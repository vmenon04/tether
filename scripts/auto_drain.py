"""Drain the band automatically from this computer, every few hours (issue #12).

A launchd agent (Mac) or a systemd timer (Linux, such as a Raspberry Pi) runs this
every hour or so (see docs/band.md, "Automatic drains"). Most runs do nothing: a drain
is due only about a day after the last good one, and only when the band is in range.
The decisions live in `tether.band.autodrain`; the drain is `scripts/band.py drain`,
so the band gets only the commands it already sends.

    uv run python scripts/auto_drain.py            # one run, as the agent does
    uv run python scripts/auto_drain.py --now      # the same, without waiting until it is due
    uv run python scripts/auto_drain.py --restore  # try again to put the sync position back
    uv run python scripts/auto_drain.py --clock    # set the band's clock if it is wrong
    uv run python scripts/auto_drain.py --status   # print the saved state; no Bluetooth

Configuration: auto-drain-config.json in ~/Library/Application Support/tether on a Mac,
~/.config/tether on Linux, e.g.

    {"repo": "~/Desktop/tether", "host": "myserver", "captures": "tether/captures",
     "ntfy_url": "https://ntfy.example/topic", "ntfy_token": null, "restore": true}

Leave out "host" when the server runs on this computer: nothing is copied then.

Log: auto-drain.log in ~/Library/Logs/tether on a Mac, ~/.local/state/tether on Linux
(outcomes only: never capture contents, the drain's own output, or the ntfy token).
The state file sits next to the configuration on a Mac and next to the log on Linux. So do
drain.lock, held for the whole run so that two never overlap, and drain-progress.json,
which says how far a running drain has got (counts only) and is gone when it ends.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import fcntl
import json
import logging
import os
import signal
import sys
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

import httpx

from tether.band.autodrain import (
    Alert,
    Config,
    Notifier,
    Outcome,
    Progress,
    Runner,
    State,
    check_clock,
    pair,
    put_back,
    run_once,
)


def folders(platform: str, home: Path, env: Mapping[str, str]) -> tuple[Path, Path, Path]:
    """Where the configuration, state and log live: (config, state, log)."""
    if platform == "darwin":
        support = home / "Library" / "Application Support" / "tether"
        logs = home / "Library" / "Logs" / "tether"
        return (
            support / "auto-drain-config.json",
            support / "auto-drain-state.json",
            logs / "auto-drain.log",
        )
    config = Path(env.get("XDG_CONFIG_HOME") or home / ".config") / "tether"
    state = Path(env.get("XDG_STATE_HOME") or home / ".local" / "state") / "tether"
    return (
        config / "auto-drain-config.json",
        state / "auto-drain-state.json",
        state / "auto-drain.log",
    )


CONFIG, STATE, LOG = folders(sys.platform, Path.home(), os.environ)
LOCK = STATE.with_name("drain.lock")
PROGRESS = STATE.with_name("drain-progress.json")
BUSY = 75  # exit code of what is asked for while another drain runs

log = logging.getLogger("tether.auto_drain")

# After a time-out, how long the drain gets to disconnect cleanly before it is killed.
STOP_GRACE_SECONDS = 15.0


def setup_logging() -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=LOG,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )


def take_lock(path: Path) -> IO[str] | None:
    """The open lock file, or None if another run holds it. The system releases the lock
    when every process that has the file open is gone, however they ended."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a", encoding="utf-8")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    return handle


class ProgressFile:
    """`Progress` as a file another program can read, replaced whole at each change."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.progress = Progress()
        self.started_at = datetime.now(UTC).isoformat()

    def start(self, command: list[str]) -> None:
        self.progress.start(command)
        self.save()

    def read(self, line: str) -> None:
        before = asdict(self.progress)
        self.progress.read(line)
        if asdict(self.progress) != before:
            self.save()

    def save(self) -> None:
        data = {"pid": os.getpid(), "started_at": self.started_at, **asdict(self.progress)}
        tmp = self.path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(data) + "\n", encoding="utf-8")
            tmp.replace(self.path)
        except OSError as exc:  # a full disk must not end a drain over a progress report
            log.warning("progress not saved: %s", type(exc).__name__)

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)


async def collect(process: asyncio.subprocess.Process, on_line: Callable[[str], None]) -> bytes:
    """Everything the process prints, with each line handed over as it comes."""
    assert process.stdout is not None
    out, partial = bytearray(), b""
    while chunk := await process.stdout.read(65536):
        out += chunk
        *lines, partial = (partial + chunk).split(b"\n")
        for line in lines:
            on_line(line.decode("utf-8", errors="replace"))
    await process.wait()
    return bytes(out)


def make_runner(
    timeout: float, progress: ProgressFile | None = None, lock: IO[str] | None = None
) -> Runner:
    async def run(command: list[str], cwd: Path, env: dict[str, str]) -> tuple[int, str]:
        name = " ".join(command[-3:]) if "band.py" in " ".join(command) else command[0]
        if command[0] == "uv":
            # launchd's PATH lacks ~/.local/bin; `uv run` puts its own path in UV.
            # (Not set when a configured interpreter runs this directly.)
            command = [os.environ.get("UV", "uv"), *command[1:]]
        if progress:
            progress.start(command)
        # The drain shares the lock: if this script is killed outright, no other run starts
        # until the drain it left behind has let go of the band.
        share = [lock.fileno()] if lock and "scripts/band.py" in command else []
        # Its own session, so a time-out reaches the whole group: `uv run` and the
        # Python it starts, which would otherwise keep the band's connection.
        process = await asyncio.create_subprocess_exec(
            *command,
            cwd=cwd,
            env={**os.environ, **env},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
            pass_fds=share,
        )
        on_line = progress.read if progress else lambda line: None
        try:
            out = await asyncio.wait_for(collect(process, on_line), timeout=timeout)
        except TimeoutError:
            await stop_group(process)
            log.warning("%s: timed out after %.0f s", name, timeout)
            return 124, ""
        except asyncio.CancelledError:
            # Its own session, so it does not get the signal that is stopping this script,
            # and would go on holding the band's connection.
            await stop_group(process)
            log.warning("%s: stopped", name)
            raise
        code = process.returncode if process.returncode is not None else 1
        log.info("%s: exit %d", name, code)  # the output itself stays out of the log
        return code, out.decode("utf-8", errors="replace")

    return run


async def stop_group(process: asyncio.subprocess.Process) -> None:
    """Interrupt the process group (band.py then disconnects and keeps what it has; uv
    passes the signal on and waits), then kill whatever is left after a grace period."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGINT)
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(process.wait(), timeout=STOP_GRACE_SECONDS)
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)  # the leader, or anything it started
    await process.wait()


