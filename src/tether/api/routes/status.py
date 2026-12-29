"""The home page (`/`, how am I today), its numbers as JSON (`/api/today`), the trends page, the
Apple Health export and the redirect to Grafana. Read the database only."""

from __future__ import annotations

import logging
from datetime import date
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.exc import SQLAlchemyError

from tether.api.export import build_export
from tether.api.home import build_home, ring_svg
from tether.api.templating import templates
from tether.api.today import build_today
from tether.api.trends import DEFAULT_RANGE, RANGES, build_trends

router = APIRouter()
log = logging.getLogger(__name__)


@router.get("/", response_class=HTMLResponse)
async def home(request: Request, day: date | None = None) -> Response:
    """Rings, health check and freshness for one day (the latest by default)."""
    async with request.app.state.session_factory() as session:
        stale_hours = request.app.state.settings.band_stale_hours
        view = await build_home(session, day, stale_hours=stale_hours)
    return templates.TemplateResponse(request, "home.html", {"home": view, "ring_svg": ring_svg})


@router.get("/api/today")
async def today(request: Request, response: Response) -> dict[str, object]:
    """The latest night's numbers and the band's state. 503 while the database is down."""
    response.headers["Cache-Control"] = "no-store"
    try:
        async with request.app.state.session_factory() as session:
            return await build_today(session, request.app.state.settings)
    except (SQLAlchemyError, OSError):  # asyncpg raises OSError when it can't connect
        log.exception("today: the database did not answer")
        response.status_code = 503
        return {"status": "unavailable"}


@router.get("/trends", response_class=HTMLResponse)
async def trends(request: Request, days: int = DEFAULT_RANGE) -> Response:
    """Each everyday metric over the last 7, 30 or 90 days."""
    async with request.app.state.session_factory() as session:
        view = await build_trends(session, days)
    return templates.TemplateResponse(request, "trends.html", {"view": view, "ranges": RANGES})


@router.get("/api/health-export")
async def health_export(
    request: Request, after: date | Literal[""] | None = None
) -> dict[str, object]:
    """Finished nights after a date, for the Apple Health Shortcut (docs/apple-health.md).
    An empty `after` is the Shortcut's first run, before it has saved a date."""
    async with request.app.state.session_factory() as session:
        return await build_export(session, after or None)


@router.get("/health")
async def health_dashboards(request: Request) -> Response:
    """Grafana's dashboards (per-minute detail and data health). 302, never cached."""
    return RedirectResponse(request.app.state.settings.grafana_home, status_code=302)
