"""Workouts detected from heart rate (migration 0015). Synthetic data only."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import text

from tests.test_derived_metrics import minute
from tether.db import SessionFactory
from tether.models import AppConfig
from tether.pipeline.store import refresh_derived

START = datetime(2026, 6, 10, 18, tzinfo=UTC)  # 14:00 in New York
EASY, MODERATE, VIGOROUS, DIP = 80.0, 140.0, 160.0, 100.0  # of a maximum of 200


async def workouts(session_factory: SessionFactory, *heart_rates: float) -> list[dict[str, Any]]:
    async with session_factory() as session, session.begin():
        await session.merge(AppConfig(id=1, local_timezone="America/New_York", hr_max_estimate=200))
        for i, hr in enumerate(heart_rates):
            session.add(minute(START + timedelta(minutes=i), hr))
    await refresh_derived(session_factory)
    async with session_factory() as session:
        rows = await session.execute(text("SELECT * FROM ble_workouts ORDER BY started_at"))
        return [dict(row._mapping) for row in rows]


async def test_a_bout_spans_short_dips_and_is_scored_like_strain(
    session_factory: SessionFactory,
) -> None:
    hr = [EASY] * 5 + [MODERATE] * 8 + [DIP] * 2 + [VIGOROUS] * 8 + [EASY] * 5
    [w] = await workouts(session_factory, *hr)
    assert w["started_at"] == START + timedelta(minutes=5)
    assert w["ended_at"] == START + timedelta(minutes=23)
    assert (w["minutes"], w["active_minutes"], w["vigorous_minutes"]) == (18, 16, 8)
    assert w["hr_peak"] == VIGOROUS
    # Edwards zones: 70% is zone 3, 80% zone 4, the 50% dips zone 1.
    assert w["trimp"] == 8 * 3 + 2 * 1 + 8 * 4
    assert w["day"] == date(2026, 6, 10)


async def test_three_minutes_below_ends_a_bout(session_factory: SessionFactory) -> None:
    hr = [MODERATE] * 9 + [DIP] * 3 + [MODERATE] * 9
    assert await workouts(session_factory, *hr) == []  # two 9-minute bouts: too short


async def test_ten_minutes_is_the_shortest_workout(session_factory: SessionFactory) -> None:
    hr = [MODERATE] * 9 + [EASY] * 10 + [MODERATE] * 10
    [w] = await workouts(session_factory, *hr)
    assert w["started_at"] == START + timedelta(minutes=19)
    assert w["minutes"] == 10


async def test_the_day_is_the_local_date_it_started(session_factory: SessionFactory) -> None:
    async with session_factory() as session, session.begin():
        await session.merge(AppConfig(id=1, local_timezone="America/New_York", hr_max_estimate=200))
        late = datetime(2026, 6, 11, 3, tzinfo=UTC)  # 23:00 on 10 June in New York
        for i in range(12):
            session.add(minute(late + timedelta(minutes=i), MODERATE))
    await refresh_derived(session_factory)
    async with session_factory() as session:
        day = (await session.execute(text("SELECT day FROM ble_workouts"))).scalar_one()
    assert day == date(2026, 6, 10)
