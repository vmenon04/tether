"""Starts one service, as its launchd agent does. launchd can't start agents in order, so api
and worker wait here for Postgres and apply any missing migrations first."""

from __future__ import annotations

import fcntl
import os
import signal
import subprocess
import time
from pathlib import Path
from types import FrameType

from tether.mac.layout import DATABASE, Layout, read_settings
from tether.mac.services import app_env, base_env, program

POSTGRES_WAIT_SECONDS = 60.0
LEFTOVER_WAIT_SECONDS = 30.0


def run_service(service: str, layout: Layout) -> int:
    """Become the service. Returns only for Postgres, or if it could not start; launchd then
    tries again."""
    settings = read_settings(layout.settings)
    started = program(service, layout, settings)
    env = {**base_env(layout), **started.env}
    if service == "postgres":
        stop_leftover(layout.cluster)
        return supervise_postgres(started.command, env)
    if service in ("api", "worker"):
        if not wait_for_postgres(layout):
            print(f"{service}: Postgres did not answer; see postgres.log", flush=True)
            return 1
        migrate(layout, {**base_env(layout), **app_env(layout, settings)})
    os.chdir(layout.program)
    os.execve(started.command[0], started.command, env)  # noqa: S606


def stop_leftover(cluster: Path) -> None:
    """If an earlier launcher was killed outright, its Postgres may still be running, and a
    second one can't use the same data. Its process id is checked first: after a restart of
    the Mac the number in the file may belong to some other program."""
    try:
        pid = int((cluster / "postmaster.pid").read_text().split("\n", 1)[0])
    except (FileNotFoundError, ValueError):
        return
    deadline = time.monotonic() + LEFTOVER_WAIT_SECONDS
    asked = False
    while str(cluster) in command_of(pid) and time.monotonic() < deadline:
        if not asked:
            print(f"postgres: stopping one left running (pid {pid})", flush=True)
            os.kill(pid, signal.SIGINT)
            asked = True
        time.sleep(0.2)


def command_of(pid: int) -> str:
    """The command line of a running process, or nothing."""
    ps = ["/bin/ps", "-ww", "-o", "command=", "-p", str(pid)]
    return subprocess.run(ps, capture_output=True, text=True, check=False).stdout  # noqa: S603


def supervise_postgres(command: list[str], env: dict[str, str]) -> int:
    """Run Postgres and pass on the signal to stop. launchd sends SIGTERM, on which Postgres
    waits for every client to leave; SIGINT closes their connections and shuts down cleanly."""
    process: subprocess.Popen[bytes] | None = None
    stopping = False

    def stop(number: int, frame: FrameType | None) -> None:
        nonlocal stopping
        stopping = True
        if process:
            process.send_signal(signal.SIGINT)

    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, stop)
    # Its own session, so Ctrl-C in a terminal reaches it once, through `stop`.
    process = subprocess.Popen(command, env=env, start_new_session=True)  # noqa: S603
    if stopping:  # asked to stop while it was starting
        process.send_signal(signal.SIGINT)
    return process.wait()


def wait_for_postgres(layout: Layout, seconds: float = POSTGRES_WAIT_SECONDS) -> bool:
    ready = [layout.postgres_program("pg_isready"), "-q", "-h", str(layout.run), "-U", DATABASE]
    deadline = time.monotonic() + seconds
    while subprocess.run(ready, env=base_env(layout), check=False).returncode != 0:  # noqa: S603
        if time.monotonic() > deadline:
            return False
        time.sleep(0.5)
    return True


def migrate(layout: Layout, env: dict[str, str]) -> None:
    """What the `migrate` container does. Under a lock: api and worker start together, and
    the second must wait for the first."""
    python = str(layout.python)
    with (layout.run / "migrate.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for command in (["alembic", "upgrade", "head"], ["tether.cli", "setup-db"]):
            subprocess.run(  # noqa: S603
                [python, "-m", *command], cwd=layout.program, env=env, check=True
            )
