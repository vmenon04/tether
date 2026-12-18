"""Capture files: what is written, and the summary of it."""

from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from tests.frames import metadata_frame, record_frame
from tether.band.commands import build_allowed
from tether.capture.files import CaptureWriter
from tether.capture.summary import render, summarize
from tether.protocol.gatt import (
    DATA_CHARACTERISTIC,
    HEART_RATE_MEASUREMENT,
    parse_heart_rate_measurement,
)
from tether.protocol.packets import Command


def test_standard_heart_rate_measurement_with_rr_intervals() -> None:
    measurement = parse_heart_rate_measurement(bytes([0x10, 58]) + struct.pack("<HH", 1034, 1021))
    assert measurement is not None
    assert measurement.heart_rate == 58
    assert measurement.rr_raw == (1034, 1021)
    wide = parse_heart_rate_measurement(bytes([0x01]) + struct.pack("<H", 301))
    assert wide is not None
    assert wide.heart_rate == 301
    assert parse_heart_rate_measurement(b"\x00") is None


def test_capture_round_trip_and_summary(tmp_path: Path) -> None:
    writer = CaptureWriter(tmp_path / "run")
    writer.write("tx", "fd4b0002", build_allowed(Command.SEND_HISTORICAL_DATA, 2))
    frames = [record_frame(18, i, 1_790_000_000 + i) for i in range(61)]
    frames += [record_frame(21, 100, 1_790_000_030, payload=1220), metadata_frame(2)]
    stream = b"".join(frames)
    for start in range(0, len(stream), 180):  # split as notifications would be
        writer.write("rx", DATA_CHARACTERISTIC, stream[start : start + 180])
    writer.write("rx", HEART_RATE_MEASUREMENT, bytes([0x10, 61]) + struct.pack("<H", 980))
    writer.write("rx", DATA_CHARACTERISTIC, b"\x01\x02\x03")  # noise
    writer.close()

    lines = [json.loads(line) for line in writer.path.read_text().splitlines()]
    assert {line["dir"] for line in lines} == {"rx", "tx"}
    assert (
        bytes.fromhex("".join(x["hex"] for x in lines if x["char"] == DATA_CHARACTERISTIC))[
            : len(stream)
        ]
        == stream
    )  # the raw bytes survive exactly

    summary = summarize(writer.path)
    assert summary.sent == 1
    assert summary.frames == 63
    assert summary.by_packet_type == {47: 62, 49: 1}
    assert summary.metadata == {2: 1}
    assert summary.discarded_bytes == 3
    biometric = summary.records[(47, 18)]
    assert biometric.count == 61
    assert biometric.span_seconds == 60
    assert biometric.records_per_second == pytest.approx(1.0)
    assert summary.records[(47, 21)].records_per_second is None  # one record says nothing
    assert (summary.heart_rate_min, summary.heart_rate_max, summary.rr_intervals) == (61, 61, 1)

    text = render(summary)
    assert "type 47 layout 18: 61 records" in text
    assert "1.00 records/s" in text
    assert "metadata HISTORY_END: 1" in text
    assert "bytes that fit no valid frame: 3" in text