async def stoppable[T](work: Coroutine[Any, Any, T]) -> T:
    """Run `work`, cancelling it once on SIGTERM or SIGINT. A second signal changes
    nothing: the drain is already being stopped, and that must finish."""
    task = asyncio.ensure_future(work)
    asked = False

    def stop() -> None:
        nonlocal asked
        if not asked:
            asked = True
            task.cancel()

    loop = asyncio.get_running_loop()
    for number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(number, stop)
    return await task


def make_notifier(config: Config) -> Notifier:
    async def notify(alert: Alert) -> bool:
        if not config.ntfy_url:
            log.warning("alert (ntfy not configured): %s", alert.title)
            return False
        headers = {"Title": alert.title, "Priority": alert.priority, "Tags": "watch"}
        if config.ntfy_token:
            headers["Authorization"] = f"Bearer {config.ntfy_token}"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(
                    config.ntfy_url, content=alert.message, headers=headers
                )
                response.raise_for_status()
        except httpx.HTTPError as exc:
            log.warning("alert not sent (%s): %s", type(exc).__name__, alert.title)
            return False
        log.info("alert sent: %s", alert.title)
        return True

    return notify


def print_status(state: State) -> None:
    print(f"last success: {state.last_success or 'never'}")
    print(f"last attempt: {state.last_attempt or 'never'} ({state.last_outcome or '-'})")
    print(f"copy to the server pending: {'yes' if state.pending_push else 'no'}")


def run_locked(
    config: Config, lock: IO[str], request: str | None, reread_hours: float = 0.0
) -> Outcome:
    """A scheduled run, or what was asked for: "now", "restore", "clock" or "pair"."""
    state = State.load(STATE)
    progress = ProgressFile(PROGRESS)
    run = make_runner(config.command_timeout_seconds, progress, lock)
    work: Coroutine[Any, Any, Outcome]
    if request == "restore":
        work = put_back(config, state, run)
    elif request == "clock":
        work = check_clock(config, run)
    elif request == "pair":
        work = pair(config, run)
    else:
        now, notify = datetime.now(UTC), make_notifier(config)
        force = request == "now"
        work = run_once(
            config, state, now, run, notify, force=force, reread_hours=reread_hours if force else 0
        )
    try:
        outcome = asyncio.run(stoppable(work))
    except asyncio.CancelledError:
        outcome = Outcome.STOPPED
    finally:
        progress.clear()
    if request:
        state.last_request_code = outcome.name.lower()
    state.save(STATE)
    return outcome


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    what = parser.add_mutually_exclusive_group()
    what.add_argument("--status", action="store_true", help="print the saved state and exit")
    for name, text in (
        ("now", "drain even if none is due yet"),
        ("restore", "put the sync position back, after a drain that could not"),
        ("clock", "set the band's clock if it is wrong"),
        ("pair", "the same, but keep trying for five minutes until the band is in pairing mode"),
    ):
        what.add_argument(f"--{name}", dest="request", action="store_const", const=name, help=text)
    parser.add_argument(
        "--reread-hours",
        type=float,
        default=0.0,
        help="with --now: also read this much older history again, once. The word `reread` must "
        "come on standard input (see `band.py drain --help`)",
    )
    parser.add_argument("--config", type=Path, default=CONFIG)
    args = parser.parse_args()

    if args.reread_hours and args.request != "now":
        parser.error("--reread-hours needs --now")
    if args.status:
        print_status(State.load(STATE))
        return 0

    setup_logging()
    if not args.config.exists():
        log.error("no configuration at %s", args.config)
        return 1
    config = Config.load(args.config)
    lock = take_lock(LOCK)
    if lock is None:
        log.info("run: a drain is already running")
        if args.request:
            print("A drain is already running.", file=sys.stderr)
            return BUSY
        return 0  # a scheduled run has nothing to do
    with lock:
        outcome = run_locked(config, lock, args.request, args.reread_hours)
    if outcome != Outcome.NOT_DUE:
        log.info("run: %s", outcome.value)
        if args.request:
            print(f"Result: {outcome.value}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
