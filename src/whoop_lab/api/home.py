"""The home page's numbers: how am I today, at a glance.

Everything comes from the stored metrics (`all_metric_values`, see `registry`) under the
current metrics version. Rings and colours follow fixed, documented rules:

- Sleep: hours asleep against the recommended 7 or more for adults (Watson et al.
  2015). Good from 7 h, fair from 6 h.
- Recovery: the Recovery z-score as a percentile of a normal distribution (a standard
  conversion, no weights). Good in the top third, fair in the middle third.
- Activity: active minutes over the last 7 full days against WHO's 150 a week (Bull et
  al. 2020). Good from 150, fair from 75.

The health check compares last night with published ranges for adults at rest: resting
heart rate at most 100 bpm (lower is common in fit people), breathing 12 to 20 a minute,
blood oxygen 95% or more, sleep 7 h or more, and skin temperature within 2 standard
deviations of your previous 30 nights. Not medical advice.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from whoop_lab.ble.metrics import METRICS_VERSION

Tone = Literal["good", "fair", "low", "none"]
STALE_HOURS = 36
WEEKLY_ACTIVE_MINUTES = 150  # WHO's lower guideline for adults
SLEEP_HOURS = 7.0  # recommended minimum for adults


@dataclass(frozen=True)
class Ring:
    label: str
    value: str
    detail: str
    fraction: float  # 0 to 1: how much of the ring is filled
    tone: Tone
    trend: str = ""  # SVG polyline points for the last 7 days, empty if too few


@dataclass(frozen=True)
class Check:
    label: str
    value: str
    reference: str
    ok: bool | None  # None when there is no value


@dataclass(frozen=True)
class Home:
    day: date | None
    previous: date | None
    following: date | None
    rings: list[Ring] = field(default_factory=list)
    strain: str = "no data"
    strain_note: str = ""
    checks: list[Check] = field(default_factory=list)
    synced: str = "never"
    stale: bool = True
    battery: int | None = None

    @property
    def checks_ok(self) -> int:
        return sum(1 for c in self.checks if c.ok)

    @property
    def checks_known(self) -> int:
        return sum(1 for c in self.checks if c.ok is not None)


def percentile(z: float) -> float:
    """Where z falls in a standard normal distribution, from 0 to 100."""
    return 50 * (1 + math.erf(z / math.sqrt(2)))


def tone(value: float | None, good: float, fair: float) -> Tone:
    if value is None:
        return "none"
    return "good" if value >= good else "fair" if value >= fair else "low"


def trend(values: Sequence[float | None]) -> str:
    """SVG polyline points in a 70 x 20 box, oldest left; gaps are skipped."""
    known = [(i, v) for i, v in enumerate(values) if v is not None]
    if len(known) < 2:
        return ""
    low = min(v for _, v in known)
    span = (max(v for _, v in known) - low) or 1.0
    step = 70 / max(len(values) - 1, 1)
    return " ".join(f"{i * step:.1f},{18 - (v - low) / span * 16:.1f}" for i, v in known)


def hours(value: float) -> str:
    whole = int(value)
    return f"{whole} h {round((value - whole) * 60):02d}"


def ago(then: datetime, now: datetime) -> str:
    seconds = (now - then).total_seconds()
    if seconds < 3600:
        return f"{max(int(seconds // 60), 1)} min ago"
    if seconds < 48 * 3600:
        return f"{int(seconds // 3600)} h ago"
    return f"{int(seconds // 86400)} days ago"


async def _series(session: AsyncSession, metric: str, first: date, last: date) -> dict[date, float]:
    rows = await session.execute(
        text(
            "SELECT day, value FROM all_metric_values "
            "WHERE metric = :metric AND version = :version AND day BETWEEN :first AND :last"
        ),
        {"metric": metric, "version": METRICS_VERSION, "first": first, "last": last},
    )
    return {row.day: row.value for row in rows}


def _days(last: date, count: int) -> list[date]:
    return [last - timedelta(days=count - 1 - i) for i in range(count)]


async def build_home(
    session: AsyncSession, requested: date | None, now: datetime | None = None
) -> Home:
    now = now or datetime.now(UTC)
    bounds = (
        await session.execute(
            text(
                "SELECT min(wake_date) AS first, max(wake_date) AS last FROM ble_nights "
                "WHERE metrics_version = :version"
            ),
            {"version": METRICS_VERSION},
        )
    ).one()
    newest = await session.scalar(text("SELECT max(minute) FROM ble_minutes"))
    battery = await session.scalar(
        text(
            "SELECT (payload->>'soc_percent')::float FROM ble_events "
            "WHERE event = 3 AND payload ? 'soc_percent' ORDER BY occurred_at DESC LIMIT 1"
        )
    )
    synced = ago(newest, now) if newest else "never"
    stale = newest is None or (now - newest) > timedelta(hours=STALE_HOURS)
    if bounds.last is None:
        return Home(None, None, None, synced=synced, stale=stale)

    day = min(max(requested or bounds.last, bounds.first), bounds.last)
    week = _days(day, 7)
    month = _days(day - timedelta(days=1), 30)
    values: dict[str, dict[date, float]] = {}
    for metric in (
        "asleep_hours",
        "recovery",
        "active_minutes",
        "strain",
        "resting_hr_median",
        "respiratory_rate",
        "spo2_mean",
        "skin_temp_mean_c",
    ):
        values[metric] = await _series(session, metric, month[0], day)

    def at(metric: str, when: date) -> float | None:
        return values[metric].get(when)

    sleep = at("asleep_hours", day)
    z = at("recovery", day)
    recovery = percentile(z) if z is not None else None
    # Active minutes are keyed by the wake-up that starts the day, so the last full
    # day before this morning is `day - 1`: the week is the 7 full days before it.
    active_days = _days(day - timedelta(days=1), 7)
    active = [at("active_minutes", d) for d in active_days]
    active_total = sum(v for v in active if v is not None)
    known_active = sum(1 for v in active if v is not None)

    rings = [
        Ring(
            "Sleep",
            hours(sleep) if sleep is not None else "—",
            f"of {SLEEP_HOURS:.0f} h recommended",
            min((sleep or 0) / SLEEP_HOURS, 1.0),
            tone(sleep, SLEEP_HOURS, 6.0),
            trend([at("asleep_hours", d) for d in week]),
        ),
        Ring(
            "Recovery",
            f"{recovery:.0f}" if recovery is not None else "—",
            "vs your last 7 nights" if recovery is not None else "needs 5 nights of HRV",
            (recovery or 0) / 100,
            tone(recovery, 200 / 3, 100 / 3),
            trend([percentile(v) if (v := at("recovery", d)) is not None else None for d in week]),
        ),
        Ring(
            "Activity",
            f"{active_total:.0f}" if known_active else "—",
            f"of {WEEKLY_ACTIVE_MINUTES} min this week"
            + (f" ({known_active} of 7 days recorded)" if 0 < known_active < 7 else ""),
            min(active_total / WEEKLY_ACTIVE_MINUTES, 1.0),
            tone(active_total if known_active else None, WEEKLY_ACTIVE_MINUTES, 75),
            trend(active),
        ),
    ]

    yesterday = at("strain", day - timedelta(days=1))
    earlier = [v for d in month[:-1] if (v := at("strain", d)) is not None]
    usual = statistics.median(earlier) if len(earlier) >= 5 else None
    strain_note = ""
    if yesterday is not None and usual:
        ratio = yesterday / usual
        strain_note = (
            "harder than usual"
            if ratio > 1.25
            else "lighter than usual"
            if ratio < 0.75
            else "usual"
        ) + f" (usual {usual:.0f})"

    skin = at("skin_temp_mean_c", day)
    skin_history = [v for d in month if d != day and (v := at("skin_temp_mean_c", d)) is not None]
    skin_ok: bool | None = None
    if skin is not None and len(skin_history) >= 7:
        mean, sd = statistics.fmean(skin_history), statistics.stdev(skin_history)
        skin_ok = abs(skin - mean) <= 2 * sd

    def check(label: str, value: float | None, fmt: str, reference: str, ok: bool | None) -> Check:
        return Check(label, fmt.format(value) if value is not None else "—", reference, ok)

    rhr, breath, oxygen = (
        at("resting_hr_median", day),
        at("respiratory_rate", day),
        at("spo2_mean", day),
    )
    checks = [
        check(
            "Resting heart rate",
            rhr,
            "{:.0f} bpm",
            "100 or less",
            None if rhr is None else rhr <= 100,
        ),
        check(
            "Breathing",
            breath,
            "{:.1f} /min",
            "12 to 20",
            None if breath is None else 12 <= breath <= 20,
        ),
        check(
            "Blood oxygen",
            oxygen,
            "{:.0f}%",
            "95% or more",
            None if oxygen is None else oxygen >= 95,
        ),
        check(
            "Sleep",
            sleep,
            "{:.1f} h",
            "7 h or more",
            None if sleep is None else sleep >= SLEEP_HOURS,
        ),
        check("Skin temperature", skin, "{:.1f} °C", "within your usual range", skin_ok),
    ]

    return Home(
        day=day,
        previous=day - timedelta(days=1) if day > bounds.first else None,
        following=day + timedelta(days=1) if day < bounds.last else None,
        rings=rings,
        strain=f"{yesterday:.0f}" if yesterday is not None else "no data",
        strain_note=strain_note,
        checks=checks,
        synced=synced,
        stale=stale,
        battery=round(battery) if battery is not None else None,
    )


def ring_svg(ring: Ring) -> dict[str, Any]:
    """Geometry for a ring of radius 44: its circumference and how much of it stays
    empty (the dash offset the fill animates to)."""
    circumference = 2 * math.pi * 44
    return {
        "circumference": f"{circumference:.1f}",
        "offset": f"{circumference * (1 - ring.fraction):.1f}",
    }
