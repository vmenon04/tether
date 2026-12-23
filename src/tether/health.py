"""Data-health checks that alert through ntfy."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import text

from tether.config import Settings
from tether.db import SessionFactory
from tether.notify import notify

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class BandFreshness:
    newest: datetime | None  # the newest band minute on the server; None before any drain
    age_hours: float | None
    days_left: float | None  # before the band starts overwriting what hasn't been drained

    def stale(self, settings: Settings) -> bool:
        return self.age_hours is not None and self.age_hours >= settings.band_stale_hours


def band_freshness(newest: datetime | None, now: datetime, settings: Settings) -> BandFreshness:
    if newest is None:
        return BandFreshness(None, None, None)
    age = (now - newest).total_seconds() / 3600
    return BandFreshness(newest, age, settings.band_history_days - age / 24)


def should_alert(freshness: BandFreshness, now: datetime, settings: Settings) -> bool:
    """Once when the data first crosses the threshold (this hourly run), then once a day
    at the morning alert hour. Decided from the clock alone: no state to lose or reset."""
    if freshness.age_hours is None or not freshness.stale(settings):
        return False
    just_crossed = freshness.age_hours < settings.band_stale_hours + 1
    local = now.astimezone(settings.tz)
    return just_crossed or local.hour == settings.morning_alert_hour


async def check_band_freshness(
    session_factory: SessionFactory,
    settings: Settings,
    *,
    http: httpx.AsyncClient | None = None,
    now: datetime | None = None,
) -> BandFreshness:
    """Alert when band data is overdue (issue #8). Runs hourly."""
    now = now or datetime.now(UTC)
    async with session_factory() as session:
        newest = (await session.execute(text("SELECT max(minute) FROM ble_minutes"))).scalar()
    freshness = band_freshness(newest, now, settings)
    newest_at, age, left = freshness.newest, freshness.age_hours, freshness.days_left
    if newest_at is None or age is None or left is None:
        return freshness
    if not should_alert(freshness, now, settings):
        return freshness
    if left > 0:
        outlook = (
            f"The band keeps about {settings.band_history_days:.0f} days: "
            f"about {left:.0f} left before it starts overwriting."
        )
    else:
        outlook = "The band may already be overwriting its oldest undrained history."
    log.warning("health: newest band data is %.1f h old", age)
    await notify(
        settings,
        f"tether: band not drained for {age / 24:.1f} days",
        f"Newest band data: {newest_at.astimezone(settings.tz):%a %b %-d %H:%M}. "
        f"{outlook} Drain it near the computer that drains it.",
        priority="high" if left <= 5 else "default",
        tags="warning",
        http=http,
    )
    return freshness


@dataclass(frozen=True)
class LostData:
    """A gap in band history that lost data, as the worker hands it over from the import."""

    started_at: datetime
    ended_at: datetime
    reason: str  # the cause, e.g. "battery ran flat" or "890 records missing"


async def alert_lost_data(
    settings: Settings,
    lost: Sequence[LostData],
    *,
    http: httpx.AsyncClient | None = None,
    now: datetime | None = None,
) -> list[LostData]:
    """Alert on gaps just found that lost data (issue #9): the battery ran flat, records
    the band numbered but never handed over, or a stretch nothing explains. Gaps that
    ended before the band's history window are left out, so importing old captures stays
    quiet. Returns the gaps alerted on."""
    now = now or datetime.now(UTC)
    oldest = now - timedelta(days=settings.band_history_days)
    recent = [gap for gap in lost if gap.ended_at >= oldest]
    if not recent:
        return []

    def describe(gap: LostData) -> str:
        minutes = (gap.ended_at - gap.started_at).total_seconds() / 60
        start = gap.started_at.astimezone(settings.tz)
        return f"{start:%a %b %-d %H:%M}, {minutes:.0f} min ({gap.reason})"

    log.warning("health: %d new gaps in band history lost data", len(recent))
    plural = "s" if len(recent) > 1 else ""
    more = f"; and {len(recent) - 5} more" if len(recent) > 5 else ""
    await notify(
        settings,
        f"tether: band data lost in {len(recent)} gap{plural}",
        "; ".join(describe(gap) for gap in recent[:5])
        + more
        + ". Details on the Data health dashboard.",
        tags="warning",
        http=http,
    )
    return recent
