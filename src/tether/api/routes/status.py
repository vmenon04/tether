"""The home page (`/`, how am I today) and the status page (is data arriving).
Both read the database only."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import func, select

from tether.api.home import build_home, ring_svg
from tether.api.templating import templates
from tether.models import Cycle, Recovery, Sleep, Workout

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
async def home(request: Request, day: date | None = None) -> Response:
    """Rings, health check and freshness for one day (the latest by default)."""
    async with request.app.state.session_factory() as session:
        view = await build_home(session, day)
    return templates.TemplateResponse(request, "home.html", {"home": view, "ring_svg": ring_svg})


@router.get("/health")
async def health_dashboards(request: Request) -> Response:
    """Grafana's dashboards (trends and advanced analytics). 302, never cached."""
    return RedirectResponse(request.app.state.settings.grafana_home, status_code=302)


@router.get("/status", response_class=HTMLResponse)
async def status(request: Request) -> Response:
    tz = request.app.state.settings.tz
    async with request.app.state.session_factory() as session:
        tables: list[dict[str, Any]] = []
        for label, model, when in (
            ("Cycles", Cycle, Cycle.start),
            ("Sleeps", Sleep, Sleep.end),
            ("Recoveries", Recovery, Recovery.created_at),
            ("Workouts", Workout, Workout.start),
        ):
            total, latest = (
                await session.execute(
                    select(func.count(), func.max(when)).where(model.deleted_at.is_(None))
                )
            ).one()
            tables.append({"label": label, "count": total, "latest": latest})

    return templates.TemplateResponse(
        request,
        "status.html",
        {
            "tables": tables,
            "tz": tz,
        },
    )
