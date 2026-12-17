"""Session diagnostics rebuilt from a capture. Synthetic frames only; no real data."""

from __future__ import annotations

import io
import json
from pathlib import Path

from tether.band.commands import build_allowed, build_config_read
from tether.band.output import OUTPUT_FILE, OutputLog
from tether.capture.diagnostics import (
    Outcome,
    diagnose,
    render,
)
from tether.capture.files import NOTIFICATIONS_FILE
from tether.capture.summary import summarize
from tether.protocol.gatt import MEMFAULT_CHARACTERISTIC
from tether.protocol.packets import Command
from tether.protocol.vendor.whoop5 import synth

COMMAND = "fd4b0002-cce1-4033-93ce-002d5875f58a"
REPLIES = "fd4b0003-cce1-4033-93ce-002d5875f58a"
EVENTS = "fd4b0004-cce1-4033-93ce-002d5875f58a"
DATA = "fd4b0005-cce1-4033-93ce-002d5875f58a"
SUCCESS, FAILURE = 1, 0
START, END, COMPLETE = 1, 2, 3


def sent(command: Command, sequence: int) -> tuple[str, str, bytes]:
    return ("tx", COMMAND, build_allowed(command, sequence))


def reply(command: int, origin: int, result: int, body: bytes = b"\x00") -> tuple[str, str, bytes]:
    return ("rx", REPLIES, synth.wrap(bytes([36, origin + 10, command, origin, result]) + body))


def state(meta: int) -> tuple[str, str, bytes]:
    return ("rx", DATA, synth.short_metadata(meta))


def write_capture(root: Path, lines: list[tuple[str, str, bytes]]) -> Path:
    path = root / NOTIFICATIONS_FILE
    path.write_text(
        "".join(
            json.dumps({"t": 1000.0 + i, "dir": d, "char": c, "hex": frame.hex()}) + "\n"
            for i, (d, c, frame) in enumerate(lines)
        )
    )
    return path


def test_accepted_request_with_no_transfer_is_not_reported_as_started(tmp_path: Path) -> None:
    """What the band has done since the membership ended (#68)."""
    path = write_capture(
        tmp_path,
        [
            sent(Command.SEND_HISTORICAL_DATA, 3),
            reply(Command.SEND_HISTORICAL_DATA, 3, SUCCESS),
            ("rx", EVENTS, synth.battery_event(soc_tenths=456, millivolts=3837)),
            sent(Command.ABORT_HISTORICAL_TRANSMITS, 4),
            reply(Command.ABORT_HISTORICAL_TRANSMITS, 4, SUCCESS),
        ],
    )
    result = diagnose(path)
    assert result.accepted
    assert not result.transfer_started
    assert result.outcome is Outcome.ACCEPTED_BUT_NO_TRANSFER_STARTED
    assert result.history_records == 0
    assert result.aborted
    assert not result.complete
    assert "aborted" in result.ended
    assert result.battery is not None
    assert result.battery["soc_percent"] == 45.6
    assert result.battery["millivolts"] == 3837
    assert result.commands_sent == {"SEND_HISTORICAL_DATA": 1, "ABORT_HISTORICAL_TRANSMITS": 1}
    assert result.replies["SEND_HISTORICAL_DATA: SUCCESS"] == 1
    text = render(result)
    assert "accepted the request, but no transfer started" in text
    assert "BATTERY_LEVEL 45.6% 3837 mV" in text


def test_records_after_a_start_count_as_received(tmp_path: Path) -> None:
    path = write_capture(
        tmp_path,
        [
            sent(Command.SEND_HISTORICAL_DATA, 3),
            reply(Command.SEND_HISTORICAL_DATA, 3, SUCCESS),
            state(START),
            ("rx", DATA, synth.r18()),
            ("rx", DATA, synth.r18()),
            state(END),
            state(COMPLETE),
        ],
    )
    result = diagnose(path)
    assert result.outcome is Outcome.RECORDS_RECEIVED
    assert result.transfer_started
    assert result.history_records == 2
    assert result.history_record_bytes == 2 * 124
    assert result.complete
    assert not result.aborted
    assert result.states == {"HISTORY_START": 1, "HISTORY_END": 1, "HISTORY_COMPLETE": 1}
    assert [s.text for s in result.timeline if s.kind == "state"] == [
        "HISTORY_START",
        "HISTORY_END",
        "HISTORY_COMPLETE",
    ]


