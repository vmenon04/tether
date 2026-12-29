"""What `scripts/band.py` does, seen from outside: the bytes it sends, what it has on disk
when it sends them, its exit codes and its text. No Bluetooth: see `fake_band.py`.

These pin behaviour that must survive any reorganisation of the code, above all that
history is acknowledged only once it is safely stored.
"""

from __future__ import annotations

import argparse
import builtins
import importlib.util
import json
import struct
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from tests.fake_band import FAILURE, MEMFAULT, FakeBand, capture_lines, install
from tether.band.autodrain import Config as AutodrainConfig
from tether.band.autodrain import (
    Outcome,
    Progress,
    classify_drain,
    classify_scan,
    drain_command,
    scan_command,
)

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "band.py"
INTERFACE = Path(__file__).resolve().parent / "band_cli.json"

# The whole conversation of the simple stages, arguments padded as on the wire.
HELLO = (145, b"\x01")
CLOCK = (11, b"\x00")
BATTERY = (26, b"\x00")
RANGE = (34, b"\x00")
REQUEST = (22, b"\x00")
ABORT = (20, b"\x00")


def ack(number: int) -> tuple[int, bytes]:
    return 23, b"\x01TOKEN%03d" % number


def position(page: int, wrap: int) -> tuple[int, bytes]:
    return 23, b"\x01" + struct.pack("<II", page, wrap)


@dataclass
class Result:
    code: int
    output: str


@dataclass
class Runner:
    """Runs the script's own `main()` in an empty directory against a fake band."""

    band: FakeBand
    capsys: pytest.CaptureFixture[str]
    monkeypatch: pytest.MonkeyPatch
    answers: list[str] = field(default_factory=list)
    prompts: list[str] = field(default_factory=list)

    def __call__(self, *argv: str, answers: tuple[str, ...] = ()) -> Result:
        self.answers[:] = answers
        self.monkeypatch.setattr(sys, "argv", ["band.py", *argv])
        # main() replaces both streams; setting them here restores them after the test.
        self.monkeypatch.setattr(sys, "stdout", sys.stdout)
        self.monkeypatch.setattr(sys, "stderr", sys.stderr)
        code = load_main()()
        captured = self.capsys.readouterr()
        assert not self.answers, "a prompt was not shown"
        return Result(code, captured.out + captured.err)

    def answer(self, prompt: str = "") -> str:
        self.prompts.append(prompt)
        assert self.answers, f"unexpected prompt: {prompt}"
        return self.answers.pop(0)


