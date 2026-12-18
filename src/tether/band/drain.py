"""Draining stored history, and putting the band's sync position back afterwards.

The order in `stage_drain` is what keeps data safe: a chunk is written and fsynced
before it is acknowledged, because the band then forgets it. `tests/test_band_cli.py`
pins that order and every way a drain can end.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import time
from pathlib import Path
from typing import Any

from tether.band.commands import CommandNotAllowedError, rewind_page
from tether.band.output import say, write_json
from tether.band.reports import finish
from tether.band.session import Session, open_session
from tether.protocol.packets import META_HISTORY_COMPLETE, Command, DataRange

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


async def finish_restore(session: Session, original: DataRange, directory: Path) -> None:
    say("Putting the band's sync position back ...")
    if await session.restore_trim(original):
        say(RESTORE_OK.format(page=original.trim_page))
    else:
        say(RESTORE_FAILED.format(page=original.trim_page, directory=directory))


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
    try:
        await session.hello()
        before = await session.data_range("before")
        if before is None:
            say("No history range, so not draining.")
            return 4
        write_json(directory / RANGE_FILE, dataclasses.asdict(before))
        started = time.monotonic()
        chunks = handled = 0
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
        seen_received, last_activity = writer.received, time.monotonic()
        outcome = "the band reporting HISTORY_COMPLETE"
        while META_HISTORY_COMPLETE not in session.metadata[meta_seen:]:
            await asyncio.sleep(0.02)
            now = time.monotonic()
            if writer.received != seen_received:
                seen_received, last_activity = writer.received, now
            if len(session.end_frames) > handled:
                end_frame = session.end_frames[handled]
                handled += 1
                writer.sync()  # on disk first: after the acknowledgement the band forgets it
                await session.acknowledge(end_frame)
                chunks += 1
                if chunks % 100 == 0:
                    megabytes = writer.received_bytes / 1e6
                    say(f"  {chunks} chunks, {megabytes:.1f} MB, {now - started:.0f} s")
                if args.max_chunks and chunks >= args.max_chunks:
                    outcome = f"the --max-chunks limit of {args.max_chunks}"
                    await session.send(Command.ABORT_HISTORICAL_TRANSMITS)
                    break
            elif not client.is_connected:
                outcome = "the band disconnecting (unacknowledged data will be sent again)"
                break
            elif now - last_activity > args.idle_timeout:
                outcome = f"{args.idle_timeout:.0f} s of silence"
                drain_info["timed_out"] = True
                await session.send(Command.ABORT_HISTORICAL_TRANSMITS)
                break
        writer.sync()
        elapsed = time.monotonic() - started
        say(f"Drain ended with {outcome}: {chunks} chunks acknowledged in {elapsed:.0f} s")
        drain_info.update(end_reason=outcome, chunks_acknowledged=chunks, seconds=round(elapsed, 1))
        if client.is_connected:
            await asyncio.sleep(1.5)
            after = await session.data_range("after")
            if after is not None and before.total_pages:
                moved = (after.trim_page - before.trim_page) % before.total_pages
                say(
                    f"Trim moved forward {moved} pages, {moved * 4096 / 1e6:.1f} MB of band storage"
                )
            if args.restore or args.reread_hours:
                await finish_restore(session, before, directory)
            else:
                say("No --restore: WHOOP will not receive this history.")
        elif args.restore or args.reread_hours:
            say(RESTORE_FAILED.format(page=before.trim_page, directory=directory))
    finally:
        if client.is_connected:
            await client.disconnect()
        writer.close()
    return finish(directory, drain_info)
