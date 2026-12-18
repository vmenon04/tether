"""The Bluetooth characteristics this project uses on a WHOOP 5.0 band, and the one
standard value it parses: the Heart Rate Measurement."""

from __future__ import annotations

import struct
from dataclasses import dataclass

SERVICE = "fd4b0001-cce1-4033-93ce-002d5875f58a"
COMMAND_CHARACTERISTIC = "fd4b0002-cce1-4033-93ce-002d5875f58a"
RESPONSE_CHARACTERISTIC = "fd4b0003-cce1-4033-93ce-002d5875f58a"
# Live events. The same events also arrive inside history, on the data channel.
EVENTS_CHARACTERISTIC = "fd4b0004-cce1-4033-93ce-002d5875f58a"
# History: records, events, console logs and the HISTORY_* states.
DATA_CHARACTERISTIC = "fd4b0005-cce1-4033-93ce-002d5875f58a"
# Memfault diagnostics: not WHOOP framing. Recorded raw.
MEMFAULT_CHARACTERISTIC = "fd4b0007-cce1-4033-93ce-002d5875f58a"

# The channels a session subscribes to, in this order.
NOTIFY_CHARACTERISTICS = (RESPONSE_CHARACTERISTIC, EVENTS_CHARACTERISTIC, DATA_CHARACTERISTIC)

HEART_RATE_MEASUREMENT = "00002a37-0000-1000-8000-00805f9b34fb"

# Device Information Service strings worth knowing.
DEVICE_INFORMATION = {
    "manufacturer": "00002a29-0000-1000-8000-00805f9b34fb",
    "model": "00002a24-0000-1000-8000-00805f9b34fb",
    "serial": "00002a25-0000-1000-8000-00805f9b34fb",
    "hardware": "00002a27-0000-1000-8000-00805f9b34fb",
    "firmware": "00002a26-0000-1000-8000-00805f9b34fb",
    "software": "00002a28-0000-1000-8000-00805f9b34fb",
}


@dataclass(frozen=True)
class HeartRateMeasurement:
    heart_rate: int
    rr_raw: tuple[int, ...]  # as sent; reported to be milliseconds on this band, not 1/1024 s


def parse_heart_rate_measurement(data: bytes) -> HeartRateMeasurement | None:
    """The standard Bluetooth Heart Rate Measurement (0x2A37) layout."""
    if len(data) < 2:
        return None
    flags, offset = data[0], 1
    if flags & 0x01:
        if len(data) < 3:
            return None
        (heart_rate,) = struct.unpack_from("<H", data, offset)
        offset += 2
    else:
        heart_rate = data[offset]
        offset += 1
    if flags & 0x08:  # energy expended
        offset += 2
    intervals: list[int] = []
    if flags & 0x10:
        while offset + 2 <= len(data):
            intervals.append(struct.unpack_from("<H", data, offset)[0])
            offset += 2
    return HeartRateMeasurement(heart_rate, tuple(intervals))
