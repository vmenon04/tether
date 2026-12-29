"""Draining stored history, and putting the band's sync position back afterwards.

The order in `stage_drain` is what keeps data safe: a chunk is written and fsynced
before it is acknowledged, because the band then forgets it. `tests/test_band_cli.py`
pins that order and every way a drain can end.

Exit codes of `drain`, which the automatic drain reads (`band/autodrain.py`):
0 the band reported HISTORY_COMPLETE, or the --max-chunks limit was reached; 3 no
connection; 4 no history range; 6 the band accepted the request and sent nothing (it
withholds history); 7 a transfer started but did not finish (disconnect, silence or a
failed write). Whatever arrived is on disk in every case. A failed restore prints
RESTORE_FAILED, whatever the exit code.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import shlex
import time
import traceback
from pathlib import Path
from typing import Any

from tether.band.commands import CommandNotAllowedError, rewind_page
from tether.band.output import say, write_json
from tether.band.reports import finish
from tether.band.session import Session, open_session
from tether.protocol.packets import (
    META_HISTORY_COMPLETE,
    META_HISTORY_START,
    Command,
    DataRange,
)

RESTORE_OK = """\
Trim is back at page {page}. Now turn the phone's Bluetooth on, re-pair the band in
the WHOOP app, and let it sync: it will upload this same history to WHOOP."""

RESTORE_FAILED = """\
WARNING: the band's sync position could NOT be put back to page {page}.
The capture is safe on disk, but WHOOP will not receive this history unless a later
restore works. Do not open the WHOOP app yet. Try:
    uv run --group ble python scripts/band.py restore {directory}
