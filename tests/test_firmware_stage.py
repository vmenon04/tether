from __future__ import annotations

import asyncio
import hashlib
import struct
from dataclasses import dataclass, field
from typing import Any

import pytest

from tether.band.firmware_stage import (
    FIRMWARE_COMMIT_MIN_BATTERY,
    FIRMWARE_MIN_BATTERY,
    battery_sufficient,
    battery_sufficient_for_commit,
    commit_confirmed,
    confirmed,
    plan_stage,
    run_commit,
    run_staging,
    summarize_plan,
)
from tether.protocol.framing import check_frame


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


# --- the staging sequence (run_staging), driven by a fake session, no band -----------------

_RESULT_NAMES = {0: "FAILURE", 1: "SUCCESS", 2: "PENDING", 3: "UNSUPPORTED"}


@dataclass
class FakeReply:
    result: int

    @property
    def result_name(self) -> str:
        return _RESULT_NAMES.get(self.result, str(self.result))


@dataclass
class FakeSession:
    """Programmable replies and a commit guard. `None` for a step means "no reply".
    `loads` may be one result for every chunk or a list of per-chunk results."""

    start: int | None = 1
    loads: int | list[int | None] | None = 1
    verify: int | None = 1
    calls: list[tuple[Any, ...]] = field(default_factory=list)
    _load_index: int = 0

    async def firmware_start_load(self) -> FakeReply | None:
        self.calls.append(("start",))
        return None if self.start is None else FakeReply(self.start)

    async def firmware_load_data(self, offset: int, data: bytes) -> FakeReply | None:
        self.calls.append(("load", offset, len(data)))
        result = self.loads[self._load_index] if isinstance(self.loads, list) else self.loads
        self._load_index += 1
        return None if result is None else FakeReply(result)

    async def firmware_verify(self) -> FakeReply | None:
        self.calls.append(("verify",))
        return None if self.verify is None else FakeReply(self.verify)

    async def firmware_commit(self) -> FakeReply:  # the guard: run_staging must never call this
        self.calls.append(("commit",))
        raise AssertionError("the commit (144) must never be sent")


def _kinds(session: FakeSession) -> list[str]:
    return [call[0] for call in session.calls]


def test_run_staging_sends_start_then_every_chunk_then_verify() -> None:
    session = FakeSession(start=1, loads=1, verify=1)
    outcome = asyncio.run(run_staging(session, bytes(300), chunk_bytes=128))
    assert outcome.ok
    assert outcome.staged_chunks == 3
    assert outcome.verify == "SUCCESS"
    assert _kinds(session) == ["start", "load", "load", "load", "verify"]


@pytest.mark.parametrize("start", [0, 3, None])
def test_run_staging_aborts_when_start_load_is_not_success(start: int | None) -> None:
    session = FakeSession(start=start)
    outcome = asyncio.run(run_staging(session, bytes(300), chunk_bytes=128))
    assert not outcome.ok
    assert outcome.staged_chunks == 0
    assert outcome.verify is None
    assert _kinds(session) == ["start"]  # no chunk, no verify, no commit


def test_run_staging_stops_at_a_failed_chunk_and_sends_nothing_after() -> None:
    session = FakeSession(start=1, loads=[1, 1, 0, 1], verify=1)  # third chunk fails
    outcome = asyncio.run(run_staging(session, bytes(512), chunk_bytes=128))  # four chunks
    assert not outcome.ok
    assert outcome.staged_chunks == 2
    assert outcome.verify is None
    assert _kinds(session) == ["start", "load", "load", "load"]  # no verify, no commit
    assert "offset 256" in outcome.detail


def test_run_staging_stops_on_a_missing_chunk_reply() -> None:
    session = FakeSession(start=1, loads=[1, None], verify=1)
    outcome = asyncio.run(run_staging(session, bytes(200), chunk_bytes=128))  # two chunks
    assert not outcome.ok
    assert outcome.staged_chunks == 1
    assert _kinds(session) == ["start", "load", "load"]


