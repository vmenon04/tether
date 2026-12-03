"""Data-health checks that alert through ntfy."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import text

from vhoop.ble.gaps import Gap
from vhoop.config import Settings
from vhoop.db import SessionFactory
from vhoop.models import OAuthToken
from vhoop.notify import notify

log = logging.getLogger(__name__)


async def check_morning_recovery(
    session_factory: SessionFactory,
    settings: Settings,
    *,
    http: httpx.AsyncClient | None = None,
    now: datetime | None = None,
) -> bool:
    """Alert if this morning's recovery is not scored yet. Returns True when it is fine.

    "This morning's recovery" is yesterday's outcome, read from daily_outcomes so
    the definition matches the analysis exactly.
    """
    local_now = (now or datetime.now(settings.tz)).astimezone(settings.tz)
    yesterday = local_now.date() - timedelta(days=1)
    async with session_factory() as session:
        if await session.get(OAuthToken, 1) is None:
            return True  # WHOOP was never connected; nothing to expect yet
        scored = (
            await session.execute(
                text("SELECT outcome_scored FROM daily_outcomes WHERE local_date = :day"),
                {"day": yesterday},
            )
        ).scalar()
    if scored:
        return True
    log.warning("health: no scored recovery for the morning of %s", local_now.date())
    await notify(
        settings,
        "vhoop: no recovery this morning",
        f"No scored recovery for {local_now.date():%a %b %-d} by {local_now:%H:%M}. "
        f"Check the WHOOP app has synced, then {settings.public_base_url}/",
        priority="high",
        tags="warning",
        http=http,
    )
    return False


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
        f"vhoop: band not drained for {age / 24:.1f} days",
        f"Newest band data: {newest_at.astimezone(settings.tz):%a %b %-d %H:%M}. "
        f"{outlook} Drain it near the Mac.",
        priority="high" if left <= 5 else "default",
        tags="warning",
        http=http,
    )
    return freshness


async def alert_new_gaps(
    settings: Settings,
    gaps: list[Gap],
    *,
    http: httpx.AsyncClient | None = None,
    now: datetime | None = None,
) -> list[Gap]:
    """Alert on gaps just found that lost data (issue #9): records the band numbered but
    never handed over, or a stretch nothing explains. Not-worn time and pauses after a
    restart are expected and only shown on Data health. Gaps older than the band's
    history are left out, so a first import of old captures stays quiet. Returns the
    gaps alerted on."""
    now = now or datetime.now(UTC)
    oldest = now - timedelta(days=settings.band_history_days)
    lost = [
        g for g in gaps if g.cause.is_loss and datetime.fromtimestamp(g.end_unix, UTC) >= oldest
    ]
    if not lost:
        return []

    def describe(gap: Gap) -> str:
        start = datetime.fromtimestamp(gap.start_unix, UTC).astimezone(settings.tz)
        why = f"{gap.missing_records} records missing" if gap.missing_records else gap.cause.value
        return f"{start:%a %b %-d %H:%M}, {gap.seconds / 60:.0f} min ({why})"

    log.warning("health: %d new gaps in band history", len(lost))
    await notify(
        settings,
        f"vhoop: {len(lost)} new gap{'s' if len(lost) > 1 else ''} in band history",
        "; ".join(describe(g) for g in lost[:5])
        + (f"; and {len(lost) - 5} more" if len(lost) > 5 else "")
        + ". Details on the Data health dashboard.",
        tags="warning",
        http=http,
    )
    return lost
