"""`/api/today`: the home page's numbers for a program. Synthetic data."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from tests.test_home import LAST, NOW, seed
from tether.api.app import create_app
from tether.api.home import build_home
from tether.api.today import build_today
from tether.config import Settings
from tether.db import SessionFactory


async def test_the_numbers_are_the_home_pages(
    settings: Settings, session_factory: SessionFactory
) -> None:
    await seed(session_factory, NOW - timedelta(hours=3))
    async with session_factory() as session:
        data = await build_today(session, settings, NOW)
        home = await build_home(session, None, NOW)
    assert data["schema"] == 1
    assert data["day"] == LAST.isoformat()
    assert data["is_today"] is True
    assert data["generated_at"] == "2026-06-10T15:00:00Z"
    night = data["night"]
    assert (night["asleep_hours"], night["hrv_ms"], night["resting_hr_bpm"]) == (6.5, 45.0, 52.0)
    sleep, recovery, _ = home.rings
    assert str(round(night["recovery"])) in recovery.value
    assert data["tones"] == {"sleep": sleep.tone, "recovery": recovery.tone}
    assert data["yesterday"]["steps"] is None  # none recorded: null, not 0
    assert data["today"] == {"active_minutes": 2.0}
    assert data["band"] == {
        "newest_data_at": "2026-06-10T12:00:00Z",
        "stale": False,
        "battery_percent": 62,
        "battery_at": "2026-06-10T12:00:00Z",
    }


async def test_an_old_night_is_not_today(
    settings: Settings, session_factory: SessionFactory
) -> None:
    await seed(session_factory, NOW - timedelta(hours=3))
    async with session_factory() as session:
        data = await build_today(session, settings, NOW + timedelta(days=2))
    assert (data["day"], data["is_today"]) == (LAST.isoformat(), False)
    assert data["band"]["stale"] is True


async def test_the_configured_limit_decides_what_is_stale(
    settings: Settings, session_factory: SessionFactory
) -> None:
    await seed(session_factory, NOW - timedelta(hours=3))
    strict = settings.model_copy(update={"band_stale_hours": 2})
    async with session_factory() as session:
        assert (await build_today(session, strict, NOW))["band"]["stale"] is True
        assert (await build_home(session, None, NOW, stale_hours=2)).stale


async def test_before_the_first_night_everything_is_null(api: httpx.AsyncClient) -> None:
    response = await api.get("/api/today")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert (data["day"], data["is_today"]) == (None, False)
    assert set(data["night"].values()) == {None}
    assert data["tones"] == {"sleep": "none", "recovery": "none"}
    assert data["band"]["stale"] is True
    assert data["band"]["battery_percent"] is None


async def test_unavailable_while_the_database_is_down(settings: Settings) -> None:
    engine = create_async_engine("postgresql+asyncpg://nobody:x@127.0.0.1:1/none")
    app = create_app(settings, async_sessionmaker(engine))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://tether.test"
        ) as client,
    ):
        response = await client.get("/api/today")
    await engine.dispose()
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}


def shape(value: object) -> object:
    """Names and kinds of values, with null standing for any."""
    if isinstance(value, dict):
        return {key: shape(item) for key, item in value.items()}
    return (
        "number" if isinstance(value, float | int) and not isinstance(value, bool) else type(value)
    )


async def test_the_apps_samples_are_what_the_server_sends(
    settings: Settings, session_factory: SessionFactory
) -> None:
    """macapp/Tests reads the same files, so the app and the server can't drift apart."""
    folder = Path(__file__).parent / "samples"
    samples = {path.name: json.loads(path.read_text()) for path in folder.glob("today*.json")}
    assert len(samples) == 3
    async with session_factory() as session:
        empty = await build_today(session, settings, NOW)
    assert shape(samples["today_empty.json"]) == shape(empty)
    await seed(session_factory, NOW - timedelta(hours=3))
    async with session_factory() as session:
        full = await build_today(session, settings, NOW)
    for sample in samples.values():
        assert sample.keys() == full.keys()
        for key, value in full.items():
            if isinstance(value, dict):
                assert sample[key].keys() == value.keys()
    for section in ("night", "tones", "fills", "today", "band"):
        assert shape(samples["today.json"][section]) == shape(full[section])
