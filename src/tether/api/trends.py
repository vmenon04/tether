"""The trends page's numbers: each everyday metric over the last 7, 30 or 90 days.

Values come from `all_metric_values` under the current metrics version, and labels,
units and decimals from the registry, so a metric added to `TRENDS` needs no template
change. Recovery is shown as on the Today page, as a percentile of its z-score. The
reference line is the mean of the last 30 nights that have a value. Missing nights are
gaps: a line is drawn only between consecutive days. On ranges longer than a week the
main line is a 7-night trailing mean (drawn where at least 4 of the 7 nights have a
value), with each night's value faint behind it.

Grafana keeps the detailed, per-minute and data-health views.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from tether.api.home import hours, percentile
from tether.pipeline.metrics import METRICS_VERSION
from tether.pipeline.registry import METRICS

RANGES = (7, 30, 90)
DEFAULT_RANGE = 30
REFERENCE_NIGHTS = 30
SMOOTH_NIGHTS, SMOOTH_MINIMUM = 7, 4
# Day totals whose newest day is still running (today so far, migration 0019): their
# charts end yesterday, as the Today page shows yesterday's Strain and steps.
DAY_SO_FAR = frozenset({"strain", "steps", "active_minutes"})
# The everyday metrics, in page order: the headline scores, then body and activity.
TRENDS = (
    "recovery",
    "strain",
    "asleep_hours",
    "rmssd_sleep_ms",
    "resting_hr_median",
    "respiratory_rate",
    "skin_temp_mean_c",
    "spo2_mean",
    "steps",
    "active_minutes",
)
# Chart box: WIDTH x HEIGHT, values drawn between TOP and BOTTOM.
WIDTH, HEIGHT, TOP, BOTTOM = 300.0, 70.0, 6.0, 64.0
# How values are written, as on the Today page; others use the registry's decimals.
FORMATS = {
    "recovery": "{:.0f}",
    "strain": "{:.0f}",
    "rmssd_sleep_ms": "{:.0f} ms",
    "resting_hr_median": "{:.0f} bpm",
    "respiratory_rate": "{:.1f} /min",
    "skin_temp_mean_c": "{:.1f} °C",
    "spo2_mean": "{:.0f}%",
    "steps": "{:,.0f}",
    "active_minutes": "{:.0f} min",
}
# Plainer names than the registry's, as on the Today page.
LABELS = {"respiratory_rate": "Breathing"}


@dataclass(frozen=True)
class Trend:
    key: str
    label: str
    headline: bool
    latest: str  # the newest value in the range, formatted; "—" if none
    average: str  # the mean over the range, formatted; "" if none
    reference: str  # the 30-night mean, formatted; "" if none
    lines: list[str]  # SVG polyline points, one per run of consecutive days
    dots: list[tuple[float, float]]  # nights with no neighbour, drawn as points
    smooth: list[str]  # the 7-night mean's runs; empty on the 7-day range
    reference_y: float | None
    known: int  # days in the range with a value
    days: int
    to_yesterday: bool = False  # a day total that ends at yesterday, not last night


@dataclass(frozen=True)
class Trends:
    last: date | None
    days: int
    trends: list[Trend]

    @property
    def first(self) -> date | None:
        return self.last - timedelta(days=self.days - 1) if self.last else None


def display(key: str, value: float) -> float:
    """The value as the page shows it: Recovery as a percentile, others as stored."""
    return percentile(value) if key == "recovery" else value


def formatted(key: str, value: float) -> str:
    metric = METRICS[key]
    if metric.unit == "h":
        return hours(value)
    return FORMATS.get(key, f"{{:.{metric.decimals}f}} {metric.unit}").format(value)


def build_trend(key: str, values: dict[date, float], last: date, days: int) -> Trend:
    """One metric's chart over `days` days ending at `last` (the day before for a day
    total still running); `values` may hold earlier days too, for the reference and the
    7-night mean."""
    metric = METRICS[key]
    if key in DAY_SO_FAR:
        last -= timedelta(days=1)
    window = [last - timedelta(days=days - 1 - i) for i in range(days)]
    shown = {d: display(key, values[d]) for d in window if d in values}
    earlier = sorted((d for d in values if d <= last), reverse=True)[:REFERENCE_NIGHTS]
    reference = statistics.fmean(display(key, values[d]) for d in earlier) if earlier else None

    smoothed: dict[date, float] = {}
    if days > SMOOTH_NIGHTS:
        for day in window:
            week = [
                display(key, values[d])
                for n in range(SMOOTH_NIGHTS)
                if (d := day - timedelta(days=n)) in values
            ]
            if len(week) >= SMOOTH_MINIMUM:
                smoothed[day] = statistics.fmean(week)

    # Every line drawn sets the scale, so none leaves the box.
    scale = [*shown.values(), *smoothed.values(), *([reference] if reference is not None else [])]
    low, high = (min(scale), max(scale)) if scale else (0.0, 1.0)
    if high - low < 1e-9:
        low, high = low - 1, high + 1

    def xy(index: int, value: float) -> tuple[float, float]:
        x = WIDTH * index / max(days - 1, 1)
        y = BOTTOM - (value - low) / (high - low) * (BOTTOM - TOP)
        return round(x, 1), round(y, 1)

    def runs(series: dict[date, float]) -> list[list[tuple[float, float]]]:
        found: list[list[tuple[float, float]]] = []
        previous = False
        for index, day in enumerate(window):
            if day in series:
                point = xy(index, series[day])
                if previous:
                    found[-1].append(point)
                else:
                    found.append([point])
            previous = day in series
        return found

    nightly = runs(shown)

    newest = max(shown) if shown else None
    return Trend(
        key=key,
        label=LABELS.get(key, metric.label),
        headline=metric.tier == "headline",
        latest=formatted(key, shown[newest]) if newest else "—",
        average=formatted(key, statistics.fmean(shown.values())) if shown else "",
        reference=formatted(key, reference) if reference is not None else "",
        lines=[points(run) for run in nightly if len(run) > 1],
        dots=[run[0] for run in nightly if len(run) == 1],
        smooth=[points(run) for run in runs(smoothed) if len(run) > 1],
        reference_y=xy(0, reference)[1] if reference is not None else None,
        known=len(shown),
        days=days,
        to_yesterday=key in DAY_SO_FAR,
    )


def points(run: list[tuple[float, float]]) -> str:
    return " ".join(f"{x},{y}" for x, y in run)


async def build_trends(session: AsyncSession, days: int) -> Trends:
    days = days if days in RANGES else DEFAULT_RANGE
    last = await session.scalar(
        text("SELECT max(wake_date) FROM ble_nights WHERE metrics_version = :version"),
        {"version": METRICS_VERSION},
    )
    if last is None:
        return Trends(None, days, [])
    # Enough history for the range (a day earlier for day totals), the 7-night mean of its
    # first day and a full reference.
    first = last - timedelta(days=max(days + SMOOTH_NIGHTS, REFERENCE_NIGHTS * 2))
    rows = await session.execute(
        text(
            "SELECT metric, day, value FROM all_metric_values "
            "WHERE metric = ANY(:metrics) AND version = :version "
            "AND day BETWEEN :first AND :last"
        ),
        {"metrics": list(TRENDS), "version": METRICS_VERSION, "first": first, "last": last},
    )
    values: dict[str, dict[date, float]] = {key: {} for key in TRENDS}
    for row in rows:
        values[row.metric][row.day] = row.value
    return Trends(last, days, [build_trend(key, values[key], last, days) for key in TRENDS])
