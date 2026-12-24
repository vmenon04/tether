from __future__ import annotations

import re

import httpx

from tether.api.app import create_app
from tether.api.templating import asset
from tether.config import Settings
from tether.db import SessionFactory


async def test_retired_routes_are_gone(api: httpx.AsyncClient) -> None:
    for method, path in (
        ("GET", "/oauth/start"),
        ("GET", "/oauth/callback"),
        ("POST", "/webhooks/whoop"),
        ("GET", "/privacy"),
        ("GET", "/status"),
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
        page = await client.get("/trends")
    assert response.headers["location"] == "http://localhost:3001/grafana/"
    assert 'href="/health"' in page.text  # which redirects to the address above


async def test_pages_link_their_static_files_and_they_are_served(api: httpx.AsyncClient) -> None:
    page = (await api.get("/")).text
    for path in (
        "/static/favicon.svg",
        "/static/favicon.ico",
        "/static/apple-touch-icon.png",
        asset("tether.css"),
        asset("htmx.min.js"),
    ):
        assert f'="{path}"' in page
        response = await api.get(path)
        assert response.status_code == 200
        assert response.content


def test_static_urls_carry_a_hash_of_their_contents() -> None:
    assert re.fullmatch(r"/static/tether\.css\?v=[0-9a-f]{10}", asset("tether.css"))


async def test_pages_link_the_source(api: httpx.AsyncClient) -> None:
    assert 'href="https://github.com/vmenon04/tether"' in (await api.get("/")).text
