from __future__ import annotations

import httpx

from tether.api.app import create_app
from tether.config import Settings
from tether.db import SessionFactory


async def test_healthz_ok(settings: Settings, session_factory: SessionFactory) -> None:
    app = create_app(settings, session_factory)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://tether.test"
        ) as client,
    ):
        response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def get_uptime(settings: Settings, session_factory: SessionFactory) -> httpx.Response:
    app = create_app(settings, session_factory)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://tether.test"
        ) as client,
    ):
        return await client.get("/uptime")


async def test_uptime_is_ok_while_the_database_answers(
    settings: Settings, session_factory: SessionFactory
) -> None:
    response = await get_uptime(settings, session_factory)
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"database": "ok"}}
