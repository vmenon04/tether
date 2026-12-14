"""Raw Memfault notifications (fd4b0007), grouped into messages without decoding them.

The band's Memfault payloads are not documented, and this module does not assume
the standard Memfault Diagnostic Service chunk format. It keeps every notification's
bytes and boundary as received, and groups notifications into messages using only
what has been seen on this band (2026-12-14, firmware 50.44.1.0, five notifications):

- a notification whose first byte has the top bit set (0x80 was seen) continued the
  notification before it;
- any other first byte (0x08 and 0x48 were seen) began a new message.

That rule is a heuristic from one capture. Every message records the first bytes of
its notifications so the rule can be checked, and a continuation with nothing before
it is kept as its own message and flagged, never dropped or merged.

Beyond grouping, only two things are pulled out, both as hints for offline decoding:
printable ASCII runs, and big-endian u32 values after a 0x1A byte (a CBOR uint32
marker) that fall in a plausible Unix-time range. Neither is interpreted.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tether.ble.capture import MEMFAULT_CHARACTERISTIC, read_capture

CONTINUATION_BIT = 0x80
BOUNDARY_RULE = (
    "observed on this band, not from a specification: first byte with bit 7 set continues "
    "the previous notification; any other first byte starts a message"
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
    }
