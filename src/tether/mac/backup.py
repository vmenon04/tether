"""`tether-mac backup`: a copy of each recording, encrypted, in a folder the person chooses
(docs/design/backups.md). The band keeps about three weeks, and the database is computed
from the recordings, so they are what has to survive this Mac.

age (github.com/FiloSottile/age) encrypts to a public key. The key that opens the backup is
in the backup folder too, locked with ten words. `words.txt` is the BIP 39 English list, which
age also uses.

The words also stay on this Mac, in a file only its owner can read, so they can be shown
again: the recordings are beside it anyway. Not in the keychain, which refuses them to the
next version of an app that signs itself.
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from tether.mac.install import draining, write
from tether.mac.layout import Layout, read_settings

FOLDER = "Tether Backup"
SUFFIX = ".tar.gz.age"
WORDS = 10  # of 2,048: 110 bits, as many as age's own passphrases
SETTLE_SECONDS = 60.0  # a recording that changed more recently may still be written
BUSY = 75  # exit code when another backup runs, as in scripts/auto_drain.py
# What another install would not find out by itself. Never the passwords.
KEPT_SETTINGS = ("LOCAL_TIMEZONE", "HR_MAX_ESTIMATE")

README = """\
These are encrypted copies of the recordings Tether read from your band.

To get them back, install Tether on a Mac and run tether-mac restore with this folder. You
need your ten recovery words. Nobody can open the backup without them.

