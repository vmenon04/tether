"""`tether` command line."""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo

import typer

from tether.band.firmware_stage import plan_stage, summarize_plan
from tether.capture.files import (
    NOTIFICATIONS_FILE,
    describe_files,
    recent_captures,
    since_days,
)
from tether.capture.records import load_biometrics
from tether.config import get_settings
from tether.db import make_engine, make_session_factory
from tether.firmware import compare_images, inspect_image, read_image
from tether.log import configure_logging
from tether.pipeline.importer import import_captures
from tether.pipeline.metrics import METRICS_VERSION, nightly
from tether.pipeline.minutes import MINUTES_VERSION
from tether.protocol.decode import DECODER_VERSION
from tether.setup_db import setup_database

app = typer.Typer(no_args_is_help=True, add_completion=False)


@app.callback()
def _root() -> None:
    """The band's own data, and the archived WHOOP history."""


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
    found = ", ".join(f"{n} {cause}" for cause, n in causes.items())
    typer.echo(
        f"gaps: {len(summary.gaps)} found ({found}); new: {len(summary.new_gaps)}"
        if summary.gaps
        else "gaps: none"
    )
    if summary.skipped:
        typer.echo(f"could not read, so left out: {describe_files(summary.skipped)}", err=True)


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


firmware_app = typer.Typer(
    no_args_is_help=True,
    help="Inspect firmware image files offline. Never talks to the band.",
)
app.add_typer(firmware_app, name="firmware")


def _image(path: Path) -> Path:
    if not path.is_file():
        raise typer.BadParameter(f"not a file: {path}")
    return path


@firmware_app.command("inspect")
def firmware_inspect(
    image: Annotated[Path, typer.Argument(help="Firmware image file.")],
) -> None:
    """Hash, container type, version strings and known markers of one image, as JSON."""
    typer.echo(json.dumps(inspect_image(read_image(_image(image))), indent=2))


@firmware_app.command("compare")
def firmware_compare(
    left: Annotated[Path, typer.Argument(help="Older image.")],
    right: Annotated[Path, typer.Argument(help="Newer image.")],
) -> None:
    """Strings and version strings found in only one of two images, as JSON."""
    result = compare_images(read_image(_image(left)), read_image(_image(right)))
    typer.echo(json.dumps(result, indent=2))


@firmware_app.command("stage-plan")
def firmware_stage_plan(
    image: Annotated[Path, typer.Argument(help="Firmware image to plan staging for.")],
    chunk: Annotated[int, typer.Option(help="Bytes per load-data frame (1-255).")] = 128,
) -> None:
    """Show the exact frames a staging run would send, as JSON. Builds offline; sends nothing."""
    plan = plan_stage(_image(image).read_bytes(), chunk_bytes=chunk)
    typer.echo(json.dumps(summarize_plan(plan), indent=2))


def main() -> None:
    app()


if __name__ == "__main__":
    main()
