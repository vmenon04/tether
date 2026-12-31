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
3. Drain, with Wi-Fi paused while it connects if `pause_wifi` is set, restoring the
   band's sync position afterwards while `restore` is on (the WHOOP app still syncs from
   it until the membership ends).
4. Copy the captures to the server, if it runs elsewhere; the worker imports them. A
   drain that stopped part-way is copied too, but is not a success: the next run tries
   again.

Nothing here prints or logs a capture's contents, the ntfy token, or the drain script's
output (which summarises the capture): only outcomes.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path

from tether.band.drain import REREAD_PAGES_PER_HOUR

log = logging.getLogger(__name__)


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
    STOPPED = "stopped before it finished"
    DRAINED = "drained"
    # Of what is only done when asked for: `put_back` and `check_clock`.
    RESTORED = "the band's sync position was put back"
    CLOCK_SET = "the band's clock was wrong and is now set"
    CLOCK_RIGHT = "the band's clock is right"


# Text the drain script prints in these cases (scripts/band.py).
STALE_BOND_MARK = "still holds a bond the band has since deleted"
RESTORE_FAILED_MARK = "could NOT be put back"
NOT_FOUND_MARK = "No WHOOP band found."
NOT_CONFIRMED_MARK = "Not re-reading."
CLOCK_SET_MARK = "The band's clock is set"


@dataclass(frozen=True)
class Config:
    repo: Path  # this repository on the computer that drains
    # The server's ssh name, as for push_ble.sh. None: the server runs on this computer,
    # so there is nothing to copy.
    host: str | None = None
    captures: str = "tether/captures"  # the folder on that server the worker reads
    # This computer's folder for captures, if not `captures/` in `repo`. A server on this
    # computer must read the same one (its CAPTURES_DIR).
    captures_dir: str | None = None
    ntfy_url: str | None = None
    ntfy_token: str | None = None
    restore: bool = True  # put the sync position back after each drain
    # An interpreter that has bleak, run instead of `uv run --group ble python`: for a
    # machine that can't install the whole project (a Raspberry Pi has no wheels for
    # numpy or scipy). Relative to `repo` unless absolute.
    python: str | None = None
    # A Wi-Fi interface to pause while the drain connects to the band. On a Raspberry Pi,
    # Wi-Fi on 2.4 GHz shares the radio with Bluetooth and makes most connections fail.
    pause_wifi: str | None = None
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
        if data.get("captures_dir"):
            data["captures_dir"] = str(data["repo"] / Path(data["captures_dir"]).expanduser())
        known = {f.name for f in fields(cls)}
        unknown = sorted(data.keys() - known)
        if unknown:  # misspelt, or meant for a newer version
            log.warning("ignored unknown settings: %s", ", ".join(unknown))
        return cls(**{key: value for key, value in data.items() if key in known})


@dataclass
class State:
    last_success: datetime | None = None
    last_attempt: datetime | None = None
    last_outcome: str | None = None
    pending_push: bool = False  # drained, but the captures have not reached the server
    alerted: dict[str, datetime] = field(default_factory=dict)  # alert kind -> when sent
    last_outcome_code: str | None = None  # the Outcome's name, e.g. "stale_bond", for programs
    last_request_code: str | None = None  # the same, for the last run somebody asked for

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
            last_outcome_code=data.get("last_outcome_code"),
            last_request_code=data.get("last_request_code"),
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
    if NOT_CONFIRMED_MARK in output:
        return Outcome.STOPPED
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
                "History was read, but WHOOP won't receive it until the position is "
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


CHUNKS_LINE = re.compile(r"^\s*(\d+) chunks, ([\d.]+) MB, ")
BACKLOG_LINE = re.compile(r"^\s*unsynced backlog (\d+) pages;")
RESTORING_LINE = "Putting the band's sync position back"


