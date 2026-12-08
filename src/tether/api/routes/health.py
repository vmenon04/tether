"""Liveness (`/healthz`) and an end-to-end check for an uptime monitor (`/uptime`)."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request, Response
from sqlalchemy import text

router = APIRouter()
log = logging.getLogger(__name__)


@router.get("/healthz")
async def healthz(request: Request, response: Response) -> dict[str, str]:
    try:
        async with request.app.state.session_factory() as session:
            await session.execute(text("SELECT 1"))
    except Exception:
        log.exception("healthz: database check failed")
        response.status_code = 503
        return {"status": "unavailable"}
    return {"status": "ok"}


@router.get("/uptime")
async def uptime(request: Request, response: Response) -> dict[str, object]:
    """For an uptime monitor: 200 while the database answers. The body names the check
    and its result, nothing else."""
    checks = {"database": "failed"}
    try:
        async with request.app.state.session_factory() as session:
            await session.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:
        log.exception("uptime: database check failed")
    healthy = all(value == "ok" for value in checks.values())
    if not healthy:
        response.status_code = 503
    return {"status": "ok" if healthy else "degraded", "checks": checks}
