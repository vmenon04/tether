"""Memfault notifications (fd4b0007): kept raw, grouped into messages, then decoded.

Every notification's bytes and boundary are kept as received. Grouping uses the first
byte of each notification: bit 7 set continues the message before it, anything else
begins one. A continuation with nothing before it is kept as its own message and
flagged, never dropped or merged.

Decoding follows the Memfault firmware SDK (github.com/memfault/memfault-firmware-sdk),
checked against the five notifications seen on this band (2026-12-14, firmware
50.44.1.0); all three of their messages pass the SDK's CRC:

- Chunk transport (`util/src/memfault_chunk_transport.c`): header byte bit 7 =
  continuation, bit 6 = more data, bits 3-5 = 0b001 on the first chunk. A first chunk
  with more to come carries varint(total length); a continuation carries
  varint(offset). The message ends with CRC-16/CCITT (poly 0x1021, init 0),
  little-endian, after the last chunk's data.
- Message header (`core/src/memfault_data_packetizer.c`): bits 0-5 message type
  (2 = event), bit 6 = a 32-character project key and NUL follow, bit 7 = RLE.
- Event body: one CBOR map with the keys in `core/serializer_key_ids.h`.

The project key is WHOOP's Memfault credential. It is skipped, and only its presence
is reported: nothing here returns or logs it. Heartbeat metrics are an array whose
order is set by WHOOP's firmware; without its definitions they are kept as numbers,
not named.
"""

from __future__ import annotations

import json
import re
import struct
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tether.ble.capture import read_capture
from tether.protocol.gatt import MEMFAULT_CHARACTERISTIC

# --- the Memfault SDK's constants -------------------------------------------------------------

MORE_DATA_BIT = 0x40
INIT_CONFIG = 0x08  # bits 3-5 = 0b001 on a first chunk: CRC at the end of the last chunk
MESSAGE_TYPES = {1: "coredump", 2: "event", 3: "log", 4: "cdr"}
PROJECT_KEY_BIT = 0x40
RLE_BIT = 0x80
PROJECT_KEY_LENGTH = 33  # 32 characters and a NUL
EVENT_KEYS = {
    1: "captured_unix",
    2: "type",
    3: "cbor_schema_version",
    4: "info",
    5: "user_info",
    6: "hardware_version",
    7: "device_serial",
    8: "release_version",
    9: "software_version",
    10: "software_type",
    11: "build_id",
}
EVENT_TYPES = {
    1: "heartbeat",
    2: "trace",
    3: "log_error",
    4: "logs",
    5: "cdr",
    6: "logs_timestamped",
}
HEARTBEAT_KEYS = {1: "metrics", 2: "session"}
TRACE_KEYS = {
    1: "reason",
    2: "program_counter",
    3: "link_register",
    4: "mcu_reason_register",
    5: "coredump_saved",
    6: "user_reason",
    7: "status_code",
    8: "log",
    9: "compact_log",
}
REBOOT_REASONS = {
    0x0000: "Unknown",
    0x0001: "UserShutdown",
    0x0002: "UserReset",
    0x0003: "FirmwareUpdate",
    0x0004: "LowPower",
    0x0005: "DebuggerHalted",
    0x0006: "ButtonReset",
    0x0007: "PowerOnReset",
    0x0008: "SoftwareReset",
    0x0009: "DeepSleep",
    0x000A: "PinReset",
    0x000B: "SelfTest",
    0x8000: "UnknownError",
    0x8001: "Assert",
    0x8002: "WatchdogDeprecated",
    0x8003: "BrownOutReset",
    0x8004: "Nmi",
    0x8005: "HardwareWatchdog",
    0x8006: "SoftwareWatchdog",
    0x8007: "ClockFailure",
    0x8008: "KernelPanic",
    0x8009: "FirmwareUpdateError",
    0x800A: "OutOfMemory",
    0x800B: "StackOverflow",
    0x800C: "TaskWatchdog",
    0x9100: "BusFault",
    0x9200: "MemFault",
    0x9300: "UsageFault",
    0x9400: "HardFault",
    0x9401: "Lockup",
    0x9402: "SecurityViolation",
    0x9403: "ParityError",
    0x9404: "Temperature",
    0x9405: "Hardware",
}
# Custom reasons are the base plus their order in the firmware's own list (the base itself
# is not a reason), so a name needs WHOOP's definitions; only the range is known.
CUSTOM_EXPECTED = (0x1000, 0x1100)
CUSTOM_UNEXPECTED = (0xA000, 0xA100)

