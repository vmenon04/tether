"""Recovery, Strain and the other derived metrics (migrations 0011 to 0020), and the
maximum heart rate. Synthetic data only."""

from __future__ import annotations

import math
import statistics
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text

from tether.db import SessionFactory
from tether.models import AppConfig, BleMinute, BleNight, MetricValue
from tether.pipeline.store import refresh_derived

V = "ble-nightly-test"
WAKE = datetime(2026, 6, 10, 11, tzinfo=UTC)  # 07:00 in New York


def minute(at: datetime, hr: float, seconds_with_hr: int = 60) -> BleMinute:
    return BleMinute(
        minute=at,
        minutes_version="ble-minutes-1",
        decoder_version="decoder@1",
        seconds_recorded=60,
        seconds_with_hr=seconds_with_hr,
        hr_mean=hr,
        hr_min=int(hr),
        hr_max=int(hr),
        rr_intervals=0,
        band_state="WAKE",
        seconds_asleep=0,
        seconds_still=0,
        seconds_walk=0,
        seconds_run=0,
        steps=0,
        steps_hw=0,
        accel_mean_g=None,
        skin_temp_c=None,
    )


def night(day: date, sleep_end: datetime) -> BleNight:
    return BleNight(
        wake_date=day,
        metrics_version=V,
        decoder_version="decoder@1",
        sleep_start=sleep_end - timedelta(hours=8),
        sleep_end=sleep_end,
        seconds_recorded=28_000,
    )


async def derived(session_factory: SessionFactory, metric: str) -> dict[date, float]:
    await refresh_derived(session_factory)  # as the worker does after an import
    async with session_factory() as session:
        rows = await session.execute(
            text("SELECT day, value FROM derived_metric_values WHERE metric = :m AND version = :v"),
            {"m": metric, "v": V},
        )
        return {row.day: row.value for row in rows}


async def test_recovery_is_hrv_against_the_previous_ten_nights(
    session_factory: SessionFactory,
) -> None:
    # 30 May to 10 June. The first is too old to count, the last is low.
    hrv = [90, 57, 64, 62, 60, 62, 58, 61, 59, 63, 60, 45]
    days = [date(2026, 5, 30) + timedelta(days=i) for i in range(12)]
    async with session_factory() as session, session.begin():
        for day, value in zip(days, hrv, strict=True):
            session.add(
                MetricValue(
                    day=day,
                    metric="rmssd_sleep_ms",
                    version=V,
                    value=value,
                    basis_seconds=28_000,
                    decoder_version="decoder@1",
                )
            )
    recovery = await derived(session_factory, "recovery")
    baseline = [math.log(v) for v in hrv[1:11]]
    expected = (math.log(45) - statistics.fmean(baseline)) / statistics.stdev(baseline)
    assert recovery[date(2026, 6, 10)] == pytest.approx(expected)
    assert date(2026, 6, 4) in recovery  # 5 nights before it are enough
    assert date(2026, 6, 3) not in recovery  # 4 are not


async def test_strain_scores_minutes_by_zone_between_wake_ups(
    session_factory: SessionFactory,
) -> None:
    async with session_factory() as session, session.begin():
        await session.merge(AppConfig(id=1, local_timezone="America/New_York", hr_max_estimate=200))
        session.add(night(date(2026, 6, 10), WAKE))
        session.add(night(date(2026, 6, 11), WAKE + timedelta(days=1)))
        for i in range(24 * 60):
            # 10 minutes at 92.5% of 200 (zone 5), 30 at 65% (zone 2), the rest below 50%.
            hr = 185.0 if i < 10 else 130.0 if i < 40 else 60.0
            session.add(minute(WAKE + timedelta(minutes=i), hr))
    strain = await derived(session_factory, "strain")
    assert strain == {date(2026, 6, 10): 10 * 5 + 30 * 2}
    # The same minutes as ACSM's bands: 65% is moderate, 92.5% vigorous.
    assert await derived(session_factory, "moderate_minutes") == {date(2026, 6, 10): 30}
    assert await derived(session_factory, "vigorous_minutes") == {date(2026, 6, 10): 10}
    assert await derived(session_factory, "active_minutes") == {date(2026, 6, 10): 30 + 2 * 10}


