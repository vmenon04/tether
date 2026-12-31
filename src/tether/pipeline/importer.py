"""Import Bluetooth captures into `ble_nights`, `ble_minutes`, `ble_events` and `ble_gaps`.

Used by `tether ble-import` and by the worker, which imports whenever the captures
copied to the server change.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from datetime import time as dt_time
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import exists, func, select
from sqlalchemy.dialects.postgresql import insert

from tether.capture.files import captures_by_time, since_days
from tether.capture.records import load_capture
from tether.db import SessionFactory
from tether.models import BleImportedCapture, BleNight
from tether.pipeline.gaps import Gap, find_gaps
from tether.pipeline.metrics import METRICS_VERSION, NightMetrics, nightly
from tether.pipeline.minutes import Minute, minutes
from tether.pipeline.store import (
    refresh_derived,
    store_events,
    store_gaps,
    store_minutes,
    store_nights,
)
from tether.protocol.decode import DECODER_VERSION, BandEvent, Biometric

# What identifies a capture's contents without reading it: size and mtime in nanoseconds.
Stamp = tuple[int, int]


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
    gaps: list[Gap]
    new_gaps: list[Gap]  # not stored before this import


# Decoded records take about 80 MB of memory a night, so a year can't be read at once.
BATCH_DAYS = 10


def batches(found: Sequence[tuple[datetime, Path]], overlap: timedelta) -> Iterator[list[Path]]:
    """Captures, sorted by when they were taken, in groups small enough to read at once.

    Captures taken within `overlap` of each other share a group, and each group shares at
    least one capture with the next, so nights and gaps between two drains are seen whole.
    Newest first: recent nights appear soonest, and a group that lacks the older half of a
    re-read is followed by the one that has it, whose gaps then replace its own.
    """
    last, first = len(found) - 1, len(found)
    while first > 0 and last >= 0:
        since = found[last][0] - timedelta(days=BATCH_DAYS)
        reaches = next(i for i, (taken, _) in enumerate(found) if taken >= since)
        # At least two captures, and one further back than the group before, across any pause.
        first = max(min(reaches, last - 1, first - 1), 0)
        yield [path for _, path in found[first : last + 1]]
        until = found[first][0] + overlap
        last = min(last - 1, max(i for i, (taken, _) in enumerate(found) if taken <= until))


def together(parts: Sequence[ImportSummary]) -> ImportSummary:
    """One summary of several imports. What two of them read counts twice, except files and
    nights."""
    nights: dict[tuple[date, str], NightMetrics] = {}
    for night in (night for part in parts for night in part.nights):
        key = (night.wake_date, night.metrics_version)
        if key not in nights or night.seconds_recorded >= nights[key].seconds_recorded:
            nights[key] = night
    return ImportSummary(
        sorted({path for part in parts for path in part.files}),
        sum(part.records for part in parts),
        [nights[key] for key in sorted(nights)],
        sum(part.minutes for part in parts),
        sum(part.nights_written for part in parts),
        sum(part.minutes_written for part in parts),
        sum(part.events for part in parts),
        sum(part.events_written for part in parts),
        sorted({path for part in parts for path in part.skipped}),
        [gap for part in parts for gap in part.gaps],
        [gap for part in parts for gap in part.new_gaps],
    )


def stamp(path: Path) -> Stamp:
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


@dataclass(frozen=True)
class _Computed:
    records: int
    span: tuple[int, int] | None  # first and last record, unix seconds
    nights: list[NightMetrics]
    minutes: list[Minute]
    events: list[BandEvent]
    gaps: list[Gap]
    skipped: list[Path]
    first: Biometric | None


@dataclass(frozen=True)
class Later:
    """What a batch must know of the newer one read before it."""

    first: Biometric
    events: list[BandEvent]


def _compute(files: list[Path], tz: ZoneInfo, later: Later | None = None) -> _Computed:
    capture = load_capture(files)
    records, events = capture.biometrics, capture.events
    nights = nightly(records, tz)
    around, around_events = records, events
    if later and records:
        last = records[-1].unix_s
        nights = [n for n in nights if not _seen_whole(n, last, later.first.unix_s, tz)]
        if later.first.unix_s > last:  # a gap may lie between the two batches
            around = [*records, later.first]
            around_events = sorted(
                [*events, *later.events], key=lambda e: (e.unix_s, e.subsec, e.event)
            )
    return _Computed(
        len(records),
        (around[0].unix_s, around[-1].unix_s) if around else None,
        nights,
        minutes(records),
        events,
        find_gaps(around, around_events),
        capture.skipped,
        records[0] if records else None,
    )


def _seen_whole(night: NightMetrics, last: int, later_first: int, tz: ZoneInfo) -> bool:
    """Whether this batch ends before the night's search does (6 pm at the latest) while the
    newer batch, already stored, had all of it from noon the day before."""
    noon = datetime.combine(night.wake_date, dt_time(12), tz)
    ends, starts = noon + timedelta(hours=6), noon - timedelta(days=1)
    return last < ends.timestamp() and later_first <= starts.timestamp()


async def import_captures(
    session_factory: SessionFactory, files: list[Path], tz: ZoneInfo
) -> ImportSummary:
    """Compute and store nights, minutes, events and gaps from these capture files.

    Decoding runs in a thread: a day of captures takes long enough to stall the worker's
    other jobs if it ran on the event loop.
    """
    return await _store(session_factory, files, await asyncio.to_thread(_compute, files, tz))


async def _store(session_factory: SessionFactory, files: list[Path], c: _Computed) -> ImportSummary:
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
        c.skipped,
        c.gaps,
        new_gaps,
    )


class CaptureWatcher:
    """Imports captures that `ble_imported_captures` does not list with their current size
    and modification time, however old they are: one copied to the server days late,
    or copied again, is imported like a new one. Captures taken up to `days` before or
    after a new one are read with it, so a night split between two drains is whole.

    The first check after start may read more. If the current `METRICS_VERSION` lacks
    a night that an older version has (a new version), or has no night at all (a new
    install), it reads every capture, so past nights are recomputed without anyone
    running `ble-import --all`. If the table is still empty (an upgrade), captures
    taken before the last `days` days are recorded without being read: the watcher
    that kept no record had imported them.

    A capture that could not be read is recorded as failed, and tried again only when
    it changes or on the first check after the worker starts: a fix to the decoding
    reaches the server by a deploy, which restarts the worker.
    """

    def __init__(self, root: Path, days: int, tz: ZoneInfo, settle_seconds: float = 0.0) -> None:
        self.settle_seconds = settle_seconds
        self.root = root
        self.days = days
        self.tz = tz
        self.caught_up = False

    async def check(
        self, session_factory: SessionFactory, now: datetime | None = None
    ) -> ImportSummary | None:
        if not self.root.is_dir():
            return None
        found = captures_by_time(self.root, self.tz)
        if self.settle_seconds:
            settled = time.time() - self.settle_seconds
            found = [(taken, path) for taken, path in found if path.stat().st_mtime <= settled]
        if not found:
            return None
        stamps = {path: stamp(path) for _, path in found}  # before reading: a later change shows
        imported = await self._imported(session_factory)
        retry_failed = not self.caught_up
        if not self.caught_up:
            self.caught_up = True
            if await _behind(session_factory):
                return await self._import(session_factory, found, stamps)
            if not imported:
                since = since_days(self.days, now)
                assert since is not None
                older = {path: stamps[path] for taken, path in found if taken < since}
                await self._record(session_factory, older)
                imported = {self._key(path): (value, False) for path, value in older.items()}

        def is_new(path: Path) -> bool:
            row = imported.get(self._key(path))
            return row is None or row[0] != stamps[path] or (retry_failed and row[1])

        new = [taken for taken, path in found if is_new(path)]
        if not new:
            return None
        margin = timedelta(days=self.days)
        start, end = min(new) - margin, max(new) + margin
        near = [(taken, path) for taken, path in found if start <= taken <= end]
        return await self._import(session_factory, near, stamps)

    def _key(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    async def _import(
        self,
        session_factory: SessionFactory,
        found: list[tuple[datetime, Path]],
        stamps: dict[Path, Stamp],
    ) -> ImportSummary:
        parts = []
        later: Later | None = None
        for files in batches(found, timedelta(days=self.days)):
            computed = await asyncio.to_thread(_compute, files, self.tz, later)
            part = await _store(session_factory, files, computed)
            if computed.first:
                later = Later(computed.first, computed.events)
            # After each batch, so a restart goes on from there.
            stamped = {path: stamps[path] for path in files}
            await self._record(session_factory, stamped, failed=set(part.skipped))
            parts.append(part)
        return together(parts)

    async def _imported(self, session_factory: SessionFactory) -> dict[str, tuple[Stamp, bool]]:
        """Each recorded capture: its size and mtime when imported, and whether it failed."""
        table = BleImportedCapture
        async with session_factory() as session:
            rows = await session.execute(
                select(table.path, table.size, table.mtime_ns, table.failed)
            )
            return {path: ((size, mtime_ns), failed) for path, size, mtime_ns, failed in rows}

    async def _record(
        self,
        session_factory: SessionFactory,
        stamps: dict[Path, Stamp],
        failed: Collection[Path] = (),
    ) -> None:
        if not stamps:
            return
        rows = [
            {"path": self._key(path), "size": size, "mtime_ns": mtime_ns, "failed": path in failed}
            for path, (size, mtime_ns) in stamps.items()
        ]
        statement = insert(BleImportedCapture).values(rows)
        statement = statement.on_conflict_do_update(
            index_elements=[BleImportedCapture.path],
            set_={
                "size": statement.excluded.size,
                "mtime_ns": statement.excluded.mtime_ns,
                "failed": statement.excluded.failed,
                "imported_at": func.now(),
            },
        )
        async with session_factory() as session, session.begin():
            await session.execute(statement)


async def _behind(session_factory: SessionFactory) -> bool:
    """Whether the current metrics version has no nights, or lacks one an older has."""
    current = select(BleNight.wake_date).where(BleNight.metrics_version == METRICS_VERSION)
    missing = exists().where(
        BleNight.metrics_version != METRICS_VERSION, BleNight.wake_date.not_in(current)
    )
    async with session_factory() as session:
        has_any = await session.scalar(select(exists(current)))
        return not has_any or bool(await session.scalar(select(missing)))
