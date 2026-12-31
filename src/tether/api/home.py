"""The home page's numbers: how am I today, at a glance.

Everything comes from the stored metrics (`all_metric_values`, see `registry`) under the
current metrics version. Rings and colours follow fixed, documented rules:

- Sleep: hours asleep against the recommended 7 or more for adults (Watson et al.
  2015). Good from 7 h, fair from 6 h.
- Recovery: the Recovery z-score as a percentile of a normal distribution (a standard
  conversion, no weights). Low from one standard deviation below your previous 10
  nights, the one threshold HRV-guided training uses for a single day (Kiviniemi et al.
  2007); good otherwise.
- Activity: active minutes over the last 7 days, today so far included, against WHO's
  150 a week (Bull et al. 2020). Good from 150, fair from 75.

Vitals compare last night with your previous 30 nights (an arrow when the difference is
more than half their standard deviation, the smallest change worth noticing in HRV
monitoring) and with published ranges for adults at rest: resting heart rate at most
100 bpm (lower is common in fit people), breathing 12 to 20 a minute, blood oxygen 95%
or more, and skin temperature within 2 standard deviations of your previous 30 nights.
Sleep efficiency is compared with 85% or more (Ohayon et al. 2017) and sleep
regularity, the spread of the sleep midpoint over the last 7 nights, with under 30
minutes (Chung et al. 2021). Steps are compared with the 8,000 to 10,000 a day at which
the benefit for adults under 60 levels off (Paluch et al. 2022). Not medical advice.

Workouts are yesterday's bouts of raised heart rate (`ble_workouts`, migration 0015).
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from tether.config import Settings
from tether.pipeline.metrics import METRICS_VERSION

Tone = Literal["good", "fair", "low", "none"]
# When the band's data counts as old, unless BAND_STALE_HOURS says otherwise.
STALE_HOURS = Settings.model_fields["band_stale_hours"].default
WEEKLY_ACTIVE_MINUTES = 150  # WHO's lower guideline for adults
SLEEP_HOURS = 7.0  # recommended minimum for adults


@dataclass(frozen=True)
class Ring:
    label: str
    value: str
    detail: str
    fraction: float  # 0 to 1: how much of the ring is filled
    tone: Tone
    # A key under the ring, one entry per segment: (text, shade), e.g. "64 moderate".
    keys: tuple[tuple[str, str], ...] = ()
    # Ring segments as (share of the whole ring, shade), drawn one after another; empty
    # means a single segment of `fraction`. Shades: "light" or "full".
    segments: tuple[tuple[float, str], ...] = ()


@dataclass(frozen=True)
class Vital:
    label: str
    value: str
    average: str  # the previous 30 nights' mean, formatted
    arrow: Literal["up", "down", "flat", ""]
    good: bool | None  # whether the arrow's direction is good news, None if neutral
    in_range: bool | None
    reference: str


@dataclass(frozen=True)
class WeekDay:
    label: str  # "Mon"
    recovery: float | None  # percentile
    strain: float | None


@dataclass(frozen=True)
class Workout:
    start: str  # "15:01", local
    end: str
    minutes: int
    hr_mean: int
    trimp: int  # Strain points


@dataclass(frozen=True)
class Numbers:
    """The page's main values before they are formatted, for `/api/today`."""

    asleep_hours: float | None = None
    hrv_ms: float | None = None
    resting_hr_bpm: float | None = None
    recovery: float | None = None  # percentile
    strain_yesterday: float | None = None
    steps_yesterday: float | None = None
    active_minutes: float | None = None  # of the day itself, so far if it is still running


