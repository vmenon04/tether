"""The automatic drain's decisions (issue #12). No Bluetooth: commands are faked."""

from __future__ import annotations

import asyncio
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tether.band import autodrain
from tether.band.autodrain import (
    CLOCK_SET_MARK,
    NOT_CONFIRMED_MARK,
    NOT_FOUND_MARK,
    PAIR_SECONDS,
    PERMISSION_SECONDS,
    RESTORE_FAILED_MARK,
    STALE_BOND_MARK,
    Alert,
    Config,
    Outcome,
    Progress,
    State,
    check_clock,
    classify_drain,
    classify_scan,
    drain_command,
    pair,
    put_back,
    run_once,
    scan_command,
)
from tether.band.drain import REREAD_PAGES_PER_HOUR

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
CONFIG = Config(repo=Path("/repo"), host="server", ntfy_url="https://ntfy.invalid/t")


class Fake:
    """Answers each command by its kind: scan, drain or push."""

    def __init__(
        self, scan: int = 0, drain: tuple[int, str] = (0, ""), push: int | list[int] = 0
    ) -> None:
        self.scan, self.drain = scan, drain
        self.push = push if isinstance(push, list) else [push]
        self.timer = 0
        self.calls: list[str] = []
        self.alerts: list[Alert] = []

    async def run(self, command: list[str], cwd: Path, env: dict[str, str]) -> tuple[int, str]:
        if "scan" in command:
            self.calls.append("scan")
            return self.scan, ""
        if "drain" in command:
            self.calls.append("drain")
            return self.drain
        if "wpa_cli" in " ".join(command):
            self.calls.append("timer" if command[0] == "systemd-run" else command[-1])
            return self.timer if command[0] == "systemd-run" else 0, ""
        self.calls.append("push")
        assert env == {"TETHER_HOST": "server", "TETHER_CAPTURES": "tether/captures"}
        return self.push.pop(0) if len(self.push) > 1 else self.push[0], ""

    async def notify(self, alert: Alert) -> bool:
        self.alerts.append(alert)
        return True


async def go(fake: Fake, state: State, now: datetime = NOW, config: Config = CONFIG) -> Outcome:
    return await run_once(config, state, now, fake.run, fake.notify)


async def test_not_due_touches_nothing() -> None:
    fake, state = Fake(), State(last_success=NOW - timedelta(hours=19))
    assert await go(fake, state) == Outcome.NOT_DUE
    assert fake.calls == []
    assert fake.alerts == []
    assert state.last_attempt is None


async def test_due_drains_and_copies() -> None:
    fake, state = Fake(), State(last_success=NOW - timedelta(hours=20))
    assert await go(fake, state) == Outcome.DRAINED
    assert fake.calls == ["scan", "drain", "push"]
    assert state.last_success == NOW
    assert not state.pending_push
    assert fake.alerts == []


async def test_first_run_is_due() -> None:
    assert await go(Fake(), State()) == Outcome.DRAINED


async def test_out_of_range_stays_quiet_for_two_days() -> None:
    fake, state = Fake(scan=2), State(last_success=NOW - timedelta(hours=47))
    assert await go(fake, state) == Outcome.OUT_OF_RANGE
    assert fake.calls == ["scan"]
    assert fake.alerts == []
    assert state.last_success == NOW - timedelta(hours=47)  # not a success


async def test_out_of_range_alerts_after_two_days_but_not_every_hour() -> None:
    fake, state = Fake(scan=2), State(last_success=NOW - timedelta(days=2))
    await go(fake, state)
    assert [a.kind for a in fake.alerts] == ["missing"]
    assert "2 days" in fake.alerts[0].title
    await go(fake, state, NOW + timedelta(hours=1))
    assert len(fake.alerts) == 1
    await go(fake, state, NOW + timedelta(hours=20))
    assert len(fake.alerts) == 2


async def test_busy_band_points_at_the_whoop_app_once_overdue() -> None:
    fake, state = (
        Fake(drain=(3, "could not subscribe")),
        State(last_success=NOW - timedelta(days=3)),
    )
    assert await go(fake, state) == Outcome.UNREACHABLE
    assert [a.kind for a in fake.alerts] == ["missing"]
    assert "WHOOP app closed" in fake.alerts[0].message


