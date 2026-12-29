"""Requests for a host name the app doesn't answer to are refused, once names are configured."""

from __future__ import annotations

import httpx
import pytest
from pydantic import ValidationError

from tether.api.app import create_app
from tether.config import Settings
from tether.db import SessionFactory


async def status_for(
    host: str, allowed: str, settings: Settings, session_factory: SessionFactory
) -> int:
    configured = settings.model_copy(update={"allowed_hosts": allowed})
    app = create_app(configured, session_factory)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://tether.test"
        ) as client,
    ):
        codes = {
            (await client.get(path, headers={"Host": host})).status_code
            for path in ("/", "/trends", "/healthz", "/static/tether.css")
        }
    assert len(codes) == 1, "every path is treated alike"
    return codes.pop()


async def test_any_host_is_accepted_by_default(
    settings: Settings, session_factory: SessionFactory
) -> None:
    assert await status_for("evil.example", "", settings, session_factory) == 200


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("tether.example.com", 200),
        ("TETHER.example.com:8000", 200),
        ("a.home.example", 200),
        ("localhost:8000", 200),
        ("127.0.0.1:8000", 200),  # the container's health check
        ("[::1]:8000", 200),
        ("evil.example", 400),
        ("tether.example.com.evil.example", 400),
        ("127.0.0.1.evil.example", 400),
        ("home.example", 400),  # the wildcard covers names under it only
    ],
)
async def test_only_configured_names_and_this_computer(
    host: str, expected: int, settings: Settings, session_factory: SessionFactory
) -> None:
    allowed = "tether.example.com, *.home.example"
    assert await status_for(host, allowed, settings, session_factory) == expected


@pytest.mark.parametrize("value", ["https://tether.example.com", "tether:8000", "*", "a.*.b"])
def test_values_that_are_not_host_names_are_rejected(value: str) -> None:
    with pytest.raises(ValidationError, match="not a host name"):
        Settings(_env_file=None, allowed_hosts=value)
