from __future__ import annotations

import httpx

from tests import payloads
from tests.fakes import seed_token
from tether.api.app import create_app
from tether.config import Settings
from tether.db import SessionFactory
from tether.ingest import upsert
from tether.models import SyncRun


async def test_status_page_before_connecting(api: httpx.AsyncClient) -> None:
    response = await api.get("/status")
    assert response.status_code == 200
    assert "Connect WHOOP" in response.text
    assert "No sync has run yet" in response.text


async def test_status_page_shows_counts_and_never_tokens(
    api: httpx.AsyncClient, session_factory: SessionFactory
) -> None:
    await seed_token(session_factory, access="at-SECRET", refresh="rt-SECRET")
    async with session_factory() as session, session.begin():
        await upsert.upsert_sleep(session, payloads.sleep())
        session.add(SyncRun(kind="reconcile", rows_upserted=3, error="sleep: HTTP 500"))

    response = await api.get("/status")

    assert response.status_code == 200
    assert "Connected." in response.text
    assert "reconcile" in response.text
    assert "sleep: HTTP 500" in response.text
    assert "SECRET" not in response.text


async def test_status_page_prompts_for_reauth(
    api: httpx.AsyncClient, session_factory: SessionFactory
) -> None:
    await seed_token(session_factory, status="reauth_required")
    response = await api.get("/status")
    assert "Reconnect WHOOP" in response.text


async def test_privacy_page_is_static(api: httpx.AsyncClient) -> None:
    response = await api.get("/privacy")
    assert response.status_code == 200
    assert "Privacy policy" in response.text
    assert "set-cookie" not in response.headers


async def test_dashboards_redirect_to_grafana(api: httpx.AsyncClient) -> None:
    response = await api.get("/health", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "/grafana/"


async def test_dashboards_follow_a_separate_grafana_address(
    settings: Settings, session_factory: SessionFactory
) -> None:
    local = settings.model_copy(update={"grafana_url": "http://localhost:3001/grafana/"})
    app = create_app(local, session_factory)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://whoop.test"
        ) as client,
    ):
        response = await client.get("/health", follow_redirects=False)
        page = await client.get("/status")
    assert response.headers["location"] == "http://localhost:3001/grafana/"
    assert 'href="http://localhost:3001/grafana/"' in page.text


async def test_pages_link_the_icons_and_they_are_served(api: httpx.AsyncClient) -> None:
    page = (await api.get("/status")).text
    for path in ("/static/favicon.svg", "/static/favicon.ico", "/static/apple-touch-icon.png"):
        assert f'href="{path}"' in page
        response = await api.get(path)
        assert response.status_code == 200
        assert response.content


async def test_pages_link_the_source(api: httpx.AsyncClient) -> None:
    for path in ("/status", "/privacy"):
        assert 'href="https://github.com/vmenon04/tether"' in (await api.get(path)).text


async def test_status_page_says_whoop_ended_when_syncing_is_off(
    settings: Settings, session_factory: SessionFactory
) -> None:
    await seed_token(session_factory, status="reauth_required")
    async with session_factory() as session, session.begin():
        await upsert.upsert_sleep(session, payloads.sleep())
    app = create_app(settings.model_copy(update={"whoop_sync": False}), session_factory)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://whoop.test"
        ) as client,
    ):
        response = await client.get("/status")
    assert response.status_code == 200
    assert "Ended." in response.text
    assert "Reconnect WHOOP" not in response.text
    assert "Connect WHOOP" not in response.text