async def test_stale_bond_is_recognised_and_explained() -> None:
    fake = Fake(drain=(3, f"This Mac {STALE_BOND_MARK}: re-pairing ..."))
    assert await go(fake, State()) == Outcome.STALE_BOND
    assert "push" not in fake.calls
    assert "Forget This Device" in fake.alerts[0].message


async def test_restore_failure_alerts_every_time_and_still_copies() -> None:
    fake = Fake(drain=(0, f"WARNING: the band's sync position {RESTORE_FAILED_MARK} to page 9"))
    state = State()
    assert await go(fake, state) == Outcome.RESTORE_FAILED
    assert fake.calls == ["scan", "drain", "push"]
    assert state.last_success == NOW  # the band was drained: not again for a day
    assert fake.alerts[0].priority == "high"
    assert "restore" in fake.alerts[0].message
    state.last_success = None
    await go(fake, state, NOW + timedelta(minutes=5))
    assert len(fake.alerts) == 2  # never rate-limited


async def test_failed_copy_is_retried_each_run_without_draining_again() -> None:
    fake, state = Fake(push=[1, 0]), State()
    assert await go(fake, state) == Outcome.PUSH_FAILED
    assert state.pending_push
    assert state.last_success == NOW
    assert [a.kind for a in fake.alerts] == ["push_failed"]
    assert await go(fake, state, NOW + timedelta(hours=1)) == Outcome.NOT_DUE
    assert fake.calls == ["scan", "drain", "push", "push"]
    assert not state.pending_push


@pytest.fixture
def wifi(monkeypatch: pytest.MonkeyPatch) -> Config:
    monkeypatch.setattr(autodrain, "WIFI_SETTLE_SECONDS", 0.0)
    return replace(CONFIG, pause_wifi="wlan0")


async def test_wifi_goes_down_only_after_its_return_is_scheduled(wifi: Config) -> None:
    fake = Fake()
    assert await go(fake, State(), config=wifi) == Outcome.DRAINED
    assert fake.calls == ["scan", "timer", "disconnect", "drain", "reconnect", "push"]


async def test_wifi_stays_up_when_its_return_cannot_be_scheduled(wifi: Config) -> None:
    fake = Fake()
    fake.timer = 1
    assert await go(fake, State(), config=wifi) == Outcome.DRAINED
    assert fake.calls == ["scan", "timer", "drain", "push"]


async def test_wifi_stays_up_when_the_band_is_away(wifi: Config) -> None:
    fake = Fake(scan=2)
    assert await go(fake, State(), config=wifi) == Outcome.OUT_OF_RANGE
    assert fake.calls == ["scan"]


async def test_wifi_returns_after_a_failed_drain(wifi: Config) -> None:
    fake = Fake(drain=(3, ""))
    assert await go(fake, State(), config=wifi) == Outcome.UNREACHABLE
    assert fake.calls[-1] == "reconnect"


async def test_the_copy_waits_for_wifi_to_come_back(wifi: Config) -> None:
    fake, state = Fake(push=[1, 1, 0]), State()
    assert await go(fake, state, config=wifi) == Outcome.DRAINED
    assert fake.calls.count("push") == 3
    assert not state.pending_push


async def test_a_band_that_sends_nothing_is_not_a_success_and_alerts() -> None:
    fake, state = Fake(drain=(6, "")), State(last_success=NOW - timedelta(hours=21))
    assert await go(fake, state) == Outcome.NO_TRANSFER
    assert fake.calls == ["scan", "drain"]
    assert state.last_success == NOW - timedelta(hours=21)  # tried again next run
    assert [a.kind for a in fake.alerts] == ["no_transfer"]
    await go(fake, state, NOW + timedelta(hours=1))
    assert len(fake.alerts) == 1  # rate-limited like the other failures


async def test_an_incomplete_drain_is_copied_and_retried() -> None:
    fake, state = Fake(drain=(7, "")), State(last_success=NOW - timedelta(hours=21))
    assert await go(fake, state) == Outcome.INCOMPLETE
    assert fake.calls == ["scan", "drain", "push"]
    assert state.last_success == NOW - timedelta(hours=21)
    assert fake.alerts == []  # a dropped connection now and then is normal
    assert await go(fake, state, NOW + timedelta(hours=1)) == Outcome.INCOMPLETE


async def test_incomplete_drains_alert_once_overdue() -> None:
    fake, state = Fake(drain=(7, "")), State(last_success=NOW - timedelta(days=2))
    assert await go(fake, state) == Outcome.INCOMPLETE
    assert [a.kind for a in fake.alerts] == ["missing"]


