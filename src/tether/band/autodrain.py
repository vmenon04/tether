"""Automatic band drains from the computer near the band, a Mac or a Raspberry Pi (issue
#12): when to drain, what happened, and whom to tell. No Bluetooth here: the drain itself
is `scripts/band.py`, run as a separate process, so the commands sent to the band stay
exactly the allowlisted ones it already uses. `scripts/auto_drain.py` wires this module
to that script, `push_ble.sh`, ntfy and a log file; a launchd agent or a systemd timer
runs it every hour or so.

One run:
1. Stop unless the last complete drain was at least `interval_hours` ago.
2. Scan for the band. Not in range: stop (and alert if no drain has worked for
   `missing_alert_hours`).
3. Drain, restoring the band's sync position afterwards while `restore` is on (the
   WHOOP app still syncs from it until the membership ends).
4. Copy the captures to the server; the worker imports them. A drain that stopped
   part-way is copied too, but is not a success: the next run tries again.

Nothing here prints or logs a capture's contents, the ntfy token, or the drain script's
output (which summarises the capture): only outcomes.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path


class Outcome(Enum):
    NOT_DUE = "not due"
    OUT_OF_RANGE = "band not in range"
    # In range but would not connect or let us read: usually the WHOOP app on the phone
    # holds the connection (until the membership ends). Not alarming by itself.
    UNREACHABLE = "band in range but busy or unpaired"
    STALE_BOND = "this computer holds a bond the band has dropped"
    NO_PERMISSION = "Bluetooth permission missing"
    NO_HISTORY = "the band reported no history range"
    # It accepted the history request and sent nothing: the firmware withholding history
    # (December 2026, 50.44.1.0). Nothing was acknowledged, so nothing is lost yet.
    NO_TRANSFER = "the band accepted the history request but sent nothing"
    # A transfer started and did not finish: what arrived is kept and goes to the server;
    # the rest stays on the band for the next try, an hour later.
    INCOMPLETE = "the drain stopped before the band finished"
    RESTORE_FAILED = "the band's sync position was not put back"
    PUSH_FAILED = "drained, but the captures did not reach the server"
    ERROR = "the drain failed"
    DRAINED = "drained and copied to the server"


# Text the drain script prints in these cases (scripts/band.py).
STALE_BOND_MARK = "still holds a bond the band has since deleted"
RESTORE_FAILED_MARK = "could NOT be put back"


@dataclass(frozen=True)
class Config:
    repo: Path  # this repository on the computer that drains
    host: str  # ssh name of the server, as for push_ble.sh
    captures: str = "tether/captures"  # the server folder the worker reads
    ntfy_url: str | None = None
    ntfy_token: str | None = None
    restore: bool = True  # put the sync position back after each drain
    # An interpreter that has bleak, run instead of `uv run --group ble python`: for a
    # machine that can't install the whole project (a Raspberry Pi has no wheels for
    # numpy or scipy). Relative to `repo` unless absolute.
    python: str | None = None
    interval_hours: float = 20.0  # about once a day
    missing_alert_hours: float = 48.0
    alert_repeat_hours: float = 20.0  # the same alert at most this often
    # A day of history takes about 6.5 minutes (about 220x real time, measured 2026-11-12),
    # so 3 hours covers a backlog of about three weeks, all the band holds. A drain cut
    # off here loses nothing, but its restore never runs: hence the generous limit.
    command_timeout_seconds: float = 10800.0

    @classmethod
    def load(cls, path: Path) -> Config:
        data = json.loads(path.read_text(encoding="utf-8"))
        data["repo"] = Path(data["repo"]).expanduser()
        if data.get("python"):
            data["python"] = str(data["repo"] / Path(data["python"]).expanduser())
        return cls(**data)


@dataclass
class State:
    last_success: datetime | None = None
    last_attempt: datetime | None = None
    last_outcome: str | None = None
    pending_push: bool = False  # drained, but the captures have not reached the server
    alerted: dict[str, datetime] = field(default_factory=dict)  # alert kind -> when sent

    @classmethod
    def load(cls, path: Path) -> State:
        if not path.exists():
            return cls()
        data = json.loads(path.read_text(encoding="utf-8"))

        def when(value: str | None) -> datetime | None:
            return datetime.fromisoformat(value) if value else None

        return cls(
            last_success=when(data.get("last_success")),
            last_attempt=when(data.get("last_attempt")),
            last_outcome=data.get("last_outcome"),
            pending_push=bool(data.get("pending_push", False)),
            alerted={k: datetime.fromisoformat(v) for k, v in data.get("alerted", {}).items()},
        )

    def save(self, path: Path) -> None:
        def iso(value: datetime | None) -> str | None:
            return value.isoformat() if value else None

        data = asdict(self)
        data["last_success"] = iso(self.last_success)
        data["last_attempt"] = iso(self.last_attempt)
        data["alerted"] = {k: v.isoformat() for k, v in self.alerted.items()}
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)


@dataclass(frozen=True)
class Alert:
    kind: str  # rate-limiting key
    title: str
    message: str
    priority: str = "default"
    urgent: bool = False  # sent every time, never rate-limited


def is_due(state: State, now: datetime, config: Config) -> bool:
    return state.last_success is None or now - state.last_success >= timedelta(
        hours=config.interval_hours
    )


def classify_scan(code: int) -> Outcome | None:
    """None: the band was seen, go on and drain."""
    if code == 0:
        return None
    if code == 2:
        return Outcome.OUT_OF_RANGE
    if code == 5:
        return Outcome.NO_PERMISSION
    return Outcome.ERROR


def classify_drain(code: int, output: str) -> Outcome | None:
    """None: the drain succeeded. A failed restore exits 0, so the output is checked."""
    if RESTORE_FAILED_MARK in output:
        return Outcome.RESTORE_FAILED
    if code == 0:
        return None
    if code == 3:
        return Outcome.STALE_BOND if STALE_BOND_MARK in output else Outcome.UNREACHABLE
    if code == 4:
        return Outcome.NO_HISTORY
    if code == 5:
        return Outcome.NO_PERMISSION
    if code == 6:
        return Outcome.NO_TRANSFER
    if code == 7:
        return Outcome.INCOMPLETE
    return Outcome.ERROR


FIXES = {
    Outcome.STALE_BOND: "Forget the band on this computer (Mac: System Settings, Bluetooth, "
    "WHOOP, Forget This Device; Linux: `bluetoothctl remove <address>`). Then tap the band "
    "until it flashes blue and pair it again (docs/band.md, Automatic drains).",
    Outcome.NO_PERMISSION: "System Settings, Privacy & Security, Bluetooth: allow the program "
    "the drain agent runs (see docs/band.md, Automatic drains).",
    Outcome.NO_TRANSFER: "Nothing was acknowledged, so nothing is lost yet, but the band "
    "keeps only about three weeks. Check its firmware and clock: "
    "`uv run --group ble python scripts/band.py status`.",
    Outcome.RESTORE_FAILED: "Don't open the WHOOP app yet. Run "
    "`uv run --group ble python scripts/band.py restore <capture directory>` "
    "(the newest drain in captures/).",
}


def alerts_for(outcome: Outcome, state: State, now: datetime, config: Config) -> list[Alert]:
    """What to tell the owner after a run."""
    alerts: list[Alert] = []
    if outcome == Outcome.RESTORE_FAILED:
        alerts.append(
            Alert(
                "restore",
                "tether: band sync position NOT restored",
                "The drain worked, but WHOOP won't receive that history until it is "
                f"restored. {FIXES[outcome]}",
                priority="high",
                urgent=True,
            )
        )
    elif outcome in (
        Outcome.STALE_BOND,
        Outcome.NO_PERMISSION,
        Outcome.NO_HISTORY,
        Outcome.NO_TRANSFER,
        Outcome.PUSH_FAILED,
        Outcome.ERROR,
    ):
        fix = FIXES.get(outcome, "See auto-drain.log (docs/band.md, Automatic drains).")
        alerts.append(Alert(outcome.name.lower(), f"tether: {outcome.value}", fix))

    missing = state.last_success is None or now - state.last_success >= timedelta(
        hours=config.missing_alert_hours
    )
    if missing and outcome in (Outcome.OUT_OF_RANGE, Outcome.UNREACHABLE, Outcome.INCOMPLETE):
        since = f"in {(now - state.last_success).days} days" if state.last_success else "yet"
        alerts.append(
            Alert(
                "missing",
                "tether: band not drained " + since,
                f"Last try: {outcome.value}. Bring the band near the computer that drains it"
                + (" and the WHOOP app closed." if outcome == Outcome.UNREACHABLE else "."),
            )
        )
    return [a for a in alerts if a.urgent or not _recent(state, a.kind, now, config)]


def _recent(state: State, kind: str, now: datetime, config: Config) -> bool:
    sent = state.alerted.get(kind)
    return sent is not None and now - sent < timedelta(hours=config.alert_repeat_hours)


# (command, cwd, extra environment) -> (exit code, combined output)
Runner = Callable[[list[str], Path, dict[str, str]], Awaitable[tuple[int, str]]]
Notifier = Callable[[Alert], Awaitable[bool]]


def band_command(config: Config, *args: str) -> list[str]:
    python = [config.python] if config.python else ["uv", "run", "--group", "ble", "python"]
    return [*python, "scripts/band.py", *args]


def scan_command(config: Config) -> list[str]:
    return band_command(config, "scan", "--timeout", "20")


def drain_command(config: Config) -> list[str]:
    command = band_command(config, "drain", "--yes", "--no-prompt", "--attempts", "2")
    if config.restore:
        command.append("--restore")
    return command


async def run_once(
    config: Config,
    state: State,
    now: datetime,
    run: Runner,
    notify: Notifier,
) -> Outcome:
    """One scheduled run. Updates `state` in place; the caller saves it."""
    env = {"TETHER_HOST": config.host, "TETHER_CAPTURES": config.captures}
    if state.pending_push and (await run(["./scripts/push_ble.sh"], config.repo, env))[0] == 0:
        state.pending_push = False  # an earlier drain's captures made it this time
    if not is_due(state, now, config):
        return Outcome.NOT_DUE
    state.last_attempt = now
    outcome = classify_scan((await run(scan_command(config), config.repo, {}))[0])
    if outcome is None:
        code, output = await run(drain_command(config), config.repo, {})
        outcome = classify_drain(code, output)
    if outcome in (None, Outcome.RESTORE_FAILED, Outcome.INCOMPLETE):
        # The captures are safe on disk either way; get them to the server.
        pushed, _ = await run(["./scripts/push_ble.sh"], config.repo, env)
        state.pending_push = pushed != 0
        if outcome is None:
            outcome = Outcome.DRAINED if pushed == 0 else Outcome.PUSH_FAILED
    if outcome in (Outcome.DRAINED, Outcome.PUSH_FAILED, Outcome.RESTORE_FAILED):
        state.last_success = now  # the band was drained; a failed copy is retried each hour
    for alert in alerts_for(outcome, state, now, config):
        if await notify(alert):
            state.alerted[alert.kind] = now
    state.last_outcome = outcome.value
    return outcome
