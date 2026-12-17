"""What a run leaves behind, and the two stages that only read saved captures."""

from __future__ import annotations

import argparse
import dataclasses
from pathlib import Path
from typing import Any

from tether.band.output import OUTPUT, say, stamp, write_json
from tether.capture.diagnostics import DIAGNOSTICS_FILE, diagnose
from tether.capture.diagnostics import render as render_diagnosis
from tether.capture.files import NOTIFICATIONS_FILE
from tether.capture.summary import render, summarize


def finish(
    directory: Path, drain: dict[str, Any] | None = None, extra: dict[str, Any] | None = None
) -> int:
    OUTPUT.attach(directory)
    say()
    say(f"Saved to {directory}/")
    say(render(summarize(directory / NOTIFICATIONS_FILE)))
    diagnosis = diagnose(directory / NOTIFICATIONS_FILE)
    data = diagnosis.to_json()
    if drain is not None:
        data["drain"] = drain
    data.update(extra or {})
    write_json(directory / DIAGNOSTICS_FILE, data)
    say()
    say(render_diagnosis(diagnosis))
    say(f"Full timeline, events and console text: {directory / DIAGNOSTICS_FILE}")
    return 0


def stage_authorization(args: argparse.Namespace) -> int:
    from tether.capture import authorization as auth

    files = auth.capture_files([Path(d) for d in args.directories])
    if not files:
        say("No captures with notifications.jsonl given.")
        return 2
    say("History requests:")
    say(f"  {'capture':24} {'outcome':34} {'trim':>6} {'write':>6} {'pending':>7} {'records':>8}")
    points = []
    for path in files:
        point = auth.first_range(path)
        if point is not None:
            points.append(point)
        diagnosis = diagnose(path)
        if not diagnosis.history_requests:
            continue
        cells = (
            f"{point.trim_page:>6} {point.write_page:>6} {point.pending:>7} "
            f"{point.record_estimate:>8}"
            if point
            else ""
        )
        say(f"  {path.parent.name:24} {diagnosis.outcome.name.lower():34} {cells}")

    events = auth.collect(files)
    say()
    say("Certificate and lock lines from the band's console (they arrive inside history,")
    say("so the newest is older than any stall):")
    valid = [e for e in events if e.kind == "certificate_valid"]
    for event in events:
        if event.kind == "certificate_valid":
            continue
        when = stamp(event.band_unix) if event.band_unix else "no band time"
        value = "" if event.value is None else f" {event.value}"
        say(f"  boot {event.boot!s:>3}  {when:19}  {event.kind}{value}")
    if valid:
        boots = sorted({e.boot for e in valid if e.boot is not None})
        last = max((e.band_unix for e in valid if e.band_unix), default=None)
        say(
            f"  'Stored certificate is valid' {len(valid)}x, boots {boots[0]}-{boots[-1]}"
            + (f", last {stamp(last)}" if last else "")
        )
    runs_out = auth.counter_runs_out(events)
    if runs_out is not None:
        say(
            f"Certificate counter: {runs_out['reading_s']} s at boot {runs_out['from_boot']}"
            f" ({stamp(runs_out['read_at_unix'])}); at that rate it reaches zero"
            f" {stamp(runs_out['runs_out_unix'])}."
        )
        for check in runs_out["consistency"]:
            say(
                f"  boots {check['boots'][0]}->{check['boots'][1]}: counter fell"
                f" {check['counter_fell_s']} s over {check['band_time_passed_s']} s of band time"
            )

    say()
    since = auth.trim_unchanged_since(points)
    if since is not None:
        say(f"Trim has not moved since {since} (page {points[-1].trim_page}).")
    lap = auth.ring_lap(points)
    if lap is not None:
        say(
            f"Writing {lap['pages_per_hour']} pages an hour with {lap['pending_pages']} pending:"
            f" the write head reaches trim about {stamp(lap['reaches_trim_unix'])}."
            " What the band does then is not known."
        )
    if args.json:
        data = {
            "events": [e.to_json() for e in events],
            "counter": runs_out,
            "ranges": [dataclasses.asdict(p) for p in points],
            "trim_unchanged_since": since,
            "ring_lap": lap,
        }
        write_json(Path(args.json), data)
        say(f"Written to {args.json}")
    return 0


def stage_report(args: argparse.Namespace) -> int:
    path = Path(args.directory)
    if path.is_dir():
        path = path / NOTIFICATIONS_FILE
    say(render(summarize(path)))
    say()
    say(render_diagnosis(diagnose(path)))
    return 0
