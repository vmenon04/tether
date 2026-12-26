from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import text

from tests.test_home import LAST, NOW, seed
from tether.api.export import build_export
from tether.db import SessionFactory

LATEST = {
    "night": "2026-06-10",
    "sleep_start": "2026-06-09T23:00:00-04:00",
    "sleep_end": "2026-06-10T07:00:00-04:00",
    "resting_heart_rate": 52.0,
    "respiratory_rate": 14.0,
    "blood_oxygen": 93.0,
}


async def nights(session_factory: SessionFactory, days_back: int | None) -> list[str]:
    after = None if days_back is None else LAST - timedelta(days=days_back)
    async with session_factory() as session:
        return [n["night"] for n in (await build_export(session, after))["nights"]]


async def test_every_night_after_the_date_oldest_first(session_factory: SessionFactory) -> None:
    await seed(session_factory, NOW)
    assert await nights(session_factory, 3) == ["2026-06-08", "2026-06-09", "2026-06-10"]
    assert await nights(session_factory, 0) == []


@pytest.mark.parametrize(
    "newest",
    [
        datetime(2026, 6, 10, 11, 30, tzinfo=UTC),  # half an hour after the end of sleep
        datetime(2026, 6, 10, 3, tzinfo=UTC),  # still the evening before, local time
    ],
)
async def test_an_unfinished_night_waits(session_factory: SessionFactory, newest: datetime) -> None:
    await seed(session_factory, newest)
    assert await nights(session_factory, 2) == ["2026-06-09"]
    assert await nights(session_factory, None) == ["2026-06-09"]


async def test_a_nap_the_evening_before_is_not_the_night(session_factory: SessionFactory) -> None:
    """Stored under the next wake date until the real night is drained."""
    await seed(session_factory, datetime(2026, 6, 10, 3, tzinfo=UTC))
    async with session_factory() as session, session.begin():
        await session.execute(
            text(
                "UPDATE ble_nights SET sleep_start = :start, sleep_end = :end WHERE wake_date = :d"
            ),
            {
                "start": datetime(2026, 6, 9, 22, tzinfo=UTC),
                "end": datetime(2026, 6, 10, 0, tzinfo=UTC),
                "d": LAST,
            },
        )
    assert await nights(session_factory, 1) == []


@pytest.mark.parametrize("query", ["", "?after=", "?after=2026-06-09"])
async def test_the_route(
    api: httpx.AsyncClient, session_factory: SessionFactory, query: str
) -> None:
    await seed(session_factory, NOW)
    response = await api.get(f"/api/health-export{query}")
    assert response.status_code == 200
    assert response.json() == {"nights": [LATEST]}


async def test_the_route_with_no_nights_and_a_bad_date(api: httpx.AsyncClient) -> None:
    assert (await api.get("/api/health-export")).json() == {"nights": []}
    assert (await api.get("/api/health-export?after=yesterday")).status_code == 422