@pytest.mark.parametrize(
    ("code", "expected"),
    [(0, None), (2, Outcome.OUT_OF_RANGE), (5, Outcome.NO_PERMISSION), (1, Outcome.ERROR)],
)
def test_classify_scan(code: int, expected: Outcome | None) -> None:
    assert classify_scan(code) == expected


@pytest.mark.parametrize(
    ("code", "output", "expected"),
    [
        (0, "", None),
        (3, "", Outcome.UNREACHABLE),
        (4, "", Outcome.NO_HISTORY),
        (5, "", Outcome.NO_PERMISSION),
        (6, "", Outcome.NO_TRANSFER),
        (7, "", Outcome.INCOMPLETE),
        (7, RESTORE_FAILED_MARK, Outcome.RESTORE_FAILED),
        (130, "", Outcome.ERROR),
        (124, "", Outcome.ERROR),  # timed out
    ],
)
def test_classify_drain(code: int, output: str, expected: Outcome | None) -> None:
    assert classify_drain(code, output) == expected


def test_drain_command_never_prompts_and_restores_while_configured() -> None:
    command = drain_command(CONFIG)
    assert command[command.index("scripts/band.py") + 1] == "drain"
    assert {"--yes", "--no-prompt", "--restore"} <= set(command)
    assert "--reread-hours" not in command  # rewinding stays a supervised, typed choice
    no_restore = Config(repo=Path("/repo"), host="server", restore=False)
    assert "--restore" not in drain_command(no_restore)


def test_commands_use_uv_unless_an_interpreter_is_configured() -> None:
    for command in (scan_command(CONFIG), drain_command(CONFIG)):
        assert command[: command.index("scripts/band.py")] == [
            "uv", "run", "--group", "ble", "python",
        ]  # fmt: skip
    pi = Config(repo=Path("/repo"), host="server", python="/repo/.venv/bin/python")
    for command in (scan_command(pi), drain_command(pi)):
        assert command[:2] == ["/repo/.venv/bin/python", "scripts/band.py"]
    assert drain_command(pi)[2:] == drain_command(CONFIG)[6:]


