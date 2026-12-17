"""Synthetic band frames shared by tests, built by the code under test."""

from __future__ import annotations

import struct

from tether.protocol.framing import build_frame


def record_frame(layout: int, index: int, unix_s: int, payload: int = 100) -> bytes:
    """A synthetic historical data record with the documented header and a filler payload."""
    body = bytes([47, layout, 0]) + struct.pack("<IIH", index, unix_s, 0) + bytes(payload)
    return build_frame(body, destination=1, source=0)


def metadata_frame(meta_type: int, token: bytes = bytes(8)) -> bytes:
    body = bytes([49, 0, meta_type]) + struct.pack("<IH", 1_790_000_000, 0) + bytes(4) + token
    return build_frame(body, destination=1, source=0)


def response_frame(command: int, result: int, body: bytes, origin_sequence: int = 1) -> bytes:
    return build_frame(
        bytes([36, 9, command, origin_sequence, result]) + body, destination=1, source=0
    )