def test_a_transfer_of_only_events_and_console_is_empty(tmp_path: Path) -> None:
    """The flat-battery days: chunks arrived and trim moved, but no data records."""
    path = write_capture(
        tmp_path,
        [
            sent(Command.SEND_HISTORICAL_DATA, 3),
            reply(Command.SEND_HISTORICAL_DATA, 3, SUCCESS),
            state(START),
            ("rx", DATA, synth.console(1, "RTC timestamp invalid\n")),
            ("rx", DATA, synth.event(9)),
            state(END),
            state(COMPLETE),
        ],
    )
    result = diagnose(path)
    assert result.outcome is Outcome.TRANSFER_STARTED_BUT_NO_RECORDS
    assert result.history_records == 0
    assert result.console_text == "RTC timestamp invalid\n"
    assert result.events == {"WRIST_ON": 1}
    # Replayed from history: counted, not listed in the timeline.
    assert not [s for s in result.timeline if s.kind == "event"]


def test_refused_unanswered_and_unrequested_are_told_apart(tmp_path: Path) -> None:
    refused = write_capture(
        tmp_path,
        [
            sent(Command.SEND_HISTORICAL_DATA, 3),
            reply(Command.SEND_HISTORICAL_DATA, 3, 2),  # PENDING is not the answer
            reply(Command.SEND_HISTORICAL_DATA, 3, FAILURE),
        ],
    )
    assert diagnose(refused).outcome is Outcome.REFUSED
    assert diagnose(refused).history_replies == ["FAILURE"]

    unanswered = write_capture(tmp_path, [sent(Command.SEND_HISTORICAL_DATA, 3)])
    assert diagnose(unanswered).outcome is Outcome.NO_REPLY

    status = write_capture(tmp_path, [sent(Command.GET_HELLO, 1)])
    result = diagnose(status)
    assert result.outcome is Outcome.NOT_REQUESTED
    assert result.ended == "no transfer"


def test_ranges_before_and_after_give_how_far_trim_moved(tmp_path: Path) -> None:
    path = write_capture(
        tmp_path,
        [
            ("rx", REPLIES, synth.data_range(write=4700, trim=4200)),
            sent(Command.SEND_HISTORICAL_DATA, 3),
            ("rx", REPLIES, synth.data_range(write=4703, trim=4690)),
        ],
    )
    data = diagnose(path).to_json()
    assert data["range_before"]["trim_page"] == 4200
    assert data["range_after"]["trim_page"] == 4690
    assert data["trim_moved_pages"] == 490
    assert data["write_moved_pages"] == 3
    assert data["outcome"] == "no_reply"
    json.dumps(data)  # the whole result is plain JSON


def test_memfault_notifications_are_counted_raw_and_never_framed(tmp_path: Path) -> None:
    # 0xAA 0x01 would start a WHOOP frame: Memfault bytes must still not be framed.
    path = write_capture(
        tmp_path,
        [
            ("rx", MEMFAULT_CHARACTERISTIC, b"\xaa\x01\x02\x03"),
            ("rx", MEMFAULT_CHARACTERISTIC, bytes(10)),
        ],
    )
    result = diagnose(path)
    assert result.memfault_notifications == 2
    assert result.memfault_bytes == 14
    assert result.notification_bytes[MEMFAULT_CHARACTERISTIC] == 14
    assert result.undecodable_bytes == 0
    data = result.to_json()
    assert data["memfault_notifications"] == 2
    assert data["memfault_bytes"] == 14
    assert data["memfault"]["messages"][0]["notifications"] == [1]

    summary = summarize(path)
    assert summary.memfault_notifications == 2
    assert summary.memfault_bytes == 14
    assert summary.discarded_bytes == 0
    assert summary.frames == 0


def test_output_log_holds_lines_until_attached_and_keeps_both_streams(tmp_path: Path) -> None:
    log = OutputLog()
    terminal_out, terminal_err = io.StringIO(), io.StringIO()
    out = log.stream("stdout", terminal_out)
    err = log.stream("stderr", terminal_err)
    out.write("scanning\n")
    log.attach(tmp_path)
    err.write("Traceback ...\n")
    out.write("no newline yet")
    log.close()

    assert terminal_out.getvalue() == "scanning\nno newline yet"
    assert terminal_err.getvalue() == "Traceback ...\n"
    lines = (tmp_path / OUTPUT_FILE).read_text().splitlines()
    assert [line.split(" ", 1)[1] for line in lines] == [
        "stdout scanning",
        "stderr Traceback ...",
        "stdout no newline yet",
    ]
    assert all(line[:4].isdigit() and "T" in line.split(" ")[0] for line in lines)


EXPECTED_DECEMBER_14 = {
    "request_status": "accepted",
    "transfer_started": False,
    "history_records_received": 0,
    "outcome": "accepted_but_no_transfer_started",
}


