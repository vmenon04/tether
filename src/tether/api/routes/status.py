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
from tether.models import Cycle, OAuthToken, Recovery, Sleep, SyncRun, WebhookEvent, Workout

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
        token = await session.get(OAuthToken, 1)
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
        events = dict(
            (
                await session.execute(
                    select(WebhookEvent.status, func.count()).group_by(WebhookEvent.status)
                )
            ).all()
        )
        last_event = (await session.execute(select(func.max(WebhookEvent.received_at)))).scalar()
        runs = list(
            (await session.execute(select(SyncRun).order_by(SyncRun.id.desc()).limit(5))).scalars()
        )

    return templates.TemplateResponse(
        request,
        "status.html",
        {
            "whoop_sync": request.app.state.settings.whoop_sync,
            # Only status and times. Token values never reach a template.
            "token_status": token.status if token else None,
            "token_expires_at": token.expires_at if token else None,
            "token_updated_at": token.updated_at if token else None,
            "tables": tables,
            "events": events,
            "last_event": last_event,
            "runs": runs,
            "tz": tz,
        },
    )


@router.get("/privacy", response_class=HTMLResponse)
async def privacy(request: Request) -> Response:
    """Static page. WHOOP's app registration asks for a privacy policy URL."""
    return templates.TemplateResponse(request, "privacy.html", {})
