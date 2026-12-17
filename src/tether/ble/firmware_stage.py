"""Assemble the frames that stage a firmware image on the band, and nothing more.

This module is OFFLINE: it builds the exact ordered frames a staging run would send, so
they can be inspected without a band. It never opens a connection and never writes. The
live send lives in `scripts/band.py` behind a typed confirmation.

The sequence is start-load (142), then the image in `FIRMWARE_CHUNK_BYTES` chunks as
load-data (143), then verify (83). It never includes the commit (144): staging writes the
image into the band's flash but installs nothing, so this changes no firmware and cannot
restore withheld history on its own. See the section note in `band/commands.py`.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from tether.band.commands import (
    FIRMWARE_CHUNK_BYTES,
    build_firmware_load_data,
    build_firmware_start_load,
    build_firmware_verify,
)
from tether.protocol.packets import RESULT_SUCCESS

# A flash that runs out of battery part-way is the one failure the owner cannot recover
# from, so staging is refused below this (the threshold OpenStrap's own flow uses).
FIRMWARE_MIN_BATTERY = 50.0

# The word the owner must type before a live staging run; see scripts/band.py.
STAGE_CONFIRMATION = "stage"

# The separate phrase the owner must type before the irreversible commit (144). Deliberately
# longer and different from STAGE_CONFIRMATION so a staging confirmation can never commit.
COMMIT_CONFIRMATION = "commit and downgrade"

# Battery floor for the commit: higher than staging's, because power loss during the install
# write is the classic brick.
FIRMWARE_COMMIT_MIN_BATTERY = 80.0


@dataclass(frozen=True)
class StagePlan:
    """The complete, ordered frame sequence for staging one image. Builds, sends nothing."""

    image_sha256: str
    image_bytes: int
    chunk_bytes: int
    start_load: bytes
    load_data: tuple[bytes, ...]
    verify: bytes

    @property
    def frames(self) -> tuple[bytes, ...]:
        """Every frame, in send order."""
        return (self.start_load, *self.load_data, self.verify)

    @property
    def total_frames(self) -> int:
        return len(self.load_data) + 2


def plan_stage(image: bytes, *, chunk_bytes: int = FIRMWARE_CHUNK_BYTES) -> StagePlan:
    """Build the staging frames for `image`. Raises for an empty image or a bad chunk size.

    Sequence numbers count up from 0 and wrap at 255 (the frame field is one byte); a live
    run sends one frame at a time and waits for its reply, so a wrapped sequence is never
    ambiguous. The commit (144) is never built.
    """
    if not image:
        raise ValueError("image is empty")
    if not 1 <= chunk_bytes <= 255:
        raise ValueError(f"chunk size must be 1 to 255 bytes, got {chunk_bytes}")
    start_load = build_firmware_start_load(0)
    load_data: list[bytes] = []
    for index, offset in enumerate(range(0, len(image), chunk_bytes), start=1):
        chunk = image[offset : offset + chunk_bytes]
        load_data.append(build_firmware_load_data(offset, chunk, index))
    verify = build_firmware_verify(len(load_data) + 1)
    return StagePlan(
        image_sha256=hashlib.sha256(image).hexdigest(),
        image_bytes=len(image),
        chunk_bytes=chunk_bytes,
        start_load=start_load,
        load_data=tuple(load_data),
        verify=verify,
    )


def confirmed(answer: str) -> bool:
    """Whether the owner typed the staging confirmation word, ignoring case and spaces."""
    return answer.strip().lower() == STAGE_CONFIRMATION


def battery_sufficient(percent: float) -> bool:
    """Whether the band has enough charge to stage safely."""
    return percent >= FIRMWARE_MIN_BATTERY


def commit_confirmed(answer: str) -> bool:
    """Whether the owner typed the exact, separate commit phrase (not the staging word)."""
    return answer.strip().lower() == COMMIT_CONFIRMATION


def battery_sufficient_for_commit(percent: float) -> bool:
    """Whether the band has enough charge for the install write."""
    return percent >= FIRMWARE_COMMIT_MIN_BATTERY


class StagingReply(Protocol):
    """A command reply, as much of it as staging reads."""

    @property
    def result(self) -> int: ...

    @property
    def result_name(self) -> str: ...


class StagingSession(Protocol):
    """The three band calls staging makes. The real `scripts/band.py` Session satisfies it;
    a test can pass a fake. There is deliberately no commit (144) method anywhere."""

    async def firmware_start_load(self) -> StagingReply | None: ...
    async def firmware_load_data(self, offset: int, data: bytes) -> StagingReply | None: ...
    async def firmware_verify(self) -> StagingReply | None: ...


@dataclass(frozen=True)
class StageOutcome:
    ok: bool
    staged_chunks: int
    verify: str | None
    detail: str


def _reply_name(reply: StagingReply | None) -> str:
    return reply.result_name if reply is not None else "no reply"


async def run_staging(
    session: StagingSession,
    image: bytes,
    *,
    chunk_bytes: int = FIRMWARE_CHUNK_BYTES,
    on_progress: Callable[[int, int], None] | None = None,
) -> StageOutcome:
    """Start-load, then every chunk as load-data, then verify. Nothing more.

    Returns as soon as any step is not SUCCESS (or gives no reply), without sending another
    frame: the transfer is never retried. It calls only the three staging methods, so the
    commit (144) cannot be sent down any path here. The verdict in a successful outcome is
    the band's own verify result; staging installs nothing.
    """
    if not image:
        raise ValueError("image is empty")
    if not 1 <= chunk_bytes <= 255:
        raise ValueError(f"chunk size must be 1 to 255 bytes, got {chunk_bytes}")
    total = (len(image) + chunk_bytes - 1) // chunk_bytes

    start = await session.firmware_start_load()
    if start is None or start.result != RESULT_SUCCESS:
        return StageOutcome(False, 0, None, f"start-load: {_reply_name(start)}")

    staged = 0
    for offset in range(0, len(image), chunk_bytes):
        reply = await session.firmware_load_data(offset, image[offset : offset + chunk_bytes])
        if reply is None or reply.result != RESULT_SUCCESS:
            return StageOutcome(
                False, staged, None, f"load-data at offset {offset}: {_reply_name(reply)}"
            )
        staged += 1
        if on_progress is not None:
            on_progress(staged, total)

    verify = await session.firmware_verify()
    if verify is None or verify.result != RESULT_SUCCESS:
        return StageOutcome(False, staged, _reply_name(verify), f"verify: {_reply_name(verify)}")
    return StageOutcome(True, staged, verify.result_name, "verified")


class CommitSession(Protocol):
    """The one call the commit makes. Kept apart from StagingSession so run_staging, which
    takes only a StagingSession, has no way to reach the commit (144)."""

    async def firmware_commit(self) -> StagingReply | None: ...


async def run_commit(session: CommitSession) -> StageOutcome:
    """Send the install (144). IRREVERSIBLE. Call only after a same-session verify SUCCESS
    and the owner's separate commit confirmation; `scripts/band.py` enforces both."""
    reply = await session.firmware_commit()
    if reply is None or reply.result != RESULT_SUCCESS:
        return StageOutcome(False, 0, _reply_name(reply), f"commit: {_reply_name(reply)}")
    return StageOutcome(True, 0, reply.result_name, "committed")


def summarize_plan(plan: StagePlan) -> dict[str, object]:
    """A JSON-friendly view: identity, counts, and the first and last frames as hex."""
    return {
        "image_sha256": plan.image_sha256,
        "image_bytes": plan.image_bytes,
        "chunk_bytes": plan.chunk_bytes,
        "load_data_frames": len(plan.load_data),
        "total_frames": plan.total_frames,
        "start_load_frame": plan.start_load.hex(),
        "first_load_data_frame": plan.load_data[0].hex(),
        "last_load_data_frame": plan.load_data[-1].hex(),
        "verify_frame": plan.verify.hex(),
        "note": (
            "Offline plan only. Staging writes the band's flash and installs nothing; "
            "the commit (144) is never sent, so no firmware changes and no history is "
            "restored. The result of a live run is the band's verify verdict."
        ),
    }