def test_the_december_14_drain_is_accepted_but_never_started(tmp_path: Path) -> None:
    """The 11:41 drain on 2026-12-14, rebuilt with synthetic frames (skill rule 6).

    Same order, times, sequence numbers, reply codes and pages as the capture; the
    hello reply carries the serial number, so its body is left out. The replies to
    22 and 20 are byte-for-byte the band's: they carry no data.
    """
    hello = synth.wrap(bytes([36, 1, Command.GET_HELLO, 1, 1]) + bytes(8))
    trace = [
        (0.000, "tx", COMMAND, build_allowed(Command.GET_HELLO, 1)),
        (0.058, "rx", REPLIES, synth.wrap(bytes([36, 1, Command.GET_HELLO, 1, 2]))),
        (0.059, "rx", REPLIES, hello),
        (0.110, "tx", COMMAND, build_allowed(Command.GET_DATA_RANGE, 2)),
        (0.207, "rx", REPLIES, synth.wrap(bytes([36, 5, Command.GET_DATA_RANGE, 2, 2, 0]))),
        (0.208, "rx", REPLIES, synth.data_range(write=46703, trim=42064)),
        (0.262, "tx", COMMAND, build_allowed(Command.SEND_HISTORICAL_DATA, 3)),
        (0.386, "rx", REPLIES, synth.wrap(bytes([36, 7, 22, 3, 1, 0x0B]))),
        (17.416, "rx", EVENTS, synth.battery_event(soc_tenths=456, millivolts=3837)),
        (47.441, "tx", COMMAND, build_allowed(Command.ABORT_HISTORICAL_TRANSMITS, 4)),
        (47.759, "rx", REPLIES, synth.wrap(bytes([36, 8, 20, 4, 1]))),
        (49.261, "tx", COMMAND, build_allowed(Command.GET_DATA_RANGE, 5)),
        (49.542, "rx", REPLIES, synth.wrap(bytes([36, 9, Command.GET_DATA_RANGE, 5, 2, 0]))),
        (49.543, "rx", REPLIES, synth.data_range(write=46706, trim=42064)),
    ]
    path = tmp_path / NOTIFICATIONS_FILE
    path.write_text(
        "".join(
            json.dumps({"t": 1797266464.204614 + t, "dir": d, "char": c, "hex": f.hex()}) + "\n"
            for t, d, c, f in trace
        )
    )
    result = diagnose(path)

    assert result.outcome is Outcome.ACCEPTED_BUT_NO_TRANSFER_STARTED
    assert result.history_requests == 1
    assert result.history_replies == ["SUCCESS"]
    assert result.accepted
    assert not result.transfer_started
    assert result.history_records == 0
    assert result.data_channel_frames == 0
    assert result.states == {}
    assert result.aborted
    assert not result.complete
    assert result.battery is not None
    assert result.battery["soc_percent"] == 45.6
    data = result.to_json()
    assert {key: data[key] for key in EXPECTED_DECEMBER_14} == EXPECTED_DECEMBER_14
    assert data["trim_moved_pages"] == 0
    assert data["write_moved_pages"] == 3
    assert data["seconds"] == 49.543
    stall = data["transfer_stall"]
    assert stall["verdict"] == "withheld_with_history_pending"
    assert stall["accepted_at_s"] == 0.386
    assert stall["aborted_at_s"] == 47.441
    assert stall["waited_without_start_s"] == 47.055
    assert stall["pending_pages_at_start"] == 46703 - 42064
    assert stall["history_channel_silent"] is True
    assert stall["band_responsive_after_accept"] is True
    assert stall["transfer_started_at_s"] is None
    assert [(s.t, s.kind) for s in result.timeline] == [
        (0.0, "command"),
        (0.058, "reply"),
        (0.059, "reply"),
        (0.11, "command"),
        (0.207, "reply"),
        (0.208, "reply"),
        (0.262, "command"),
        (0.386, "reply"),
        (17.416, "event"),
        (47.441, "command"),
        (47.759, "reply"),
        (49.261, "command"),
        (49.542, "reply"),
        (49.543, "reply"),
    ]
    assert result.timeline[7].text == (
        "reply to SEND_HISTORICAL_DATA (22), seq 3: SUCCESS (1),"
        " request accepted; waiting for a transfer to start"
    )


def test_accepted_without_any_band_activity_is_still_a_withheld_transfer(tmp_path: Path) -> None:
    """The Dec 13 to Dec 14 drains: no events at all, only command replies."""
    path = write_capture(
        tmp_path,
        [
            ("rx", REPLIES, synth.data_range(write=4700, trim=4200)),
            sent(Command.SEND_HISTORICAL_DATA, 3),
            reply(Command.SEND_HISTORICAL_DATA, 3, SUCCESS),
            sent(Command.ABORT_HISTORICAL_TRANSMITS, 4),
            reply(Command.ABORT_HISTORICAL_TRANSMITS, 4, SUCCESS),
            ("rx", REPLIES, synth.data_range(write=4702, trim=4200)),
        ],
    )
    result = diagnose(path)
    assert result.outcome is Outcome.ACCEPTED_BUT_NO_TRANSFER_STARTED
    assert result.events == {}
    stall = result.stall
    assert stall["verdict"] == "withheld_with_history_pending"
    assert stall["pending_pages_at_start"] == 500
    assert stall["live_events_after_accept"] == 0
    assert stall["replies_after_accept"] == 2
    assert stall["band_responsive_after_accept"] is True


