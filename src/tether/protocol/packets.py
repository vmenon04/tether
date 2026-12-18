"""What the band's packets mean: packet, metadata, result and command numbers, and how to
read its replies. Nothing here builds a frame or decides what may be sent; that is
`tether.band.commands`.

Numbers and layouts: LeonardSEO/wearable5.0 (`protocol/whoop5_protocol.json`,
`re/probe_read_pointer.py`) and ryanbr/noop. What has been checked on the
owner's band is in the `whoop-ble` skill.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from enum import IntEnum

PACKET_COMMAND = 35
PACKET_COMMAND_RESPONSE = 36
PACKET_REALTIME_DATA = 40
PACKET_REALTIME_RAW_DATA = 43
PACKET_HISTORICAL_DATA = 47
PACKET_EVENT = 48
PACKET_METADATA = 49
PACKET_CONSOLE_LOGS = 50

PACKET_NAMES = {
    35: "COMMAND",
    36: "COMMAND_RESPONSE",
    40: "REALTIME_DATA",
    43: "REALTIME_RAW_DATA",
    47: "HISTORICAL_DATA",
    48: "EVENT",
    49: "METADATA",
    50: "CONSOLE_LOGS",
    51: "REALTIME_IMU_DATA_STREAM",
    52: "HISTORICAL_IMU_DATA_STREAM",
}

META_HISTORY_START = 1
META_HISTORY_END = 2
META_HISTORY_COMPLETE = 3
META_NAMES = {1: "HISTORY_START", 2: "HISTORY_END", 3: "HISTORY_COMPLETE"}

RESULT_NAMES = {0: "FAILURE", 1: "SUCCESS", 2: "PENDING", 3: "UNSUPPORTED"}
RESULT_SUCCESS = 1
RESULT_PENDING = 2


class Command(IntEnum):
    GET_CLOCK = 11
    ABORT_HISTORICAL_TRANSMITS = 20
    SEND_HISTORICAL_DATA = 22
    GET_BATTERY_LEVEL = 26
    GET_DATA_RANGE = 34
    GET_HELLO = 145


# Commands outside the plain set above that a capture can hold, so its readers need them.
HISTORICAL_DATA_RESULT = 23
GET_DEVICE_CONFIG_VALUE = 121

# --- replies ------------------------------------------------------------------------------

_RESPONSE_BODY = 13  # frame offset of a command response's body


@dataclass(frozen=True)
class CommandResponse:
    command: int
    origin_sequence: int
    result: int
    body: bytes

    @property
    def result_name(self) -> str:
        return RESULT_NAMES.get(self.result, f"result {self.result}")


def parse_response(frame: bytes) -> CommandResponse | None:
    """`frame` as a command response, or None if it is another packet type."""
    if len(frame) < _RESPONSE_BODY + 4 or frame[8] != PACKET_COMMAND_RESPONSE:
        return None
    return CommandResponse(frame[10], frame[11], frame[12], frame[_RESPONSE_BODY:-4])


@dataclass(frozen=True)
class DataRange:
    """Where the band's history ring stands. Pages are 4 KB of flash."""

    read_page: int
    write_page: int
    trim_page: int
    write_wrap: int
    total_pages: int
    trim_clock: int
    newest_clock: int

    @property
    def pages_behind(self) -> int | None:
        """Pages written but not yet acknowledged by any client."""
        if not self.total_pages:
            return None
        return (self.write_page - self.trim_page) % self.total_pages


def parse_data_range(body: bytes) -> DataRange | None:
    """The final (SUCCESS) GET_DATA_RANGE body. None if it is the short PENDING reply."""
    if len(body) < 65:
        return None
    read_page, write_page, trim_page, write_wrap, total_pages = struct.unpack_from("<5I", body, 5)
    (trim_clock,) = struct.unpack_from("<I", body, 41)
    (newest_clock,) = struct.unpack_from("<I", body, 57)
    return DataRange(
        read_page, write_page, trim_page, write_wrap, total_pages, trim_clock, newest_clock
    )


@dataclass(frozen=True)
class Hello:
    battery_percent: float
    unix_s: int
    firmware: str | None


def parse_hello(body: bytes) -> Hello | None:
    if len(body) < 10:
        return None
    (battery_tenths,) = struct.unpack_from("<I", body, 1)
    (unix_s,) = struct.unpack_from("<I", body, 6)
    firmware = None
    if len(body) >= 98:
        major, minor, patch = body[91], body[92], body[93]
        (build,) = struct.unpack_from("<I", body, 94)
        firmware = f"{major}.{minor}.{patch}.{build}"
    return Hello(battery_tenths / 10.0, unix_s, firmware)


@dataclass(frozen=True)
class RecordHeader:
    """The header shared by historical (47) and realtime raw (43) data records."""

    packet_type: int
    layout: int
    record_index: int
    unix_s: int


def parse_record_header(frame: bytes) -> RecordHeader | None:
    if len(frame) < 25 or frame[8] not in (PACKET_HISTORICAL_DATA, PACKET_REALTIME_RAW_DATA):
        return None
    record_index, unix_s = struct.unpack_from("<II", frame, 11)
    return RecordHeader(frame[8], frame[9], record_index, unix_s)


def metadata_type(frame: bytes) -> int | None:
    """HISTORY_START / END / COMPLETE for a metadata frame, None for anything else."""
    if len(frame) < 15 or frame[8] != PACKET_METADATA:
        return None
    return frame[10]
