"""Staging, verifying and installing a firmware image on the band: the live half of
`firmware_stage`, which plans offline.

`Session` has no firmware methods. Staging (142, 143, 83) goes through `StagingLink` and the
install (144) through `CommitLink`, which only `_commit_staged_image` builds, after a
same-session verify SUCCESS, the battery check and the second typed confirmation.
"""

from __future__ import annotations

import argparse
import asyncio
import time
from pathlib import Path
from typing import Any

from tether.band.commands import (
    FIRMWARE_COMMIT,
    FIRMWARE_LOAD_DATA,
    FIRMWARE_START_LOAD,
    FIRMWARE_VERIFY,
    build_firmware_commit,
    build_firmware_load_data,
    build_firmware_start_load,
    build_firmware_verify,
)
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
from tether.band.output import say
from tether.band.reports import finish
from tether.band.session import Session, open_session
from tether.protocol.packets import CommandResponse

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


class StagingLink:
    """The three staging calls on one session. Satisfies `firmware_stage.StagingSession`."""

    def __init__(self, session: Session) -> None:
        self.session = session

    async def firmware_start_load(self) -> CommandResponse | None:
        """Begin staging a firmware image (142). DESTRUCTIVE; installs nothing."""
        seen = len(self.session.responses)
        self.session.sequence = (self.session.sequence + 1) & 0xFF
        await self.session.write(build_firmware_start_load(self.session.sequence))
        return await self.session.reply(FIRMWARE_START_LOAD, seen)

    async def firmware_load_data(self, offset: int, data: bytes) -> CommandResponse | None:
        """Stage one chunk at `offset` (143). DESTRUCTIVE; installs nothing."""
        seen = len(self.session.responses)
        self.session.sequence = (self.session.sequence + 1) & 0xFF
        await self.session.write(build_firmware_load_data(offset, data, self.session.sequence))
        return await self.session.reply(FIRMWARE_LOAD_DATA, seen, wait_seconds=5)

    async def firmware_verify(self) -> CommandResponse | None:
        """Ask the band to verify the staged image (83). Checks only; writes nothing."""
        seen = len(self.session.responses)
        self.session.sequence = (self.session.sequence + 1) & 0xFF
        await self.session.write(build_firmware_verify(self.session.sequence))
        return await self.session.reply(FIRMWARE_VERIFY, seen, wait_seconds=30)


class CommitLink:
    """The install on one session. Satisfies `firmware_stage.CommitSession`."""

    def __init__(self, session: Session) -> None:
        self.session = session

    async def firmware_commit(self) -> CommandResponse | None:
        """Install the staged image (144). IRREVERSIBLE; the downgrade itself."""
        seen = len(self.session.responses)
        self.session.sequence = (self.session.sequence + 1) & 0xFF
        await self.session.write(build_firmware_commit(self.session.sequence))
        return await self.session.reply(FIRMWARE_COMMIT, seen, wait_seconds=30)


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
    result = await run_commit(CommitLink(session))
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
            StagingLink(session), image, chunk_bytes=plan.chunk_bytes, on_progress=progress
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
