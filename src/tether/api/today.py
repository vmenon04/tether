"""The home page's main numbers as JSON, for a program that shows them, such as a menu-bar
app. Nothing is computed here: the values are the ones `build_home` shows, unformatted.

`SCHEMA` goes up only when a field is removed or changes meaning; new fields don't change it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from importlib.metadata import version
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from tether.api.home import build_home
from tether.config import Settings

SCHEMA = 1


async def build_today(
    session: AsyncSession, settings: Settings, now: datetime | None = None
) -> dict[str, Any]:
    """The latest night and the band's state. A missing number is null, never 0; before the
    first night, `day` is null too. `yesterday` and `today` are relative to `day`, which is
    the current date only if `is_today`."""
    now = now or datetime.now(UTC)
    home = await build_home(session, None, now, settings.band_stale_hours)
    numbers = home.numbers
    tones = {ring.label.lower(): ring.tone for ring in home.rings}
    fills = {ring.label.lower(): ring.fraction for ring in home.rings}
    return {
        "schema": SCHEMA,
        "version": version("tether"),
        "generated_at": _utc(now),
        "day": home.day.isoformat() if home.day else None,
        "is_today": home.day == now.astimezone(settings.tz).date(),
        "night": {
            "asleep_hours": _rounded(numbers.asleep_hours, 2),
            "hrv_ms": _rounded(numbers.hrv_ms),
            "resting_hr_bpm": _rounded(numbers.resting_hr_bpm),
            "recovery": _rounded(numbers.recovery),
        },
        "tones": {name: tones.get(name, "none") for name in ("sleep", "recovery")},
        # How much of each ring on the home page is filled, 0 to 1.
        "fills": {name: round(fills.get(name, 0.0), 3) for name in ("sleep", "recovery")},
        "yesterday": {
            "strain": _rounded(numbers.strain_yesterday),
            "steps": _rounded(numbers.steps_yesterday, 0),
        },
        "today": {"active_minutes": _rounded(numbers.active_minutes)},
        "band": {
            "newest_data_at": _utc(home.newest),
            "stale": home.stale,
            "battery_percent": home.battery,
            "battery_at": _utc(home.battery_at),
        },
    }


def _rounded(value: float | None, digits: int = 1) -> float | None:
    return None if value is None else round(value, digits)


def _utc(when: datetime | None) -> str | None:
    if when is None:
        return None
    return when.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