@dataclass
class Progress:
    """How far a run has got, read from what the drain script prints: counts only."""

    # A drain: then "connecting", "reading", "restoring", "copying".
    # Pairing: then "found", "pairing", and "scanning" again if that failed; or "permission".
    phase: str = "scanning"
    pages_pending: int | None = None  # on the band when the drain began
    chunks: int = 0
    megabytes: float = 0.0
    refused: bool = False  # pairing: the band was there, but not in pairing mode
    pages_reread: int = 0  # older ones asked for on top, already counted in `pages_pending`
    pairing: bool = False  # this run pairs

    def start(self, command: list[str]) -> None:
        """A command of the run is about to start."""
        self.pairing = "clock" in command
        if "drain" in command:
            self.phase = "connecting"
            if "--reread-hours" in command:
                hours = float(command[command.index("--reread-hours") + 1])
                self.pages_reread = int(hours * REREAD_PAGES_PER_HOUR)
        elif "./scripts/push_ble.sh" in command:
            self.phase = "copying"

    def _read_pairing(self, line: str) -> None:
        if line.startswith("Scanning for"):
            self.phase = "scanning"
        elif line.startswith("Found "):
            self.phase = "found"
        elif line.startswith("Subscribing to"):
            self.phase = "pairing"
        elif line.startswith(("Could not connect", "Could not subscribe")):
            self.phase, self.refused = "scanning", True
        elif line.startswith(("Bluetooth did not answer", "Bluetooth is not available")):
            self.phase = "permission"

    def read(self, line: str) -> None:
        if self.pairing:
            self._read_pairing(line)
        elif found := BACKLOG_LINE.match(line):
            if self.pages_pending is None:  # it is printed again after the drain
                # A re-read starts that far behind the newest page, so it includes the backlog.
                self.pages_pending = max(int(found[1]), self.pages_reread)
                self.phase = "reading"
        elif found := CHUNKS_LINE.match(line):
            self.chunks, self.megabytes = int(found[1]), float(found[2])
        elif line.startswith(RESTORING_LINE):
            self.phase = "restoring"


# (command, cwd, extra environment) -> (exit code, combined output)
Runner = Callable[[list[str], Path, dict[str, str]], Awaitable[tuple[int, str]]]
Notifier = Callable[[Alert], Awaitable[bool]]


def band_command(config: Config, *args: str) -> list[str]:
    python = [config.python] if config.python else ["uv", "run", "--group", "ble", "python"]
    return [*python, "scripts/band.py", *args]


def band_env(config: Config) -> dict[str, str]:
    return {"CAPTURES_DIR": config.captures_dir} if config.captures_dir else {}


def scan_command(config: Config) -> list[str]:
    return band_command(config, "scan", "--timeout", "20")


def drain_command(config: Config, reread_hours: float = 0.0) -> list[str]:
    command = band_command(config, "drain", "--yes", "--no-prompt", "--attempts", "2")
    if config.restore:
        command.append("--restore")
    if reread_hours:
        command += ["--reread-hours", f"{reread_hours:g}"]
    return command


WIFI_PAUSE_SECONDS = 75  # two attempts to connect; the drain itself survives Wi-Fi's return
WIFI_SETTLE_SECONDS = 20.0  # from asking Wi-Fi back to reaching the server
PUSH_ATTEMPTS_AFTER_PAUSE = 3


def wifi_command(interface: str, action: str) -> list[str]:
    return ["/sbin/wpa_cli", "-i", interface, action]


async def pause_wifi(interface: str, config: Config, run: Runner) -> bool:
    """Take Wi-Fi down, only once systemd has been told to bring it back: that timer
    outlives this process, so a crash can't leave the computer off the network."""
    timer = ["systemd-run", "--user", f"--on-active={WIFI_PAUSE_SECONDS}"]
    timer += ["--timer-property=AccuracySec=1s", *wifi_command(interface, "reconnect")]
    if (await run(timer, config.repo, {}))[0] != 0:
        return False
    await run(wifi_command(interface, "disconnect"), config.repo, {})
    return True


async def drain(config: Config, run: Runner, reread_hours: float) -> tuple[int, str, bool]:
    """(exit code, output, whether Wi-Fi was paused)."""
    paused = config.pause_wifi is not None and await pause_wifi(config.pause_wifi, config, run)
    code, output = await run(drain_command(config, reread_hours), config.repo, band_env(config))
    if config.pause_wifi is not None and paused:
        await run(wifi_command(config.pause_wifi, "reconnect"), config.repo, {})
    return code, output, paused


async def push(config: Config, run: Runner, *, wifi_returning: bool) -> bool:
    """Copy the captures to the server, giving Wi-Fi time to come back first. Without a
    server elsewhere they are already where they belong."""
    if not config.host:
        return True
    env = {
        "TETHER_HOST": config.host,
        "TETHER_CAPTURES": config.captures,
        **band_env(config),
    }
    for _ in range(PUSH_ATTEMPTS_AFTER_PAUSE if wifi_returning else 1):
        if wifi_returning:
            await asyncio.sleep(WIFI_SETTLE_SECONDS)
        if (await run(["./scripts/push_ble.sh"], config.repo, env))[0] == 0:
            return True
    return False


async def report(
    outcome: Outcome, config: Config, state: State, now: datetime, notify: Notifier
) -> None:
    """Record how the run ended and send the alerts it calls for."""
    state.last_outcome = outcome.value
    state.last_outcome_code = outcome.name.lower()
    for alert in alerts_for(outcome, state, now, config):
        if await notify(alert):
            state.alerted[alert.kind] = now


