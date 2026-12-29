"""The automatic drain's process handling in `scripts/auto_drain.py`. No Bluetooth."""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import json
import os
import signal
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "auto_drain.py"


@pytest.fixture
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("auto_drain_script", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def test_a_time_out_stops_the_child_the_command_started(
    script: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`uv run` starts Python; killing only uv left that Python holding the band."""
    monkeypatch.setattr(script, "STOP_GRACE_SECONDS", 1.0)
    pid_file = tmp_path / "child.pid"
    # The child ignores SIGINT, like a drain stuck in a Bluetooth call.
    child = (
        "import os, signal, sys, time; signal.signal(signal.SIGINT, signal.SIG_IGN); "
        "open(sys.argv[1], 'w').write(str(os.getpid())); time.sleep(60)"
    )
    parent = (
        "import subprocess, sys, time; "
        f"subprocess.Popen([sys.executable, '-c', {child!r}, sys.argv[1]]); time.sleep(60)"
    )
    run = script.make_runner(timeout=2.0)
    # Killing only the leader also hung here, waiting on the orphan's copy of the pipe.
    code, output = await asyncio.wait_for(
        run([sys.executable, "-c", parent, str(pid_file)], tmp_path, {}), timeout=15
    )
    assert (code, output) == (124, "")
    pid = int(pid_file.read_text())
    for _ in range(50):
        if not alive(pid):
            break
        await asyncio.sleep(0.1)
    assert not alive(pid)


async def test_a_command_that_finishes_reports_its_code_and_output(
    script: ModuleType, tmp_path: Path
) -> None:
    run = script.make_runner(timeout=10.0)
    code, output = await run(
        [sys.executable, "-c", "print('done'); raise SystemExit(3)"], tmp_path, {}
    )
    assert (code, output.strip()) == (3, "done")


def test_folders_follow_each_platform(script: ModuleType) -> None:
    home = Path("/home/u")
    mac = script.folders("darwin", home, {})
    assert mac == (
        home / "Library/Application Support/tether/auto-drain-config.json",
        home / "Library/Application Support/tether/auto-drain-state.json",
        home / "Library/Logs/tether/auto-drain.log",
    )
    assert script.folders("linux", home, {}) == (
        home / ".config/tether/auto-drain-config.json",
        home / ".local/state/tether/auto-drain-state.json",
        home / ".local/state/tether/auto-drain.log",
    )
    xdg = {"XDG_CONFIG_HOME": "/c", "XDG_STATE_HOME": "/s"}
    assert script.folders("linux", home, xdg) == (
        Path("/c/tether/auto-drain-config.json"),
        Path("/s/tether/auto-drain-state.json"),
        Path("/s/tether/auto-drain.log"),
    )


class Stand:
    """The real script in its own home folder, with a stand-in band.py whose drain prints
    some progress and then takes a minute."""

    def __init__(self, script: ModuleType, home: Path) -> None:
        self.home, self.pid_file, self.interrupted = home, home / "drain.pid", home / "interrupted"
        (home / "scripts").mkdir()
        (home / "scripts" / "band.py").write_text(
            "import os, sys, time\n"
            "from pathlib import Path\n"
            "if sys.argv[1] == 'drain':\n"
            "    try:\n"
            "        print('  unsynced backlog 400 pages; newest page written now', flush=True)\n"
            "        print('  100 chunks, 0.7 MB, 47 s', flush=True)\n"
            f"        Path({str(self.pid_file)!r}).write_text(str(os.getpid()))\n"
            "        time.sleep(60)\n"
            "    except KeyboardInterrupt:\n"
            f"        Path({str(self.interrupted)!r}).touch()\n"
        )
        config, self.state_path, _ = script.folders(sys.platform, home, {})
        config.parent.mkdir(parents=True)
        config.write_text(
            json.dumps({"repo": str(home), "host": "server", "python": sys.executable})
        )
        self.progress_path = self.state_path.with_name("drain-progress.json")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
        self.env["HOME"] = str(home)

    async def start(self, *args: str) -> asyncio.subprocess.Process:
        return await asyncio.create_subprocess_exec(
            sys.executable, str(SCRIPT), *args, env=self.env
        )

    async def draining(self) -> int:
        """Wait for the drain to be under way; its process id."""
        for _ in range(200):
            if self.pid_file.exists() and self.pid_file.read_text():
                return int(self.pid_file.read_text())
            await asyncio.sleep(0.1)
        raise AssertionError("the drain never started")


@pytest.fixture
def stand(script: ModuleType, tmp_path: Path) -> Iterator[Stand]:
    stand = Stand(script, tmp_path)
    yield stand
    if stand.pid_file.exists():
        with contextlib.suppress(ProcessLookupError):
            os.kill(int(stand.pid_file.read_text()), signal.SIGKILL)


async def ends(process: asyncio.subprocess.Process) -> int:
    try:
        return await asyncio.wait_for(process.wait(), timeout=15)
    finally:
        if process.returncode is None:
            process.kill()


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT])
async def test_stopping_the_script_stops_the_drain(stand: Stand, number: signal.Signals) -> None:
    """The drain used to carry on alone, holding the band's connection."""
    process = await stand.start()
    drain = await stand.draining()
    process.send_signal(number)
    assert await ends(process) == 0
    assert not alive(drain)
    assert stand.interrupted.exists()  # asked to stop, so it could disconnect; not killed
    state = json.loads(stand.state_path.read_text())
    assert state["last_success"] is None
    assert state["pending_push"] is True
    assert not stand.progress_path.exists()


async def test_only_one_drain_runs_and_others_can_follow_it(stand: Stand) -> None:
    process = await stand.start("--now")
    drain = await stand.draining()
    for _ in range(50):
        progress = json.loads(stand.progress_path.read_text())
        if progress["chunks"]:
            break
        await asyncio.sleep(0.1)
    assert progress["pid"] == process.pid
    assert (progress["phase"], progress["pages_pending"]) == ("reading", 400)
    assert (progress["chunks"], progress["megabytes"]) == (100, 0.7)

    assert await ends(await stand.start("--now")) == 75
    assert await ends(await stand.start()) == 0  # a scheduled run just leaves
    assert stand.pid_file.read_text() == str(drain)  # neither started a drain
    assert json.loads(stand.progress_path.read_text())["pid"] == process.pid
    process.terminate()
    assert await ends(process) == 0


async def test_a_drain_left_behind_by_a_kill_still_keeps_others_out(stand: Stand) -> None:
    process = await stand.start()
    drain = await stand.draining()
    process.kill()
    await process.wait()
    assert alive(drain)
    assert await ends(await stand.start("--now")) == 75
    os.kill(drain, signal.SIGKILL)
    stand.pid_file.unlink()
    for _ in range(50):
        if not alive(drain):
            break
        await asyncio.sleep(0.1)
    process = await stand.start("--now")
    assert await stand.draining() != drain  # the lock went with it
    process.terminate()
    assert await ends(process) == 0


def test_the_copy_reads_the_configured_captures_folder(tmp_path: Path) -> None:
    captures = tmp_path / "my captures"
    captures.mkdir()
    rsync = tmp_path / "bin" / "rsync"
    rsync.parent.mkdir()
    rsync.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    rsync.chmod(0o755)
    result = subprocess.run(  # noqa: S603
        [str(SCRIPT.parent / "push_ble.sh")],
        env={
            "PATH": f"{rsync.parent}:{os.environ['PATH']}",
            "TETHER_HOST": "server",
            "CAPTURES_DIR": str(captures),
        },
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.splitlines()[2:4] == [f"{captures}/", "server:tether/captures/"]


async def test_what_was_asked_for_is_recorded_apart_from_drains(stand: Stand) -> None:
    """The stand-in band.py does nothing for `clock`, which reads as a clock that is right."""
    assert await ends(await stand.start("--clock")) == 0
    state = json.loads(stand.state_path.read_text())
    assert (state["last_request_code"], state["last_outcome_code"]) == ("clock_right", None)
    assert state["last_success"] is None
    assert await ends(await stand.start("--restore")) == 0  # no drain to restore yet
    assert json.loads(stand.state_path.read_text())["last_request_code"] == "error"


@pytest.mark.parametrize(("typed", "code"), [("reread", "drained"), ("yes", "stopped")])
async def test_the_word_for_a_reread_reaches_the_band_script(
    stand: Stand, typed: str, code: str
) -> None:
    """As the app does it: what was typed goes in on standard input, and band.py judges it."""
    (stand.home / "scripts" / "band.py").write_text(
        "import sys\n"
        "if sys.argv[1] == 'drain':\n"
        "    assert sys.argv[-2:] == ['--reread-hours', '168']\n"
        "    if input().strip() != 'reread':\n"
        "        print('Not re-reading.')\n"
    )
    config = stand.state_path.with_name("auto-drain-config.json")
    if not config.exists():  # Linux keeps it elsewhere
        config = stand.home / ".config/tether/auto-drain-config.json"
    config.write_text(json.dumps({"repo": str(stand.home), "python": sys.executable}))
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        str(SCRIPT),
        "--now",
        "--reread-hours",
        "168",
        env=stand.env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.DEVNULL,
    )
    await asyncio.wait_for(process.communicate(f"{typed}\n".encode()), timeout=15)
    state = json.loads(stand.state_path.read_text())
    assert state["last_request_code"] == code
    assert (state["last_success"] is not None) == (code == "drained")
