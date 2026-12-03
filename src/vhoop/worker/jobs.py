"""Scheduled jobs. Each is a thin wrapper that logs and never raises into the scheduler."""

from __future__ import annotations

import logging

from vhoop.ble.importer import CaptureWatcher
from vhoop.health import (
    BandFreshness,
    alert_new_gaps,
    check_band_freshness,
    check_morning_recovery,
)
from vhoop.ingest.events import drain_events
from vhoop.ingest.sync import SyncSummary, reconcile
from vhoop.notify import notify
from vhoop.whoop.oauth import RefreshOutcome, refresh_if_needed
from vhoop.worker.context import WorkerContext

log = logging.getLogger(__name__)


async def refresh_token_job(ctx: WorkerContext) -> RefreshOutcome:
    result = await refresh_if_needed(ctx.session_factory, ctx.http, ctx.settings)
    if result.outcome is RefreshOutcome.REAUTH_REQUIRED:
        # Sent once: later ticks see AWAITING_REAUTH and stay quiet.
        await notify(
            ctx.settings,
            "vhoop: WHOOP sign-in needed",
            f"Token refresh was rejected ({result.detail}). "
            f"Open {ctx.settings.public_base_url}/oauth/start to reconnect.",
            priority="high",
            tags="warning",
            http=ctx.http,
        )
    return result.outcome


async def process_events_job(ctx: WorkerContext) -> int:
    return await drain_events(ctx.session_factory, ctx.whoop, ctx.settings)


async def reconcile_job(ctx: WorkerContext) -> SyncSummary:
    """Cycle poll plus trailing-window reconciliation of every collection."""
    return await reconcile(
        ctx.whoop, ctx.session_factory, window_days=ctx.settings.reconcile_window_days
    )


async def morning_recovery_job(ctx: WorkerContext) -> bool:
    return await check_morning_recovery(ctx.session_factory, ctx.settings, http=ctx.http)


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
    if summary.new_gaps:
        log.info("found %d new gaps in band history", len(summary.new_gaps))
        await alert_new_gaps(ctx.settings, summary.new_gaps, http=ctx.http)
    return True
