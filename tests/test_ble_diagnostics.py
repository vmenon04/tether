"""Session diagnostics rebuilt from a capture. Synthetic frames only; no real data."""

from __future__ import annotations

import io
import json
from pathlib import Path

from tether.ble.capture import NOTIFICATIONS_FILE
from tether.ble.commands import Command, build_allowed
from tether.ble.diagnostics import (
    MEMFAULT_CHARACTERISTIC,
    OUTPUT_FILE,
    OutputLog,
    Transfer,
    diagnose,
    render,
)
from tether.ble.vendor.whoop5 import synth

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
    assert result.transfer is Transfer.NOT_STARTED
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
    assert result.transfer is Transfer.RECEIVED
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
    assert result.transfer is Transfer.EMPTY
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
    assert diagnose(refused).transfer is Transfer.REFUSED
    assert diagnose(refused).history_replies == ["FAILURE"]

    unanswered = write_capture(tmp_path, [sent(Command.SEND_HISTORICAL_DATA, 3)])
    assert diagnose(unanswered).transfer is Transfer.NO_REPLY

    status = write_capture(tmp_path, [sent(Command.GET_HELLO, 1)])
    result = diagnose(status)
    assert result.transfer is Transfer.NOT_REQUESTED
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
    assert data["transfer"] == "no_reply"
    json.dumps(data)  # the whole result is plain JSON


def test_memfault_notifications_are_counted_and_not_decoded(tmp_path: Path) -> None:
    path = write_capture(tmp_path, [("rx", MEMFAULT_CHARACTERISTIC, b"\x01\x02\x03")])
    result = diagnose(path)
    assert result.memfault_notifications == 1
    assert result.notification_bytes[MEMFAULT_CHARACTERISTIC] == 3
    assert result.undecodable_bytes == 0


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