async def run_once(
    config: Config,
    state: State,
    now: datetime,
    run: Runner,
    notify: Notifier,
    *,
    force: bool = False,
    reread_hours: float = 0.0,
) -> Outcome:
    """One scheduled run, or one asked for (`force`), which differs only in not waiting
    until a drain is due. `reread_hours` also reads older history again: `band.py` then wants
    the word typed on its standard input, which is this program's. Updates `state` in place;
    the caller saves it, also when the run is cancelled: `state` then says what had been
    done."""
    if state.pending_push and await push(config, run, wifi_returning=False):
        state.pending_push = False  # an earlier drain's captures made it this time
    if not force and not is_due(state, now, config):
        return Outcome.NOT_DUE
    state.last_attempt = now
    outcome: Outcome | None = None
    draining = paused = False
    try:
        outcome = classify_scan((await run(scan_command(config), config.repo, {}))[0])
        if outcome is None:
            draining = True
            code, output, paused = await drain(config, run, reread_hours)
            draining = False
            outcome = classify_drain(code, output)
        if outcome in (None, Outcome.RESTORE_FAILED, Outcome.INCOMPLETE):
            if outcome != Outcome.INCOMPLETE:
                state.last_success = now  # the band was drained; a failed copy is retried
            # The captures are safe on disk either way; get them to the server.
            state.pending_push = True
            pushed = await push(config, run, wifi_returning=paused)
            state.pending_push = not pushed
            if outcome is None:
                outcome = Outcome.DRAINED if pushed else Outcome.PUSH_FAILED
    except asyncio.CancelledError:
        if draining:
            state.pending_push = config.host is not None  # what arrived is on disk
        # A drain that is cut off never puts the sync position back.
        lost = (draining and config.restore) or outcome == Outcome.RESTORE_FAILED
        stopped = Outcome.RESTORE_FAILED if lost else Outcome.STOPPED
        await report(stopped, config, state, now, notify)
        raise
    await report(outcome, config, state, now, notify)
    return outcome


def newest_drain(config: Config) -> Path | None:
    """The capture folder of the last drain that knew the band's sync position."""
    folder = Path(config.captures_dir) if config.captures_dir else config.repo / "captures"
    return max((path.parent for path in folder.glob("*-drain/range_before.json")), default=None)


async def put_back(config: Config, state: State, run: Runner) -> Outcome:
    """Try again to restore the sync position, after a drain that could not. Until that works
    the state keeps saying that it failed."""
    drained = newest_drain(config)
    if drained is None:
        return Outcome.ERROR
    command = band_command(config, "restore", str(drained), "--no-prompt", "--attempts", "2")
    outcome = classify_drain(*await run(command, config.repo, band_env(config)))
    if outcome is not None:
        return outcome
    state.last_outcome = Outcome.RESTORED.value
    state.last_outcome_code = Outcome.RESTORED.name.lower()
    return Outcome.RESTORED


async def check_clock(config: Config, run: Runner) -> Outcome:
    """Set the band's clock if it is wrong: after a flat battery the band records nothing
    until then."""
    command = band_command(config, "clock", "--no-prompt", "--attempts", "2")
    return classify_clock(*await run(command, config.repo, band_env(config)))


PAIR_SECONDS = 300.0  # how long to go on looking for a band in pairing mode
PERMISSION_SECONDS = 60.0  # how long somebody has to answer macOS's question
PAIR_PAUSE_SECONDS = 2.0


async def pair(
    config: Config,
    run: Runner,
    *,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> Outcome:
    """`check_clock`, tried again until the band accepts this computer, so that somebody can
    start this first and then tap the band until it flashes blue. A band that is not in
    pairing mode drops the connection, which changes nothing on it."""
    started = clock()
    command = band_command(config, "clock", "--no-prompt", "--attempts", "1", "--timeout", "20")
    while True:
        code, output = await run(command, config.repo, band_env(config))
        outcome = classify_clock(code, output)
        if outcome == Outcome.UNREACHABLE and NOT_FOUND_MARK in output:
            outcome = Outcome.OUT_OF_RANGE
        limits = {
            Outcome.UNREACHABLE: PAIR_SECONDS,
            Outcome.OUT_OF_RANGE: PAIR_SECONDS,
            Outcome.NO_PERMISSION: PERMISSION_SECONDS,
        }
        if clock() - started >= limits.get(outcome, 0.0):
            return outcome
        await sleep(PAIR_PAUSE_SECONDS)


def classify_clock(code: int, output: str) -> Outcome:
    if code == 0:
        return Outcome.CLOCK_SET if CLOCK_SET_MARK in output else Outcome.CLOCK_RIGHT
    if code in (3, 5):  # not reached, or no permission: as for a drain
        return classify_drain(code, output) or Outcome.ERROR
    return Outcome.ERROR
