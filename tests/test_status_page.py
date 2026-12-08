from __future__ import annotations

import httpx

from tests import archive, payloads
from tether.api.app import create_app
from tether.config import Settings
from tether.db import SessionFactory


async def test_status_page_counts_the_archive(
    api: httpx.AsyncClient, session_factory: SessionFactory
) -> None:
    async with session_factory() as session, session.begin():
        await archive.upsert_sleep(session, payloads.sleep())

    response = await api.get("/status")

    assert response.status_code == 200
    assert "WHOOP archive" in response.text
    assert "Sleeps</dt><dd>1 " in response.text


async def test_whoop_api_routes_are_gone(api: httpx.AsyncClient) -> None:
    for method, path in (
        ("GET", "/oauth/start"),
        ("GET", "/oauth/callback"),
        ("POST", "/webhooks/whoop"),
        ("GET", "/privacy"),
    ):
        assert (await api.request(method, path)).status_code in (404, 405)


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
            transport=httpx.ASGITransport(app=app), base_url="https://tether.test"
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
    for path in ("/", "/status"):
        assert 'href="https://github.com/vmenon04/tether"' in (await api.get(path)).text
