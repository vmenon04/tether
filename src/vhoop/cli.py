"""`vhoop` command line.

Commands that call WHOOP are meant to run in the worker container:
    docker compose exec worker vhoop backfill
They read the stored token and never refresh it; the worker's schedule does that.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo

import httpx
import typer

from vhoop.ble.capture import NOTIFICATIONS_FILE
from vhoop.ble.decode import DECODER_VERSION, load_biometrics
from vhoop.ble.importer import import_captures
from vhoop.ble.metrics import METRICS_VERSION, nightly
from vhoop.ble.minutes import MINUTES_VERSION
from vhoop.ble.store import describe_files, recent_captures, since_days
from vhoop.config import get_settings
from vhoop.db import make_engine, make_session_factory
from vhoop.ingest import sync as sync_module
from vhoop.ingest.sync import SyncSummary
from vhoop.log import configure_logging
from vhoop.setup_db import setup_database
from vhoop.whoop.client import WhoopClient

app = typer.Typer(no_args_is_help=True, add_completion=False)


@app.callback()
def _root() -> None:
    """WHOOP archive and band data."""


async def _with_client(kind: str, since: datetime | None, days: int | None) -> SyncSummary:
    settings = get_settings()
    configure_logging(settings.log_level)
    engine = make_engine(settings.db_url)
    try:
        async with httpx.AsyncClient(timeout=30.0) as http:
            session_factory = make_session_factory(engine)
            client = WhoopClient(http, session_factory, settings)
            if kind == "backfill":
                return await sync_module.backfill(client, session_factory, since=since)
            return await sync_module.reconcile(
                client,
                session_factory,
                window_days=days or settings.reconcile_window_days,
                kind="manual",
            )
    finally:
        await engine.dispose()


def _report(summary: SyncSummary) -> None:
    typer.echo(
        f"{summary.kind}: {summary.records_seen} records seen, "
        f"{summary.rows_upserted} upserted, {summary.rows_deleted} soft-deleted"
    )
    for error in summary.errors:
        typer.echo(f"error: {error}", err=True)
    if not summary.ok:
        raise typer.Exit(1)


@app.command()
def backfill(
    since: Annotated[
        datetime | None,
        typer.Option(formats=["%Y-%m-%d"], help="Only load records from this UTC date on."),
    ] = None,
) -> None:
    """Load WHOOP history for every collection. Safe to re-run."""
    start = since.replace(tzinfo=UTC) if since else None
    _report(asyncio.run(_with_client("backfill", start, None)))


@app.command()
def sync(
    days: Annotated[int | None, typer.Option(min=1, help="Trailing window in days.")] = None,
) -> None:
    """Run the reconciliation now: poll cycles and re-fetch the trailing window."""
    _report(asyncio.run(_with_client("manual", None, days)))


async def _setup_db() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    engine = make_engine(settings.db_url)
    try:
        await setup_database(make_session_factory(engine), settings)
    finally:
        await engine.dispose()


@app.command("setup-db")
def setup_db() -> None:
    """Apply settings the database needs (timezone, Grafana role). Runs on every start."""
    asyncio.run(_setup_db())


def _fmt(value: float | None, digits: int = 1) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


@app.command("ble-nights")
def ble_nights(
    captures: Annotated[
        list[Path], typer.Argument(help="Capture directories or notifications.jsonl files.")
    ],
    timezone: Annotated[str, typer.Option(help="Zone that defines a night.")] = "America/New_York",
) -> None:
    """Nightly metrics from Bluetooth captures. Needs no database; prints to the terminal only."""
    files = [path / NOTIFICATIONS_FILE if path.is_dir() else path for path in captures]
    missing = [str(path) for path in files if not path.exists()]
    if missing:
        raise typer.BadParameter(f"not found: {', '.join(missing)}")
    tz = ZoneInfo(timezone)
    records = load_biometrics(files)
    typer.echo(f"{len(records)} per-second records; decoder {DECODER_VERSION}; {METRICS_VERSION}")
    nights = nightly(records, tz)
    if not nights:
        typer.echo("No night with a sleep period ending before 14:00 in these captures.")
        return
    for night in nights:
        start = datetime.fromtimestamp(night.sleep_start_unix, tz)
        end = datetime.fromtimestamp(night.sleep_end_unix, tz)
        coverage = "n/a" if night.rr_coverage is None else f"{night.rr_coverage:.0%}"
        typer.echo(f"\nNight ending {night.wake_date}: asleep {start:%H:%M} to {end:%H:%M}")
        typer.echo(f"  beats with an R-R interval: {coverage}")
        if night.rr_corrected_share is not None:
            verdict = "ok" if night.rr_quality_ok else "POOR: above 5%, treat HRV with caution"
            typer.echo(f"  intervals corrected: {night.rr_corrected_share:.1%} ({verdict})")
        typer.echo(
            f"  RMSSD: sleep window {_fmt(night.rmssd_sleep_ms)} ms; "
            f"02:00-06:00 {_fmt(night.rmssd_fixed_ms)} ms; "
            f"median of {night.rmssd_segments} five-minute segments "
            f"{_fmt(night.rmssd_segment_median_ms)} ms"
        )
        typer.echo(
            f"  resting heart rate: median {_fmt(night.resting_hr_median)} bpm; "
            f"lowest five minutes {_fmt(night.resting_hr_lowest_segment)} bpm"
        )
        typer.echo(
            f"  respiratory rate: {_fmt(night.respiratory_rate)} per minute "
            f"({night.respiratory_windows} windows)"
        )
        typer.echo(
            f"  blood oxygen (unconfirmed field): {_fmt(night.spo2_mean)}% "
            f"({night.spo2_windows} windows)"
        )
        typer.echo(f"  skin temperature: {_fmt(night.skin_temp_mean_c, 2)} C")


async def _ble_import(captures_dir: Path, days: int | None) -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    tz = ZoneInfo(settings.local_timezone)
    files = recent_captures(captures_dir, since_days(days), tz)
    typer.echo(f"captures read: {describe_files(files)}")
    engine = make_engine(settings.db_url)
    try:
        summary = await import_captures(make_session_factory(engine), files, tz)
    finally:
        await engine.dispose()
    dates = ", ".join(str(night.wake_date) for night in summary.nights) or "none"
    typer.echo(
        f"{summary.records} per-second records; {METRICS_VERSION}; nights found: {dates}; "
        f"rows written: {summary.nights_written}"
    )
    typer.echo(
        f"{MINUTES_VERSION}: {summary.minutes} minutes found; "
        f"rows written: {summary.minutes_written}"
    )
    typer.echo(f"band events: {summary.events} found; rows written: {summary.events_written}")
    causes = Counter(gap.cause.value for gap in summary.gaps)
    typer.echo(
        f"gaps: {len(summary.gaps)} found ({', '.join(f'{n} {c}' for c, n in causes.items())}); "
        f"new: {len(summary.new_gaps)}"
        if summary.gaps
        else "gaps: none"
    )


@app.command("ble-import")
def ble_import(
    captures_dir: Annotated[
        Path, typer.Option(help="Directory holding the capture directories.")
    ] = Path("/captures"),
    days: Annotated[int, typer.Option(help="Read captures taken in the last N days.")] = 3,
    everything: Annotated[
        bool, typer.Option("--all", help="Read every capture, to recompute all nights.")
    ] = False,
) -> None:
    """Compute nightly and per-minute metrics from Bluetooth captures and store them."""
    if not captures_dir.is_dir():
        raise typer.BadParameter(f"not a directory: {captures_dir}")
    asyncio.run(_ble_import(captures_dir, None if everything else days))


def main() -> None:
    app()
