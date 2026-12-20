"""A capture file as typed values: records, events, configuration replies and Memfault
notifications. The decoding itself is in `tether.protocol`.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from tether.capture.files import read_capture
from tether.protocol.config_read import ConfigRead, parse
from tether.protocol.decode import (
    LAYOUT_BIOMETRIC,
    BandEvent,
    Biometric,
    band_event,
    biometric,
    decode,
)
from tether.protocol.framing import Reassembler
from tether.protocol.gatt import MEMFAULT_CHARACTERISTIC
from tether.protocol.memfault import Notification
from tether.protocol.packets import PACKET_EVENT, PACKET_HISTORICAL_DATA, parse_response

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Capture:
    biometrics: list[Biometric]
    events: list[BandEvent]
    skipped: list[Path] = field(default_factory=list)  # captures that could not be read


def load_capture(capture_files: Iterable[Path]) -> Capture:
    """Every layout-18 record and every event in the given captures, oldest first, each once.

    The same history can be drained more than once (a re-read, or an unacknowledged
    chunk sent again), so records are keyed on the band's own time and record index,
    and events on time, sub-second and event number. An event can also arrive live on
    the events channel and again in history; the key makes that one event.
    A capture that cannot be read is logged and left out, and listed in `skipped`, so
    one bad file does not stop the others from being imported.
    """
    records: dict[tuple[int, int], Biometric] = {}
    events: dict[tuple[int, int, int], BandEvent] = {}
    skipped: list[Path] = []
    for path in capture_files:
        try:
            file_records, file_events = _read_one(path)
        except Exception as exc:
            log.warning("skipped capture %s: %s: %s", path.parent.name, type(exc).__name__, exc)
            skipped.append(path)
            continue
        records.update(file_records)
        events.update(file_events)
    return Capture(
        biometrics=sorted(records.values(), key=lambda r: (r.unix_s, r.record_index)),
        events=sorted(events.values(), key=lambda e: (e.unix_s, e.subsec, e.event)),
        skipped=skipped,
    )


def _read_one(
    path: Path,
) -> tuple[dict[tuple[int, int], Biometric], dict[tuple[int, int, int], BandEvent]]:
    records: dict[tuple[int, int], Biometric] = {}
    events: dict[tuple[int, int, int], BandEvent] = {}
    streams: dict[str, Reassembler] = {}
    for line in read_capture(path):
        if line["dir"] != "rx":
            continue
        stream = streams.setdefault(str(line["char"]), Reassembler())
        for frame in stream.feed(bytes.fromhex(line["hex"])):
            if frame[8] == PACKET_HISTORICAL_DATA and frame[9] == LAYOUT_BIOMETRIC:
                decoded = decode(frame)
                record = biometric(decoded) if decoded is not None else None
                if record is not None:
                    records[(record.unix_s, record.record_index)] = record
            elif frame[8] == PACKET_EVENT:
                decoded = decode(frame)
                event = band_event(decoded) if decoded is not None else None
                if event is not None:
                    events[(event.unix_s, event.subsec, event.event)] = event
    return records, events


def load_biometrics(capture_files: Iterable[Path]) -> list[Biometric]:
    """Every layout-18 record in the given captures, oldest first, each one once."""
    return load_capture(capture_files).biometrics


def read_config_replies(path: Path) -> list[ConfigRead]:
    """Every reply to 121 or 128 in one capture, in order, PENDING replies included."""
    found = []
    stream = Reassembler()
    for row in read_capture(path):
        if row["dir"] != "rx" or not str(row["char"]).lower().startswith("fd4b0003"):
            continue
        for frame in stream.feed(bytes.fromhex(row["hex"])):
            response = parse_response(frame)
            if response is not None:
                parsed = parse(response)
                if parsed is not None:
                    found.append(parsed)
    return found


def read_memfault(path: Path) -> list[Notification]:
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
