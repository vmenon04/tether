"""The automatic drain's process handling in `scripts/auto_drain.py`. No Bluetooth."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import signal
import subprocess
import sys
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


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT])
async def test_stopping_the_script_stops_the_drain(
    script: ModuleType, tmp_path: Path, number: signal.Signals
) -> None:
    """The whole script against a stand-in band.py: the drain used to carry on alone,
    holding the band's connection."""
    pid_file, interrupted = tmp_path / "drain.pid", tmp_path / "interrupted"
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "band.py").write_text(
        "import os, sys, time\n"
        "from pathlib import Path\n"
        "if sys.argv[1] == 'drain':\n"
        "    try:\n"
        f"        Path({str(pid_file)!r}).write_text(str(os.getpid()))\n"
        "        time.sleep(60)\n"
        "    except KeyboardInterrupt:\n"
        f"        Path({str(interrupted)!r}).touch()\n"
    )
    config_path, state_path, _ = script.folders(sys.platform, tmp_path, {})
    config_path.parent.mkdir(parents=True)
    config_path.write_text(
        json.dumps({"repo": str(tmp_path), "host": "server", "python": sys.executable})
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
    process = await asyncio.create_subprocess_exec(
        sys.executable, str(SCRIPT), env={**env, "HOME": str(tmp_path)}
    )
    try:
        for _ in range(200):
            if pid_file.exists() and pid_file.read_text():
                break
            await asyncio.sleep(0.1)
        drain = int(pid_file.read_text())
        process.send_signal(number)
        assert await asyncio.wait_for(process.wait(), timeout=15) == 0
    finally:
        if process.returncode is None:
            process.kill()
    assert not alive(drain)
    assert interrupted.exists()  # asked to stop, so it could disconnect; not killed
    state = json.loads(state_path.read_text())
    assert state["last_success"] is None
    assert state["pending_push"] is True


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
