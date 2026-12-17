"""Reading the band's replies and frame headers."""

from __future__ import annotations

import struct

import pytest

from tests.frames import metadata_frame, record_frame, response_frame
from tether.protocol.packets import (
    metadata_type,
    parse_data_range,
    parse_hello,
    parse_record_header,
    parse_response,
)


def test_data_range_reply_is_parsed_and_the_pending_reply_is_not() -> None:
    body = bytearray(65)
    body[0] = 1
    struct.pack_into("<5I", body, 5, 2654, 3064, 2654 - 10, 7, 131072)
    struct.pack_into("<I", body, 41, 1_790_000_000)
    struct.pack_into("<I", body, 57, 1_790_005_000)
    response = parse_response(response_frame(34, 1, bytes(body)))
    assert response is not None
    assert (response.command, response.result_name) == (34, "SUCCESS")
    data_range = parse_data_range(response.body)
    assert data_range is not None
    assert (data_range.write_page, data_range.trim_page) == (3064, 2644)
    assert data_range.total_pages == 131072
    assert data_range.pages_behind == 420
    assert data_range.newest_clock == 1_790_005_000

    pending = parse_response(response_frame(34, 2, b""))
    assert pending is not None
    assert pending.result_name == "PENDING"
    assert parse_data_range(pending.body) is None


def test_pages_behind_wraps_around_the_ring() -> None:
    body = bytearray(65)
    struct.pack_into("<5I", body, 5, 0, 5, 131070, 8, 131072)
    data_range = parse_data_range(bytes(body))
    assert data_range is not None
    assert data_range.pages_behind == 7


def test_hello_reply_gives_battery_clock_and_firmware() -> None:
    body = bytearray(110)
    struct.pack_into("<I", body, 1, 873)
    struct.pack_into("<I", body, 6, 1_790_000_000)
    body[91:94] = bytes([50, 43, 2])
    hello = parse_hello(bytes(body))
    assert hello is not None
    assert hello.battery_percent == pytest.approx(87.3)
    assert hello.unix_s == 1_790_000_000
    assert hello.firmware == "50.43.2.0"
    short = parse_hello(bytes(body[:20]))
    assert short is not None
    assert short.firmware is None


def test_record_and_metadata_headers() -> None:
    header = parse_record_header(record_frame(18, 42, 1_790_000_123))
    assert header is not None
    assert (header.packet_type, header.layout, header.record_index, header.unix_s) == (
        47,
        18,
        42,
        1_790_000_123,
    )
    assert parse_record_header(metadata_frame(2)) is None
    assert metadata_type(metadata_frame(2)) == 2
    assert metadata_type(record_frame(18, 1, 1_790_000_000)) is None
    assert parse_response(record_frame(18, 1, 1_790_000_000)) is None