CONTINUATION_BIT = 0x80
BOUNDARY_RULE = (
    "Memfault chunk transport: first byte with bit 7 set continues the previous "
    "notification; any other first byte starts a message"
)
_PRINTABLE = re.compile(rb"[ -~]{5,}")
_PLAUSIBLE_UNIX = (1_600_000_000, 2_200_000_000)


@dataclass(frozen=True)
class Notification:
    n: int  # 1-based, in arrival order
    t: float
    data: bytes

    @property
    def length(self) -> int:
        return len(self.data)

    @property
    def continues(self) -> bool:
        return bool(self.data) and bool(self.data[0] & CONTINUATION_BIT)


@dataclass
class Message:
    notifications: list[Notification] = field(default_factory=list)
    orphan: bool = False  # began with a continuation: its start was not captured

    @property
    def data(self) -> bytes:
        return b"".join(n.data for n in self.notifications)

    def to_json(self) -> dict[str, Any]:
        data = self.data
        return {
            "notifications": [n.n for n in self.notifications],
            "lengths": [n.length for n in self.notifications],
            "first_bytes": [f"{n.data[0]:02x}" if n.data else "" for n in self.notifications],
            "bytes": len(data),
            "orphan_continuation": self.orphan,
            "strings": [m.decode("ascii") for m in _PRINTABLE.findall(data)],
            "candidate_unix": candidate_unix(data),
            "hex": data.hex(),
        }


def candidate_unix(data: bytes) -> list[int]:
    """u32 big-endian values after 0x1A that look like Unix seconds. Hints only."""
    found = []
    for at in range(len(data) - 4):
        if data[at] == 0x1A:
            value = int.from_bytes(data[at + 1 : at + 5], "big")
            if _PLAUSIBLE_UNIX[0] <= value <= _PLAUSIBLE_UNIX[1]:
                found.append(value)
    return found


def read_notifications(path: Path) -> list[Notification]:
    """Every Memfault notification in a capture file (`notifications.jsonl`), raw."""
    found: list[Notification] = []
    for line in read_capture(path):
        if line["dir"] == "rx" and str(line["char"]).lower() == MEMFAULT_CHARACTERISTIC:
            found.append(Notification(len(found) + 1, float(line["t"]), bytes.fromhex(line["hex"])))
    return found


def read_memfault_file(path: Path) -> list[Notification]:
    """The same from `memfault.jsonl`, checking each stored length against its bytes."""
    found = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            data = bytes.fromhex(row["hex"])
            if row["length"] != len(data):
                raise ValueError(f"notification {row['n']}: length {row['length']} != {len(data)}")
            found.append(Notification(int(row["n"]), float(row["t"]), data))
    return found


def group(notifications: list[Notification]) -> list[Message]:
    """Group notifications into messages by BOUNDARY_RULE. Every byte is kept."""
    messages: list[Message] = []
    for notification in notifications:
        if notification.continues and messages:
            messages[-1].notifications.append(notification)
        else:
            messages.append(Message([notification], orphan=notification.continues))
    return messages


def summarize(notifications: list[Notification]) -> dict[str, Any]:
    messages = group(notifications)
    return {
        "notifications": len(notifications),
        "bytes": sum(n.length for n in notifications),
        "boundary_rule": BOUNDARY_RULE,
        "messages": [message.to_json() for message in messages],
        "decoded": decode(notifications),
    }


# --- decoding ---------------------------------------------------------------------------------


class DecodeError(ValueError):
    pass


