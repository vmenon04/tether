"""Read-only evidence about why the band withholds history, across many captures.

Nothing here talks to the band. It reads captures that already exist and pulls out:

- **Authorization events from the band's console log.** Firmware 50.43 and 50.44 log
  the certificate that gates history (commands 155-158 load it; this project never
  sends them):

      <boot>, <uptime ms>: Flash: certificate counter at boot: <seconds> sec, recovered: 1
      <boot>, <uptime ms>: BLE_CMD: verify cert successful: length - 350, counter - <seconds>
      <boot>, <uptime ms>: BLE: Lock status updated to UNLOCKED.
      <boot>, <uptime ms>: BLE_CMD: Lock state determined        (50.44.1.0 and later)
      <boot>, <uptime ms>: BLE: Stored certificate is valid

  The counter counts down in seconds (on this band it fell by the elapsed time
  between boots). `counter_runs_out` adds the newest reading to its band time. That
  is the counter's own end, not a claim about when or why the band withholds history.

- **The storage ring over time**, from each capture's first GET_DATA_RANGE reply: the
  write head, trim, and the band's record estimate. A write head and record estimate
  that keep rising while trim stays put mean the band is still recording and nothing
  pending has been released. `ring_lap` estimates when the write head would reach trim
  on its next pass, from the recent write rate.

Console logs arrive inside history. While no transfer starts, no new console log
arrives, so the newest authorization event is always older than the stall.
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tether.capture.files import NOTIFICATIONS_FILE, read_capture
from tether.protocol.decode import decode
from tether.protocol.framing import Reassembler
from tether.protocol.packets import PACKET_CONSOLE_LOGS, Command

_PLAUSIBLE_UNIX = (1_600_000_000, 2_200_000_000)
_PREFIX = re.compile(r"^\s*(\d+),\s*(\d+):\s*(.*?)\s*$")
_KINDS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("certificate_counter_at_boot", re.compile(r"certificate counter at boot: (\d+) sec")),
    ("certificate_verified", re.compile(r"verify cert successful.*counter - (\d+)")),
    ("certificate_processed", re.compile(r"process certificate successful.*counter - (\d+)")),
    ("certificate_loaded", re.compile(r"load cert successful")),
    ("lock_status", re.compile(r"Lock status updated to (\w+)")),
    ("lock_state_determined", re.compile(r"Lock state determined")),
    ("certificate_valid", re.compile(r"Stored certificate is valid")),
    # Anything else about certificates or locks, kept so nothing new is missed.
    # "\block" keeps "clock" and "block" out.
    ("other", re.compile(r"certificate|\block(ed|ing)?\b|unlock|entitle", re.IGNORECASE)),
)
COUNTER_KINDS = ("certificate_counter_at_boot", "certificate_verified", "certificate_processed")


@dataclass(frozen=True)
class AuthEvent:
    kind: str
    boot: int | None
    uptime_ms: int | None
    band_unix: int | None  # time of the console frame the line began in, if plausible
    value: int | str | None
    line: str
    capture: str

    def to_json(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "boot": self.boot,
            "uptime_ms": self.uptime_ms,
            "band_unix": self.band_unix,
            "value": self.value,
            "line": self.line,
            "capture": self.capture,
        }


def console_lines(path: Path) -> list[tuple[int | None, str]]:
    """Every console line in a capture, with the band time of the frame it began in.

    Console text is split across frames mid-line, so fragments are joined in arrival
    order (per characteristic) before splitting into lines.
    """
    streams: dict[str, Reassembler] = {}
    lines: list[tuple[int | None, str]] = []
    partial, partial_time = "", None
    for row in read_capture(path):
        if row["dir"] != "rx":
            continue
        stream = streams.setdefault(str(row["char"]).lower(), Reassembler())
        for frame in stream.feed(bytes.fromhex(row["hex"])):
            if frame[8] != PACKET_CONSOLE_LOGS:
                continue
            decoded = decode(frame)
            text = str(decoded.get("text") or "") if decoded is not None else ""
            unix = decoded.get("unix_s") if decoded is not None else None
            when = int(unix) if unix and _PLAUSIBLE_UNIX[0] <= unix <= _PLAUSIBLE_UNIX[1] else None
            for piece in text.splitlines(keepends=True):
                if not partial:
                    partial_time = when
                partial += piece
                if partial.endswith(("\n", "\r")):
                    lines.append((partial_time, partial.rstrip("\r\n")))
                    partial = ""
    if partial:
        lines.append((partial_time, partial))
    return lines


def auth_events(path: Path) -> list[AuthEvent]:
    """The authorization events in one capture, in log order."""
    found = []
    for when, line in console_lines(path):
        prefix = _PREFIX.match(line)
        boot = int(prefix.group(1)) if prefix else None
        uptime = int(prefix.group(2)) if prefix else None
        body = prefix.group(3) if prefix else line.strip()
        for kind, pattern in _KINDS:
            match = pattern.search(body)
            if match is None:
                continue
            value: int | str | None = None
            if match.groups():
                raw = match.group(1)
                value = int(raw) if raw and raw.isdigit() else raw
            found.append(AuthEvent(kind, boot, uptime, when, value, body, path.parent.name))
            break
    return found


def collect(paths: list[Path]) -> list[AuthEvent]:
    """Events from many captures, each once. The same log lines come back in later
    captures (re-reads, unacknowledged chunks); boot, uptime and text identify one.
    Lines with no boot prefix are kept per capture."""
    seen: set[tuple[Any, ...]] = set()
    events = []
    for path in paths:
        for event in auth_events(path):
            key: tuple[Any, ...] = (event.boot, event.uptime_ms, event.line)
            if event.boot is None:
                key = (event.capture, *key)
            if key not in seen:
                seen.add(key)
                events.append(event)
    events.sort(key=lambda e: (e.boot if e.boot is not None else -1, e.uptime_ms or 0))
    return events


def counter_runs_out(events: list[AuthEvent]) -> dict[str, Any] | None:
    """When the newest certificate counter reading, with a band time, reaches zero."""
    readings = [
        e
        for e in events
        if e.kind in COUNTER_KINDS and isinstance(e.value, int) and e.band_unix is not None
    ]
    if not readings:
        return None
    newest = readings[-1]
    assert isinstance(newest.value, int)
    assert newest.band_unix is not None
    checks = []
    for older, newer in itertools.pairwise(readings):
        assert isinstance(older.value, int)
        assert isinstance(newer.value, int)
        assert older.band_unix is not None
        assert newer.band_unix is not None
        if newer.value < older.value:  # a reload resets it upwards; skip those
            checks.append(
                {
                    "boots": [older.boot, newer.boot],
                    "counter_fell_s": older.value - newer.value,
                    "band_time_passed_s": newer.band_unix - older.band_unix,
                }
            )
    return {
        "from_boot": newest.boot,
        "reading_s": newest.value,
        "read_at_unix": newest.band_unix,
        "runs_out_unix": newest.band_unix + newest.value,
        "consistency": checks,
    }


@dataclass(frozen=True)
class RangePoint:
    capture: str
    read_page: int
    write_page: int
    trim_page: int
    write_wrap: int
    total_pages: int
    record_estimate: int
    newest_unix: int

    @property
    def pending(self) -> int:
        return (self.write_page - self.trim_page) % self.total_pages if self.total_pages else 0


def first_range(path: Path) -> RangePoint | None:
    """The capture's first final GET_DATA_RANGE reply, with every documented field."""
    stream = Reassembler()
    for row in read_capture(path):
        if row["dir"] != "rx" or not str(row["char"]).lower().startswith("fd4b0003"):
            continue
        for frame in stream.feed(bytes.fromhex(row["hex"])):
            decoded = decode(frame)
            if not decoded or decoded.get("command") != Command.GET_DATA_RANGE:
                continue
            fields = decoded.get("fields")
            if decoded.get("result") == 1 and fields:
                return RangePoint(
                    path.parent.name,
                    int(fields["read_page"]),
                    int(fields["write_page"]),
                    int(fields["trim_page"]),
                    int(fields["write_wrap"]),
                    int(fields["total_pages"]),
                    int(fields["record_estimate"]),
                    int(fields["newest_clock_s"]),
                )
    return None


