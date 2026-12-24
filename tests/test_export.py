from __future__ import annotations

from datetime import timedelta

import httpx

from tests.test_home import NOW, seed
from tether.api.export import build_export
from tether.db import SessionFactory


async def test_last_night_on_its_wake_date(session_factory: SessionFactory) -> None:
    await seed(session_factory, NOW)
    async with session_factory() as session:
        export = await build_export(session, NOW)
    assert export == {
        "night": "2026-06-10",
        "sleep_start": "2026-06-09T23:00-04:00",
        "sleep_end": "2026-06-10T07:00-04:00",
        "asleep_hours": 6.5,
        "resting_heart_rate": 52.0,
        "respiratory_rate": 14.0,
        "blood_oxygen": 93.0,
    }


async def test_no_night_once_the_day_is_over(session_factory: SessionFactory) -> None:
    """A Shortcut run once a day must not write the same night twice."""
    await seed(session_factory, NOW)
    async with session_factory() as session:
        export = await build_export(session, NOW + timedelta(days=1))
    assert export == {"night": None}


async def test_the_route_answers_json(api: httpx.AsyncClient) -> None:
    response = await api.get("/api/health-export")
    assert response.status_code == 200
    assert response.json() == {"night": None}
