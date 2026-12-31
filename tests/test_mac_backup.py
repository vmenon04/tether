"""Backups of a Mac install, with a stand-in for age. scripts/check_mac_backup.sh, run by the
`mac` job in ci.yml, uses the real one."""

from __future__ import annotations

import fcntl
import io
import json
import os
import shutil
import stat
import sys
import tarfile
import threading
import time
from pathlib import Path

import pytest

from tether.mac import __main__ as cli
from tether.mac import backup
from tether.mac.backup import (
    BUSY,
    SUFFIX,
    BackupError,
    Target,
    back_up,
    backed_up,
    new_words,
    read_status,
    read_target,
    run_backup,
    turn_off,
    turn_on,
)
from tether.mac.install import uninstall
from tether.mac.layout import Layout, read_settings
from tether.mac.restore import find_backups, read_words, restore
from tether.mac.update import no_backup

# "Encrypts" by writing who can open the data in front of it, and a mark after it. As with age,
# a file cut short is noticed only after most of it was written out.
AGE = f"""#!{sys.executable}
import os, sys
args = sys.argv[1:]
data = sys.stdin.buffer.read()
if "-i" in args:
    who = b"age1public" if data.startswith(b"AGE-SECRET") else b"?"
    data = open(args[-1], "rb").read()
elif "batchpass" in args:
    who = os.read(int(os.environ["AGE_PASSPHRASE_FD"]), 1000)
else:
    who = args[args.index("-r") + 1].encode()
if "-d" in args:
    owner, _, data = data.partition(b"|")
    if owner != who:
        sys.exit("incorrect passphrase")
    sys.stdout.buffer.write(data.removesuffix(b"|end"))
    if not data.endswith(b"|end"):
        sys.exit("unexpected EOF")
else:
    sys.stdout.buffer.write(who + b"|" + data + b"|end")
"""
KEYGEN = f"""#!{sys.executable}
import sys
print("age1public" if "-y" in sys.argv else "AGE-SECRET-KEY-1")
"""


@pytest.fixture
def layout(tmp_path: Path) -> Layout:
    layout = Layout(tmp_path / "home", brew=tmp_path / "brew")
    layout.captures.mkdir(parents=True)
    layout.settings.write_text(
        "POSTGRES_PASSWORD=secret\nLOCAL_TIMEZONE=Europe/Paris\nHR_MAX_ESTIMATE=180\n"
    )
    layout.drain_config.write_text('{"restore": false}')
    programs = layout.brew / "bin"
    programs.mkdir(parents=True)
    for name, text in (("age", AGE), ("age-keygen", KEYGEN), ("age-plugin-batchpass", AGE)):
        (programs / name).write_text(text)
        (programs / name).chmod(0o755)
    return layout


@pytest.fixture
def disk(tmp_path: Path) -> Path:
    disk = tmp_path / "disk"
    disk.mkdir()
    return disk


def record(layout: Layout, name: str, text: str = "beats", age: float = 3600) -> Path:
    folder = layout.captures / name
    folder.mkdir()
    (folder / "notifications.jsonl").write_text(text)
    for path in (folder / "notifications.jsonl", folder):
        os.utime(path, (time.time() - age, time.time() - age))
    return folder


def another_mac(layout: Layout, tmp_path: Path) -> Layout:
    other = Layout(tmp_path / "other", brew=layout.brew)
    other.captures.mkdir(parents=True)
    other.settings.write_text("LOCAL_TIMEZONE=America/New_York\nAPI_PORT=8000\n")
    other.drain_config.write_text('{"restore": true}')
    return other


class Launchd:
    """Every agent runs at first; `calls` are the changes."""

    def __init__(self) -> None:
        self.gone: set[str] = set()
        self.calls: list[str] = []

    def __call__(self, arguments: list[str]) -> tuple[int, str]:
        name = arguments[-1].rsplit("/", 1)[-1].removesuffix(".plist")
        if arguments[0] == "print":
            return (113, "") if name in self.gone else (0, "state = running")
        self.calls.append(arguments[0])
        (self.gone.add if arguments[0] == "bootout" else self.gone.discard)(name)
        return 0, ""