def test_config_resolves_the_interpreter_from_the_repo(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text('{"repo": "/home/pi/tether", "host": "server", "python": ".venv/bin/python"}')
    assert Config.load(path).python == "/home/pi/tether/.venv/bin/python"
    path.write_text('{"repo": "/home/pi/tether", "host": "server", "python": "/usr/bin/python3"}')
    assert Config.load(path).python == "/usr/bin/python3"
    path.write_text('{"repo": "/home/pi/tether", "host": "server"}')
    assert Config.load(path).python is None


def test_state_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    state = State(NOW, NOW, "drained", True, {"missing": NOW})
    state.save(path)
    assert State.load(path) == state
    assert State.load(tmp_path / "absent.json") == State()


def test_config_expands_the_repo_path(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text('{"repo": "~/tether", "host": "server", "restore": false}')
    config = Config.load(path)
    assert config.repo == Path.home() / "tether"
    assert config.restore is False


def test_default_time_limit_covers_a_full_band() -> None:
    # 21 days at about 6.5 minutes a day, with room to spare
    assert Config(repo=Path("/repo"), host="server").command_timeout_seconds >= 21 * 6.5 * 60


class Stopped(Fake):
    """The run is cancelled while the named command runs."""

    def __init__(self, during: str, drain: tuple[int, str] = (0, "")) -> None:
        super().__init__(drain=drain)
        self.during = during

    async def run(self, command: list[str], cwd: Path, env: dict[str, str]) -> tuple[int, str]:
        result = await super().run(command, cwd, env)
        if self.calls[-1] == self.during:
            raise asyncio.CancelledError
        return result


async def test_stopping_a_drain_keeps_what_arrived_and_warns_about_the_position() -> None:
    fake, state = Stopped("drain"), State()
    with pytest.raises(asyncio.CancelledError):
        await go(fake, state)
    assert state.last_success is None  # the next run tries again
    assert state.pending_push
    assert [a.kind for a in fake.alerts] == ["restore"]


async def test_stopping_a_drain_is_quiet_when_nothing_is_restored() -> None:
    fake, state = Stopped("drain"), State()
    with pytest.raises(asyncio.CancelledError):
        await go(fake, state, config=replace(CONFIG, restore=False))
    assert state.last_outcome == Outcome.STOPPED.value
    assert fake.alerts == []


async def test_stopping_the_scan_leaves_nothing_to_copy() -> None:
    fake, state = Stopped("scan"), State()
    with pytest.raises(asyncio.CancelledError):
        await go(fake, state)
    assert not state.pending_push
    assert fake.alerts == []


async def test_stopping_the_copy_does_not_forget_the_drain() -> None:
    fake, state = Stopped("push"), State()
    with pytest.raises(asyncio.CancelledError):
        await go(fake, state)
    assert state.last_success == NOW
    assert state.pending_push


async def test_stopping_the_copy_still_reports_a_failed_restore() -> None:
    fake = Stopped("push", drain=(0, RESTORE_FAILED_MARK))
    with pytest.raises(asyncio.CancelledError):
        await go(fake, State())
    assert [a.kind for a in fake.alerts] == ["restore"]


LOCAL = replace(CONFIG, host=None)


@pytest.mark.parametrize(
    ("drain", "expected"),
    [
        ((0, ""), Outcome.DRAINED),
        ((7, ""), Outcome.INCOMPLETE),
        ((0, RESTORE_FAILED_MARK), Outcome.RESTORE_FAILED),
    ],
)
async def test_without_a_server_elsewhere_nothing_is_copied(
    drain: tuple[int, str], expected: Outcome
) -> None:
    fake, state = Fake(drain=drain), State()
    assert await go(fake, state, config=LOCAL) == expected
    assert fake.calls == ["scan", "drain"]
    assert not state.pending_push


async def test_a_copy_left_over_from_a_former_server_is_dropped() -> None:
    fake, state = Fake(), State(last_success=NOW, pending_push=True)
    assert await go(fake, state, config=LOCAL) == Outcome.NOT_DUE
    assert fake.calls == []
    assert not state.pending_push


async def test_stopping_a_drain_without_a_server_leaves_nothing_to_copy() -> None:
    state = State()
    with pytest.raises(asyncio.CancelledError):
        await go(Stopped("drain"), state, config=LOCAL)
    assert not state.pending_push


async def test_the_drain_and_the_copy_use_the_same_captures_folder() -> None:
    seen: dict[str, str | None] = {}

    async def run(command: list[str], cwd: Path, env: dict[str, str]) -> tuple[int, str]:
        for name in ("drain", "./scripts/push_ble.sh"):
            if name in command:
                seen[name] = env.get("CAPTURES_DIR")
        return 0, ""

    await run_once(replace(CONFIG, captures_dir="/data"), State(), NOW, run, Fake().notify)
    assert seen == {"drain": "/data", "./scripts/push_ble.sh": "/data"}


def test_config_needs_only_the_repo(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text('{"repo": "/tether"}')
    assert Config.load(path) == Config(repo=Path("/tether"))
    path.write_text('{"repo": "/tether", "captures_dir": "data"}')
    assert Config.load(path).captures_dir == "/tether/data"


def test_config_ignores_settings_it_does_not_know(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "config.json"
    path.write_text('{"repo": "/tether", "hots": "server", "ntfy_tokn": "secret"}')
    assert Config.load(path).host is None
    assert "hots, ntfy_tokn" in caplog.text
    assert "secret" not in caplog.text


async def test_a_drain_asked_for_does_not_wait_until_one_is_due() -> None:
    asked, scheduled = Fake(), Fake()
    await go(scheduled, State())
    state = State(last_success=NOW - timedelta(minutes=5))
    outcome = await run_once(CONFIG, state, NOW, asked.run, asked.notify, force=True)
    assert outcome == Outcome.DRAINED
    assert asked.calls == scheduled.calls


async def test_the_state_names_the_outcome_for_programs() -> None:
    state = State()
    await go(Fake(scan=5), state)
    assert state.last_outcome_code == "no_permission"


def test_progress_ignores_lines_it_does_not_know() -> None:
    progress = Progress()
    for line in ("", "Found WHOOP 5A", "chunks", "  battery 50.0%, band clock 2026"):
        progress.read(line)
    assert progress == Progress()


class Asked:
    """Answers one command, and remembers it."""

    def __init__(self, code: int, output: str = "") -> None:
        self.answer, self.commands = (code, output), list[list[str]]()

    async def run(self, command: list[str], cwd: Path, env: dict[str, str]) -> tuple[int, str]:
        self.commands.append(command)
        return self.answer


def captured(tmp_path: Path) -> Config:
    for name, complete in (("1-drain", True), ("2-drain", True), ("3-drain", False)):
        (tmp_path / name).mkdir()
        if complete:
            (tmp_path / name / "range_before.json").touch()
    (tmp_path / "4-clock").mkdir()
    return replace(CONFIG, captures_dir=str(tmp_path))


async def test_putting_the_position_back_uses_the_newest_drain(tmp_path: Path) -> None:
    config, state = captured(tmp_path), State(last_outcome_code="restore_failed")
    asked = Asked(0)
    assert await put_back(config, state, asked.run) == Outcome.RESTORED
    assert asked.commands[0][-6:] == [
        "scripts/band.py",
        "restore",
        str(tmp_path / "2-drain"),
        "--no-prompt",
        "--attempts",
        "2",
    ]
    assert state.last_outcome_code == "restored"


@pytest.mark.parametrize(
    ("code", "output", "expected"),
    [
        (0, RESTORE_FAILED_MARK, Outcome.RESTORE_FAILED),
        (3, "", Outcome.UNREACHABLE),
        (5, "", Outcome.NO_PERMISSION),
    ],
)
async def test_until_the_position_is_back_the_state_says_so(
    tmp_path: Path, code: int, output: str, expected: Outcome
) -> None:
    state = State(last_outcome_code="restore_failed")
    assert await put_back(captured(tmp_path), state, Asked(code, output).run) == expected
    assert state.last_outcome_code == "restore_failed"


async def test_nothing_is_put_back_without_a_drain(tmp_path: Path) -> None:
    asked = Asked(0)
    config = replace(CONFIG, captures_dir=str(tmp_path))
    assert await put_back(config, State(), asked.run) == Outcome.ERROR
    assert asked.commands == []


@pytest.mark.parametrize(
    ("code", "output", "expected"),
    [
        (0, "Close enough; not setting it.", Outcome.CLOCK_RIGHT),
        (0, f"{CLOCK_SET_MARK} (+0 s).", Outcome.CLOCK_SET),
        (3, STALE_BOND_MARK, Outcome.STALE_BOND),
        (5, "", Outcome.NO_PERMISSION),
        (6, "The clock did not take", Outcome.ERROR),
    ],
)
async def test_checking_the_clock(code: int, output: str, expected: Outcome) -> None:
    asked = Asked(code, output)
    assert await check_clock(CONFIG, asked.run) == expected
    assert asked.commands[0][-5:] == ["scripts/band.py", "clock", "--no-prompt", "--attempts", "2"]


def test_the_marks_are_what_the_band_script_prints() -> None:
    source = Path(autodrain.__file__).parent
    assert NOT_CONFIRMED_MARK in (source / "drain.py").read_text()
    assert CLOCK_SET_MARK in (source / "stages.py").read_text()
    assert RESTORE_FAILED_MARK in (source / "drain.py").read_text()
    connection = (source / "connection.py").read_text()
    assert STALE_BOND_MARK in connection
    assert NOT_FOUND_MARK in connection
    # What `Progress` reads while pairing.
    printed = connection + (source / "session.py").read_text()
    for start in (
        "Scanning for",
        "Found ",
        "Subscribing to",
        "Could not connect",
        "Could not subscribe",
        "Bluetooth did not answer",
        "Bluetooth is not available",
    ):
        assert re.search(rf'"{start}|^{start}', printed, re.M), start


def test_the_app_knows_only_outcomes_that_exist() -> None:
    """The app reads the codes in the state file; a renamed outcome would silence a warning."""
    core = Path(__file__).parents[1] / "macapp/Sources/TetherCore"
    cases = [
        line
        for name in ("Drain.swift", "Warnings.swift", "Setup.swift")
        for line in (core / name).read_text().splitlines()
        if line.strip().startswith('case "')
    ]
    used = set(re.findall(r'"([a-z_]+)"', " ".join(line.split(":")[0] for line in cases)))
    phases = {"reading", "connecting", "restoring", "found", "pairing", "permission"}
    assert phases < used
    assert used - phases - {"busy"} <= {outcome.name.lower() for outcome in Outcome}


async def test_a_reread_is_only_ever_asked_for() -> None:
    commands: list[list[str]] = []
    fake = Fake()

    async def run(command: list[str], cwd: Path, env: dict[str, str]) -> tuple[int, str]:
        commands.append(command)
        return await fake.run(command, cwd, env)

    await run_once(CONFIG, State(), NOW, run, fake.notify)
    assert not any("--reread-hours" in command for command in commands)
    await run_once(CONFIG, State(), NOW, run, fake.notify, force=True, reread_hours=168.0)
    assert [c[c.index("--reread-hours") + 1] for c in commands if "--reread-hours" in c] == ["168"]


async def test_a_reread_that_was_not_confirmed_is_no_drain() -> None:
    state = State()
    fake = Fake(drain=(0, NOT_CONFIRMED_MARK))
    outcome = await run_once(CONFIG, state, NOW, fake.run, fake.notify, force=True, reread_hours=24)
    assert outcome == Outcome.STOPPED
    assert state.last_success is None


def test_progress_counts_the_pages_of_a_reread() -> None:
    progress = Progress()
    progress.start(drain_command(CONFIG, 168))
    progress.read("  unsynced backlog 400 pages; newest page written now")
    assert progress.pages_pending == 168 * REREAD_PAGES_PER_HOUR
    progress = Progress()
    progress.start(drain_command(CONFIG))
    progress.read("  unsynced backlog 400 pages; newest page written now")
    assert progress.pages_pending == 400


async def paired(*answers: tuple[int, str]) -> tuple[Outcome, list[list[str]], float]:
    """`pair` against a band that answers in turn, the last answer for ever; each try takes
    10 seconds. The outcome, the commands and how long it took."""
    commands: list[list[str]] = []
    now = 0.0

    async def run(command: list[str], cwd: Path, env: dict[str, str]) -> tuple[int, str]:
        nonlocal now
        now += 10
        commands.append(command)
        return answers[min(len(commands), len(answers)) - 1]

    async def sleep(seconds: float) -> None:
        nonlocal now
        now += seconds

    outcome = await pair(CONFIG, run, clock=lambda: now, sleep=sleep)
    return outcome, commands, now


async def test_pairing_waits_for_the_band() -> None:
    missing, refused = (3, NOT_FOUND_MARK), (3, "")
    outcome, commands, _ = await paired(missing, refused, refused, (0, CLOCK_SET_MARK))
    assert outcome == Outcome.CLOCK_SET
    assert len(commands) == 4
    # Nothing but the clock command, which this could already send.
    assert {" ".join(command[command.index("scripts/band.py") + 1 :]) for command in commands} == {
        "clock --no-prompt --attempts 1 --timeout 20"
    }


async def test_pairing_gives_up_in_the_end_and_says_why() -> None:
    outcome, _, took = await paired((3, NOT_FOUND_MARK))
    assert outcome == Outcome.OUT_OF_RANGE
    assert PAIR_SECONDS <= took < PAIR_SECONDS + 15
    assert (await paired((3, "")))[0] == Outcome.UNREACHABLE
    outcome, _, took = await paired((5, ""))
    assert outcome == Outcome.NO_PERMISSION
    assert took < PERMISSION_SECONDS + 15


@pytest.mark.parametrize(
    ("answer", "expected"), [((3, STALE_BOND_MARK), Outcome.STALE_BOND), ((6, ""), Outcome.ERROR)]
)
async def test_pairing_stops_at_once_when_trying_again_is_no_use(
    answer: tuple[int, str], expected: Outcome
) -> None:
    outcome, commands, _ = await paired(answer)
    assert (outcome, len(commands)) == (expected, 1)


def test_progress_follows_the_pairing() -> None:
    progress = Progress()
    progress.start(["python", "scripts/band.py", "clock"])
    seen = []
    for line in (
        "Scanning for up to 20 s ...",
        "Found WHOOP 1",
        "Connected",
        "Subscribing to the data channels. Accept a pairing prompt if one appears ...",
        "Could not subscribe: BleakError: disconnected",
        "Bluetooth did not answer. macOS is probably waiting for permission, or refused it.",
    ):
        progress.read(line)
        seen.append((progress.phase, progress.refused))
    assert seen == [
        ("scanning", False),
        ("found", False),
        ("found", False),
        ("pairing", False),
        ("scanning", True),
        ("permission", True),
    ]
    progress.start(drain_command(CONFIG))
    progress.read("Found WHOOP 1")
    assert progress.phase == "connecting"  # a drain says so in its own way
