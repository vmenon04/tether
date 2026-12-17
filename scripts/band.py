"""Talk to a WHOOP 5.0 over Bluetooth LE and save every byte it sends.

Run from the repository root. bleak is in the optional `ble` dependency group, so the
server image does not carry it:

    uv run --group ble python scripts/band.py scan
    uv run --group ble python scripts/band.py hr --seconds 120
    uv run --group ble python scripts/band.py status
    uv run --group ble python scripts/band.py clock
    uv run --group ble python scripts/band.py peek
    uv run --group ble python scripts/band.py drain
    uv run --group ble python scripts/band.py report captures/<run>
    uv run --group ble python scripts/band.py authorization captures/*

Stages, in order of how much they touch the band:

    scan    listen for the band's advertisement. Sends nothing.
    hr      connect WITHOUT pairing, list the band's services, record the standard
            heart-rate stream. Sends nothing.
    status  pair, say hello, read battery and the history range twice.
    clock   read the band's clock and, if it is more than a minute off, set it to this
            Mac's time and read it back. A band whose battery ran flat restarts in the
            year 2000 and stores nothing until its clock is set. --check only reads.
    peek    request stored history and record the first burst. It is NOT acknowledged,
            so the band's sync position does not move and the WHOOP app loses nothing.
            The range is read before and after to prove that.

Every notification is written to captures/<run>/notifications.jsonl before anything
else happens to it. That directory is git-ignored: it holds biometric data.
Each run also leaves there output.log (everything it printed, stdout and stderr, with
times) and diagnostics.json: every command and reply code, the transfer states, events
(battery level included), console text, the range before and after, how many history
records arrived, and whether the band merely accepted the request or actually started
a transfer. `report` prints the same for any capture, old ones included.
--memfault also records fd4b0007 (Memfault diagnostics). It only subscribes, sends no
command, and the bytes are kept raw: their format is not documented. Each notification
is also saved on its own, with its time and length, in memfault.jsonl.

    drain   read ALL stored history, acknowledging each chunk once it is on disk.
            This CONSUMES it: the band's sync position moves, and the WHOOP app will
            never receive or score those hours. It asks before starting.
            With --restore the position is put back afterwards and checked, so the
            WHOOP app uploads the same history when it next syncs.
            With --reread-hours N it first moves the position back about N hours, to
            read history the app has already synced, and always restores afterwards.
    restore put the position back for an earlier drain that could not (lost connection).

Offline, reading saved captures only (no Bluetooth):

    report         the summary and diagnosis of one capture.
    authorization  across many captures: each history request's outcome, the band's
                   certificate and lock log lines with boot number and time, when the
                   certificate counter runs out, whether trim has moved, and when the
                   write head would reach trim at the current rate.

Only the commands in tether.band.commands.ALLOWED can be sent, plus the history
acknowledgement, which can only echo the token the band itself just sent, and the
clock setting, which can only copy this Mac's current time.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import sys
import time
import traceback
from pathlib import Path
from typing import Any

from tether.band.commands import CommandNotAllowedError, rewind_page
from tether.band.connection import bleak_installed, run_stage
from tether.band.firmware_stage import (
    FIRMWARE_COMMIT_MIN_BATTERY,
    FIRMWARE_MIN_BATTERY,
    StageOutcome,
    battery_sufficient,
    battery_sufficient_for_commit,
    commit_confirmed,
    confirmed,
    plan_stage,
    run_commit,
    run_staging,
)
from tether.band.output import OUTPUT, say, write_json
from tether.band.reports import finish, stage_authorization, stage_report
from tether.band.session import Session, open_session
from tether.band.stages import (
    stage_clock,
    stage_config,
    stage_hr,
    stage_peek,
    stage_scan,
    stage_status,
)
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


FIRMWARE_STAGE_WARNING = """\
This writes a firmware image into the band's flash as a STAGED image. Writing it
(commands 142 and 143) is destructive and has no documented bound on what it overwrites:
it may destroy unsynced history the band still holds. It then asks the band to verify
the staged image (command 83).
It does NOT install anything: the commit (command 144) is never sent, so the firmware
does not change and withheld history is not restored. The only result is the band's
verify verdict. It cannot be retried mid-transfer; a dropped link means starting over.
Type 'stage' to go ahead: """


COMMIT_WARNING = """\
This INSTALLS the staged image and downgrades the firmware. It is IRREVERSIBLE from here.
If the band will not boot the older firmware it may be bricked. It will probably erase the
withheld history still on the band and reset the lock and certificate state, and it is NOT
known to restore history. Do not disconnect power until the band has rebooted.
Type 'commit and downgrade' to install: """


async def _commit_staged_image(session: Session, battery_percent: float) -> StageOutcome:
    """Battery gate, a second typed confirmation, then the commit. Called only after a
    same-session verify SUCCESS."""
    if not battery_sufficient_for_commit(battery_percent):
        say(f"Battery {battery_percent:.0f}% is below {FIRMWARE_COMMIT_MIN_BATTERY:.0f}%.")
        say("Too low to risk an install; staged but not committed.")
        return StageOutcome(False, 0, None, "battery too low for commit")
    answer = await asyncio.to_thread(input, COMMIT_WARNING)
    if not commit_confirmed(answer):
        say("Not committing. The image is staged but nothing was installed.")
        return StageOutcome(False, 0, None, "commit not confirmed")
    say("Sending commit (144) ...")
    result = await run_commit(session)
    if result.ok:
        say(f"COMMIT: {result.verify}. The band accepted the install.")
        say("Let it reboot, then run 'status' to read the firmware version; do not resend.")
    else:
        say(f"Commit reply: {result.detail}. Do not retry blindly; check the band with 'status'.")
    return result


async def stage_firmware_stage(args: argparse.Namespace) -> int:
    image_path = Path(args.image)
    try:
        image = await asyncio.to_thread(image_path.read_bytes)
    except OSError as exc:
        say(f"Cannot read image {image_path}: {exc}")
        return 2
    try:
        plan = plan_stage(image, chunk_bytes=args.chunk)
    except ValueError as exc:
        say(f"Cannot plan staging: {exc}")
        return 2
    say(f"Image {image_path.name}: {plan.image_bytes} bytes, sha256 {plan.image_sha256}")
    say(
        f"{plan.total_frames} frames: 1 start-load, {len(plan.load_data)} load-data, 1 verify. "
        "The commit (144) is never sent."
    )
    answer = await asyncio.to_thread(input, FIRMWARE_STAGE_WARNING)
    if not confirmed(answer):
        say("Not staging.")
        return 0

    opened = await open_session(args, "firmware-stage")
    if opened is None:
        return 3
    client, session, directory = opened
    info: dict[str, Any] = {
        "image": image_path.name,
        "image_sha256": plan.image_sha256,
        "image_bytes": plan.image_bytes,
        "chunk_bytes": plan.chunk_bytes,
        "committed": False,
    }
    outcome = None
    try:
        hello = await session.hello()
        if hello is None:
            say("No hello reply; not staging.")
            return 4
        if not battery_sufficient(hello.battery_percent):
            say(f"Battery {hello.battery_percent:.0f}% is below {FIRMWARE_MIN_BATTERY:.0f}%.")
            say("A flash that runs out of battery can brick the band; not staging.")
            return 4
        before = await session.data_range("before")
        if before is not None and before.pages_behind:
            say(f"WARNING: {before.pages_behind} pages are not yet synced; staging may lose them.")

        say(f"Staging {plan.total_frames} frames. The commit (144) is never sent ...")
        started = time.monotonic()

        def progress(done: int, total: int) -> None:
            if done % 500 == 0:
                say(f"  {done}/{total} chunks, {time.monotonic() - started:.0f} s")

        outcome = await run_staging(
            session, image, chunk_bytes=plan.chunk_bytes, on_progress=progress
        )
        if outcome.ok:
            say(f"VERIFY: {outcome.verify}.")
        else:
            say(
                f"Aborted: {outcome.detail}. {outcome.staged_chunks} chunks staged. No commit sent."
            )
        info.update(
            result=outcome.detail,
            staged_chunks=outcome.staged_chunks,
            verify=outcome.verify,
            ok=outcome.ok,
        )

        if outcome.ok and args.commit:
            committed = await _commit_staged_image(session, hello.battery_percent)
            info["committed"] = committed.ok
            info["commit_result"] = committed.detail
        elif outcome.ok:
            say("Nothing was installed; the commit (144) was not sent (pass --commit to install).")
    finally:
        if client.is_connected:
            await client.disconnect()
        session.writer.close()
    finish(directory, extra=info)
    return 0 if outcome is not None and outcome.ok else 5


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    stages = parser.add_subparsers(dest="stage", required=True)

    def add(name: str, summary: str) -> argparse.ArgumentParser:
        stage = stages.add_parser(name, help=summary)
        stage.add_argument("--timeout", type=float, default=30.0, help="scan and connect timeout")
        return stage

    add("scan", "look for the band; sends nothing")
    hr = add("hr", "unpaired heart-rate stream; sends nothing")
    hr.add_argument("--seconds", type=int, default=120)
    status = add("status", "pair, hello, battery, history range twice")
    status.add_argument("--gap", type=int, default=180, help="seconds between range readings")
    clock = add("clock", "set the band's clock to this Mac's if it is off")
    clock.add_argument("--check", action="store_true", help="only read the clock")
    clock.add_argument(
        "--max-drift", type=int, default=60, help="seconds off before the clock is set"
    )
    config = add("config", "read one approved configuration key once (command 121)")
    config.add_argument("--key", required=True, help="an approved key; see CONFIG_READ_KEYS")
    peek = add("peek", "record the first history burst without acknowledging it")
    peek.add_argument("--burst-timeout", type=float, default=45.0)
    drain = add("drain", "read and CONSUME all unsynced history")
    drain.add_argument("--max-chunks", type=int, default=0, help="stop after this many (0: all)")
    drain.add_argument("--idle-timeout", type=float, default=30.0)
    drain.add_argument("--yes", action="store_true", help="skip the confirmation")
    drain.add_argument(
        "--restore",
        action="store_true",
        help="afterwards put the sync position back so the WHOOP app still gets everything",
    )
    drain.add_argument(
        "--reread-hours",
        type=float,
        default=0.0,
        help="first move the sync position back about this many hours, to read history the "
        "WHOOP app has already synced; the position is always restored afterwards",
    )
    restore = add("restore", "put the sync position back for an earlier drain")
    restore.add_argument("directory", help="the drain's capture directory")
    firmware = add(
        "firmware-stage", "stage a firmware image and ask the band to verify it; never installs"
    )
    firmware.add_argument("--image", required=True, help="the firmware image to stage")
    firmware.add_argument(
        "--chunk", type=int, default=128, help="bytes per load-data frame (1-255)"
    )
    firmware.add_argument(
        "--commit",
        action="store_true",
        help="after a verify SUCCESS, INSTALL the image (144): irreversible, asks again",
    )
    for stage in (status, clock, config, peek, drain, restore, firmware):
        stage.add_argument("--pair-timeout", type=float, default=90.0)
        stage.add_argument("--attempts", type=int, default=3)
        stage.add_argument("--no-prompt", action="store_true", help="do not wait for Enter")
        stage.add_argument(
            "--memfault",
            action="store_true",
            help="also record fd4b0007 (Memfault diagnostics), raw; sends no command",
        )
    report = stages.add_parser("report", help="summarise a saved capture")
    report.add_argument("directory")
    authorization = stages.add_parser(
        "authorization", help="certificate, lock and storage evidence across saved captures"
    )
    authorization.add_argument("directories", nargs="+")
    authorization.add_argument("--json", help="also write everything to this file")

    args = parser.parse_args()
    if args.stage == "report":
        return stage_report(args)
    if args.stage == "authorization":
        return stage_authorization(args)
    runner = {
        "scan": stage_scan,
        "hr": stage_hr,
        "status": stage_status,
        "clock": stage_clock,
        "config": stage_config,
        "peek": stage_peek,
        "drain": stage_drain,
        "restore": stage_restore,
        "firmware-stage": stage_firmware_stage,
    }
    if not bleak_installed():
        say("bleak is not installed. Run: uv run --group ble python scripts/band.py ...")
        return 1
    sys.stdout = OUTPUT.stream("stdout", sys.stdout)
    sys.stderr = OUTPUT.stream("stderr", sys.stderr)
    try:
        return asyncio.run(run_stage(runner[args.stage], args))
    except KeyboardInterrupt:
        say("Stopped. Whatever was received is already on disk.")
        return 130
    except Exception:
        traceback.print_exc()  # into output.log as well as the terminal
        return 1
    finally:
        OUTPUT.close()


if __name__ == "__main__":
    sys.exit(main())