def on(layout: Layout, disk: Path, *, keep_words: bool = False) -> Target:
    turn_on(layout, disk, keep_words=keep_words)
    target = read_target(layout)
    assert target is not None
    return target


def opened(path: Path) -> bytes:
    owner, _, data = path.read_bytes().partition(b"|")
    assert owner == b"age1public"
    return data.removesuffix(b"|end")


def test_a_recording_is_copied_once_and_can_be_opened(layout: Layout, disk: Path) -> None:
    target = on(layout, disk)
    source = record(layout, "20261220-080000-drain")
    (source / ".DS_Store").write_text("x")
    os.utime(source / ".DS_Store", (0, 0))
    os.utime(source, (0, 0))
    status = back_up(layout, target)
    assert (status.code, status.copied, status.total) == ("done", 1, 1)
    assert status.last_success is not None
    made = target.captures / f"20261220-080000-drain{SUFFIX}"
    with tarfile.open(fileobj=io.BytesIO(opened(made))) as tar:
        assert tar.getnames() == [
            "20261220-080000-drain",
            "20261220-080000-drain/notifications.jsonl",
        ]
        member = tar.extractfile("20261220-080000-drain/notifications.jsonl")
        assert member is not None
        assert member.read() == b"beats"
        assert {(entry.uid, entry.uname) for entry in tar} == {(0, "")}

    before = made.stat().st_mtime_ns
    record(layout, "20261221-080000-drain")
    assert back_up(layout, target).copied == 2
    assert made.stat().st_mtime_ns == before
    assert [path.name for path in target.captures.iterdir() if path.name.startswith(".")] == []
    assert not (layout.root / "backup-work").exists()


def test_the_backup_keeps_what_the_mac_lost(layout: Layout, disk: Path) -> None:
    target = on(layout, disk)
    record(layout, "20261221-080000-drain")
    back_up(layout, target)
    shutil.rmtree(layout.captures / "20261221-080000-drain")
    assert back_up(layout, target).copied == 1
    assert backed_up(target) == {"20261221-080000-drain"}


