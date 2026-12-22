"""The automatic drain's process handling in `scripts/auto_drain.py`. No Bluetooth."""

from __future__ import annotations

import asyncio
import importlib.util
import os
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
