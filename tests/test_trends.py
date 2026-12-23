"""The trends page: each everyday metric over 7, 30 or 90 days, with gaps. Synthetic data."""

from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest

from tests.test_home import LAST, NOW, seed
from tether.api.trends import BOTTOM, DEFAULT_RANGE, TOP, TRENDS, build_trend, build_trends
from tether.db import SessionFactory
from tether.pipeline.registry import METRICS

END = date(2026, 6, 30)


def days_before(*offsets: int) -> list[date]:
    return [END - timedelta(days=n) for n in offsets]


def test_every_trend_is_a_registered_metric() -> None:
    assert all(key in METRICS for key in TRENDS)
    assert [k for k in TRENDS if METRICS[k].tier == "headline"] == list(TRENDS[:4])


def test_missing_nights_are_gaps_not_lines() -> None:
    # Days 0-6 of a 7-day range: values on 0, 1, 2, then 4, then 6 (3 and 5 missing).
    values = dict(zip(days_before(6, 5, 4, 2, 0), (50.0, 52.0, 54.0, 51.0, 49.0), strict=True))
    trend = build_trend("rmssd_sleep_ms", values, END, 7)
    assert len(trend.lines) == 1  # days 0 to 2
    assert len(trend.lines[0].split()) == 3
    assert len(trend.dots) == 2  # day 4 and day 6 stand alone
    assert (trend.known, trend.days) == (5, 7)
    assert trend.latest == "49 ms"


def test_the_reference_is_the_last_30_nights_even_on_a_short_range() -> None:
    values = {END - timedelta(days=n): 60.0 if n < 7 else 40.0 for n in range(40)}
    trend = build_trend("resting_hr_median", values, END, 7)
    assert trend.average == "60 bpm"
    assert trend.reference == f"{(7 * 60 + 23 * 40) / 30:.0f} bpm"
    assert trend.reference_y is not None


def test_recovery_is_shown_as_a_percentile_and_sleep_in_hours() -> None:
    assert build_trend("recovery", {END: 0.0}, END, 7).latest == "50"
    assert build_trend("asleep_hours", {END: 7.5}, END, 7).latest == "7 h 30"
    yesterday = END - timedelta(days=1)
    assert build_trend("steps", {yesterday: 8123.0}, END, 7).latest == "8,123"


def test_longer_ranges_add_a_7_night_mean_where_4_nights_exist() -> None:
    values = {END - timedelta(days=n): float(n % 2) for n in range(30) if not 10 <= n <= 14}
    assert build_trend("steps", values, END, 7).smooth == []
    trend = build_trend("steps", values, END, 30)
    # The 5 missing nights leave windows with fewer than 4 nights: two runs of the mean.
    assert len(trend.smooth) == 2
    assert len(trend.lines) == 2


def test_the_mean_of_the_first_day_uses_the_nights_before_the_range() -> None:
    values = {END - timedelta(days=n): 50.0 for n in range(120)}
    trend = build_trend("rmssd_sleep_ms", values, END, 90)
    assert len(trend.smooth) == 1
    assert len(trend.smooth[0].split()) == 90  # from the very first day


def test_every_line_stays_inside_the_box() -> None:
    # Nights before a 30-day range far higher than any inside it.
    values = {END - timedelta(days=n): 200.0 if n >= 30 else 50.0 + n % 3 for n in range(40)}
    trend = build_trend("rmssd_sleep_ms", values, END, 30)
    ys = [float(p.split(",")[1]) for line in trend.smooth + trend.lines for p in line.split()]
    assert all(TOP <= y <= BOTTOM for y in ys)


def test_day_totals_end_yesterday_not_on_the_day_so_far() -> None:
    values = {END: 412.0, END - timedelta(days=1): 9800.0}
    steps = build_trend("steps", values, END, 7)
    assert (steps.latest, steps.to_yesterday, steps.known) == ("9,800", True, 1)
    hrv = build_trend("rmssd_sleep_ms", {END: 50.0}, END, 7)
    assert (hrv.latest, hrv.to_yesterday) == ("50 ms", False)


def test_a_metric_with_no_values_says_so() -> None:
    trend = build_trend("spo2_mean", {}, END, 30)
    assert (trend.latest, trend.average, trend.lines, trend.dots, trend.smooth) == (
        "—",
        "",
        [],
        [],
        [],
    )
    assert trend.reference_y is None


async def test_trends_from_the_database(session_factory: SessionFactory) -> None:
    await seed(session_factory, NOW)
    async with session_factory() as session:
        view = await build_trends(session, 7)
        fallback = await build_trends(session, 12)
    assert (view.last, view.days, view.first) == (LAST, 7, LAST - timedelta(days=6))
    assert [t.key for t in view.trends] == list(TRENDS)
    hrv = next(t for t in view.trends if t.key == "rmssd_sleep_ms")
    assert (hrv.latest, hrv.known) == ("45 ms", 7)
    assert fallback.days == DEFAULT_RANGE


async def test_trends_with_no_nights(session_factory: SessionFactory) -> None:
    async with session_factory() as session:
        view = await build_trends(session, 30)
    assert (view.last, view.trends) == (None, [])


@pytest.mark.parametrize("query", ["", "?days=7", "?days=90", "?days=5"])
async def test_the_page_renders(
    api: httpx.AsyncClient, session_factory: SessionFactory, query: str
) -> None:
    await seed(session_factory, NOW)
    page = await api.get(f"/trends{query}")
    assert page.status_code == 200
    for text in ("Recovery", "Strain", "Sleep", "HRV", "Resting heart rate", 'href="/health"'):
        assert text in page.text
