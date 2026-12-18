"""Raw Memfault notifications and their grouping. Synthetic bytes only; no real data."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tether.capture.files import CaptureWriter
from tether.capture.records import read_memfault, read_memfault_file
from tether.protocol.gatt import MEMFAULT_CHARACTERISTIC
from tether.protocol.memfault import (
    Notification,
    candidate_unix,
    crc16_ccitt,
    decode,
    describe,
    group,
    reboot_reason,
    summarize,
)

DATA = "fd4b0005-cce1-4033-93ce-002d5875f58a"


def note(n: int, data: bytes) -> Notification:
    return Notification(n, 1000.0 + n, data)


def test_writer_keeps_each_memfault_notification_with_its_length(tmp_path: Path) -> None:
    writer = CaptureWriter(tmp_path)
    writer.write("rx", MEMFAULT_CHARACTERISTIC, b"\x08abc")
    writer.write("rx", DATA, b"\xaa\x01")  # not Memfault: not copied
    writer.write("tx", MEMFAULT_CHARACTERISTIC, b"\x00")  # sent, not received: not copied
    writer.write("rx", MEMFAULT_CHARACTERISTIC, b"\x80de")
    writer.close()

    rows = [json.loads(line) for line in writer.memfault_path.read_text().splitlines()]
    assert [(r["n"], r["length"], r["hex"], r["char"]) for r in rows] == [
        (1, 4, "08616263", MEMFAULT_CHARACTERISTIC),
        (2, 3, "806465", MEMFAULT_CHARACTERISTIC),
    ]
    assert all(isinstance(r["t"], float) for r in rows)
    # The same notifications, with the same boundaries, from either file.
    from_file = read_memfault_file(writer.memfault_path)
    from_capture = read_memfault(writer.path)
    assert [(n.n, n.data) for n in from_file] == [(n.n, n.data) for n in from_capture]


def test_no_memfault_file_without_memfault_notifications(tmp_path: Path) -> None:
    writer = CaptureWriter(tmp_path)
    writer.write("rx", DATA, b"\xaa\x01")
    writer.close()
    assert not writer.memfault_path.exists()


def test_a_stored_length_that_does_not_match_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "memfault.jsonl"
    path.write_text(json.dumps({"n": 1, "t": 1.0, "char": "x", "length": 5, "hex": "0801"}) + "\n")
    with pytest.raises(ValueError, match="length 5 != 2"):
        read_memfault_file(path)


def test_grouping_follows_the_observed_continuation_bit() -> None:
    """The shape seen on 2026-12-14: 08, then 48+80, then 48+80."""
    notes = [
        note(1, b"\x08" + bytes(4)),
        note(2, b"\x48" + bytes(6)),
        note(3, b"\x80" + bytes(2)),
        note(4, b"\x48" + bytes(6)),
        note(5, b"\x80" + bytes(1)),
    ]
    messages = group(notes)
    assert [[n.n for n in m.notifications] for m in messages] == [[1], [2, 3], [4, 5]]
    assert not any(m.orphan for m in messages)
    assert sum(len(m.data) for m in messages) == sum(n.length for n in notes)  # nothing lost
    summary = summarize(notes)
    assert summary["notifications"] == 5
    assert summary["bytes"] == 5 + 7 + 3 + 7 + 2
    assert [m["first_bytes"] for m in summary["messages"]] == [["08"], ["48", "80"], ["48", "80"]]


def test_a_leading_continuation_is_kept_and_flagged() -> None:
    messages = group([note(1, b"\x80\x01"), note(2, b"\x08\x02"), note(3, b"\x80\x03")])
    assert [[n.n for n in m.notifications] for m in messages] == [[1], [2, 3]]
    assert messages[0].orphan
    assert not messages[1].orphan


def test_hints_are_strings_and_plausible_times_only() -> None:
    when = 1_797_266_447
    data = b"\x08hsoftware\x00\x1a" + when.to_bytes(4, "big") + b"\x1a\x00\x00\x00\x05"
    assert candidate_unix(data) == [when]
    message = summarize([note(1, data)])["messages"][0]
    assert message["strings"] == ["hsoftware"]
    assert message["candidate_unix"] == [when]
    assert message["hex"] == data.hex()


# --- decoding: synthetic chunks built the way the Memfault SDK builds them -------------------

FAKE_KEY = b"k" * 32 + b"\x00"  # never a real project key


def cbor(value: object) -> bytes:
    def head(major: int, n: int) -> bytes:
        if n < 24:
            return bytes([major << 5 | n])
        for info, size in ((24, 1), (25, 2), (26, 4)):
            if n < 1 << (8 * size):
                return bytes([major << 5 | info]) + n.to_bytes(size, "big")
        raise ValueError(n)

    if value is None:
        return b"\xf6"
    if isinstance(value, bool):
        return b"\xf5" if value else b"\xf4"
    if isinstance(value, int):
        return head(0, value) if value >= 0 else head(1, -1 - value)
    if isinstance(value, str):
        return head(3, len(value)) + value.encode()
    if isinstance(value, list):
        return head(4, len(value)) + b"".join(cbor(v) for v in value)
    if isinstance(value, dict):
        return head(5, len(value)) + b"".join(cbor(k) + cbor(v) for k, v in value.items())
    raise TypeError(value)


def varint(n: int) -> bytes:
    out = bytearray()
    while True:
        out.append(n & 0x7F | (0x80 if n > 0x7F else 0))
        n >>= 7
        if not n:
            return bytes(out)


def event_message(event: dict[int, object]) -> bytes:
    return bytes([0x40 | 2]) + FAKE_KEY + cbor(event)


def chunks(message: bytes, size: int = 244) -> list[bytes]:
    """The SDK's chunk transport: CRC-16/CCITT little-endian after the last chunk's data."""
    crc = crc16_ccitt(message).to_bytes(2, "little")
    if 1 + len(message) + 2 <= size:
        return [b"\x08" + message + crc]
    first_header = b"\x48" + varint(len(message))
    out = [first_header + message[: size - len(first_header)]]
    offset = size - len(first_header)
    while offset < len(message):
        header_len = 1 + len(varint(offset))
        take = min(size - header_len, len(message) - offset)
        last = offset + take == len(message) and size - header_len - take >= 2
        header = bytes([0x80 if last else 0xC0]) + varint(offset)
        out.append(header + message[offset : offset + take] + (crc if last else b""))
        offset += take
    if not out[-1].endswith(crc):
        out.append(bytes([0x80]) + varint(len(message)) + crc)
    return out


REBOOT = {
    2: 2,
    3: 1,
    10: "maverick",
    9: "50.44.1.0",
    6: "WG50_r45",
    1: 1_797_266_447,
    4: {1: 0x1001, 2: 0x5A0D8, 3: 0xE7DFF, 4: 1, 5: 0},
}
HEARTBEAT = {
    2: 1,
    3: 1,
    10: "maverick",
    9: "50.44.1.0",
    6: "WG50_r45",
    1: 1_797_270_051,
    4: {2: 2, 1: [3_603_750, 0, None, -1, *range(100), None, "12.0.6"]},
}


def notes(parts: list[bytes]) -> list[Notification]:
    return [note(i, part) for i, part in enumerate(parts, 1)]


def test_a_single_chunk_reboot_event_decodes_with_its_reason() -> None:
    [entry] = decode(notes(chunks(event_message(REBOOT))))
    assert entry["message_type"] == "event"
    assert entry["project_key_present"] is True
    event = entry["event"]
    assert event["type"] == "trace"
    assert event["captured_unix"] == 1_797_266_447
    assert (event["software_type"], event["software_version"]) == ("maverick", "50.44.1.0")
    assert event["info"]["reason"] == 0x1001
    assert event["info"]["reason_name"].startswith("custom expected #1")
    assert event["info"]["coredump_saved"] == 0


def test_a_heartbeat_split_across_chunks_is_reassembled() -> None:
    parts = chunks(event_message(HEARTBEAT))
    assert len(parts) > 1
    assert parts[1][0] & 0x80
    [entry] = decode(notes(parts))
    info = entry["event"]["info"]
    assert entry["event"]["type"] == "heartbeat"
    assert info["metrics_count"] == 106
    assert info["metrics_unset"] == 2
    assert info["metrics"][-1] == "12.0.6"
    assert info["session"] == 2


def test_several_messages_in_a_row_each_decode() -> None:
    parts = chunks(event_message(REBOOT)) + chunks(event_message(HEARTBEAT))
    assert [e["event"]["type"] for e in decode(notes(parts))] == ["trace", "heartbeat"]


def test_a_corrupted_byte_fails_the_crc_and_is_reported_not_guessed() -> None:
    [part] = chunks(event_message(REBOOT))
    broken = part[:50] + bytes([part[50] ^ 0x01]) + part[51:]
    [entry] = decode(notes([broken]))
    assert "CRC" in entry["error"]
    assert "event" not in entry


def test_a_missing_continuation_is_reported() -> None:
    parts = chunks(event_message(HEARTBEAT))
    [entry] = decode(notes(parts[:1]))
    assert "error" in entry


def test_the_project_key_never_appears_in_decoded_output() -> None:
    parts = chunks(event_message(REBOOT))
    summary = summarize(notes(parts))
    assert "kkkkkkkk" not in json.dumps(summary["decoded"])
    assert "kkkkkkkk" not in describe(summary["decoded"][0])


def test_the_report_line_names_the_event() -> None:
    [entry] = decode(notes(chunks(event_message(REBOOT))))
    line = describe(entry)
    assert "trace at 2026-12-14 16:40:47 UTC" in line
    assert "reboot reason 0x1001 custom expected #1" in line


@pytest.mark.parametrize(
    ("code", "name"),
    [(0x0007, "PowerOnReset"), (0x8003, "BrownOutReset"), (0xA002, "custom unexpected #2")],
)
def test_reboot_reasons_follow_the_sdk(code: int, name: str) -> None:
    assert reboot_reason(code).startswith(name)


def test_crc_matches_the_sdk_check_value() -> None:
    assert crc16_ccitt(b"123456789") == 0x31C3  # CRC-16/XMODEM: poly 0x1021, init 0
