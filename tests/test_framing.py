"""Framing: checksums, building, validation and reassembly. No device, no real frames."""

from __future__ import annotations

import pytest

from tests.frames import record_frame
from tether.band.commands import build_allowed
from tether.protocol.framing import FrameError, Reassembler, build_frame, check_frame, crc16_modbus
from tether.protocol.packets import Command

# Published by LeonardSEO/wearable5.0 and ryanbr/noop as the fixed first write of a session.
CLIENT_HELLO = bytes.fromhex("aa0108000001e67123019101363e5c8d")


def test_crc16_modbus_matches_the_standard_check_value() -> None:
    assert crc16_modbus(b"123456789") == 0x4B37


def test_builder_reproduces_the_published_client_hello_byte_for_byte() -> None:
    assert build_allowed(Command.GET_HELLO, sequence=1) == CLIENT_HELLO
    check_frame(CLIENT_HELLO)


def test_built_frames_validate_and_pad_to_four_bytes() -> None:
    for size in range(1, 12):
        frame = build_frame(bytes(range(size)))
        check_frame(frame)
        assert len(frame) % 4 == 0
        assert frame[8 : 8 + size] == bytes(range(size))


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        (lambda f: f[:10], "too short"),
        (lambda f: b"\xab" + f[1:], "does not start"),
        (lambda f: f + bytes(4), "declared length"),
        (lambda f: f[:4] + bytes([f[4] ^ 1]) + f[5:], "header checksum"),
        (lambda f: f[:9] + bytes([f[9] ^ 1]) + f[10:], "body checksum"),
    ],
)
def test_damaged_frames_are_rejected(damage: object, message: str) -> None:
    frame = record_frame(18, 1, 1_790_000_000)
    with pytest.raises(FrameError, match=message):
        check_frame(damage(frame))  # type: ignore[operator]


def test_reassembler_joins_fragments_of_any_size() -> None:
    frames = [record_frame(18, i, 1_790_000_000 + i, payload=97 + i) for i in range(6)]
    stream = b"".join(frames)
    for size in (1, 3, 20, 185, len(stream)):
        reassembler = Reassembler()
        out: list[bytes] = []
        for start in range(0, len(stream), size):
            out += reassembler.feed(stream[start : start + size])
        assert out == frames
        assert reassembler.discarded == 0
        assert reassembler.pending == 0


def test_reassembler_skips_garbage_and_counts_it() -> None:
    good = record_frame(18, 1, 1_790_000_000)
    damaged = bytearray(record_frame(18, 2, 1_790_000_001))
    damaged[30] ^= 0xFF
    reassembler = Reassembler()
    out = reassembler.feed(b"\x00\x11\xaa" + good + bytes(damaged) + good)
    assert out == [good, good]
    assert reassembler.discarded == 3 + len(damaged)


def test_reassembler_keeps_a_marker_split_across_notifications() -> None:
    good = record_frame(18, 1, 1_790_000_000)
    reassembler = Reassembler()
    assert reassembler.feed(good[:1]) == []
    assert reassembler.feed(good[1:]) == [good]
