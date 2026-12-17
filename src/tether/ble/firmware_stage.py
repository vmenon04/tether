"""Assemble the frames that stage a firmware image on the band, and nothing more.

This module is OFFLINE: it builds the exact ordered frames a staging run would send, so
they can be inspected without a band. It never opens a connection and never writes. The
live send lives in `scripts/band.py` behind a typed confirmation.

The sequence is start-load (142), then the image in `FIRMWARE_CHUNK_BYTES` chunks as
load-data (143), then verify (83). It never includes the commit (144): staging writes the
image into the band's flash but installs nothing, so this changes no firmware and cannot
restore withheld history on its own. See the section note in `commands.py`.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from tether.ble.commands import (
    FIRMWARE_CHUNK_BYTES,
    build_firmware_load_data,
    build_firmware_start_load,
    build_firmware_verify,
)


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