async def test_the_latest_day_counts_activity_so_far(session_factory: SessionFactory) -> None:
    # Migration 0019: with no next night yet, active minutes run to the newest record,
    # so the Today page can show today. Strain still waits for the full day.
    async with session_factory() as session, session.begin():
        await session.merge(AppConfig(id=1, local_timezone="America/New_York", hr_max_estimate=200))
        session.add(night(date(2026, 6, 10), WAKE))
        for i in range(3 * 60):  # three hours after waking: 20 moderate, 5 vigorous minutes
            hr = 160.0 if i < 5 else 130.0 if i < 25 else 70.0
            session.add(minute(WAKE + timedelta(minutes=i), hr))
        session.add(minute(WAKE + timedelta(hours=25), 160.0))  # past 24 h: not this day
    assert await derived(session_factory, "active_minutes") == {date(2026, 6, 10): 20 + 2 * 5}
    assert await derived(session_factory, "moderate_minutes") == {date(2026, 6, 10): 20}
    assert await derived(session_factory, "vigorous_minutes") == {date(2026, 6, 10): 5}
    assert await derived(session_factory, "strain") == {}

    # The next wake-up arrives: the day closes at it.
    async with session_factory() as session, session.begin():
        session.add(night(date(2026, 6, 11), WAKE + timedelta(hours=2)))
    # The new latest day runs from its wake-up: here only the minute 25 h after the first.
    assert await derived(session_factory, "active_minutes") == {
        date(2026, 6, 10): 20 + 2 * 5,
        date(2026, 6, 11): 2,
    }
    async with session_factory() as session, session.begin():
        await session.execute(text("DELETE FROM ble_nights WHERE wake_date = '2026-06-11'"))
        session.add(night(date(2026, 6, 11), WAKE + timedelta(minutes=3)))
    assert await derived(session_factory, "active_minutes") == {
        date(2026, 6, 10): 2 * 3,
        date(2026, 6, 11): 20 + 2 * 2,
    }


async def test_the_maximum_rises_only_with_a_clean_full_minute(
    session_factory: SessionFactory,
) -> None:
    async with session_factory() as session, session.begin():
        await session.merge(AppConfig(id=1, local_timezone="America/New_York", hr_max_estimate=193))
        session.add(minute(WAKE, 205.0, seconds_with_hr=20))  # a spike: too few seconds
        session.add(minute(WAKE + timedelta(minutes=1), 190.0))

    async def used() -> tuple[int, int, int]:
        async with session_factory() as session:
            row = (await session.execute(text("SELECT estimate, observed, used FROM hr_max"))).one()
            return (row.estimate, row.observed, row.used)

    assert await used() == (193, 190, 193)
    async with session_factory() as session, session.begin():
        session.add(minute(WAKE + timedelta(minutes=2), 196.4))
    assert await used() == (193, 197, 197)


async def test_sleep_efficiency_is_asleep_over_recorded_in_the_period(
    session_factory: SessionFactory,
) -> None:
    start = datetime(2026, 6, 10, 3, tzinfo=UTC)
    async with session_factory() as session, session.begin():
        session.add(
            BleNight(
                wake_date=date(2026, 6, 10),
                metrics_version=V,
                decoder_version="decoder@1",
                sleep_start=start,
                sleep_end=start + timedelta(hours=8, seconds=-1),
                seconds_recorded=25_920,
            )
        )
        session.add(
            MetricValue(
                day=date(2026, 6, 10),
                metric="asleep_hours",
                version=V,
                value=7.2,
                basis_seconds=25_920,
                decoder_version="decoder@1",
            )
        )
        for i in range(8 * 60):
            session.add(minute(start + timedelta(minutes=i), 55.0))
    efficiency = await derived(session_factory, "sleep_efficiency")
    assert efficiency[date(2026, 6, 10)] == pytest.approx(90.0)


async def test_regularity_is_the_spread_of_the_sleep_midpoint(
    session_factory: SessionFactory,
) -> None:
    starts = [0, 10, 20, 30, 40]  # minutes later each night; every night ends at 07:00
    async with session_factory() as session, session.begin():
        await session.merge(AppConfig(id=1, local_timezone="America/New_York"))
        for i, later in enumerate(starts):
            day = date(2026, 6, 6) + timedelta(days=i)
            end = datetime(day.year, day.month, day.day, 11, tzinfo=UTC)  # 07:00 in New York
            session.add(
                BleNight(
                    wake_date=day,
                    metrics_version=V,
                    decoder_version="decoder@1",
                    sleep_start=end - timedelta(hours=8) + timedelta(minutes=later),
                    sleep_end=end,
                    seconds_recorded=25_000,
                )
            )
    regularity = await derived(session_factory, "midpoint_sd_minutes")
    # Midpoints 03:00, 03:05, ... 03:20: half of each night's later start.
    assert regularity[date(2026, 6, 10)] == pytest.approx(statistics.stdev([0, 5, 10, 15, 20]))
    assert date(2026, 6, 9) not in regularity  # only 4 nights by then
