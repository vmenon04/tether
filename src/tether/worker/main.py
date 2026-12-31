"""Worker process: the scheduler. Imports band captures and sends data-health alerts."""

from __future__ import annotations

import asyncio
import logging
import signal
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from tether.config import Settings, get_settings
from tether.db import make_engine, make_session_factory
from tether.log import configure_logging
from tether.pipeline.importer import CaptureWatcher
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


def build_scheduler(ctx: WorkerContext) -> AsyncIOScheduler:
    """Declare every job here. Jobs live in code, not in a job store."""
    settings = ctx.settings
    scheduler = AsyncIOScheduler(
        timezone=UTC,
        job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 300},
    )
    now = datetime.now(UTC)
    scheduler.add_job(
        _guarded(jobs.band_freshness_job, ctx),
        "cron",
        minute=7,
        id="band_freshness",
    )
    watcher = CaptureWatcher(
        settings.captures_dir,
        settings.capture_import_days,
        settings.tz,
        settings.capture_settle_seconds,
    )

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
