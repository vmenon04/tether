"""Scheduled jobs. Each is a thin wrapper that logs and never raises into the scheduler."""

from __future__ import annotations

import logging

from tether.health import BandFreshness, check_band_freshness
from tether.pipeline.importer import CaptureWatcher
from tether.worker.context import WorkerContext

log = logging.getLogger(__name__)


async def band_freshness_job(ctx: WorkerContext) -> BandFreshness:
    return await check_band_freshness(ctx.session_factory, ctx.settings, http=ctx.http)


async def import_captures_job(ctx: WorkerContext, watcher: CaptureWatcher) -> bool:
    """Imports band captures when new ones have been copied to the server."""
    summary = await watcher.check(ctx.session_factory)
    if summary is None:
        return False
    log.info(
        "imported %d captures: %d nights, %d minutes and %d events written",
        len(summary.files),
        summary.nights_written,
        summary.minutes_written,
        summary.events_written,
    )
    if summary.skipped:
        log.warning(
            "could not read %d captures: %s",
            len(summary.skipped),
            ", ".join(path.parent.name for path in summary.skipped),
        )
    return True