@dataclass(frozen=True)
class Home:
    day: date | None
    previous: date | None
    following: date | None
    rings: list[Ring] = field(default_factory=list)
    strain: str = "no data"
    strain_note: str = ""
    vitals: list[Vital] = field(default_factory=list)
    week: list[WeekDay] = field(default_factory=list)
    workouts: list[Workout] = field(default_factory=list)
    synced: str = "never"
    stale: bool = True
    battery: int | None = None
    battery_at: datetime | None = None
    newest: datetime | None = None  # the newest minute received
    numbers: Numbers = Numbers()

    @property
    def vitals_flagged(self) -> list[Vital]:
        """Vitals worth a look: outside their range, or moved the wrong way."""
        return [v for v in self.vitals if v.in_range is False or v.good is False]

    @property
    def vitals_rest(self) -> list[Vital]:
        return [v for v in self.vitals if v not in self.vitals_flagged]

    def chart(self) -> dict[str, Any]:
        """The 7-day chart in a 300 x 118 box, oldest left: Recovery (0-100) as a line of
        points, Strain (scaled to the week's highest) as bars from the baseline at y 96."""
        top = max((d.strain for d in self.week if d.strain is not None), default=1.0) or 1.0
        xs = [20 + i * 260 / max(len(self.week) - 1, 1) for i in range(len(self.week))]

        def points(values: list[float | None], scale: float) -> list[tuple[float, float, float]]:
            return [
                (x, 96 - v / scale * 84, v)
                for x, v in zip(xs, values, strict=True)
                if v is not None
            ]

        recovery = points([d.recovery for d in self.week], 100.0)
        strain = points([d.strain for d in self.week], top)
        return {
            "labels": list(zip(xs, [d.label for d in self.week], strict=True)),
            "recovery": recovery,
            "recovery_low": LOW_RECOVERY,
            "strain": strain,
            "recovery_line": " ".join(f"{x:.1f},{y:.1f}" for x, y, _ in recovery),
        }


def percentile(z: float) -> float:
    """Where z falls in a standard normal distribution, from 0 to 100."""
    return 50 * (1 + math.erf(z / math.sqrt(2)))


LOW_RECOVERY = percentile(-1.0)  # one standard deviation below the baseline


def tone(value: float | None, good: float, fair: float) -> Tone:
    if value is None:
        return "none"
    return "good" if value >= good else "fair" if value >= fair else "low"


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


async def _series(
    session: AsyncSession, metrics: Sequence[str], first: date, last: date
) -> dict[str, dict[date, float]]:
    """Every value of these metrics between two days, in one query."""
    rows = await session.execute(
        text(
            "SELECT metric, day, value FROM all_metric_values "
            "WHERE metric = ANY(:metrics) AND version = :version "
            "AND day BETWEEN :first AND :last"
        ),
        {"metrics": list(metrics), "version": METRICS_VERSION, "first": first, "last": last},
    )
    found: dict[str, dict[date, float]] = {metric: {} for metric in metrics}
    for row in rows:
        found[row.metric][row.day] = row.value
    return found


def _days(last: date, count: int) -> list[date]:
    return [last - timedelta(days=count - 1 - i) for i in range(count)]


