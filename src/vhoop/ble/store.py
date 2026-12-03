"""Write band nights to `ble_nights` and their measures to `metric_values`, minutes to
`ble_minutes`, band events to `ble_events`, gaps to `ble_gaps`, and pick captures to
import."""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select, text, tuple_
from sqlalchemy.dialects.postgresql import insert

from vhoop.ble.capture import NOTIFICATIONS_FILE
from vhoop.ble.decode import BandEvent
from vhoop.ble.gaps import Gap
from vhoop.ble.metrics import NightMetrics
from vhoop.ble.minutes import Minute
from vhoop.db import SessionFactory
from vhoop.models import BleEvent, BleGap, BleMinute, BleNight, MetricValue
from vhoop.registry import NIGHTLY

# Capture directories are named by `ble_spike.py` as YYYYMMDD-HHMMSS-<stage>, in the
# capturing computer's local time.
CAPTURE_NAME = re.compile(r"^(\d{8}-\d{6})-")


def capture_time(directory: Path, tz: ZoneInfo) -> datetime:
    """When a capture was taken: from its name (read in `tz`), or its modification time."""
    match = CAPTURE_NAME.match(directory.name)
    if match:
        return datetime.strptime(match.group(1), "%Y%m%d-%H%M%S").replace(tzinfo=tz)
    return datetime.fromtimestamp(directory.stat().st_mtime, UTC)


def recent_captures(root: Path, since: datetime | None, tz: ZoneInfo) -> list[Path]:
    """Notification files of captures taken at or after `since` (all if None), oldest first.

    A capture only holds history recorded before it was taken, so a night ending at T
    is in no capture older than T. A re-read capture also holds older nights; those
    are recomputed only if they gain records (see `store_nights`).
    """
    found = [
        (capture_time(directory, tz), directory / NOTIFICATIONS_FILE)
        for directory in root.iterdir()
        if (directory / NOTIFICATIONS_FILE).is_file()
    ]
    return [path for taken, path in sorted(found) if since is None or taken >= since]


def _night_row(night: NightMetrics, decoder_version: str) -> dict[str, Any]:
    return {
        "wake_date": night.wake_date,
        "metrics_version": night.metrics_version,
        "decoder_version": decoder_version,
        "sleep_start": datetime.fromtimestamp(night.sleep_start_unix, UTC),
        "sleep_end": datetime.fromtimestamp(night.sleep_end_unix, UTC),
        "seconds_recorded": night.seconds_recorded,
    }


def _value_rows(night: NightMetrics, decoder_version: str) -> list[dict[str, Any]]:
    """One row per registered nightly metric that has a value for this night."""
    rows = []
    for metric in NIGHTLY:
        assert metric.nightly is not None
        value = metric.nightly(night)
        if value is not None:
            rows.append(
                {
                    "day": night.wake_date,
                    "metric": metric.key,
                    "version": night.metrics_version,
                    "value": value,
                    "basis_seconds": night.seconds_recorded,
                    "decoder_version": decoder_version,
                }
            )
    return rows


# Rows per INSERT statement; asyncpg allows at most 32,767 bind parameters.
CHUNK_ROWS = 1000


async def _upsert(
    session_factory: SessionFactory,
    table: type[BleNight] | type[BleMinute],
    keys: set[str],
    rows: Sequence[dict[str, Any]],
) -> int:
    """Insert rows, replacing an existing row only if the new one saw at least as many
    seconds of records, so a partial capture never overwrites one computed from fuller
    data. Returns how many rows were inserted or changed."""
    count = 0
    async with session_factory() as session, session.begin():
        for offset in range(0, len(rows), CHUNK_ROWS):
            chunk = rows[offset : offset + CHUNK_ROWS]
            statement = insert(table).values(list(chunk))
            update = {c: statement.excluded[c] for c in chunk[0] if c not in keys} | {
                "computed_at": func.now()
            }
            statement = statement.on_conflict_do_update(
                index_elements=sorted(keys),
                set_=update,
                where=statement.excluded.seconds_recorded >= table.seconds_recorded,
            )
            result = await session.execute(statement)
            count += result.rowcount  # type: ignore[attr-defined]
    return count


async def store_nights(
    session_factory: SessionFactory, nights: Sequence[NightMetrics], decoder_version: str
) -> int:
    """Upsert nights and their metric values; returns how many nights were inserted or
    changed. A night is replaced only by one computed from at least as many seconds
    asleep, the rule `_upsert` applies to minutes, and its values are replaced with it,
    all at once."""
    if not nights:
        return 0
    by_key = {(n.wake_date, n.metrics_version): n for n in nights}
    async with session_factory() as session, session.begin():
        accepted: list[tuple[date, str]] = []
        rows = [_night_row(n, decoder_version) for n in by_key.values()]
        for offset in range(0, len(rows), CHUNK_ROWS):
            chunk = rows[offset : offset + CHUNK_ROWS]
            upsert = insert(BleNight).values(chunk)
            statement = upsert.on_conflict_do_update(
                index_elements=["wake_date", "metrics_version"],
                set_={
                    c: upsert.excluded[c]
                    for c in chunk[0]
                    if c not in {"wake_date", "metrics_version"}
                }
                | {"computed_at": func.now()},
                where=upsert.excluded.seconds_recorded >= BleNight.seconds_recorded,
            ).returning(BleNight.wake_date, BleNight.metrics_version)
            result = await session.execute(statement)
            accepted += [(row.wake_date, row.metrics_version) for row in result.all()]
        if accepted:
            await session.execute(
                delete(MetricValue).where(
                    tuple_(MetricValue.day, MetricValue.version).in_(accepted)
                )
            )
            values = [v for key in accepted for v in _value_rows(by_key[key], decoder_version)]
            for offset in range(0, len(values), CHUNK_ROWS):
                await session.execute(
                    insert(MetricValue).values(values[offset : offset + CHUNK_ROWS])
                )
    return len(accepted)


