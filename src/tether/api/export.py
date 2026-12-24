"""Last night's sleep and vitals as JSON, for an Apple Shortcut that writes them into Apple
Health (HealthKit has no server API: only the phone can write to it).

Only values with a matching Health type are given. HRV is left out: Health's type is SDNN,
ours is RMSSD. Recovery, Strain and activity have no Health type. Steps are left out: the
phone counts its own.

A night is given only on its wake date, so a Shortcut run once a day writes each night once.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from tether.pipeline.metrics import METRICS_VERSION

VALUES = {
    "resting_heart_rate": "resting_hr_median",
    "respiratory_rate": "respiratory_rate",
    "blood_oxygen": "spo2_mean",
}


async def build_export(session: AsyncSession, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    zone = ZoneInfo(await session.scalar(text("SELECT local_timezone FROM app_config")))
    today = now.astimezone(zone).date()
    night = (
        await session.execute(
            text(
                "SELECT sleep_start, sleep_end FROM ble_nights "
                "WHERE wake_date = :day AND metrics_version = :version"
            ),
            {"day": today, "version": METRICS_VERSION},
        )
    ).one_or_none()
    if night is None:
        return {"night": None}
    rows = await session.execute(
        text(
            "SELECT metric, value FROM all_metric_values "
            "WHERE day = :day AND version = :version AND metric = ANY(:metrics)"
        ),
        {"day": today, "version": METRICS_VERSION, "metrics": [*VALUES.values(), "asleep_hours"]},
    )
    found = {row.metric: row.value for row in rows}
    return {
        "night": today.isoformat(),
        "sleep_start": night.sleep_start.astimezone(zone).isoformat(timespec="minutes"),
        "sleep_end": night.sleep_end.astimezone(zone).isoformat(timespec="minutes"),
        "asleep_hours": _round(found.get("asleep_hours"), 2),
        **{name: _round(found.get(metric), 1) for name, metric in VALUES.items()},
    }


def _round(value: float | None, digits: int) -> float | None:
    return None if value is None else round(value, digits)