def ring_lap(points: list[RangePoint], *, min_hours: float = 1.0) -> dict[str, Any] | None:
    """When the write head would reach trim on its next pass, at the recent write rate.

    The rate comes from the newest point and the latest earlier one at least
    `min_hours` older by the band's newest-record clock. What the band does when the
    ring is full is not known.
    """
    usable = [p for p in points if _PLAUSIBLE_UNIX[0] <= p.newest_unix <= _PLAUSIBLE_UNIX[1]]
    if len(usable) < 2:
        return None
    newest = usable[-1]
    earlier = [p for p in usable[:-1] if newest.newest_unix - p.newest_unix >= min_hours * 3600]
    if not earlier:
        return None
    start = earlier[-1]
    pages = (newest.write_page - start.write_page) % newest.total_pages
    hours = (newest.newest_unix - start.newest_unix) / 3600
    if pages <= 0:
        return None
    rate = pages / hours
    free = newest.total_pages - newest.pending
    return {
        "pages_per_hour": round(rate, 1),
        "rate_from": [start.capture, newest.capture],
        "pending_pages": newest.pending,
        "free_pages": free,
        "reaches_trim_unix": int(newest.newest_unix + free / rate * 3600),
    }


def trim_unchanged_since(points: list[RangePoint]) -> str | None:
    """The first capture from which trim has not moved, if it has stayed put."""
    if not points:
        return None
    since = points[-1]
    for point in reversed(points[:-1]):
        if point.trim_page != since.trim_page:
            break
        since = point
    return since.capture if since is not points[-1] else None


def capture_files(directories: list[Path]) -> list[Path]:
    return sorted(
        directory / NOTIFICATIONS_FILE
        for directory in directories
        if (directory / NOTIFICATIONS_FILE).exists()
    )