def load_main() -> Callable[[], int]:
    spec = importlib.util.spec_from_file_location("band_script", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    main: Callable[[], int] = module.main
    return main


@pytest.fixture
def band() -> FakeBand:
    return FakeBand()


@pytest.fixture
def run(
    band: FakeBand,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> Runner:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CAPTURES_DIR", raising=False)
    install(band, monkeypatch)
    runner = Runner(band, capsys, monkeypatch)
    monkeypatch.setattr(builtins, "input", runner.answer)
    return runner


def sent(band: FakeBand) -> list[tuple[int, bytes]]:
    """Every command, its arguments without the frame's zero padding (at least one byte)."""
    return [(command, args.rstrip(b"\x00") or b"\x00") for command, args in band.sent()]


def padded(commands: list[tuple[int, bytes]]) -> list[tuple[int, bytes]]:
    return [(command, args.rstrip(b"\x00") or b"\x00") for command, args in commands]


def capture(stage: str) -> Path:
    (directory,) = Path("captures").glob(f"*-{stage}")
    return directory


def diagnostics(stage: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((capture(stage) / "diagnostics.json").read_text())
    return data


def assert_stored_before_acknowledged(band: FakeBand) -> None:
    """The rule the whole drain rests on: once acknowledged, the band forgets a chunk."""
    by_token = {chunk.token: chunk for chunk in band.served}
    acknowledgements = [w for w in band.writes if w.command == 23 and w.args[1:9] in by_token]
    assert acknowledgements
    for write in acknowledgements:
        assert set(by_token[write.args[1:9]].sent) <= write.synced


# --- the command line ------------------------------------------------------------------------


def interface(parser: argparse.ArgumentParser) -> dict[str, Any]:
    """Every subcommand and argument, independent of how argparse lays out its help."""
    (stages,) = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    helps = {action.dest: action.help for action in stages._choices_actions}
    return {
        name: {
            "help": helps[name],
            "arguments": [
                {
                    "name": "/".join(action.option_strings) or action.dest,
                    "dest": action.dest,
                    "default": action.default,
                    "type": getattr(action.type, "__name__", None),
                    "nargs": action.nargs,
                    "required": action.required,
                    "help": action.help,
                }
                for action in stage._actions
                if action.dest != "help"
            ],
        }
        for name, stage in stages.choices.items()
    }


def test_subcommands_and_arguments_are_unchanged(
    run: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """band_cli.json is the reviewed interface. Change it only with a deliberate change."""
    seen: list[argparse.ArgumentParser] = []

    def stop(parser: argparse.ArgumentParser, *_: Any) -> argparse.Namespace:
        seen.append(parser)
        raise SystemExit(0)

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", stop)
    with pytest.raises(SystemExit):
        run()
    assert interface(seen[0]) == json.loads(INTERFACE.read_text())


def test_without_bleak_it_says_how_to_run_and_offline_stages_still_work(
    run: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    run("peek", "--no-prompt")
    monkeypatch.setitem(sys.modules, "bleak", None)
    missing = run("scan")
    assert missing.code == 1
    assert "uv run --group ble python scripts/band.py" in missing.output
    assert "Outcome: history records arrived." in run("report", str(capture("peek"))).output


# --- stages that only listen or read ---------------------------------------------------------


def test_scan_sends_nothing_and_does_not_connect(run: Runner, band: FakeBand) -> None:
    assert run("scan").code == 0
    assert band.connections == 0
    band.in_range = False
    assert run("scan").code == 2


def test_hr_records_the_heart_rate_stream_and_sends_nothing(run: Runner, band: FakeBand) -> None:
    assert run("hr", "--seconds", "20").code == 0
    assert band.writes == []
    assert [line["hex"] for line in capture_lines()] == ["103ce803"] * 3
    assert json.loads((capture("hr") / "device.json").read_text())["model"] == "TEST123"


def test_status_reads_hello_battery_and_the_range_twice(run: Runner, band: FakeBand) -> None:
    assert run("status", "--no-prompt").code == 0
    assert sent(band) == [HELLO, BATTERY, RANGE, RANGE]


def test_a_good_clock_is_left_alone(run: Runner, band: FakeBand) -> None:
    assert run("clock", "--no-prompt").code == 0
    assert sent(band) == [HELLO, CLOCK]


def test_a_wrong_clock_is_set_to_this_computers_time(run: Runner, band: FakeBand) -> None:
    band.clock_offset = -800_000_000
    before = int(time.time())
    assert run("clock", "--no-prompt").code == 0
    assert band.commands() == [145, 11, 10, 145, 11]
    seconds, zeros = struct.unpack_from("<I4s", band.writes[2].args)
    assert before <= seconds <= int(time.time())
    assert zeros == bytes(4)
    assert abs(band.clock_offset) <= 1


def test_clock_check_never_sets_it(run: Runner, band: FakeBand) -> None:
    band.clock_offset = -800_000_000
    assert run("clock", "--check", "--no-prompt").code == 0
    assert sent(band) == [HELLO, CLOCK]


def test_config_reads_the_approved_key_between_two_range_reads(run: Runner, band: FakeBand) -> None:
    key = "hello_lock_timeout_100ms"
    assert run("config", "--key", key, "--no-prompt").code == 0
    assert sent(band) == [HELLO, RANGE, (121, b"\x01" + key.encode()), HELLO, RANGE]
    record = json.loads((capture("config") / "config_read.json").read_text())
    assert (record["replies"][0]["value"], record["trim_unchanged"]) == ("0", True)


def test_config_refuses_any_other_key(run: Runner, band: FakeBand) -> None:
    result = run("config", "--key", "something_else", "--no-prompt")
    assert result.code == 1
    assert "CommandNotAllowedError" in result.output
    assert 121 not in band.commands()


def test_peek_takes_one_burst_and_acknowledges_nothing(run: Runner, band: FakeBand) -> None:
    result = run("peek", "--no-prompt")
    assert result.code == 0
    assert sent(band) == [HELLO, RANGE, REQUEST, ABORT, RANGE]
    assert "Trim page unchanged" in result.output


# --- draining --------------------------------------------------------------------------------


def test_drain_stores_each_chunk_before_acknowledging_it(run: Runner, band: FakeBand) -> None:
    result = run("drain", "--yes", "--no-prompt")
    assert result.code == 0
    assert sent(band) == [HELLO, RANGE, REQUEST, ack(0), ack(1), ack(2), RANGE]
    assert_stored_before_acknowledged(band)
    drain = diagnostics("drain")["drain"]
    assert drain["end_reason"] == "the band reporting HISTORY_COMPLETE"
    assert (drain["chunks_acknowledged"], drain["timed_out"]) == (3, False)


def test_every_command_is_in_the_capture_before_it_is_sent(run: Runner, band: FakeBand) -> None:
    run("drain", "--yes", "--no-prompt", "--restore")
    assert all(write.logged_first for write in band.writes)
    assert [w.sequence for w in band.writes] == list(range(1, len(band.writes) + 1))


def test_everything_received_is_stored_as_it_came(run: Runner, band: FakeBand) -> None:
    run("drain", "--yes", "--no-prompt")
    received = {line["hex"] for line in capture_lines() if line["dir"] == "rx"}
    assert {part for chunk in band.served for part in chunk.sent} <= received
    directory = capture("drain")
    assert {p.name for p in directory.iterdir()} == {
        "notifications.jsonl",
        "diagnostics.json",
        "gatt.json",
        "output.log",
        "range_before.json",
    }


def test_captures_go_to_the_configured_folder_and_the_band_sees_no_difference(
    run: Runner, band: FakeBand, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    band.restores = False
    run("drain", "--yes", "--no-prompt", "--restore")
    usual = sent(band)
    elsewhere = tmp_path / "Application Support" / "captures"
    monkeypatch.setenv("CAPTURES_DIR", str(elsewhere))
    second = FakeBand(restores=False)
    install(second, monkeypatch)
    result = run("drain", "--yes", "--no-prompt", "--restore")
    assert sent(second) == usual
    assert_stored_before_acknowledged(second)
    (directory,) = elsewhere.glob("*-drain")
    assert (directory / "diagnostics.json").exists()
    assert len(list(Path("captures").iterdir())) == 1  # only the first run's
    assert f"restore '{directory}'" in result.output  # can be pasted, spaces and all


def test_the_automatic_drain_can_follow_what_a_drain_prints(run: Runner, band: FakeBand) -> None:
    band.chunks, band.restores = 230, True
    result = run("drain", "--yes", "--no-prompt", "--restore")
    progress = Progress()
    progress.start(["python", "scripts/band.py", "drain"])
    phases = []
    for line in result.output.splitlines():
        progress.read(line)
        if progress.phase not in phases:
            phases.append(progress.phase)
    assert phases == ["connecting", "reading", "restoring"]
    assert progress.pages_pending == band.write_page - 4990
    assert progress.chunks == 200  # printed every hundred
    assert progress.megabytes >= 0


def test_drain_stops_at_the_chunk_limit(run: Runner, band: FakeBand) -> None:
    assert run("drain", "--yes", "--no-prompt", "--max-chunks", "2").code == 0
    assert sent(band) == [HELLO, RANGE, REQUEST, ack(0), ack(1), ABORT, RANGE]


def test_silence_ends_a_drain_with_an_abort(run: Runner, band: FakeBand) -> None:
    band.completes = False
    result = run("drain", "--yes", "--no-prompt")
    assert result.code == 7
    assert classify_drain(result.code, result.output) == Outcome.INCOMPLETE
    assert sent(band) == [HELLO, RANGE, REQUEST, ack(0), ack(1), ack(2), ABORT, RANGE]
    assert diagnostics("drain")["drain"]["timed_out"] is True


def test_a_band_that_withholds_history_is_asked_once_and_nothing_is_acknowledged(
    run: Runner, band: FakeBand
) -> None:
    band.serves = False
    result = run("drain", "--yes", "--no-prompt")
    assert classify_drain(result.code, result.output) == Outcome.NO_TRANSFER
    assert sent(band) == [HELLO, RANGE, REQUEST, ABORT, RANGE]
    assert diagnostics("drain")["outcome"] == "accepted_but_no_transfer_started"


def test_a_chunk_cut_off_by_a_disconnect_is_kept_but_not_acknowledged(
    run: Runner, band: FakeBand
) -> None:
    band.drop_after_acks = 1
    result = run("drain", "--yes", "--no-prompt")
    assert classify_drain(result.code, result.output) == Outcome.INCOMPLETE
    assert sent(band) == [HELLO, RANGE, REQUEST, ack(0)]
    received = {line["hex"] for line in capture_lines() if line["dir"] == "rx"}
    assert set(band.served[1].sent) <= received
    assert "disconnecting" in diagnostics("drain")["drain"]["end_reason"]


def test_a_failed_acknowledgement_is_not_retried_and_the_chunk_is_on_disk(
    run: Runner, band: FakeBand
) -> None:
    band.ack_error_after = 1
    result = run("drain", "--yes", "--no-prompt")
    assert classify_drain(result.code, result.output) == Outcome.INCOMPLETE
    assert sent(band) == [HELLO, RANGE, REQUEST, ack(0), ack(1)]
    assert_stored_before_acknowledged(band)
    assert "link lost" in (capture("drain") / "output.log").read_text()
    assert "an error after 1 chunks" in diagnostics("drain")["drain"]["end_reason"]


def test_a_failed_acknowledgement_still_puts_the_position_back(run: Runner, band: FakeBand) -> None:
    band.ack_error_after = 1
    result = run("drain", "--yes", "--no-prompt", "--restore")
    assert result.code == 7
    assert band.trim == 4990
    assert "Trim is back at page 4990" in result.output


def test_a_failed_acknowledgement_warns_when_the_restore_fails_too(
    run: Runner, band: FakeBand
) -> None:
    band.ack_error_after = 1
    band.restores = False
    result = run("drain", "--yes", "--no-prompt", "--restore")
    assert classify_drain(result.code, result.output) == Outcome.RESTORE_FAILED


def test_drain_needs_the_typed_word(run: Runner, band: FakeBand) -> None:
    assert run("drain", "--no-prompt", answers=("yes",)).code == 0
    assert band.connections == 0
    assert run("drain", "--no-prompt", answers=("drain",)).code == 0
    assert len(band.acknowledged) == 3


def test_drain_without_a_range_requests_nothing(run: Runner, band: FakeBand) -> None:
    band.answers_range = False
    result = run("drain", "--yes", "--no-prompt")
    assert sent(band) == [HELLO, RANGE]
    assert classify_drain(result.code, result.output) == Outcome.NO_HISTORY


# --- putting the position back ---------------------------------------------------------------


def test_restore_puts_trim_back_where_the_drain_found_it(run: Runner, band: FakeBand) -> None:
    result = run("drain", "--yes", "--no-prompt", "--restore")
    assert result.code == 0
    home = padded([position(4990, 1)])[0]
    assert sent(band) == [
        *(HELLO, RANGE, REQUEST, ack(0), ack(1), ack(2), RANGE),
        *(REQUEST, home, ABORT, RANGE),
    ]
    assert band.trim == 4990
    assert len(band.acknowledged) == 3  # the chunk the restore rode in on is not


def test_reread_moves_back_drains_and_restores(run: Runner, band: FakeBand) -> None:
    result = run("drain", "--yes", "--no-prompt", "--reread-hours", "1", answers=("reread",))
    assert result.code == 0
    # 260 pages back from the write head; the chunk that carried the move is not acknowledged.
    back, home = padded([position(4740, 1), position(4990, 1)])
    assert sent(band) == [
        *(HELLO, RANGE, REQUEST, back, ack(1), ack(2), ack(3), RANGE),
        *(REQUEST, home, ABORT, RANGE),
    ]
    assert band.trim == 4990
    assert_stored_before_acknowledged(band)


def test_reread_always_asks_even_with_yes(run: Runner, band: FakeBand) -> None:
    assert run("drain", "--yes", "--no-prompt", "--reread-hours", "1", answers=("drain",)).code == 0
    assert band.connections == 0


def test_reread_moves_nothing_when_the_band_serves_no_chunk(run: Runner, band: FakeBand) -> None:
    band.serves = False
    result = run("drain", "--yes", "--no-prompt", "--reread-hours", "1", answers=("reread",))
    assert result.code == 4
    assert sent(band) == [HELLO, RANGE] + [REQUEST, ABORT] * 4
    assert band.positions == []


def test_the_restore_stage_uses_the_range_the_drain_saved(run: Runner, band: FakeBand) -> None:
    run("drain", "--yes", "--no-prompt")
    band.writes.clear()
    assert run("restore", str(capture("drain")), "--no-prompt").code == 0
    home = padded([position(4990, 1)])[0]
    assert sent(band) == [HELLO, RANGE, REQUEST, home, ABORT, RANGE]
    band.writes.clear()
    for old in Path("captures").glob("*-restore"):
        old.rename(old.with_name("done"))
    assert "Nothing to do" in run("restore", str(capture("drain")), "--no-prompt").output
    assert sent(band) == [HELLO, RANGE]


# --- what the automatic drain relies on ------------------------------------------------------


def test_autodrain_sends_arguments_the_script_accepts(run: Runner, band: FakeBand) -> None:
    config = AutodrainConfig(repo=Path(), host="server")
    for command in (scan_command(config), drain_command(config)):
        argv = command[command.index("scripts/band.py") + 1 :]
        assert run(*argv).code == 0
    assert run.prompts == []
    assert band.trim == 4990


def test_autodrain_recognises_how_a_scan_ends(
    run: Runner, band: FakeBand, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert classify_scan(run("scan").code) is None
    band.in_range = False
    assert classify_scan(run("scan").code) == Outcome.OUT_OF_RANGE

    async def refused(timeout: float, return_adv: bool = False) -> None:  # noqa: ASYNC109
        raise OSError("Bluetooth is off")

    monkeypatch.setattr(sys.modules["bleak"].BleakScanner, "discover", staticmethod(refused))
    assert classify_scan(run("scan").code) == Outcome.NO_PERMISSION


def test_autodrain_recognises_a_failed_restore(run: Runner, band: FakeBand) -> None:
    band.restores = False
    result = run("drain", "--yes", "--no-prompt", "--restore")
    assert len(band.positions) == 3
    assert classify_drain(result.code, result.output) == Outcome.RESTORE_FAILED


def test_autodrain_recognises_a_disconnect_that_prevented_the_restore(
    run: Runner, band: FakeBand
) -> None:
    band.drop_after_acks = 1
    result = run("drain", "--yes", "--no-prompt", "--restore")
    assert classify_drain(result.code, result.output) == Outcome.RESTORE_FAILED


def test_autodrain_recognises_a_stale_bond_and_a_busy_band(run: Runner, band: FakeBand) -> None:
    band.connect_error = "CBErrorDomain Code=14 Peer removed pairing information"
    stale = run("drain", "--yes", "--no-prompt")
    assert classify_drain(stale.code, stale.output) == Outcome.STALE_BOND
    band.connect_error = "timed out"
    busy = run("drain", "--yes", "--no-prompt")
    assert classify_drain(busy.code, busy.output) == Outcome.UNREACHABLE


def test_a_refused_subscription_is_retried_and_leaves_no_capture(
    run: Runner, band: FakeBand
) -> None:
    band.subscribe_error = "disconnected"
    result = run("peek", "--no-prompt", "--attempts", "2")
    assert result.code == 3
    assert band.connections == 2
    assert band.writes == []
    assert list(Path("captures").iterdir()) == []


def test_pairing_is_prompted_for_and_memfault_only_subscribes(run: Runner, band: FakeBand) -> None:
    assert run("peek", "--memfault", answers=("",)).code == 0
    assert "pairing mode" in run.prompts[0]
    assert MEMFAULT in band.subscribed
    assert sent(band) == [HELLO, RANGE, REQUEST, ABORT, RANGE]


# --- firmware: every gate --------------------------------------------------------------------

IMAGE = bytes(range(1, 251)) + b"\xff" * 50  # 300 bytes: chunks of 128, 128 and 44
STAGED = [
    (142, b"\x01"),
    *(
        (143, b"\x01" + struct.pack("<IB", at, len(IMAGE[at : at + 128])) + IMAGE[at : at + 128])
        for at in (0, 128, 256)
    ),
    (83, b"\x01"),
]


@pytest.fixture
def image(run: Runner) -> str:
    Path("image.zbin").write_bytes(IMAGE)
    return "image.zbin"


def stage(run: Runner, image: str, *extra: str, answers: tuple[str, ...]) -> Result:
    return run("firmware-stage", "--image", image, "--no-prompt", *extra, answers=answers)


def test_staging_needs_the_typed_word(run: Runner, band: FakeBand, image: str) -> None:
    assert stage(run, image, answers=("yes",)).code == 0
    assert band.connections == 0


def test_staging_sends_the_image_verifies_and_installs_nothing(
    run: Runner, band: FakeBand, image: str
) -> None:
    assert stage(run, image, answers=("stage",)).code == 0
    assert sent(band) == [HELLO, RANGE, *STAGED]
    assert diagnostics("firmware-stage")["committed"] is False


def test_staging_is_refused_below_half_charge(run: Runner, band: FakeBand, image: str) -> None:
    band.battery = 49.9
    assert stage(run, image, "--commit", answers=("stage",)).code == 4
    assert sent(band) == [HELLO]


def test_staging_stops_at_a_failed_chunk(run: Runner, band: FakeBand, image: str) -> None:
    band.fail_chunk_at = 128
    assert stage(run, image, "--commit", answers=("stage",)).code == 5
    assert sent(band) == [HELLO, RANGE, *STAGED[:3]]


def test_a_failed_verify_never_reaches_the_commit(run: Runner, band: FakeBand, image: str) -> None:
    band.results[83] = FAILURE
    assert stage(run, image, "--commit", answers=("stage",)).code == 5
    assert sent(band) == [HELLO, RANGE, *STAGED]


def test_commit_needs_the_second_phrase(run: Runner, band: FakeBand, image: str) -> None:
    assert stage(run, image, "--commit", answers=("stage", "stage")).code == 0
    assert sent(band) == [HELLO, RANGE, *STAGED]


def test_commit_is_refused_below_eighty_percent_without_asking(
    run: Runner, band: FakeBand, image: str
) -> None:
    band.battery = 79.9
    assert stage(run, image, "--commit", answers=("stage",)).code == 0
    assert sent(band) == [HELLO, RANGE, *STAGED]


def test_commit_is_sent_once_after_verify_and_both_confirmations(
    run: Runner, band: FakeBand, image: str
) -> None:
    result = stage(run, image, "--commit", answers=("stage", "commit and downgrade"))
    assert result.code == 0
    assert sent(band) == [HELLO, RANGE, *STAGED, (144, b"\x01")]
    assert diagnostics("firmware-stage")["committed"] is True


def test_a_missing_image_touches_nothing(run: Runner, band: FakeBand) -> None:
    assert stage(run, "absent.zbin", answers=()).code == 2
    assert band.connections == 0