and tell me what it prints."""

RANGE_FILE = "range_before.json"
# Deliberately above the measured 200 to 250, so a re-read starts a little early.
REREAD_PAGES_PER_HOUR = 260

NO_TRANSFER = 6
INCOMPLETE = 7


async def finish_restore(session: Session, original: DataRange, directory: Path) -> None:
    """Put the sync position back, and say loudly if that did not work, error or not."""
    say("Putting the band's sync position back ...")
    try:
        restored = await session.restore_trim(original)
    except Exception:
        traceback.print_exc()
        restored = False
    if restored:
        say(RESTORE_OK.format(page=original.trim_page))
    else:
        say(RESTORE_FAILED.format(page=original.trim_page, directory=shlex.quote(str(directory))))


async def stage_restore(args: argparse.Namespace) -> int:
    source = Path(args.directory) / RANGE_FILE
    original = DataRange(**json.loads(source.read_text(encoding="utf-8")))
    opened = await open_session(args, "restore")
    if opened is None:
        return 3
    client, session, directory = opened
    try:
        await session.hello()
        now = await session.data_range("now")
        if now is not None and now.trim_page == original.trim_page:
            say("Trim is already at the recorded page. Nothing to do.")
        else:
            await finish_restore(session, original, Path(args.directory))
    finally:
        if client.is_connected:
            await client.disconnect()
        session.writer.close()
    return finish(directory)


REREAD_WARNING = """\
This moves the band's sync position BACK about {hours:g} hours, reads forward from
there to now, then puts the position back exactly where it started and checks it.
It re-reads history the WHOOP app already has; the app loses nothing if the final
restore succeeds, and receives some history twice if it does not.
The method is documented by one project (firmware 50.43.2.0); it has worked on this
band on 50.43.2.0 and 50.44.1.0.
Type 'reread' to go ahead: """

DRAIN_WARNING = """\
This reads all history the band has not yet synced and acknowledges it.
Acknowledged history is removed from the band's queue: the WHOOP app will never
receive it, so WHOOP will show no data, scores or API records for those hours.
Each chunk is written to disk before it is acknowledged.
With --restore the position is put back afterwards, so the app still gets it all.
Type 'drain' to go ahead: """


async def stage_drain(args: argparse.Namespace) -> int:
    if args.reread_hours:
        # Moving the band's position backwards is never skipped with --yes.
        answer = await asyncio.to_thread(input, REREAD_WARNING.format(hours=args.reread_hours))
        if answer.strip().lower() != "reread":
            say("Not re-reading.")
            return 0
    elif not args.yes:
        answer = await asyncio.to_thread(input, DRAIN_WARNING)
        if answer.strip().lower() != "drain":
            say("Not draining.")
            return 0
    opened = await open_session(args, "drain")
    if opened is None:
        return 3
    client, session, directory = opened
    writer = session.writer
    drain_info: dict[str, Any] = {"idle_timeout_s": args.idle_timeout}
    code = 0
    try:
        await session.hello()
        before = await session.data_range("before")
        if before is None:
            say("No history range, so not draining.")
            return 4
        write_json(directory / RANGE_FILE, dataclasses.asdict(before))
        started = time.monotonic()
        handled = 0
        drain_info["timed_out"] = False
        if args.reread_hours:
            pages_back = int(args.reread_hours * REREAD_PAGES_PER_HOUR)
            try:
                page, wrap = rewind_page(before, pages_back)
            except CommandNotAllowedError as exc:
                say(f"Cannot re-read: {exc}")
                return 4
            say(f"Rewinding the sync position to page {page} (wrap {wrap}) ...")
            if not await session.rewind(before, pages_back):
                say("The band served no chunk, so the position was not moved. Nothing changed.")
                return 4
            handled = len(session.end_frames)  # the chunk we rode in on is not acknowledged
        else:
            await session.send(Command.SEND_HISTORICAL_DATA)
        meta_seen = len(session.metadata)
        drain = _Drain(handled=handled)
        failed = False
        try:
            await _drain_loop(args, client, session, drain, started)
        except Exception:
            traceback.print_exc()  # into output.log; every chunk acknowledged was on disk first
            failed = True
            drain.outcome = f"an error after {drain.chunks} chunks"
        writer.sync()
        elapsed = time.monotonic() - started
        acknowledged = f"{drain.chunks} chunks acknowledged in {elapsed:.0f} s"
        say(f"Drain ended with {drain.outcome}: {acknowledged}")
        drain_info.update(
            end_reason=drain.outcome,
            timed_out=drain.timed_out,
            chunks_acknowledged=drain.chunks,
            seconds=round(elapsed, 1),
        )
        started_transfer = args.reread_hours or META_HISTORY_START in session.metadata[meta_seen:]
        if failed or not (drain.complete or drain.limited):
            code = INCOMPLETE if started_transfer or drain.chunks else NO_TRANSFER
        if code == NO_TRANSFER:
            say("The band accepted the request but sent no history.")
        elif code == INCOMPLETE:
            say("The drain did not finish: run it again to get the rest.")
        restore = args.restore or args.reread_hours
        if client.is_connected and not failed:
            await asyncio.sleep(1.5)
            after = await session.data_range("after")
            if after is not None and before.total_pages:
                moved = (after.trim_page - before.trim_page) % before.total_pages
                say(
                    f"Trim moved forward {moved} pages, {moved * 4096 / 1e6:.1f} MB of band storage"
                )
        if restore and client.is_connected:
            await finish_restore(session, before, directory)
        elif restore:
            say(RESTORE_FAILED.format(page=before.trim_page, directory=shlex.quote(str(directory))))
        else:
            say("No --restore: WHOOP will not receive this history.")
    finally:
        if client.is_connected:
            await client.disconnect()
        writer.close()
    finish(directory, drain_info)
    return code


@dataclasses.dataclass
class _Drain:
    handled: int  # HISTORY_END frames dealt with so far
    chunks: int = 0  # chunks acknowledged
    outcome: str = "the band reporting HISTORY_COMPLETE"
    complete: bool = False
    limited: bool = False  # stopped at --max-chunks, on purpose
    timed_out: bool = False


async def _drain_loop(
    args: argparse.Namespace, client: Any, session: Session, drain: _Drain, started: float
) -> None:
    """Acknowledge each chunk once it is on disk, until the band says it is done, falls
    silent, disconnects or the chunk limit is reached. Updates `drain` as it goes, so
    an exception leaves it describing what had happened."""
    writer = session.writer
    meta_seen = len(session.metadata)
    seen_received, last_activity = writer.received, time.monotonic()
    while META_HISTORY_COMPLETE not in session.metadata[meta_seen:]:
        await asyncio.sleep(0.02)
        now = time.monotonic()
        if writer.received != seen_received:
            seen_received, last_activity = writer.received, now
        if len(session.end_frames) > drain.handled:
            end_frame = session.end_frames[drain.handled]
            drain.handled += 1
            writer.sync()  # on disk first: after the acknowledgement the band forgets it
            await session.acknowledge(end_frame)
            drain.chunks += 1
            if drain.chunks % 100 == 0:
                megabytes = writer.received_bytes / 1e6
                say(f"  {drain.chunks} chunks, {megabytes:.1f} MB, {now - started:.0f} s")
            if args.max_chunks and drain.chunks >= args.max_chunks:
                drain.outcome = f"the --max-chunks limit of {args.max_chunks}"
                drain.limited = True
                await session.send(Command.ABORT_HISTORICAL_TRANSMITS)
                return
        elif not client.is_connected:
            drain.outcome = "the band disconnecting (unacknowledged data will be sent again)"
            return
        elif now - last_activity > args.idle_timeout:
            drain.outcome = f"{args.idle_timeout:.0f} s of silence"
            drain.timed_out = True
            await session.send(Command.ABORT_HISTORICAL_TRANSMITS)
            return
    drain.complete = True
