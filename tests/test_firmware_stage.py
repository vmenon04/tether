from __future__ import annotations

import hashlib
import struct

import pytest

from tether.ble.firmware_stage import plan_stage, summarize_plan
from tether.ble.framing import check_frame


def test_plan_orders_start_load_then_chunks_then_verify() -> None:
    image = bytes(range(256)) * 2  # 512 bytes -> 4 chunks of 128
    plan = plan_stage(image, chunk_bytes=128)

    assert plan.image_bytes == 512
    assert plan.image_sha256 == hashlib.sha256(image).hexdigest()
    assert len(plan.load_data) == 4
    assert plan.total_frames == 6
    assert plan.frames == (plan.start_load, *plan.load_data, plan.verify)

    for frame in plan.frames:
        check_frame(frame)
    assert plan.start_load[10] == 142
    assert {frame[10] for frame in plan.load_data} == {143}
    assert plan.verify[10] == 83
    assert all(frame[10] != 144 for frame in plan.frames)  # never a commit


def test_plan_covers_the_whole_image_with_correct_offsets_and_a_short_last_chunk() -> None:
    image = bytes(range(200))  # 200 bytes -> 128 + 72
    plan = plan_stage(image, chunk_bytes=128)
    assert len(plan.load_data) == 2

    rebuilt = bytearray()
    for frame in plan.load_data:
        offset = struct.unpack_from("<I", frame, 12)[0]
        length = frame[16]
        assert offset == len(rebuilt)
        rebuilt += frame[17 : 17 + length]
    assert bytes(rebuilt) == image
    assert plan.load_data[-1][16] == 72


@pytest.mark.parametrize("bad_chunk", [0, 256])
def test_plan_refuses_an_empty_image_or_a_bad_chunk_size(bad_chunk: int) -> None:
    with pytest.raises(ValueError, match="empty"):
        plan_stage(b"", chunk_bytes=128)
    with pytest.raises(ValueError, match="chunk size"):
        plan_stage(b"x", chunk_bytes=bad_chunk)


def test_summary_counts_frames_and_says_nothing_is_installed() -> None:
    summary = summarize_plan(plan_stage(bytes(300), chunk_bytes=128))
    assert summary["load_data_frames"] == 3
    assert summary["total_frames"] == 5
    assert "installs nothing" in summary["note"]  # type: ignore[operator]
    assert "144" in summary["note"]  # type: ignore[operator]