def test_a_recording_being_written_waits(layout: Layout, disk: Path) -> None:
    target = on(layout, disk)
    record(layout, "20261220-080000-drain")
    record(layout, "20261221-080000-drain")
    record(layout, "20261222-080000-drain", age=5)  # by hand in a terminal: no lock, but fresh
    with (layout.root / "drain.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert back_up(layout, target).copied == 2  # all but the newest
    assert backed_up(target) == {"20261220-080000-drain", "20261221-080000-drain"}
    assert back_up(layout, target, now=lambda: time.time() + 120).copied == 3


def test_the_settings_go_along_but_no_password(layout: Layout, disk: Path) -> None:
    target = on(layout, disk)
    back_up(layout, target)
    sealed = target.folder / "settings.json.age"
    assert json.loads(opened(sealed)) == {
        "HR_MAX_ESTIMATE": "180",
        "LOCAL_TIMEZONE": "Europe/Paris",
        "whoop_app": False,
    }
    before = sealed.stat().st_ino
    back_up(layout, target)
    assert sealed.stat().st_ino == before  # written again only after a change
    layout.drain_config.write_text('{"restore": true}')
    back_up(layout, target)
    assert json.loads(opened(sealed))["whoop_app"] is True


def test_the_words_open_the_key_and_stay_on_this_mac(layout: Layout, disk: Path) -> None:
    words = turn_on(layout, disk)
    target = read_target(layout)
    assert target is not None
    assert target.folder.parent == disk / "Tether Backup"
    locked = (target.folder / "key.age").read_bytes()
    assert backup.Age(layout).unlock(locked, words) == b"AGE-SECRET-KEY-1\n"
    with pytest.raises(BackupError, match="incorrect passphrase"):
        backup.Age(layout).unlock(locked, "wrong")
    kept = layout.root / "recovery-words" / f"{target.folder.name}.txt"
    assert kept.read_text() == f"{words}\n"
    assert stat.S_IMODE(kept.stat().st_mode) == 0o600
    assert stat.S_IMODE(kept.parent.stat().st_mode) == 0o700
    assert not (target.folder / "recovery-words.txt").exists()
    assert "ten recovery words" in (target.folder / "README.txt").read_text()


def test_the_words_can_be_kept_with_the_backup(layout: Layout, disk: Path) -> None:
    words = turn_on(layout, disk, keep_words=True)
    target = read_target(layout)
    assert target is not None
    assert (target.folder / "recovery-words.txt").read_text() == f"{words}\n"


def test_words_are_ten_from_a_list_of_2048() -> None:
    known = Path(backup.__file__).with_name("words.txt").read_text().split()
    assert len(set(known)) == 2048
    assert len({word[:4] for word in known}) == 2048  # four letters are enough to complete one
    words = new_words().split("-")
    assert len(words) == 10
    assert set(words) <= set(known)
    assert new_words() != new_words()


def test_an_unplugged_disk_is_not_made_up(layout: Layout, disk: Path) -> None:
    target = on(layout, disk)
    record(layout, "20261220-080000-drain")
    back_up(layout, target)
    shutil.rmtree(disk)
    with pytest.raises(BackupError, match="can't be found"):
        back_up(layout, target)
    assert not disk.exists()
    status = read_status(layout)
    assert status.code == "folder_missing"
    assert status.last_success is not None


def test_a_failure_leaves_no_half_backup(
    layout: Layout, disk: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = on(layout, disk)
    record(layout, "20261220-080000-drain")

    def full(descriptor: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("tether.mac.backup.os.fsync", full)
    with pytest.raises(BackupError, match="no space"):
        back_up(layout, target)
    assert read_status(layout).code == "no_space"
    assert list(target.captures.iterdir()) == []


def test_age_failing_is_an_error(layout: Layout, disk: Path) -> None:
    target = on(layout, disk)
    back_up(layout, target)
    record(layout, "20261220-080000-drain", text="x" * 500_000)
    (layout.brew / "bin" / "age").write_text("#!/bin/sh\necho broken >&2\nexit 1\n")
    with pytest.raises(BackupError, match="broken"):
        back_up(layout, target)
    assert backed_up(target) == set()


def test_what_reads_back_differently_is_refused(
    layout: Layout, disk: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = on(layout, disk)
    monkeypatch.setattr("tether.mac.backup.digest", lambda path: path.name)
    record(layout, "20261220-080000-drain")
    with pytest.raises(BackupError, match="read back"):
        back_up(layout, target)
    assert list(target.captures.iterdir()) == []


def test_files_icloud_moved_away_count(layout: Layout, disk: Path) -> None:
    target = on(layout, disk)
    (target.captures / f".20261220-080000-drain{SUFFIX}.icloud").touch()
    (target.captures / f".20261221-080000-drain{SUFFIX}.part").touch()
    (target.captures / "notes.txt").touch()
    assert backed_up(target) == {"20261220-080000-drain"}


def test_the_folder_must_exist_and_be_outside(layout: Layout, disk: Path) -> None:
    with pytest.raises(BackupError, match="no folder"):
        turn_on(layout, disk / "nowhere")
    with pytest.raises(BackupError, match="outside"):
        turn_on(layout, layout.captures)
    on(layout, disk)
    with pytest.raises(BackupError, match="already"):
        turn_on(layout, disk)


def test_age_comes_from_homebrew_when_missing(layout: Layout, disk: Path) -> None:
    programs = layout.brew / "bin"
    (programs / "age-plugin-batchpass").unlink()
    with pytest.raises((BackupError, FileNotFoundError)):
        turn_on(layout, disk)
    brew = programs / "brew"
    brew.write_text(
        f'#!/bin/sh\necho "$@" > "{layout.root}/asked"\ntouch "{programs}/age-plugin-batchpass"\n'
    )
    brew.chmod(0o755)
    on(layout, disk)
    assert (layout.root / "asked").read_text() == "install age\n"


def test_turning_off_leaves_the_backups(layout: Layout, disk: Path) -> None:
    target = on(layout, disk)
    assert turn_off(layout) == target.folder
    assert target.folder.is_dir()
    assert turn_off(layout) is None
    assert run_backup(layout) == 1


def test_deleting_the_data_shows_the_words_a_last_time(
    layout: Layout, disk: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    words = turn_on(layout, disk)
    for folder in (layout.logs, layout.agents):
        folder.mkdir(parents=True, exist_ok=True)
    launchd = Launchd()
    assert uninstall(layout, lambda question: "delete", delete_data=True, ctl=launchd)
    said = capsys.readouterr().out
    assert words.replace("-", " ") in said
    assert str(disk) in said
    assert not layout.root.exists()
    assert (disk / "Tether Backup").is_dir()


def test_one_backup_at_a_time_and_an_update_waits(layout: Layout, disk: Path) -> None:
    on(layout, disk)
    entered = threading.Event()

    def update() -> None:
        with no_backup(layout):
            entered.set()

    with backup.only_backup(layout) as mine:
        assert mine
        assert run_backup(layout) == BUSY
        waiting = threading.Thread(target=update)
        waiting.start()
        assert not entered.wait(0.2)
    assert entered.wait(5)
    waiting.join()


def test_the_command(
    layout: Layout, disk: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "Layout", lambda home: layout)
    record(layout, "20261220-080000-drain")
    assert cli.main(["backup"]) == 1
    assert cli.main(["backup", "on"]) == 2
    assert cli.main(["backup", "on", str(disk)]) == 0
    said = capsys.readouterr().out
    assert "Your recovery words" in said
    assert "Recordings backed up: 1, of which 1 new." in said
    assert cli.main(["backup", "status"]) == 0
    assert "Recordings: 1 of 1" in capsys.readouterr().out
    assert cli.main(["backup", "off"]) == 0
    assert cli.main(["backup", "status"]) == 0
    assert "Backups are off." in capsys.readouterr().out


def test_what_the_app_uses(
    layout: Layout, disk: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "Layout", lambda home: layout)
    assert cli.main(["backup", "on", str(disk / "gone"), "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "folder_missing"
    assert cli.main(["backup", "on", str(disk), "--json"]) == 0
    words = json.loads(capsys.readouterr().out)["words"]
    target = read_target(layout)
    assert target is not None
    assert backed_up(target) == set()  # the app starts the first backup itself

    assert cli.main(["backup", "words"]) == 0
    assert capsys.readouterr().out == words.replace("-", " ") + "\n"
    kept = target.folder / "recovery-words.txt"
    assert not kept.exists()
    assert cli.main(["backup", "keep-words"]) == 0
    assert kept.read_text() == f"{words}\n"


# --- Restoring -------------------------------------------------------------------------------


def test_another_mac_gets_everything_back(layout: Layout, disk: Path, tmp_path: Path) -> None:
    words = turn_on(layout, disk)
    target = read_target(layout)
    assert target is not None
    first = record(layout, "20261220-080000-drain", "one")
    record(layout, "20261221-080000-drain", "two")
    back_up(layout, target)

    other, launchd = another_mac(layout, tmp_path), Launchd()
    (found,) = find_backups(disk)
    result = restore(other, found, words, ctl=launchd, up=lambda url: True)
    assert result.added == ["20261220-080000-drain", "20261221-080000-drain"]
    assert (result.already, result.damaged) == (0, [])
    brought = other.captures / "20261220-080000-drain" / "notifications.jsonl"
    assert brought.read_text() == "one"
    assert brought.stat().st_mtime == pytest.approx(
        (first / "notifications.jsonl").stat().st_mtime, abs=1
    )
    settings = read_settings(other.settings)
    assert (settings["LOCAL_TIMEZONE"], settings["HR_MAX_ESTIMATE"]) == ("Europe/Paris", "180")
    assert json.loads(other.drain_config.read_text())["restore"] is False
    assert set(launchd.calls) == {"bootout", "bootstrap"}
    assert launchd.gone == set()
    assert not (other.root / "restore-work").exists()
    assert backup.saved_words(other, target) == words
    assert read_target(other) == target  # and it goes on backing up there
    assert back_up(other, target).copied == 2


def test_a_mac_with_data_keeps_its_own(layout: Layout, disk: Path, tmp_path: Path) -> None:
    words = turn_on(layout, disk)
    target = read_target(layout)
    assert target is not None
    record(layout, "20261220-080000-drain", "one")
    record(layout, "20261221-080000-drain", "two")
    back_up(layout, target)
    other, launchd = another_mac(layout, tmp_path), Launchd()
    record(other, "20261220-080000-drain", "its own")
    result = restore(other, target.folder, words, ctl=launchd, up=lambda url: True)
    assert (result.added, result.already) == (["20261221-080000-drain"], 1)
    kept = other.captures / "20261220-080000-drain" / "notifications.jsonl"
    assert kept.read_text() == "its own"
    assert read_settings(other.settings)["LOCAL_TIMEZONE"] == "America/New_York"
    assert launchd.calls == []


def test_a_damaged_recording_is_left_out(layout: Layout, disk: Path, tmp_path: Path) -> None:
    words = turn_on(layout, disk)
    target = read_target(layout)
    assert target is not None
    for day in (20, 21, 22):
        record(layout, f"202612{day}-080000-drain", "beats " * 5000)
    back_up(layout, target)
    cut = target.captures / f"20261220-080000-drain{SUFFIX}"
    cut.write_bytes(cut.read_bytes()[:-20])
    (target.captures / f"20261221-080000-drain{SUFFIX}").write_bytes(b"nothing")
    other = another_mac(layout, tmp_path)
    result = restore(other, target.folder, words, ctl=Launchd(), up=lambda url: True)
    assert result.added == ["20261222-080000-drain"]
    assert result.damaged == ["20261220-080000-drain", "20261221-080000-drain"]
    assert [path.name for path in other.captures.iterdir()] == ["20261222-080000-drain"]


def test_wrong_words_change_nothing(layout: Layout, disk: Path, tmp_path: Path) -> None:
    target = on(layout, disk)
    other = another_mac(layout, tmp_path)
    with pytest.raises(BackupError, match="don't open"):
        restore(other, target.folder, new_words(), ctl=Launchd())
    assert read_target(other) is None


def test_words_can_be_typed_loosely() -> None:
    words = "abandon-ability-able-about-above-absent-absorb-abstract-absurd-zoo"
    assert read_words(words) == words
    assert read_words("1 Abandon  2. abil, ABLE about abov absen absorb abst absu zoo\n") == words
    for wrong in ("xylo", "ab", "abilities"):
        with pytest.raises(BackupError, match=f"Word 2, {wrong},"):
            read_words(f"abandon {wrong}")
    with pytest.raises(BackupError, match="not 2"):
        read_words("abandon zoo")


def test_the_restore_command(
    layout: Layout, disk: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "Layout", lambda home: layout)
    assert cli.main(["restore", str(disk)]) == 1
    assert "no Tether backup" in capsys.readouterr().out
    target = on(layout, disk, keep_words=True)
    record(layout, "20261220-080000-drain")
    back_up(layout, target)
    assert cli.main(["restore", str(disk)]) == 0  # the words are in the folder
    assert "Brought back: 0. Already here: 1." in capsys.readouterr().out
    shutil.copytree(target.folder, target.folder.with_name("second"))
    assert cli.main(["restore", str(disk)]) == 2
    assert "more than one" in capsys.readouterr().out


def test_restoring_for_the_app(
    layout: Layout,
    disk: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    words = turn_on(layout, disk)
    target = read_target(layout)
    assert target is not None
    record(layout, "20261220-080000-drain")
    record(layout, "20261221-080000-drain")
    back_up(layout, target)
    other = another_mac(layout, tmp_path)
    record(other, "20261220-080000-drain")
    monkeypatch.setattr(cli, "Layout", lambda home: other)

    def run(typed: str) -> tuple[int, list[dict[str, object]]]:
        monkeypatch.setattr("builtins.input", lambda prompt: typed)
        code = cli.main(["restore", str(target.folder), "--json"])
        return code, [json.loads(line) for line in capsys.readouterr().out.splitlines()]

    code, (problem,) = run(new_words())
    assert (code, problem["code"]) == (1, "wrong_words")
    assert run(words) == (
        0,
        [
            {"done": 0, "total": 1},
            {"done": 1, "total": 1},
            {"added": 1, "already": 1, "damaged": 0},
        ],
    )
    (target.folder / "recovery-words.txt").write_text(words)
    code, lines = run("not asked for")
    assert (code, lines[-1]["added"]) == (0, 0)
