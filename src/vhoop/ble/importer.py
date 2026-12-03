"""Import Bluetooth captures into `ble_nights`, `ble_minutes`, `ble_events` and `ble_gaps`.

Used by `vhoop ble-import` and by the worker, which imports whenever the captures
copied to the server change.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import exists, select

from vhoop.ble.decode import DECODER_VERSION, BandEvent, load_capture
from vhoop.ble.gaps import Gap, find_gaps
from vhoop.ble.metrics import METRICS_VERSION, NightMetrics, nightly
from vhoop.ble.minutes import Minute, minutes
from vhoop.ble.store import (
    recent_captures,
    refresh_derived,
    since_days,
    store_events,
    store_gaps,
    store_minutes,
    store_nights,
)
from vhoop.db import SessionFactory
from vhoop.models import BleNight

# What identifies the captures' contents without reading them: path, size, mtime.
Fingerprint = tuple[tuple[str, int, int], ...]


@dataclass(frozen=True)
class ImportSummary:
    files: list[Path]
    records: int
    nights: list[NightMetrics]
    minutes: int
    nights_written: int
    minutes_written: int
    events: int
    events_written: int
    gaps: list[Gap]
    new_gaps: list[Gap]  # not stored before this import


def fingerprint(files: list[Path]) -> Fingerprint:
    stats = [(path, path.stat()) for path in files]
    return tuple((str(path), stat.st_size, stat.st_mtime_ns) for path, stat in stats)


@dataclass(frozen=True)
class _Computed:
    records: int
    span: tuple[int, int] | None  # first and last record, unix seconds
    nights: list[NightMetrics]
    minutes: list[Minute]
    events: list[BandEvent]
    gaps: list[Gap]


def _compute(files: list[Path], tz: ZoneInfo) -> _Computed:
    capture = load_capture(files)
    records = capture.biometrics
    return _Computed(
        len(records),
        (records[0].unix_s, records[-1].unix_s) if records else None,
        nightly(records, tz),
        minutes(records),
        capture.events,
        find_gaps(records, capture.events),
    )


async def import_captures(
    session_factory: SessionFactory, files: list[Path], tz: ZoneInfo
) -> ImportSummary:
    """Compute and store nights, minutes and events from these capture files.

    Decoding runs in a thread: a day of captures takes long enough to stall the worker's
    other jobs if it ran on the event loop.
    """
    c = await asyncio.to_thread(_compute, files, tz)
    nights_written = await store_nights(session_factory, c.nights, DECODER_VERSION)
    minutes_written = await store_minutes(session_factory, c.minutes, DECODER_VERSION)
    events_written = await store_events(session_factory, c.events, DECODER_VERSION)
    new_gaps = await store_gaps(session_factory, c.gaps, c.span, DECODER_VERSION) if c.span else []
    await refresh_derived(session_factory)
    return ImportSummary(
        files,
        c.records,
        c.nights,
        len(c.minutes),
        nights_written,
        minutes_written,
        len(c.events),
        events_written,
        c.gaps,
        new_gaps,
    )


class CaptureWatcher:
    """Imports recent captures when they differ from what it last imported.

    The first check after start imports once; rows are upserted, so that is harmless.
    If the current `METRICS_VERSION` lacks a night that an older version has (a new
    version), or has no night at all (a new install), that first import reads every
    capture, so past nights are recomputed without anyone running `ble-import --all`.
    """

    def __init__(self, root: Path, days: int, tz: ZoneInfo) -> None:
        self.root = root
        self.days = days
        self.tz = tz
        self.seen: Fingerprint | None = None
        self.caught_up = False

    def recent(self, now: datetime | None = None) -> list[Path]:
        if not self.root.is_dir():
            return []
        return recent_captures(self.root, since_days(self.days, now), self.tz)

    async def check(
        self, session_factory: SessionFactory, now: datetime | None = None
    ) -> ImportSummary | None:
        files = self.recent(now)
        if files and not self.caught_up:
            self.caught_up = True
            if await _behind(session_factory):
                files = recent_captures(self.root, None, self.tz)
        current = fingerprint(files)
        if not files or current == self.seen:
            return None
        summary = await import_captures(session_factory, files, self.tz)
        self.seen = current
        return summary


async def _behind(session_factory: SessionFactory) -> bool:
    """Whether the current metrics version has no nights, or lacks one an older has."""
    current = select(BleNight.wake_date).where(BleNight.metrics_version == METRICS_VERSION)
    missing = exists().where(
        BleNight.metrics_version != METRICS_VERSION, BleNight.wake_date.not_in(current)
    )
    async with session_factory() as session:
        has_any = await session.scalar(select(exists(current)))
        return not has_any or bool(await session.scalar(select(missing)))