def test_memfault_notifications_do_not_change_the_outcome(tmp_path: Path) -> None:
    path = write_capture(
        tmp_path,
        [
            ("rx", REPLIES, synth.data_range(write=4700, trim=4200)),
            sent(Command.SEND_HISTORICAL_DATA, 3),
            reply(Command.SEND_HISTORICAL_DATA, 3, SUCCESS),
            ("rx", MEMFAULT_CHARACTERISTIC, b"\x08" + bytes(20)),
            ("rx", MEMFAULT_CHARACTERISTIC, b"\x80" + bytes(5)),
            sent(Command.ABORT_HISTORICAL_TRANSMITS, 4),
        ],
    )
    result = diagnose(path)
    assert result.outcome is Outcome.ACCEPTED_BUT_NO_TRANSFER_STARTED
    assert not result.transfer_started
    assert result.data_channel_frames == 0
    assert result.memfault_notifications == 2
    assert result.stall["history_channel_silent"] is True


def test_stall_verdicts(tmp_path: Path) -> None:
    def verdict(lines: list[tuple[str, str, bytes]]) -> str:
        return str(diagnose(write_capture(tmp_path, lines)).stall["verdict"])

    accepted = [sent(Command.SEND_HISTORICAL_DATA, 3), reply(Command.SEND_HISTORICAL_DATA, 3, 1)]
    assert verdict([sent(Command.GET_HELLO, 1)]) == "no_request"
    assert verdict([sent(Command.SEND_HISTORICAL_DATA, 3)]) == "request_not_accepted"
    assert verdict(accepted) == "not_started_pending_unknown"
    nothing = [("rx", REPLIES, synth.data_range(write=4200, trim=4200)), *accepted]
    assert verdict(nothing) == "not_started_nothing_pending"
    started = diagnose(write_capture(tmp_path, [*accepted, state(START)])).stall
    assert started["verdict"] == "started"
    assert started["seconds_to_start"] == 1.0  # one line later, one second apart
    assert started["waited_without_start_s"] is None


def test_console_evidence_counts_certificate_clock_and_transfer_lines(tmp_path: Path) -> None:
    log = (
        " 24, 100: Flash: RTC timestamp 946703976 is invalid; not saving data to flash.\n"
        " 24, 101: BLE: hist transfer start response ack, start burst\n"
        " 24, 102: BLE: PullStats: Data: 0, Events: 12, Bytes: 900\n"
        " 24, 103: BLE: Stored certificate is valid\n"
        " 24, 104: Clock synced; block 7 written\n"  # neither clock nor block is a lock
        " 24, 105: Device locked\n"
    )
    path = write_capture(
        tmp_path,
        [
            sent(Command.SEND_HISTORICAL_DATA, 3),
            reply(Command.SEND_HISTORICAL_DATA, 3, SUCCESS),
            state(START),
            ("rx", DATA, synth.console(1, log)),
        ],
    )
    evidence = diagnose(path).to_json()["console_evidence"]
    assert evidence["counts"] == {
        "certificate_valid": 1,
        "certificate_other": 0,
        "lock_or_authorization": 1,
        "rtc_invalid_not_saving": 1,
        "transfer_start_acknowledged": 1,
        "pull_stats": 1,
    }
    assert evidence["examples"]["certificate_valid"] == ["BLE: Stored certificate is valid"]
    assert evidence["examples"]["lock_or_authorization"] == ["Device locked"]


def test_a_configuration_read_is_in_the_diagnosis_and_report(tmp_path: Path) -> None:
    key = b"hello_lock_timeout_100ms"
    body = bytes([1]) + key + bytes(32 - len(key)) + b"0" + bytes(31)
    path = write_capture(
        tmp_path,
        [
            ("tx", COMMAND, build_config_read(key.decode(), 1)),
            reply(121, 1, SUCCESS, body),
        ],
    )
    result = diagnose(path)
    assert result.outcome is Outcome.NOT_REQUESTED
    assert [(r.key, r.status.name, r.value) for r in result.config_reads] == [
        ("hello_lock_timeout_100ms", "VALUE", "0")
    ]
    data = result.to_json()
    assert data["config_reads"][0]["status"] == "VALUE"
    json.dumps(data)  # serialisable as saved in diagnostics.json
    assert "configuration read (121, device_config)" in render(result)
    assert "value '0'" in render(result)
