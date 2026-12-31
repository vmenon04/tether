"""The home page: rings, health check and freshness from stored metrics. Synthetic data."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import httpx
import pytest

from tests.test_derived_metrics import minute
from tether.api.home import (
    Ring,
    Workout,
    activity_segments,
    build_home,
    percentile,
    ring_svg,
)
from tether.db import SessionFactory
from tether.models import AppConfig, BleEvent, BleMinute, BleNight, MetricValue
from tether.pipeline.metrics import METRICS_VERSION
from tether.pipeline.store import refresh_derived

LAST = date(2026, 6, 10)
NOW = datetime(2026, 6, 10, 15, tzinfo=UTC)


async def seed(session_factory: SessionFactory, newest: datetime) -> None:
    async with session_factory() as session, session.begin():
        for i in range(8):
            day = LAST - timedelta(days=7 - i)
            end = datetime(day.year, day.month, day.day, 11, tzinfo=UTC)
            session.add(
                BleNight(
                    wake_date=day,
                    metrics_version=METRICS_VERSION,
                    decoder_version="d",
                    sleep_start=end - timedelta(hours=8),
                    sleep_end=end,
                    seconds_recorded=27_000,
                )
            )
            last = day == LAST
            for metric, value in (
                ("asleep_hours", 6.5 if last else 7.5),
                ("rmssd_sleep_ms", 45.0 if last else 60.0 + i % 3),
                ("resting_hr_median", 52.0),
                ("respiratory_rate", 14.0),
                ("spo2_mean", 93.0 if last else 96.0),
                ("skin_temp_mean_c", 33.5 + 0.1 * (i % 2)),
            ):
                session.add(
                    MetricValue(
                        day=day,
                        metric=metric,
                        version=METRICS_VERSION,
                        value=value,
                        basis_seconds=27_000,
                        decoder_version="d",
                    )
                )
        session.add(
            BleMinute(
                minute=newest,
                minutes_version="ble-minutes-1",
                decoder_version="d",
                seconds_recorded=60,
                seconds_with_hr=60,
                hr_mean=60.0,
                hr_min=60,
                hr_max=60,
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
        )
        session.add(
            BleEvent(
                occurred_at=newest,
                subsec=0,
                event=3,
                event_name="BATTERY_LEVEL",
                payload={"soc_percent": 61.6},
                payload_hex="",
                decoder_version="d",
            )
        )
    await refresh_derived(session_factory)  # as the worker does after an import


async def test_the_latest_day_with_rings_and_checks(session_factory: SessionFactory) -> None:
    await seed(session_factory, NOW - timedelta(hours=3))
    async with session_factory() as session:
        home = await build_home(session, None, NOW)
    assert home.day == LAST
    assert home.following is None
    assert home.previous == LAST - timedelta(days=1)
    sleep, recovery, activity = home.rings
    assert (sleep.value, sleep.tone) == ("6 h 30", "fair")
    assert recovery.tone == "low"  # 45 ms after a week around 61
    # The day so far counts (migration 0019): its one minute is the highest recorded, so
    # vigorous, and counts twice.
    assert activity.value == "2"
    assert activity.detail == "of 150 a week, 1 of 7 days recorded"
    vitals = {v.label: v for v in home.vitals}
    assert {label: v.in_range for label, v in vitals.items()} == {
        "HRV": None,  # no population range applies to this measurement
        "Resting heart rate": True,
        "Breathing": True,
        "Blood oxygen": False,
        "Sleep efficiency": None,  # no minutes recorded in the sleep period
        "Sleep regularity": True,  # every night ends at the same time
        "Skin temperature": True,
        "Steps, yesterday": None,  # no steps recorded
    }
    assert [v.label for v in home.vitals_flagged] == ["HRV", "Blood oxygen"]
    assert len(home.vitals_rest) == 6
    hrv = vitals["HRV"]
    assert (hrv.value, hrv.arrow, hrv.good) == ("45 ms", "down", False)
    assert vitals["Blood oxygen"].arrow == "down"  # 93 after a week of 96
    assert len(home.week) == 7
    assert home.week[-1].recovery is not None
    assert (home.synced, home.stale, home.battery) == ("3 h ago", False, 62)


async def test_yesterdays_workouts(session_factory: SessionFactory) -> None:
    async with session_factory() as session, session.begin():
        await session.merge(AppConfig(id=1, local_timezone="America/New_York", hr_max_estimate=200))
        start = datetime(2026, 6, 9, 21, 5, tzinfo=UTC)  # 17:05 on 9 June in New York
        for i in range(12):
            session.add(minute(start + timedelta(minutes=i), 140.0))  # 70%: zone 3
    await seed(session_factory, NOW - timedelta(hours=3))
    async with session_factory() as session:
        home = await build_home(session, None, NOW)
    assert home.workouts == [Workout("17:05", "17:17", 12, 140, 36)]


async def test_an_earlier_day_and_stale_data(session_factory: SessionFactory) -> None:
    await seed(session_factory, NOW - timedelta(days=3))
    async with session_factory() as session:
        home = await build_home(session, LAST - timedelta(days=2), NOW)
    assert home.day == LAST - timedelta(days=2)
    assert home.following == LAST - timedelta(days=1)
    assert home.stale
    assert home.synced == "3 days ago"
    recovery = home.rings[1]  # an ordinary night, with 5 nights before it
    assert (recovery.tone, recovery.detail) == ("good", "vs last 10 nights")
    assert home.chart()["recovery_low"] == pytest.approx(15.87, abs=0.01)


async def test_no_data_yet(session_factory: SessionFactory) -> None:
    async with session_factory() as session:
        home = await build_home(session, None, NOW)
    assert home.day is None
    assert home.rings == []
    assert home.stale


@pytest.mark.parametrize(("z", "expected"), [(0.0, 50.0), (-1.0, 15.87), (1.96, 97.5)])
def test_recovery_percentile(z: float, expected: float) -> None:
    assert percentile(z) == pytest.approx(expected, abs=0.01)


async def test_the_page_renders(api: httpx.AsyncClient, session_factory: SessionFactory) -> None:
    await seed(session_factory, NOW)
    page = await api.get("/")
    assert page.status_code == 200
    for text in ("Sleep", "Recovery", "Activity", "Vitals", "Strain"):
        assert text in page.text
    assert page.text.count('class="track low"') == 1  # Recovery, after the low last night
    assert (await api.get("/?day=2026-06-05")).status_code == 200
    assert (await api.get("/health", follow_redirects=False)).status_code == 302


def test_activity_segments_count_vigorous_twice() -> None:
    assert activity_segments(75, 0) == ((0.5, "light"), (0.0, "full"))
    (moderate_share, light), (vigorous_share, full) = activity_segments(50, 25)
    assert (light, full) == ("light", "full")
    assert (moderate_share, vigorous_share) == pytest.approx((1 / 3, 1 / 3))
    # Over target: both scaled down so the ring is exactly full, in proportion.
    moderate, vigorous = activity_segments(200, 100)
    assert moderate[0] + vigorous[0] == pytest.approx(1.0)
    assert moderate[0] == pytest.approx(0.5)


def test_ring_segments_follow_each_other() -> None:
    ring = Ring("Activity", "123", "", 0.82, "fair", segments=activity_segments(73, 25))
    first, second = ring_svg(ring)
    assert first["rotate"] == "-90.0"  # starts at the top
    assert float(second["rotate"]) == pytest.approx(-90 + 360 * 73 / 150, abs=0.1)
