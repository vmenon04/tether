"""`tether-mac restore`: bring recordings back from a backup that `tether-mac backup` made
(docs/design/backups.md). Adds what this Mac lacks and replaces nothing; the worker then
computes the nights again."""

from __future__ import annotations

import contextlib
import errno
import json
import re
import subprocess
import tarfile
import zlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from tether.mac.backup import (
    FOLDER,
    KEPT_SETTINGS,
    SUFFIX,
    WORDS,
    Age,
    BackupError,
    Target,
    backed_up,
    known_words,
    read_target,
    recordings,
    save_words,
    working_folder,
    write_target,
)
from tether.mac.install import set_whoop_app, wait_until_up
from tether.mac.layout import Layout, read_settings, write_settings
from tether.mac.setup import Launchctl, launchctl, start, stop
from tether.mac.update import no_backup, record_url

Ask = Callable[[str], str]


@dataclass
class Restored:
    added: list[str] = field(default_factory=list)
    already: int = 0
    damaged: list[str] = field(default_factory=list)


def find_backups(chosen: Path) -> list[Path]:
    """The folder of each backup in `chosen`, which may also be that folder itself."""
    places = (chosen, *chosen.glob("*"), *chosen.glob(f"{FOLDER}/*"))
    return sorted({place for place in places if (place / "key.age").is_file()})


def read_words(text: str) -> str:
    """The words as age wants them, from however they were typed. The start of a word
    is enough, but a word that isn't in the list is not swapped for a similar one."""
    known = known_words()
    words = []
    for number, typed in enumerate(re.findall(r"[a-z]+", text.lower()), 1):
        fitting = [typed] if typed in known else [w for w in known if w.startswith(typed)]
        if len(fitting) != 1:
            raise BackupError("wrong_words", f"Word {number}, {typed}, is not a recovery word.")
        words += fitting
    if len(words) != WORDS:
        raise BackupError("wrong_words", f"There are {WORDS} recovery words, not {len(words)}.")
    return "-".join(words)


def open_key(age: Age, folder: Path, words: str) -> bytes:
    try:
        return age.unlock((folder / "key.age").read_bytes(), words)
    except BackupError as error:
        if "incorrect passphrase" in str(error):
            raise BackupError("wrong_words", "These words don't open this backup.") from error
        raise


def restore(
    layout: Layout,
    folder: Path,
    words: str,
    *,
    ctl: Launchctl = launchctl,
    up: Callable[[str], bool] = wait_until_up,
    progress: Callable[[int, int], None] = lambda done, total: None,
) -> Restored:
    age = Age(layout)
    age.install()
    key = open_key(age, folder, words)
    target = Target(folder.resolve(), age.recipient(key))
    with no_backup(layout):
        here = {path.name for path in recordings(layout)}
        names = sorted(backed_up(target))
        result = Restored(already=len(here.intersection(names)))
        with working_folder(layout, "restore-work") as work:
            missing = [name for name in names if name not in here]
            for number, name in enumerate(missing):
                progress(number, len(missing))
                # Moved into place whole, so the worker never reads half a recording.
                own = work / str(number)
                own.mkdir()
                if unpack(age, key, target.captures / f"{name}{SUFFIX}", own, name):
                    (own / name).rename(layout.captures / name)
                    result.added.append(name)
                else:
                    result.damaged.append(name)
            progress(len(missing), len(missing))
        if not here:
            use_settings(layout, read_kept(age, key, folder), ctl, up)
        save_words(layout, target, words)
        if read_target(layout) is None:
            write_target(layout, target)
    return result


def unpack(age: Age, key: bytes, file: Path, work: Path, name: str) -> bool:
    """Whether the recording came out whole. Only then may it be used: age checks a file piece
    by piece, so the start of a damaged one still opens."""
    process = subprocess.Popen(  # noqa: S603
        [age.bin / "age", "-d", "-i", "-", str(file)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    assert process.stdin is not None
    assert process.stdout is not None
    try:
        with contextlib.suppress(BrokenPipeError):  # age stopped; its exit code says so
            process.stdin.write(key)
            process.stdin.close()
        with tarfile.open(fileobj=process.stdout, mode="r|gz") as tar:
            tar.extractall(work, filter="data")
        while process.stdout.read(1 << 20):
            pass
        return process.wait() == 0 and [path.name for path in work.iterdir()] == [name]
    except (tarfile.TarError, EOFError, zlib.error, OSError) as error:
        if isinstance(error, OSError) and error.errno in (errno.ENOSPC, errno.EDQUOT):
            raise BackupError("no_space", "There is not enough space on this Mac.") from error
        return False
    finally:
        process.kill()
        process.wait()
        process.stdout.close()


def read_kept(age: Age, key: bytes, folder: Path) -> dict[str, object]:
    """The settings in the backup. Without them the recordings still come back."""
    file = folder / "settings.json.age"
    try:
        kept = json.loads(age.run("age", "-d", "-i", "-", str(file), data=key))
    except (BackupError, ValueError):
        return {}
    return kept if isinstance(kept, dict) else {}


def use_settings(
    layout: Layout, kept: Mapping[str, object], ctl: Launchctl, up: Callable[[str], bool]
) -> None:
    if "whoop_app" in kept:
        set_whoop_app(layout, bool(kept["whoop_app"]))
    chosen = {name: str(kept[name]) for name in KEPT_SETTINGS if name in kept}
    before = read_settings(layout.settings)
    if all(before.get(name) == value for name, value in chosen.items()):
        return
    stop(ctl)  # they read their settings when they start
    try:
        write_settings(layout, chosen)
    finally:
        start(layout, ctl)
    if not up(str(record_url(layout))):
        raise BackupError("failed", f"Tether did not start again. See the logs in {layout.logs}")


def restore_for_app(layout: Layout, folder: Path, ask: Ask) -> int:
    """`--json`: the words come as a line of input unless the backup has them. Each line of
    output is an object: how far it is, and at the end what came back or what went wrong."""

    def tell(**line: object) -> None:
        print(json.dumps(line), flush=True)

    try:
        words = read_words(kept_words(folder) or ask(""))
        result = restore(
            layout, folder, words, progress=lambda done, total: tell(done=done, total=total)
        )
    except BackupError as error:
        tell(code=error.code, text=str(error))
        return 1
    tell(added=len(result.added), already=result.already, damaged=len(result.damaged))
    return 0


def kept_words(folder: Path) -> str | None:
    try:
        return (folder / "recovery-words.txt").read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


def command(layout: Layout, chosen: Path, ask: Ask, *, as_json: bool = False) -> int:
    if as_json:
        return restore_for_app(layout, chosen, ask)
    found = find_backups(chosen.expanduser())
    if not found:
        print(f"There is no Tether backup in {chosen}")
        return 1
    if len(found) > 1:
        print("There is more than one backup. Name one of these folders:")
        for folder in found:
            print(f"  {folder}")
        return 2
    folder = found[0]
    try:
        words = read_words(kept_words(folder) or ask("Type your ten recovery words: "))
        print("Bringing your recordings back", flush=True)
        result = restore(layout, folder, words)
    except BackupError as error:
        print(error)
        return 1
    print(f"Brought back: {len(result.added)}. Already here: {result.already}.")
    if result.added:
        print("Tether now computes your nights again, the newest first. That can take a while.")
    if result.damaged:
        print("These could not be read, and were left out:")
        for name in result.damaged:
            print(f"  {name}")
        return 1
    return 0
