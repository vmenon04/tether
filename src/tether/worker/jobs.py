"""Scheduled jobs. Each is a thin wrapper that logs and never raises into the scheduler."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from tether.health import BandFreshness, LostData, alert_lost_data, check_band_freshness
from tether.pipeline.gaps import Cause, Gap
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
    if summary.new_gaps:
        log.info("found %d new gaps in band history", len(summary.new_gaps))
        lost = [lost_data(gap) for gap in summary.new_gaps if gap.cause.is_loss]
        if lost:
            await alert_lost_data(ctx.settings, lost, http=ctx.http)
    return True


def lost_data(gap: Gap) -> LostData:
    reason = (
        f"{gap.missing_records} records missing" if gap.cause == Cause.MISSING else gap.cause.value
    )
    return LostData(
        datetime.fromtimestamp(gap.start_unix, UTC),
        datetime.fromtimestamp(gap.end_unix, UTC),
        reason,
    )