Without Tether, install age (https://github.com/FiloSottile/age), then for each file:

  age -d -i key.age captures/NAME.tar.gz.age > NAME.tar.gz
  tar -xzf NAME.tar.gz

age asks for a passphrase: the ten words with a hyphen between them, as in one-two-three.
"""


class BackupError(Exception):
    """A backup that could not be made. `code` is for the app, the text for a person."""

    def __init__(self, code: str, text: str) -> None:
        super().__init__(text)
        self.code = code


@dataclass(frozen=True)
class Target:
    folder: Path  # <chosen folder>/Tether Backup/<id>
    recipient: str  # the public key

    @property
    def captures(self) -> Path:
        return self.folder / "captures"


@dataclass(frozen=True)
class Status:
    """What the app shows; `backup-state.json`."""

    last_success: str | None = None
    last_attempt: str | None = None
    code: str | None = None  # running, done, or a BackupError's
    copied: int = 0  # recordings in the backup
    total: int = 0
    settings: str | None = None  # fingerprint of the settings last copied


# --- The files that say where backups go and how the last one went ---------------------------


def config_path(layout: Layout) -> Path:
    return layout.root / "backup-config.json"


def state_path(layout: Layout) -> Path:
    return layout.root / "backup-state.json"


def read_target(layout: Layout) -> Target | None:
    try:
        data = json.loads(config_path(layout).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    return Target(Path(data["folder"]), data["recipient"])


def write_target(layout: Layout, target: Target) -> None:
    data = {"folder": str(target.folder), "recipient": target.recipient}
    write(config_path(layout), json.dumps(data, indent=2) + "\n", 0o600)


def words_path(layout: Layout, target: Target) -> Path:
    """One file for each backup, so that a new backup leaves the words of the old one alone."""
    return layout.root / "recovery-words" / f"{target.folder.name}.txt"


def save_words(layout: Layout, target: Target, words: str) -> None:
    path = words_path(layout, target)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    write(path, f"{words}\n", 0o600)


def saved_words(layout: Layout, target: Target) -> str | None:
    try:
        return words_path(layout, target).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None


def read_status(layout: Layout) -> Status:
    try:
        return Status(**json.loads(state_path(layout).read_text(encoding="utf-8")))
    except (FileNotFoundError, ValueError, TypeError):
        return Status()


def save_status(layout: Layout, status: Status) -> Status:
    write(state_path(layout), json.dumps(asdict(status), indent=2) + "\n", 0o600)
    return status


@contextlib.contextmanager
def only_backup(layout: Layout) -> Iterator[bool]:
    """Holds the lock that `tether-mac update` waits for. False: another backup has it."""
    with (layout.root / "backup.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


# --- age -------------------------------------------------------------------------------------


class Age:
    def __init__(self, layout: Layout) -> None:
        self.bin = layout.brew / "bin"

    def install(self) -> None:
        needed = ("age", "age-keygen", "age-plugin-batchpass")
        if all((self.bin / name).exists() for name in needed):
            return
        # Not to the output, which the app reads.
        print("Installing age, which encrypts the backups", file=sys.stderr, flush=True)
        brew = [str(self.bin / "brew"), "install", "age"]
        done = subprocess.run(brew, stdout=sys.stderr, check=False)  # noqa: S603
        if done.returncode or not all((self.bin / name).exists() for name in needed):
            raise BackupError("no_age", "Homebrew could not install age. Its message is above.")

    def run(self, name: str, *arguments: str, data: bytes = b"", words: str = "") -> bytes:
        # age finds its plugin through PATH. The words go through a pipe: other programs could
        # read them from the arguments.
        env = {"PATH": f"{self.bin}:/usr/bin:/bin"}
        read, send = os.pipe()
        try:
            os.write(send, words.encode())
            os.close(send)
            if words:
                env["AGE_PASSPHRASE_FD"] = str(read)
            done = subprocess.run(  # noqa: S603
                [self.bin / name, *arguments],
                input=data,
                capture_output=True,
                env=env,
                pass_fds=[read] if words else [],
                check=False,
            )
        finally:
            os.close(read)
        if done.returncode:
            raise BackupError("failed", done.stderr.decode(errors="replace").strip()[:500])
        return done.stdout

    def new_key(self) -> bytes:
        return self.run("age-keygen")

    def recipient(self, key: bytes) -> str:
        return self.run("age-keygen", "-y", data=key).decode().strip()

    def lock(self, key: bytes, words: str) -> bytes:
        return self.run("age", "-e", "-j", "batchpass", data=key, words=words)

    def unlock(self, locked: bytes, words: str) -> bytes:
        return self.run("age", "-d", "-j", "batchpass", data=locked, words=words)

    def encrypt(self, recipient: str, data: bytes) -> bytes:
        return self.run("age", "-e", "-r", recipient, data=data)

    def encrypt_folder(self, recipient: str, folder: Path, to: Path) -> None:
        """The folder as an encrypted .tar.gz, without ever writing it to disk unencrypted."""
        with to.open("wb") as out:
            process = subprocess.Popen(  # noqa: S603
                [self.bin / "age", "-e", "-r", recipient],
                stdin=subprocess.PIPE,
                stdout=out,
                stderr=subprocess.PIPE,
            )
            assert process.stdin is not None
            assert process.stderr is not None
            broken = False
            try:
                # Level 9, the default, takes three times as long and saves 4%.
                with tarfile.open(fileobj=process.stdin, mode="w|gz", compresslevel=6) as tar:
                    tar.add(folder, folder.name, filter=anonymous)
            except BrokenPipeError:  # age stopped, and says why
                broken = True
            except BaseException:  # half a recording must not look like a whole one
                process.kill()
                process.wait()
                raise
            with contextlib.suppress(BrokenPipeError):
                process.stdin.close()
            said = process.stderr.read().decode(errors="replace").strip()
            process.stderr.close()
            if process.wait() or broken:
                if "no space left" in said:
                    raise OSError(errno.ENOSPC, "No space left on device")
                raise BackupError("failed", said[:500] or "age stopped")


def anonymous(entry: tarfile.TarInfo) -> tarfile.TarInfo | None:
    if Path(entry.name).name == ".DS_Store":
        return None
    entry.uid = entry.gid = 0
    entry.uname = entry.gname = ""
    return entry


def known_words() -> list[str]:
    return Path(__file__).with_name("words.txt").read_text(encoding="ascii").split()


def new_words() -> str:
    known = known_words()
    return "-".join(secrets.choice(known) for _ in range(WORDS))


# --- Turning backups on and off --------------------------------------------------------------


def turn_on(
    layout: Layout, chosen: Path, *, keep_words: bool = False, instead: bool = False
) -> str:
    """Make a key, and a backup folder in `chosen`. Returns the words that open it.
    `instead`: also when backups are on. The old ones stay, with their own words."""
    if (target := read_target(layout)) and not instead:
        raise BackupError("already_on", f"Backups already go to {target.folder}")
    chosen = chosen.expanduser().resolve()
    if not chosen.is_dir():
        raise BackupError("folder_missing", f"There is no folder {chosen}")
    if chosen.is_relative_to(layout.root.resolve()):
        raise BackupError("folder_inside", "Choose a folder outside Tether's own.")
    age = Age(layout)
    age.install()
    key, words = age.new_key(), new_words()
    recipient = age.recipient(key)
    locked = age.lock(key, words)
    if age.recipient(age.unlock(locked, words)) != recipient:
        raise BackupError("failed", "The recovery words did not open the key they were made for.")
    # Public keys can be long, so the folder is named after a fingerprint.
    folder = chosen / FOLDER / hashlib.sha256(recipient.encode()).hexdigest()[:8]
    target = Target(folder, recipient)
    with explained(target):
        target.captures.mkdir(parents=True)
        place(locked, folder / "key.age")
        place(README.encode(), folder / "README.txt")
        if keep_words:
            place(f"{words}\n".encode(), folder / "recovery-words.txt")
    save_words(layout, target, words)
    save_status(layout, Status())
    write_target(layout, target)
    return words


def keep_with_backup(layout: Layout) -> None:
    """Put the words in the backup folder, for a person who would lose them."""
    target = read_target(layout)
    if target is None:
        raise BackupError("off", "Backups are off.")
    with explained(target):
        words = saved_words(layout, target)
        if words is None:
            raise BackupError("no_words", "The words of this backup are not on this Mac.")
        place(f"{words}\n".encode(), target.folder / "recovery-words.txt")


def turn_off(layout: Layout) -> Path | None:
    """Stop making backups. Those already made stay where they are."""
    target = read_target(layout)
    config_path(layout).unlink(missing_ok=True)
    state_path(layout).unlink(missing_ok=True)
    return target.folder if target else None


# --- Making a backup -------------------------------------------------------------------------


@contextlib.contextmanager
def explained(target: Target) -> Iterator[None]:
    try:
        yield
    except OSError as error:
        if error.errno in (errno.ENOSPC, errno.EDQUOT):
            raise BackupError("no_space", "There is no space left for the backup.") from error
        if error.errno in (errno.EPERM, errno.EACCES, errno.EROFS):
            raise BackupError("no_access", f"Tether may not write to {target.folder}") from error
        if not target.folder.is_dir():
            raise missing(target) from error
        raise BackupError("failed", f"{type(error).__name__}: {error.strerror}") from error


def missing(target: Target) -> BackupError:
    return BackupError("folder_missing", f"The backup folder can't be found: {target.folder}")


def recordings(layout: Layout) -> list[Path]:
    """Every recording, oldest first: a folder in `captures/`, named after its time."""
    return sorted(
        path
        for path in layout.captures.iterdir()
        if path.is_dir() and not path.name.startswith(".")
    )


def changed_at(folder: Path) -> float:
    return max(path.stat().st_mtime for path in (folder, *folder.rglob("*")))


def backed_up(target: Target) -> set[str]:
    """Names only: opening a file that iCloud has moved off this Mac would download it.
    Before macOS 14 such a file was listed as .<name>.icloud."""
    names = (path.name for path in target.captures.iterdir())
    whole = (
        name[1:].removesuffix(".icloud")
        if name.startswith(".") and name.endswith(".icloud")
        else name
        for name in names
    )
    return {name.removesuffix(SUFFIX) for name in whole if name.endswith(SUFFIX)}


def place(data: bytes, to: Path) -> None:
    with tempfile.TemporaryDirectory() as work:
        made = Path(work) / to.name
        made.write_bytes(data)
        copy(made, to)


def copy(made: Path, to: Path) -> None:
    """Under a temporary name until what is there reads back the same, so half a file is never
    taken for a backup."""
    part = to.with_name(f".{to.name}.part")
    try:
        with made.open("rb") as source, part.open("wb") as out:
            while chunk := source.read(1 << 20):
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        if digest(part) != digest(made):
            raise BackupError("failed", f"{to.name} did not read back as it was written.")
        part.replace(to)
    finally:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)


def digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


@contextlib.contextmanager
def working_folder(layout: Layout, name: str = "backup-work") -> Iterator[Path]:
    """One fixed place, so what a killed backup left is cleared by the next."""
    work = layout.root / name
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(mode=0o700)
    try:
        yield work
    finally:
        shutil.rmtree(work, ignore_errors=True)


def kept_settings(layout: Layout) -> bytes:
    settings = read_settings(layout.settings)
    drains = json.loads(layout.drain_config.read_text(encoding="utf-8"))
    kept: dict[str, object] = {name: settings[name] for name in KEPT_SETTINGS if name in settings}
    kept["whoop_app"] = bool(drains.get("restore"))
    return json.dumps(kept, sort_keys=True).encode()


def back_up(layout: Layout, target: Target, *, now: Callable[[], float] = time.time) -> Status:
    """Copy what the backup lacks. Nothing in it is ever deleted, and no recording replaced."""

    def stamp() -> str:
        return datetime.fromtimestamp(now(), UTC).isoformat(timespec="seconds")

    status = replace(read_status(layout), last_attempt=stamp(), code="running")
    try:
        # Never made again here: an unplugged disk's folder would appear on the Mac's own disk.
        if not target.captures.is_dir():
            raise missing(target)
        with explained(target):
            every = recordings(layout)
            if draining(layout):  # the newest may be the one being written
                every = every[:-1]
            every = [path for path in every if now() - changed_at(path) >= SETTLE_SECONDS]
            done = backed_up(target)
            waiting = [path for path in every if path.name not in done]
            total = len(done) + len(waiting)
            status = save_status(layout, replace(status, copied=len(done), total=total))
            age = Age(layout)
            settings = kept_settings(layout)
            fingerprint = hashlib.sha256(settings).hexdigest()
            if status.settings != fingerprint:
                sealed = age.encrypt(target.recipient, settings)
                place(sealed, target.folder / "settings.json.age")
                status = save_status(layout, replace(status, settings=fingerprint))
            with working_folder(layout) as work:
                for path in waiting:
                    made = work / f"{path.name}{SUFFIX}"
                    age.encrypt_folder(target.recipient, path, made)
                    copy(made, target.captures / made.name)
                    made.unlink()
                    status = save_status(layout, replace(status, copied=status.copied + 1))
    except BaseException as error:
        code = error.code if isinstance(error, BackupError) else "stopped"
        save_status(layout, replace(status, code=code))
        raise
    return save_status(layout, replace(status, code="done", last_success=stamp()))


# --- The command -----------------------------------------------------------------------------


def run_backup(layout: Layout) -> int:
    target = read_target(layout)
    if target is None:
        print("Backups are off. To turn them on: tether-mac backup on <folder>")
        return 1
    with only_backup(layout) as mine:
        if not mine:
            print("A backup is already running.")
            return BUSY
        before = read_status(layout).copied
        try:
            status = back_up(layout, target)
        except BackupError as error:
            print(error)
            return 1
    new = status.copied - before
    print(f"Recordings backed up: {status.copied}, of which {new} new.")
    return 0


def show_status(layout: Layout) -> None:
    target, status = read_target(layout), read_status(layout)
    if target is None:
        print("Backups are off.")
        return
    print(f"Backups go to {target.folder}")
    print(f"Last backup: {status.last_success or 'never'}")
    print(f"Recordings: {status.copied} of {status.total}")
    if status.code not in (None, "done"):
        print(f"The last try: {status.code}")


def turn_on_for_app(layout: Layout, folder: Path) -> int:
    """`on --json`: only makes the key and the folder, so the app can show the words at once.
    It then runs `tether-mac backup` itself."""
    answer: dict[str, str]
    try:
        answer = {"words": turn_on(layout, folder, instead=True)}
    except BackupError as error:
        answer = {"code": error.code, "text": str(error)}
    print(json.dumps(answer))
    return 0 if "words" in answer else 1


def command(
    layout: Layout,
    action: str,
    folder: Path | None,
    *,
    keep_words: bool = False,
    as_json: bool = False,
) -> int:
    if action == "status":
        show_status(layout)
        return 0
    if action == "off":
        left = turn_off(layout)
        print(f"Backups are off. Those already made are in {left}" if left else "They were off.")
        return 0
    if action == "words":
        target = read_target(layout)
        words = saved_words(layout, target) if target else None
        print(words.replace("-", " ") if words else "There are no recovery words on this Mac.")
        return 0 if words else 1
    if action == "keep-words":
        try:
            keep_with_backup(layout)
        except BackupError as error:
            print(error)
            return 1
        return 0
    if action == "on":
        if folder is None:
            print("Say where: tether-mac backup on <folder>")
            return 2
        if as_json:
            return turn_on_for_app(layout, folder)
        try:
            words = turn_on(layout, folder, keep_words=keep_words)
        except BackupError as error:
            print(error)
            return 1
        print("Your recovery words:\n")
        print(f"  {words.replace('-', ' ')}\n")
        print(
            "They open the backup on another Mac. Save them somewhere other than this one: if you"
        )
        print("lose it, nobody can open the backup without them.")
        print("To see them again: tether-mac backup words\n")
        if keep_words:
            print("They are also in the backup folder, so anyone who can open it can read it.\n")
    return run_backup(layout)
