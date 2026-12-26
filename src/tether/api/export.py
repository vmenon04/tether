"""Finished nights as JSON, for an Apple Shortcut that writes them into Apple Health
(HealthKit has no server API: only the phone can write to it).

The phone keeps the last night it wrote and asks for the ones after it, so a night drained
late is still written and a repeated run writes nothing twice.

Only values with a matching Health type are given. HRV is left out: Health's type is SDNN,
ours is RMSSD. Recovery, Strain and activity have no Health type. Steps are left out: the
phone counts its own.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from tether.pipeline.metrics import DEFAULT_PARAMS, METRICS_VERSION

VALUES = {
    "resting_heart_rate": "resting_hr_median",
    "respiratory_rate": "respiratory_rate",
    "blood_oxygen": "spo2_mean",
}

# A drain during the night stores the night so far, and a later one replaces it. A night is
# finished once the band has recorded, on the wake date, longer past the end of sleep than
# the longest gap the sleep detection bridges.
FINISHED = text(
    "SELECT n.wake_date, n.sleep_start, n.sleep_end, c.local_timezone "
    "FROM ble_nights n CROSS JOIN app_config c "
    "CROSS JOIN (SELECT max(minute) AS newest FROM ble_minutes) m "
    "WHERE n.metrics_version = :version AND m.newest >= n.sleep_end + :settled "
    "AND (m.newest AT TIME ZONE c.local_timezone)::date >= n.wake_date "
    "AND (CAST(:after AS date) IS NULL OR n.wake_date > :after) "
    "ORDER BY n.wake_date DESC LIMIT :limit"
)


async def build_export(session: AsyncSession, after: date | None = None) -> dict[str, Any]:
    """Every finished night after `after`, oldest first; only the latest without it."""
    nights = (
        await session.execute(
            FINISHED,
            {
                "version": METRICS_VERSION,
                "settled": timedelta(seconds=DEFAULT_PARAMS.spt_max_gap_s),
                "after": after,
                "limit": 1 if after is None else None,
            },
        )
    ).all()[::-1]
    rows = await session.execute(
        text(
            "SELECT day, metric, value FROM all_metric_values "
            "WHERE day = ANY(:days) AND version = :version AND metric = ANY(:metrics)"
        ),
        {
            "days": [night.wake_date for night in nights],
            "version": METRICS_VERSION,
            "metrics": list(VALUES.values()),
        },
    )
    found: dict[date, dict[str, float]] = defaultdict(dict)
    for row in rows:
        found[row.day][row.metric] = round(row.value, 1)
    return {
        "nights": [
            {
                "night": night.wake_date.isoformat(),
                "sleep_start": _local(night.sleep_start, night.local_timezone),
                "sleep_end": _local(night.sleep_end, night.local_timezone),
                **{name: found[night.wake_date].get(metric) for name, metric in VALUES.items()},
            }
            for night in nights
        ]
    }


def _local(when: datetime, zone: str) -> str:
    return when.astimezone(ZoneInfo(zone)).isoformat(timespec="seconds")