def test_run_staging_reports_the_bands_rejection_at_verify_without_committing() -> None:
    session = FakeSession(start=1, loads=1, verify=0)  # band rejects the staged image
    outcome = asyncio.run(run_staging(session, bytes(300), chunk_bytes=128))
    assert not outcome.ok
    assert outcome.staged_chunks == 3
    assert outcome.verify == "FAILURE"
    assert session.calls[-1] == ("verify",)  # verify ran; commit never did


def test_run_staging_never_calls_commit_and_the_guard_would_catch_it() -> None:
    session = FakeSession(start=1, loads=1, verify=1)
    asyncio.run(run_staging(session, bytes(1000), chunk_bytes=128))
    assert "commit" not in _kinds(session)
    with pytest.raises(AssertionError, match="commit"):
        asyncio.run(session.firmware_commit())


def test_run_staging_reports_progress_for_every_staged_chunk() -> None:
    seen: list[tuple[int, int]] = []
    session = FakeSession(start=1, loads=1, verify=1)
    asyncio.run(
        run_staging(
            session, bytes(300), chunk_bytes=128, on_progress=lambda d, t: seen.append((d, t))
        )
    )
    assert seen == [(1, 3), (2, 3), (3, 3)]


@pytest.mark.parametrize(
    ("answer", "ok"),
    [
        ("stage", True),
        ("  STAGE ", True),
        ("Stage", True),
        ("yes", False),
        ("", False),
        ("staged", False),
    ],
)
def test_confirmed_requires_the_exact_word(answer: str, ok: bool) -> None:
    assert confirmed(answer) is ok


def test_battery_threshold_is_fifty_percent() -> None:
    assert FIRMWARE_MIN_BATTERY == 50.0
    assert battery_sufficient(50.0)
    assert battery_sufficient(80.0)
    assert not battery_sufficient(49.9)


# --- the commit (run_commit), the install step, driven by a fake session -------------------


@dataclass
class FakeCommitSession:
    """A session whose only call is the commit, with a programmable result."""

    commit: int | None = 1
    calls: list[str] = field(default_factory=list)

    async def firmware_commit(self) -> FakeReply | None:
        self.calls.append("commit")
        return None if self.commit is None else FakeReply(self.commit)


def test_run_commit_sends_the_install_and_reports_success() -> None:
    session = FakeCommitSession(commit=1)
    outcome = asyncio.run(run_commit(session))
    assert outcome.ok
    assert outcome.verify == "SUCCESS"
    assert outcome.detail == "committed"
    assert session.calls == ["commit"]


@pytest.mark.parametrize("commit", [0, 3, None])
def test_run_commit_reports_a_failed_or_missing_commit_reply(commit: int | None) -> None:
    session = FakeCommitSession(commit=commit)
    outcome = asyncio.run(run_commit(session))
    assert not outcome.ok
    assert session.calls == ["commit"]


def test_run_staging_session_cannot_reach_commit() -> None:
    """run_staging takes a StagingSession, which has no firmware_commit, so the install can
    never be sent from the staging path. The staging fake's commit guard confirms it."""
    assert not hasattr(run_staging, "firmware_commit")
    session = FakeSession(start=1, loads=1, verify=1)
    asyncio.run(run_staging(session, bytes(300), chunk_bytes=128))
    assert "commit" not in _kinds(session)


@pytest.mark.parametrize(
    ("answer", "ok"),
    [
        ("commit and downgrade", True),
        ("  Commit And Downgrade ", True),
        ("commit", False),
        ("stage", False),
        ("downgrade", False),
        ("", False),
    ],
)
def test_commit_confirmed_requires_the_exact_distinct_phrase(answer: str, ok: bool) -> None:
    assert commit_confirmed(answer) is ok
    # the staging word must never satisfy the commit gate
    if answer.strip().lower() == "stage":
        assert confirmed(answer)
        assert not commit_confirmed(answer)


def test_commit_battery_floor_is_higher_than_staging() -> None:
    assert FIRMWARE_COMMIT_MIN_BATTERY == 80.0
    assert FIRMWARE_COMMIT_MIN_BATTERY > FIRMWARE_MIN_BATTERY
    assert battery_sufficient_for_commit(80.0)
    assert not battery_sufficient_for_commit(79.9)
    assert battery_sufficient(60.0)
    assert not battery_sufficient_for_commit(60.0)