async def build_home(
    session: AsyncSession,
    requested: date | None,
    now: datetime | None = None,
    stale_hours: float = STALE_HOURS,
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
    reading = (
        await session.execute(
            text(
                "SELECT (payload->>'soc_percent')::float AS percent, occurred_at FROM ble_events "
                "WHERE event = 3 AND payload ? 'soc_percent' ORDER BY occurred_at DESC LIMIT 1"
            )
        )
    ).one_or_none()
    battery = round(reading.percent) if reading else None
    battery_at = reading.occurred_at if reading else None
    synced = ago(newest, now) if newest else "never"
    stale = newest is None or (now - newest) > timedelta(hours=stale_hours)
    if bounds.last is None:
        return Home(
            None,
            None,
            None,
            synced=synced,
            stale=stale,
            battery=battery,
            battery_at=battery_at,
            newest=newest,
        )

    day = min(max(requested or bounds.last, bounds.first), bounds.last)
    week = _days(day, 7)
    month = _days(day - timedelta(days=1), 30)
    values = await _series(
        session,
        (
            "asleep_hours",
            "recovery",
            "active_minutes",
            "strain",
            "resting_hr_median",
            "respiratory_rate",
            "spo2_mean",
            "skin_temp_mean_c",
            "rmssd_sleep_ms",
            "steps",
            "moderate_minutes",
            "vigorous_minutes",
            "sleep_efficiency",
            "midpoint_sd_minutes",
        ),
        month[0],
        day,
    )

    def at(metric: str, when: date) -> float | None:
        return values[metric].get(when)

    sleep = at("asleep_hours", day)
    z = at("recovery", day)
    recovery = percentile(z) if z is not None else None
    # Active minutes are keyed by the wake-up that starts the day; the latest day counts
    # up to the newest record (migration 0019), so the week is today so far and the 6
    # full days before it.
    active_days = _days(day, 7)
    active = [at("active_minutes", d) for d in active_days]
    active_total = sum(v for v in active if v is not None)
    known_active = sum(1 for v in active if v is not None)
    moderate = sum(v for d in active_days if (v := at("moderate_minutes", d)) is not None)
    vigorous = sum(v for d in active_days if (v := at("vigorous_minutes", d)) is not None)

    rings = [
        Ring(
            "Sleep",
            hours(sleep) if sleep is not None else "—",
            f"of {SLEEP_HOURS:.0f} h",
            min((sleep or 0) / SLEEP_HOURS, 1.0),
            tone(sleep, SLEEP_HOURS, 6.0),
        ),
        Ring(
            "Recovery",
            f"{recovery:.0f}" if recovery is not None else "—",
            "vs last 10 nights" if recovery is not None else "needs 5 nights of HRV",
            (recovery or 0) / 100,
            "none" if recovery is None else "low" if recovery < LOW_RECOVERY else "good",
        ),
        Ring(
            "Activity",
            f"{active_total:.0f}" if known_active else "—",
            f"of {WEEKLY_ACTIVE_MINUTES} a week"
            + (f", {known_active} of 7 days recorded" if 0 < known_active < 7 else ""),
            min(active_total / WEEKLY_ACTIVE_MINUTES, 1.0),
            tone(active_total if known_active else None, WEEKLY_ACTIVE_MINUTES, 75),
            ((f"{moderate:.0f} moderate", "light"), (f"{vigorous:.0f} vigorous", "full"))
            if known_active
            else (),
            activity_segments(moderate, vigorous) if known_active else (),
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

    def vital(
        label: str,
        metric: str,
        when: date,
        fmt: str,
        better: Literal["up", "down", ""],
        reference: str,
        in_range: Callable[[float, list[float]], bool | None],
    ) -> Vital:
        value = at(metric, when)
        history = [v for d in month if d != when and (v := at(metric, d)) is not None]
        mean = statistics.fmean(history) if history else None
        arrow: Literal["up", "down", "flat", ""] = ""
        if value is not None and mean is not None and len(history) >= 7:
            sd = statistics.stdev(history)
            arrow = "flat" if abs(value - mean) <= 0.5 * sd else "up" if value > mean else "down"
        good = None if not better or arrow in ("", "flat") else arrow == better
        return Vital(
            label,
            fmt.format(value) if value is not None else "—",
            fmt.format(mean) if mean is not None else "",
            arrow,
            good,
            None if value is None else in_range(value, history),
            reference,
        )

    def usual_band(value: float, history: list[float]) -> bool | None:
        if len(history) < 7:
            return None
        return abs(value - statistics.fmean(history)) <= 2 * statistics.stdev(history)

    vitals = [
        vital("HRV", "rmssd_sleep_ms", day, "{:.0f} ms", "up", "vs your usual", lambda v, h: None),
        vital(
            "Resting heart rate",
            "resting_hr_median",
            day,
            "{:.0f} bpm",
            "down",
            "100 or less",
            lambda v, h: v <= 100,
        ),
        vital(
            "Breathing",
            "respiratory_rate",
            day,
            "{:.1f} /min",
            "",
            "12 to 20",
            lambda v, h: 12 <= v <= 20,
        ),
        vital(
            "Blood oxygen", "spo2_mean", day, "{:.0f}%", "up", "95% or more", lambda v, h: v >= 95
        ),
        vital(
            "Sleep efficiency",
            "sleep_efficiency",
            day,
            "{:.0f}%",
            "up",
            "85% or more",
            lambda v, h: v >= 85,
        ),
        vital(
            "Sleep regularity",
            "midpoint_sd_minutes",
            day,
            "±{:.0f} min",
            "down",
            "under 30 min",
            lambda v, h: v < 30,
        ),
        vital(
            "Skin temperature",
            "skin_temp_mean_c",
            day,
            "{:.1f} °C",
            "",
            "your usual range",
            usual_band,
        ),
        vital(
            "Steps, yesterday",
            "steps",
            day - timedelta(days=1),
            "{:,.0f}",
            "up",
            "8,000 to 10,000",
            lambda v, h: v >= 8000,
        ),
    ]
    workout_rows = await session.execute(
        text(
            "SELECT to_char(started_at AT TIME ZONE c.local_timezone, 'HH24:MI') AS start, "
            "to_char(ended_at AT TIME ZONE c.local_timezone, 'HH24:MI') AS end, "
            "minutes, hr_mean, trimp "
            "FROM ble_workouts CROSS JOIN app_config c WHERE day = :day ORDER BY started_at"
        ),
        {"day": day - timedelta(days=1)},
    )
    workouts = [
        Workout(r.start, r.end, r.minutes, round(r.hr_mean), round(r.trimp)) for r in workout_rows
    ]
    week_days = [
        WeekDay(
            d.strftime("%a"),
            percentile(z) if (z := at("recovery", d)) is not None else None,
            at("strain", d),
        )
        for d in week
    ]

    return Home(
        day=day,
        previous=day - timedelta(days=1) if day > bounds.first else None,
        following=day + timedelta(days=1) if day < bounds.last else None,
        rings=rings,
        strain=f"{yesterday:.0f}" if yesterday is not None else "no data",
        strain_note=strain_note,
        vitals=vitals,
        week=week_days,
        workouts=workouts,
        synced=synced,
        stale=stale,
        battery=battery,
        battery_at=battery_at,
        newest=newest,
        numbers=Numbers(
            asleep_hours=sleep,
            hrv_ms=at("rmssd_sleep_ms", day),
            resting_hr_bpm=at("resting_hr_median", day),
            recovery=recovery,
            strain_yesterday=yesterday,
            steps_yesterday=at("steps", day - timedelta(days=1)),
            active_minutes=at("active_minutes", day),
        ),
    )


def activity_segments(moderate: float, vigorous: float) -> tuple[tuple[float, str], ...]:
    """Moderate minutes, then vigorous minutes counted twice (as WHO counts them), as
    shares of the weekly 150; scaled down together if the week is over target."""
    parts = [moderate / WEEKLY_ACTIVE_MINUTES, 2 * vigorous / WEEKLY_ACTIVE_MINUTES]
    total = sum(parts)
    if total > 1:
        parts = [p / total for p in parts]
    return ((parts[0], "light"), (parts[1], "full"))


def ring_svg(ring: Ring) -> list[dict[str, Any]]:
    """Each segment of a ring of radius 44: its drawn length, the circumference, where
    it starts (degrees, 0 at the top) and its shade. Segments follow each other."""
    circumference = 2 * math.pi * 44
    segments = ring.segments or ((ring.fraction, "full"),)
    drawn, start = [], 0.0
    for index, (share, shade) in enumerate(segments):
        if share <= 0:
            continue
        drawn.append(
            {
                "length": f"{circumference * share:.1f}",
                "circumference": f"{circumference:.1f}",
                "rotate": f"{-90 + 360 * start:.1f}",
                "shade": shade,
                "delay": f"{0.75 * index:.2f}",
            }
        )
        start += share
    return drawn
