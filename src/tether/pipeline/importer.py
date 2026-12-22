"""Import Bluetooth captures into `ble_nights`, `ble_minutes` and `ble_events`.

Used by `tether ble-import` and by the worker, which imports whenever the captures
copied to the server change.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import exists, select

from tether.capture.files import recent_captures, since_days
from tether.capture.records import load_capture
from tether.db import SessionFactory
from tether.models import BleNight
from tether.pipeline.metrics import METRICS_VERSION, NightMetrics, nightly
from tether.pipeline.minutes import Minute, minutes
from tether.pipeline.store import (
    refresh_derived,
    store_events,
    store_minutes,
    store_nights,
)
from tether.protocol.decode import DECODER_VERSION, BandEvent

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
    skipped: list[Path]  # captures that could not be read; the rest were imported


def fingerprint(files: list[Path]) -> Fingerprint:
    stats = [(path, path.stat()) for path in files]
    return tuple((str(path), stat.st_size, stat.st_mtime_ns) for path, stat in stats)


def _compute(
    files: list[Path], tz: ZoneInfo
) -> tuple[int, list[NightMetrics], list[Minute], list[BandEvent], list[Path]]:
    capture = load_capture(files)
    records = capture.biometrics
    return len(records), nightly(records, tz), minutes(records), capture.events, capture.skipped


async def import_captures(
    session_factory: SessionFactory, files: list[Path], tz: ZoneInfo
) -> ImportSummary:
    """Compute and store nights, minutes and events from these capture files.

    Decoding runs in a thread: a day of captures takes long enough to stall the worker's
    other jobs if it ran on the event loop.
    """
    count, nights, summaries, events, skipped = await asyncio.to_thread(_compute, files, tz)
    nights_written = await store_nights(session_factory, nights, DECODER_VERSION)
    minutes_written = await store_minutes(session_factory, summaries, DECODER_VERSION)
    events_written = await store_events(session_factory, events, DECODER_VERSION)
    await refresh_derived(session_factory)
    return ImportSummary(
        files,
        count,
        nights,
        len(summaries),
        nights_written,
        minutes_written,
        len(events),
        events_written,
        skipped,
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