def crc16_ccitt(data: bytes) -> int:
    """CRC-16/CCITT as the Memfault SDK computes it: polynomial 0x1021, initial value 0."""
    crc = 0
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def _varint(data: bytes, at: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        if at >= len(data) or shift > 28:
            raise DecodeError("truncated or oversized varint")
        byte = data[at]
        at += 1
        value |= (byte & 0x7F) << shift
        shift += 7
        if not byte & 0x80:
            return value, at


def reassemble(message: Message) -> bytes:
    """The message's bytes without chunk headers, after checking lengths, offsets and CRC."""
    body = bytearray()
    total: int | None = None
    for index, notification in enumerate(message.notifications):
        data = notification.data
        if not data:
            raise DecodeError(f"notification {notification.n} is empty")
        header, at = data[0], 1
        more = bool(header & MORE_DATA_BIT)
        if index == 0:
            if header & CONTINUATION_BIT:
                raise DecodeError("the message begins with a continuation")
            if header & 0x38 != INIT_CONFIG:
                raise DecodeError(f"unsupported chunk configuration in header {header:02x}")
            if more:
                total, at = _varint(data, at)
        else:
            if not header & CONTINUATION_BIT:
                raise DecodeError(f"notification {notification.n} is not a continuation")
            offset, at = _varint(data, at)
            if offset != len(body):
                raise DecodeError(f"continuation at offset {offset}, expected {len(body)}")
        body += data[at:]
        last = index == len(message.notifications) - 1
        if more == last:
            raise DecodeError(f"notification {notification.n}: more-data bit does not match")
    if len(body) < 2:
        raise DecodeError("too short for a CRC")
    payload, crc = bytes(body[:-2]), int.from_bytes(body[-2:], "little")
    if total is not None and total != len(payload):
        raise DecodeError(f"length {len(payload)}, header says {total}")
    if crc16_ccitt(payload) != crc:
        raise DecodeError(f"CRC {crc:04x} does not match {crc16_ccitt(payload):04x}")
    return payload


def _cbor(data: bytes, at: int, depth: int = 0) -> tuple[Any, int]:
    """A minimal CBOR reader: definite-length items, the types Memfault events use."""
    if depth > 16:
        raise DecodeError("CBOR nested too deeply")
    if at >= len(data):
        raise DecodeError("truncated CBOR")
    initial = data[at]
    at += 1
    major, info = initial >> 5, initial & 31
    if major == 7:
        simple = {20: False, 21: True, 22: None}
        if info in simple:
            return simple[info], at
        floats = {25: (">e", 2), 26: (">f", 4), 27: (">d", 8)}
        if info in floats:
            fmt, size = floats[info]
            return struct.unpack(fmt, data[at : at + size])[0], at + size
        raise DecodeError(f"unsupported CBOR simple value {info}")
    if info < 24:
        value = info
    elif info in (24, 25, 26, 27):
        size = 1 << (info - 24)
        if at + size > len(data):
            raise DecodeError("truncated CBOR")
        value = int.from_bytes(data[at : at + size], "big")
        at += size
    else:
        raise DecodeError(f"unsupported CBOR length encoding {info}")
    if major == 0:
        return value, at
    if major == 1:
        return -1 - value, at
    if major in (2, 3):
        if at + value > len(data):
            raise DecodeError("truncated CBOR string")
        raw = data[at : at + value]
        return (raw.hex() if major == 2 else raw.decode("utf-8", "replace")), at + value
    if major == 4:
        items = []
        for _ in range(value):
            item, at = _cbor(data, at, depth + 1)
            items.append(item)
        return items, at
    if major == 5:
        mapping = {}
        for _ in range(value):
            key, at = _cbor(data, at, depth + 1)
            mapping[key], at = _cbor(data, at, depth + 1)
        return mapping, at
    raise DecodeError(f"unsupported CBOR major type {major}")


def reboot_reason(code: int) -> str:
    if code in REBOOT_REASONS:
        return REBOOT_REASONS[code]
    if CUSTOM_EXPECTED[0] < code < CUSTOM_EXPECTED[1]:
        return f"custom expected #{code - CUSTOM_EXPECTED[0]} (named in WHOOP's firmware)"
    if CUSTOM_UNEXPECTED[0] < code < CUSTOM_UNEXPECTED[1]:
        return f"custom unexpected #{code - CUSTOM_UNEXPECTED[0]} (named in WHOOP's firmware)"
    return "not a Memfault reason"


def decode_event(payload: bytes) -> dict[str, Any]:
    """One reassembled message as a named event. The project key is never returned."""
    if not payload:
        raise DecodeError("empty message")
    header = payload[0]
    kind = header & 0x3F
    if header & RLE_BIT:
        raise DecodeError("RLE-compressed messages are not decoded")
    at = 1
    has_key = bool(header & PROJECT_KEY_BIT)
    if has_key:
        if len(payload) < 1 + PROJECT_KEY_LENGTH or payload[PROJECT_KEY_LENGTH] != 0:
            raise DecodeError("project key is not 32 characters and a NUL")
        at += PROJECT_KEY_LENGTH
    decoded: dict[str, Any] = {
        "message_type": MESSAGE_TYPES.get(kind, f"type {kind}"),
        "project_key_present": has_key,
    }
    if kind != 2:
        decoded["undecoded_bytes"] = len(payload) - at
        return decoded
    body, end = _cbor(payload, at)
    if end != len(payload):
        raise DecodeError(f"{len(payload) - end} bytes after the event")
    if not isinstance(body, dict):
        raise DecodeError("an event is not a CBOR map")
    event = {EVENT_KEYS.get(key, f"key {key}"): value for key, value in body.items()}
    event_type = event.get("type")
    known = EVENT_TYPES.get(event_type) if isinstance(event_type, int) else None
    event["type"] = known or f"type {event_type}"
    info = event.get("info")
    if isinstance(info, dict):
        names = TRACE_KEYS if event["type"] == "trace" else HEARTBEAT_KEYS
        info = {names.get(key, f"key {key}"): value for key, value in info.items()}
        if event["type"] == "trace" and isinstance(info.get("reason"), int):
            info["reason_name"] = reboot_reason(info["reason"])
        if event["type"] == "heartbeat" and isinstance(info.get("metrics"), list):
            metrics = info["metrics"]
            info["metrics_count"] = len(metrics)
            info["metrics_unset"] = sum(value is None for value in metrics)
        event["info"] = info
    decoded["event"] = event
    return decoded


def decode(notifications: list[Notification]) -> list[dict[str, Any]]:
    """Every message decoded, or the reason it could not be. Raw bytes stay in `group`."""
    results = []
    for message in group(notifications):
        entry: dict[str, Any] = {"notifications": [n.n for n in message.notifications]}
        try:
            entry.update(decode_event(reassemble(message)))
        except DecodeError as exc:
            entry["error"] = str(exc)
        results.append(entry)
    return results


def describe(entry: dict[str, Any]) -> str:
    """One decoded message as a line for a report."""
    where = "+".join(str(n) for n in entry.get("notifications", []))
    if "error" in entry:
        return f"message {where}: not decoded ({entry['error']})"
    event = entry.get("event")
    if event is None:
        return f"message {where}: {entry.get('message_type')}, not an event"
    when = event.get("captured_unix")
    stamp = (
        datetime.fromtimestamp(when, UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
        if isinstance(when, int)
        else "no time"
    )
    info = event.get("info") or {}
    if event.get("type") == "trace":
        detail = f"reboot reason 0x{info.get('reason', 0):04x} {info.get('reason_name')}"
    elif event.get("type") == "heartbeat":
        detail = f"{info.get('metrics_count')} metrics, {info.get('metrics_unset')} unset"
    else:
        detail = str(event.get("type"))
    return (
        f"message {where}: {event.get('type')} at {stamp}, {detail}"
        f" ({event.get('software_type')} {event.get('software_version')})"
    )
