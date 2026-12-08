"""Drain the band automatically from this Mac, about once a day (issue #12).

A launchd agent runs this every hour or so (see docs/band.md, "Automatic drains"). Most
runs do nothing: a drain is due only about a day after the last good one, and only
when the band is in range. The decisions live in `tether.ble.autodrain`; the drain is
`scripts/ble_spike.py drain`, so the band gets only the commands it already sends.

    uv run python scripts/auto_drain.py            # one run, as the agent does
    uv run python scripts/auto_drain.py --status   # print the saved state; no Bluetooth

Configuration: ~/Library/Application Support/tether/auto-drain-config.json, e.g.

    {"repo": "~/Desktop/whoop-lab", "host": "slimjim", "captures": "whoop/captures",
     "ntfy_url": "https://ntfy.example/topic", "ntfy_token": null, "restore": true}

Log: ~/Library/Logs/tether/auto-drain.log (outcomes only: never capture contents, the
drain's own output, or the ntfy token).
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx

from tether.ble.autodrain import Alert, Config, Notifier, Outcome, Runner, State, run_once

SUPPORT = Path.home() / "Library" / "Application Support" / "tether"
CONFIG = SUPPORT / "auto-drain-config.json"
STATE = SUPPORT / "auto-drain-state.json"
LOG = Path.home() / "Library" / "Logs" / "tether" / "auto-drain.log"

log = logging.getLogger("tether.auto_drain")


def setup_logging() -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=LOG,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )


def make_runner(timeout: float) -> Runner:
    async def run(command: list[str], cwd: Path, env: dict[str, str]) -> tuple[int, str]:
        name = " ".join(command[-3:]) if "ble_spike.py" in " ".join(command) else command[0]
        if command[0] == "uv":
            # launchd's PATH lacks ~/.local/bin; `uv run` puts its own path in UV.
            command = [os.environ.get("UV", "uv"), *command[1:]]
        process = await asyncio.create_subprocess_exec(
            *command,
            cwd=cwd,
            env={**os.environ, **env},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        try:
            out, _ = await asyncio.wait_for(process.communicate(), timeout=timeout)
        except TimeoutError:
            process.kill()
            await process.wait()
            log.warning("%s: timed out after %.0f s", name, timeout)
            return 124, ""
        code = process.returncode if process.returncode is not None else 1
        log.info("%s: exit %d", name, code)  # the output itself stays out of the log
        return code, out.decode("utf-8", errors="replace")

    return run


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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--status", action="store_true", help="print the saved state and exit")
    parser.add_argument("--config", type=Path, default=CONFIG)
    args = parser.parse_args()

    state = State.load(STATE)
    if args.status:
        print(f"last success: {state.last_success or 'never'}")
        print(f"last attempt: {state.last_attempt or 'never'} ({state.last_outcome or '-'})")
        print(f"copy to the server pending: {'yes' if state.pending_push else 'no'}")
        return 0

    setup_logging()
    if not args.config.exists():
        log.error("no configuration at %s", args.config)
        return 1
    config = Config.load(args.config)
    outcome = asyncio.run(
        run_once(
            config,
            state,
            datetime.now(UTC),
            make_runner(config.command_timeout_seconds),
            make_notifier(config),
        )
    )
    state.save(STATE)
    if outcome != Outcome.NOT_DUE:
        log.info("run: %s", outcome.value)
    return 0


if __name__ == "__main__":
    sys.exit(main())
