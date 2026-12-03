"""The stale-band alert (issue #8): the rules alone, then the check against the database."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from pydantic import SecretStr

from tests.test_derived_metrics import minute
from tether.config import Settings
from tether.db import SessionFactory
from tether.health import band_freshness, check_band_freshness, should_alert

NTFY = "https://ntfy.test/whoop-topic"


@pytest.fixture
def rules() -> Settings:
    """Settings for the rules alone, which need no database."""
    return Settings(
        _env_file=None,
        database_url=SecretStr("postgresql+psycopg://unused/unused"),
        whoop_client_id="test-client-id",
        whoop_client_secret=SecretStr("test-client-secret"),
        public_base_url="https://whoop.test",
    )


# 10:07 in New York: an hourly run, two hours before the default noon alert hour.
NOW = datetime(2026, 12, 12, 15, 7, tzinfo=UTC)


def test_nothing_to_say_before_the_first_drain(rules: Settings) -> None:
    freshness = band_freshness(None, NOW, rules)
    assert freshness.age_hours is None
    assert not should_alert(freshness, NOW, rules)


def test_alerts_once_on_crossing_then_daily(rules: Settings) -> None:
    def alerts(age_hours: float, at: datetime = NOW) -> bool:
        return should_alert(band_freshness(at - timedelta(hours=age_hours), at, rules), at, rules)

    assert not alerts(35.9)  # fresh enough
    assert alerts(36.2)  # this run is the first to see it stale
    assert not alerts(37.2)  # the next hourly run stays quiet
    noon = NOW + timedelta(hours=2)  # 12:07 in New York
    assert alerts(40.0, noon)  # the daily reminder
    assert not alerts(30.0, noon)  # not stale: no reminder


def test_counts_down_to_overwriting(rules: Settings) -> None:
    freshness = band_freshness(NOW - timedelta(days=5), NOW, rules)
    assert freshness.days_left == rules.band_history_days - 5


async def test_check_alerts_with_the_days_left(
    session_factory: SessionFactory,
    settings: Settings,
    http: httpx.AsyncClient,
    whoop_mock: respx.MockRouter,
) -> None:
    settings = settings.model_copy(update={"ntfy_url": NTFY})
    route = whoop_mock.post(NTFY).mock(return_value=httpx.Response(200))
    newest = NOW - timedelta(hours=36, minutes=30)
    async with session_factory() as session, session.begin():
        session.add(minute(newest - timedelta(minutes=1), 60.0))
        session.add(minute(newest, 60.0))

    freshness = await check_band_freshness(session_factory, settings, http=http, now=NOW)
    assert freshness.newest == newest
    assert route.call_count == 1
    request = route.calls[0].request
    assert request.headers["title"] == "tether: band not drained for 1.5 days"
    assert "about 20 left before it starts overwriting" in request.content.decode()

    # A drain arrives: quiet again, even at the daily hour.
    async with session_factory() as session, session.begin():
        session.add(minute(NOW - timedelta(minutes=5), 60.0))
    noon = NOW + timedelta(hours=2)
    await check_band_freshness(session_factory, settings, http=http, now=noon)
    assert route.call_count == 1


async def test_check_is_quiet_without_band_data(
    session_factory: SessionFactory,
    settings: Settings,
    http: httpx.AsyncClient,
    whoop_mock: respx.MockRouter,
) -> None:
    settings = settings.model_copy(update={"ntfy_url": NTFY})
    route = whoop_mock.post(NTFY).mock(return_value=httpx.Response(200))
    freshness = await check_band_freshness(session_factory, settings, http=http, now=NOW)
    assert freshness.newest is None
    assert route.call_count == 0
