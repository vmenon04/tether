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
import sys
import traceback

from tether.band.connection import bleak_installed, run_stage
from tether.band.drain import stage_drain, stage_restore
from tether.band.firmware_live import stage_firmware_stage
from tether.band.output import OUTPUT, say
from tether.band.reports import stage_authorization, stage_report
from tether.band.stages import (
    stage_clock,
    stage_config,
    stage_hr,
    stage_peek,
    stage_scan,
    stage_status,
)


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
