"""Worker process: the scheduler. The only process that talks to WHOOP after sign-in."""

from __future__ import annotations

import asyncio
import logging
import signal
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from tether.ble.importer import CaptureWatcher
from tether.config import Settings, get_settings
from tether.db import make_engine, make_session_factory
from tether.log import configure_logging
from tether.worker import jobs
from tether.worker.context import WorkerContext

log = logging.getLogger(__name__)

Job = Callable[[WorkerContext], Awaitable[Any]]


def _guarded(job: Job, ctx: WorkerContext) -> Callable[[], Awaitable[None]]:
    async def run() -> None:
        try:
            await job(ctx)
        except Exception:
            log.exception("job %s failed", job.__name__)

    return run


def _add_whoop_jobs(scheduler: AsyncIOScheduler, ctx: WorkerContext, now: datetime) -> None:
    """The jobs that need a WHOOP membership: every WHOOP API call, and the alert for a
    missing WHOOP recovery."""
    settings = ctx.settings
    scheduler.add_job(
        _guarded(jobs.refresh_token_job, ctx),
        "interval",
        seconds=settings.token_refresh_check_seconds,
        next_run_time=now,
        id="refresh_token",
    )
    scheduler.add_job(
        _guarded(jobs.process_events_job, ctx),
        "interval",
        seconds=settings.event_poll_seconds,
        id="process_events",
    )
    scheduler.add_job(
        _guarded(jobs.reconcile_job, ctx),
        "interval",
        hours=settings.reconcile_interval_hours,
        next_run_time=now + timedelta(minutes=1),
        id="reconcile",
    )
    scheduler.add_job(
        _guarded(jobs.morning_recovery_job, ctx),
        "cron",
        hour=settings.morning_alert_hour,
        minute=0,
        timezone=settings.tz,
        id="morning_recovery",
    )


def build_scheduler(ctx: WorkerContext) -> AsyncIOScheduler:
    """Declare every job here. Jobs live in code, not in a job store."""
    settings = ctx.settings
    scheduler = AsyncIOScheduler(
        timezone=UTC,
        job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 300},
    )
    now = datetime.now(UTC)
    if settings.whoop_sync:
        _add_whoop_jobs(scheduler, ctx, now)
    else:
        log.info("WHOOP syncing is off (WHOOP_SYNC=false); only band jobs are scheduled")
    scheduler.add_job(
        _guarded(jobs.band_freshness_job, ctx),
        "cron",
        minute=7,
        id="band_freshness",
    )
    watcher = CaptureWatcher(settings.captures_dir, settings.capture_import_days, settings.tz)

    async def import_captures(ctx: WorkerContext) -> bool:
        return await jobs.import_captures_job(ctx, watcher)

    scheduler.add_job(
        _guarded(import_captures, ctx),
        "interval",
        minutes=settings.capture_poll_minutes,
        next_run_time=now + timedelta(minutes=3),
        id="import_captures",
    )
    return scheduler


async def run(settings: Settings) -> None:
    configure_logging(settings.log_level)
    # One line per job run every few seconds is noise; keep warnings and errors.
    logging.getLogger("apscheduler.executors").setLevel(logging.WARNING)
    engine = make_engine(settings.db_url)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    async with httpx.AsyncClient(timeout=30.0) as http:
        ctx = WorkerContext.create(settings, make_session_factory(engine), http)
        scheduler = build_scheduler(ctx)
        scheduler.start()
        log.info("worker started with jobs: %s", [job.id for job in scheduler.get_jobs()])
        try:
            await stop.wait()
        finally:
            scheduler.shutdown(wait=False)
    await engine.dispose()
    log.info("worker stopped")


if __name__ == "__main__":
    asyncio.run(run(get_settings()))
