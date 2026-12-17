"""Offline parsing of configuration-read replies (121, 128). Synthetic frames only."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tether.band.commands import (
    ALLOWED,
    CONFIG_READ_KEYS,
    CommandNotAllowedError,
    build_allowed,
    build_config_read,
)
from tether.capture.files import NOTIFICATIONS_FILE
from tether.capture.records import read_config_replies
from tether.protocol import config_read
from tether.protocol.config_read import (
    GET_FF_VALUE,
    ConfigRead,
    Status,
    parse,
)
from tether.protocol.framing import check_frame
from tether.protocol.packets import GET_DEVICE_CONFIG_VALUE, parse_response
from tether.protocol.vendor.whoop5 import synth

REPLIES = "fd4b0003-cce1-4033-93ce-002d5875f58a"
KEY = "hello_lock_timeout_100ms"


def field(text: str | bytes) -> bytes:
    raw = text.encode("ascii") if isinstance(text, str) else text
    return raw + bytes(32 - len(raw))


def reply(key: str | bytes, value: str | bytes, *, result: int = 1, command: int = 121) -> bytes:
    body = bytes([1]) + field(key) + field(value)
    return synth.wrap(bytes([36, 9, command, 4, result]) + body)


def read(frame: bytes) -> ConfigRead:
    response = parse_response(frame)
    assert response is not None
    parsed = parse(response)
    assert parsed is not None
    return parsed


def test_a_successful_read_returns_the_value_for_that_key() -> None:
    result = read(reply(KEY, "300"))
    assert result.status is Status.VALUE
    assert result.namespace == "device_config"
    assert result.revision == 1
    assert result.key == KEY
    assert result.value == "300"
    assert result.number == 300.0
    assert result.answers(KEY)
    assert not result.answers("enable_rfid")  # noop: only a matching key counts


def test_values_are_kept_as_sent_and_numbers_parsed_only_when_they_are_numbers() -> None:
    assert read(reply("max_collection_backlog", "12.5")).number == 12.5
    odd = read(reply("some_key", "on"))
    assert odd.status is Status.VALUE
    assert odd.value == "on"
    assert odd.number is None


def test_an_unknown_key_is_rejected_not_read() -> None:
    result = read(reply("no_such_key", b"", result=0))
    assert result.status is Status.KEY_REJECTED
    assert result.key == "no_such_key"
    assert result.value is None
    assert not result.answers("no_such_key")


def test_zero_filled_failures_are_not_values() -> None:
    # Result 1 with an all-zero value: a read failure or fallback (noop).
    zero = read(reply(KEY, b""))
    assert zero.status is Status.ZERO_VALUE
    assert not zero.answers(KEY)
    # Result 0 and 64 zero bytes after the revision: unsupported request revision.
    unsupported = synth.wrap(bytes([36, 9, 121, 4, 0, 1]) + bytes(64))
    result = read(unsupported)
    assert result.status is Status.UNSUPPORTED_REVISION
    assert result.key is None


@pytest.mark.parametrize(
    ("frame", "problem"),
    [
        (synth.wrap(bytes([36, 9, 121, 4, 1, 1]) + field(KEY)), "body is"),
        (reply(b"x" * 32, "1"), "no NUL terminator"),
        (reply(KEY.encode() + b"\x00junk", "1"), "bytes after the NUL"),
        (reply(KEY, b"\xff\x00"), "not ASCII"),
        (reply(b"\x01\x02", "1"), "not printable"),
        (reply(KEY, "1", result=0), "result 0 with a non-zero value"),
        (reply(KEY, "1", result=3), "result 3"),
    ],
)
def test_malformed_replies_say_why(frame: bytes, problem: str) -> None:
    result = read(frame)
    assert result.status is Status.MALFORMED
    assert result.problem is not None
    assert problem in result.problem
    assert result.value is None


def test_pending_and_feature_flag_replies() -> None:
    pending = read(synth.wrap(bytes([36, 9, 121, 4, 2])))
    assert pending.status is Status.PENDING
    flag = read(reply("enable_r22_v4_packets", "1", command=GET_FF_VALUE))
    assert flag.namespace == "feature_flag"
    assert flag.answers("enable_r22_v4_packets")


def test_other_commands_are_not_config_reads() -> None:
    response = parse_response(synth.data_range(write=10, trim=5))
    assert response is not None
    assert parse(response) is None


def test_reads_in_a_capture(tmp_path: Path) -> None:
    lines = [reply(KEY, "300"), synth.data_range(write=10, trim=5), reply("x", b"", result=0)]
    path = tmp_path / NOTIFICATIONS_FILE
    path.write_text(
        "".join(
            json.dumps({"t": float(i), "dir": "rx", "char": REPLIES, "hex": f.hex()}) + "\n"
            for i, f in enumerate(lines)
        )
    )
    assert [r.status for r in read_config_replies(path)] == [Status.VALUE, Status.KEY_REJECTED]


@pytest.mark.parametrize("command", [115, 116, 117, 118, 119, 120, GET_DEVICE_CONFIG_VALUE, 128])
def test_config_commands_stay_off_the_allowlist(command: int) -> None:
    with pytest.raises(CommandNotAllowedError):
        build_allowed(command, 1)


def test_the_parser_cannot_build_a_request() -> None:
    assert not [name for name in dir(config_read) if "build" in name.lower()]


def test_only_the_approved_key_can_be_read() -> None:
    assert CONFIG_READ_KEYS == ("hello_lock_timeout_100ms",)
    assert 121 not in {int(command) for command in ALLOWED}
    for key in ("enable_rfid", "hello_lock_timeout_100ms\x00", "", "x" * 40):
        with pytest.raises(CommandNotAllowedError):
            build_config_read(key, 1)


def test_the_approved_read_is_exactly_the_documented_request() -> None:
    frame = build_config_read(KEY, 7)
    check_frame(frame)
    body = frame[8:-4]
    assert body[:4] == bytes([35, 7, 121, 1])  # command packet, sequence, 121, revision 1
    assert body[4:36] == KEY.encode() + bytes(32 - len(KEY))
    assert not any(body[36:])  # only framing padding after the key
    # A reply to it parses with the same key echoed.
    assert read(reply(KEY, "300")).answers(KEY)


def test_an_unsupported_reply_says_so() -> None:
    result = read(synth.wrap(bytes([36, 9, 121, 4, 3])))
    assert result.status is Status.MALFORMED
    assert result.problem is not None
    assert "UNSUPPORTED" in result.problem