async def store_minutes(
    session_factory: SessionFactory, summaries: Sequence[Minute], decoder_version: str
) -> int:
    """Upsert minutes; returns how many rows were inserted or changed (see `_upsert`)."""
    rows = []
    for summary in summaries:
        values = dataclasses.asdict(summary)
        start = values.pop("start_unix")
        rows.append(
            {
                **values,
                "decoder_version": decoder_version,
                "minute": datetime.fromtimestamp(start, UTC),
            }
        )
    return await _upsert(session_factory, BleMinute, {"minute", "minutes_version"}, rows)


async def store_events(
    session_factory: SessionFactory, events: Sequence[BandEvent], decoder_version: str
) -> int:
    """Insert events; an event already stored is rewritten only if a newer decoder reads
    it differently. Returns how many rows were inserted or changed."""
    rows = [
        {
            "occurred_at": datetime.fromtimestamp(event.unix_s, UTC),
            "subsec": event.subsec,
            "event": event.event,
            "event_name": event.event_name,
            "payload": event.payload,
            "payload_hex": event.payload_hex,
            "decoder_version": decoder_version,
        }
        for event in events
    ]
    count = 0
    async with session_factory() as session, session.begin():
        for offset in range(0, len(rows), CHUNK_ROWS):
            statement = insert(BleEvent).values(rows[offset : offset + CHUNK_ROWS])
            changed = ("event_name", "payload", "payload_hex", "decoder_version")
            statement = statement.on_conflict_do_update(
                index_elements=["occurred_at", "subsec", "event"],
                set_={c: statement.excluded[c] for c in changed},
                where=tuple_(*(getattr(BleEvent, c) for c in changed)).is_distinct_from(
                    tuple_(*(statement.excluded[c] for c in changed))
                ),
            )
            result = await session.execute(statement)
            count += result.rowcount  # type: ignore[attr-defined]
    return count


async def store_gaps(
    session_factory: SessionFactory,
    gaps: Sequence[Gap],
    span: tuple[int, int],
    decoder_version: str,
) -> list[Gap]:
    """Replace the gaps inside `span` (the first and last record an import read, unix
    seconds) with `gaps`, found in that same span. Returns the gaps not stored before.

    Replacing, not upserting: a later drain can fill what looked like a gap, and the
    gap must then go.
    """
    first, last = (datetime.fromtimestamp(s, UTC) for s in span)
    async with session_factory() as session, session.begin():
        inside = (BleGap.started_at >= first) & (BleGap.ended_at <= last)
        known = set((await session.execute(select(BleGap.started_at).where(inside))).scalars())
        await session.execute(delete(BleGap).where(inside))
        rows = [
            {
                "started_at": datetime.fromtimestamp(gap.start_unix, UTC),
                "ended_at": datetime.fromtimestamp(gap.end_unix, UTC),
                "missing_records": gap.missing_records,
                "cause": gap.cause.value,
                "decoder_version": decoder_version,
            }
            for gap in gaps
        ]
        if rows:
            statement = insert(BleGap).values(rows)
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=["started_at"],
                    set_={
                        c: statement.excluded[c]
                        for c in ("ended_at", "missing_records", "cause", "decoder_version")
                    },
                )
            )
    return [g for g in gaps if datetime.fromtimestamp(g.start_unix, UTC) not in known]


def since_days(days: int | None, now: datetime | None = None) -> datetime | None:
    if days is None:
        return None
    return (now or datetime.now(UTC)) - timedelta(days=days)


def describe_files(files: Iterable[Path]) -> str:
    names = [path.parent.name for path in files]
    return ", ".join(names) if names else "none"


async def refresh_derived(session_factory: SessionFactory) -> None:
    """Recompute the stored derived metrics (Recovery, Strain, activity, steps, sleep
    efficiency and regularity; migration 0014) and the detected workouts (0015) from the
    current nights and minutes. Concurrent: readers keep the previous values until it
    finishes."""
    async with session_factory() as session, session.begin():
        await session.execute(text("REFRESH MATERIALIZED VIEW CONCURRENTLY derived_metric_values"))
        await session.execute(text("REFRESH MATERIALIZED VIEW CONCURRENTLY ble_workouts"))
