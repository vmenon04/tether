"""Recovery, Strain and the maximum heart rate, as the views of migration 0011 define
them. Synthetic data only."""

from __future__ import annotations

import math
import statistics
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text

from whoop_lab.db import SessionFactory
from whoop_lab.models import AppConfig, BleMinute, BleNight, MetricValue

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
    async with session_factory() as session:
        rows = await session.execute(
            text("SELECT day, value FROM derived_metric_values WHERE metric = :m AND version = :v"),
            {"m": metric, "v": V},
        )
        return {row.day: row.value for row in rows}


async def test_recovery_is_hrv_against_the_previous_seven_nights(
    session_factory: SessionFactory,
) -> None:
    hrv = [60, 62, 58, 61, 59, 63, 60, 45]  # 3 to 10 June: the last night is low
    days = [date(2026, 6, 3) + timedelta(days=i) for i in range(8)]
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
    baseline = [math.log(v) for v in hrv[:7]]
    expected = (math.log(45) - statistics.fmean(baseline)) / statistics.stdev(baseline)
    assert recovery[date(2026, 6, 10)] == pytest.approx(expected)
    assert date(2026, 6, 7) not in recovery  # only 4 nights before it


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
