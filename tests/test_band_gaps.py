"""Gaps in band history (issue #9). Synthetic records and frames only; no real data."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import respx
from sqlalchemy import select

from tether.capture.files import NOTIFICATIONS_FILE
from tether.capture.records import load_capture
from tether.config import Settings
from tether.db import SessionFactory
from tether.health import LostData, alert_lost_data
from tether.models import BleGap
from tether.pipeline.gaps import (
    BOOT,
    CHARGING_ON,
    RTC_LOST,
    WRIST_OFF,
    WRIST_ON,
    Cause,
    Gap,
    find_gaps,
)
from tether.pipeline.importer import CaptureWatcher, _seen_whole, import_captures
from tether.pipeline.metrics import NightMetrics
from tether.pipeline.store import store_gaps
from tether.protocol.decode import BandEvent, Biometric
from tether.protocol.vendor.whoop5 import synth
from tether.worker.jobs import lost_data

T0 = 1_796_000_000  # 2026-12-01 in UTC
NY = ZoneInfo("America/New_York")
NTFY = "https://ntfy.test/tether-topic"
DATA_CHAR = "fd4b0005-cce1-4033-93ce-002d5875f58a"
EVENTS_CHAR = "fd4b0004-cce1-4033-93ce-002d5875f58a"


def records(*runs: tuple[int, int, int]) -> list[Biometric]:
    """Runs of per-second records: (first second after T0, count, first record index)."""
    return [
        Biometric(T0 + start + i, index + i, 60, (), "WAKE", None, None)
        for start, count, index in runs
        for i in range(count)
    ]


def event(number: int, second: int) -> BandEvent:
    return BandEvent(T0 + second, 0, number, str(number), None, "")


def test_continuous_history_has_no_gaps() -> None:
    assert find_gaps(records((0, 600, 1)), []) == []


def test_a_short_pause_is_not_a_gap() -> None:
    # A restart alone stops recording for 10 to 70 seconds.
    assert find_gaps(records((0, 60, 1), (119, 60, 61)), [event(BOOT, 55)]) == []


def test_a_pause_after_a_restart() -> None:
    # Pairing mode restarts the band; the restart logs a wrist on/off blip, then the band
    # records nothing for a while. The index carries on where it stopped.
    history = records((0, 60, 1), (60 + 26 * 60, 60, 61))
    events = [event(BOOT, 52), event(WRIST_ON, 56), event(WRIST_OFF, 57)]
    assert find_gaps(history, events) == [Gap(T0 + 59, T0 + 60 + 26 * 60, 0, Cause.RESTART)]


def test_off_the_wrist_is_not_worn() -> None:
    history = records((0, 60, 1), (3600, 60, 61))
    events = [event(WRIST_ON, 0), event(WRIST_OFF, 59), event(WRIST_ON, 3600)]
    assert [g.cause for g in find_gaps(history, events)] == [Cause.NOT_WORN]


def test_off_the_wrist_on_the_charger() -> None:
    history = records((0, 60, 1), (3600, 60, 61))
    # Seen both ways round: the charger first and then WRIST_OFF, or the reverse.
    charger_first = [event(WRIST_ON, 0), event(CHARGING_ON, 53), event(WRIST_OFF, 59)]
    wrist_first = [event(WRIST_ON, 0), event(WRIST_OFF, 59), event(CHARGING_ON, 167)]
    for events in (charger_first, wrist_first):
        [gap] = find_gaps(history, events)
        assert gap.cause == Cause.CHARGING
        assert not gap.cause.is_loss
    # On the wrist with the battery pack the band keeps recording: no gap at all.
    assert find_gaps(records((0, 3600, 1)), [event(WRIST_ON, 0), event(CHARGING_ON, 600)]) == []


def test_a_charge_long_before_is_just_not_worn() -> None:
    history = records((0, 60, 1), (3600, 60, 61))
    events = [event(CHARGING_ON, -3600), event(WRIST_ON, 0), event(WRIST_OFF, 59)]
    assert [g.cause for g in find_gaps(history, events)] == [Cause.NOT_WORN]


def test_a_flat_battery() -> None:
    # The band restarts with its clock lost and keeps numbering records it does not
    # store, so the index jumps by every second without a clock: the battery, not the
    # transfer, is the cause.
    history = records((0, 60, 1), (4 * 86400, 60, 61 + 4 * 86400))
    events = [event(BOOT, 55), event(RTC_LOST, 62), event(WRIST_ON, 63)]
    [gap] = find_gaps(history, events)
    assert (gap.cause, gap.missing_records) == (Cause.BATTERY, 4 * 86400)
    assert gap.cause.is_loss


def test_a_skipped_index_is_missing_records() -> None:
    history = records((0, 60, 1), (600, 60, 601))  # indexes 61 to 600 never arrived
    [gap] = find_gaps(history, [event(WRIST_OFF, 59)])  # missing wins over the wrist
    assert (gap.cause, gap.missing_records, gap.seconds) == (Cause.MISSING, 540, 541)
    assert gap.cause.is_loss


def test_nothing_explains_it() -> None:
    [gap] = find_gaps(records((0, 60, 1), (900, 60, 61)), [event(WRIST_ON, 0)])
    assert gap.cause == Cause.UNEXPLAINED
    assert gap.cause.is_loss
    assert not Cause.RESTART.is_loss
    assert not Cause.NOT_WORN.is_loss


def record_frame(index: int, unix: int) -> bytes:
    return synth.record(18, 124, {22: bytes([60, 0])}, index=index, unix=unix)


def write_capture(root: Path, name: str, frames: list[tuple[str, bytes]]) -> Path:
    directory = root / name
    directory.mkdir()
    path = directory / NOTIFICATIONS_FILE
    lines = [
        json.dumps({"t": 0.0, "dir": "rx", "char": char, "hex": frame.hex()})
        for char, frame in frames
    ]
    path.write_text("\n".join(lines) + "\n")
    return path


def holed_capture(root: Path) -> Path:
    """Ten minutes, a restart, a 26-minute pause, ten more minutes, then a hole where
    300 numbered records never arrived."""
    frames = [(DATA_CHAR, record_frame(1 + i, T0 + i)) for i in range(600)]
    frames.append((EVENTS_CHAR, synth.event(BOOT, T0 + 595)))
    resume = T0 + 600 + 26 * 60
    frames += [(DATA_CHAR, record_frame(601 + i, resume + i)) for i in range(600)]
    frames += [(DATA_CHAR, record_frame(1501 + i, resume + 900 + i)) for i in range(60)]
    return write_capture(root, "20261201-120000-drain", frames)


def test_a_synthetic_capture_with_holes(tmp_path: Path) -> None:
    capture = load_capture([holed_capture(tmp_path)])
    gaps = find_gaps(capture.biometrics, capture.events)
    assert [(g.cause, g.missing_records) for g in gaps] == [
        (Cause.RESTART, 0),
        (Cause.MISSING, 300),
    ]


async def stored(session_factory: SessionFactory) -> list[tuple[datetime, str]]:
    async with session_factory() as session:
        rows = await session.execute(
            select(BleGap.started_at, BleGap.cause).order_by(BleGap.started_at)
        )
        return [(row.started_at, row.cause) for row in rows]


def at(second: int) -> datetime:
    return datetime.fromtimestamp(T0 + second, UTC)


async def test_gaps_inside_the_span_are_replaced(session_factory: SessionFactory) -> None:
    first = Gap(T0 + 100, T0 + 1000, 0, Cause.RESTART)
    second = Gap(T0 + 5000, T0 + 6000, 0, Cause.UNEXPLAINED)
    new = await store_gaps(session_factory, [first, second], (T0, T0 + 9000), "d@1")
    assert new == [first, second]
    assert await store_gaps(session_factory, [first, second], (T0, T0 + 9000), "d@1") == []

    # A later drain fills the second gap: it disappears. One outside the span stays.
    later = Gap(T0 + 20_000, T0 + 21_000, 0, Cause.NOT_WORN)
    await store_gaps(session_factory, [later], (T0 + 19_000, T0 + 22_000), "d@1")
    assert await store_gaps(session_factory, [first], (T0, T0 + 9000), "d@1") == []
    assert await stored(session_factory) == [
        (at(100), "paused after a restart"),
        (at(20_000), "not worn"),
    ]


async def test_import_stores_gaps_and_reports_new_ones(
    tmp_path: Path, session_factory: SessionFactory
) -> None:
    files = [holed_capture(tmp_path)]
    summary = await import_captures(session_factory, files, NY)
    assert [g.cause for g in summary.new_gaps] == [Cause.RESTART, Cause.MISSING]
    again = await import_captures(session_factory, files, NY)
    assert len(again.gaps) == 2
    assert again.new_gaps == []
    assert [cause for _, cause in await stored(session_factory)] == [
        "paused after a restart",
        "records missing",
    ]


async def test_a_gap_between_two_batches_is_found(
    tmp_path: Path, session_factory: SessionFactory
) -> None:
    """Drains three weeks apart are read separately; each one alone has no gap."""
    pause = 20 * 24 * 3600
    for name, start, index in (
        ("20261201-120000-drain", T0, 1),
        ("20261221-120000-drain", T0 + pause, 61),
    ):
        frames = [(DATA_CHAR, record_frame(index + i, start + i)) for i in range(60)]
        frames.append((EVENTS_CHAR, synth.event(WRIST_OFF, start + 59)))
        write_capture(tmp_path, name, frames)
    # Both drains share a batch with a third in between, which holds no records.
    write_capture(tmp_path, "20261211-120000-drain", [])
    summary = await CaptureWatcher(tmp_path, days=3, tz=NY).check(session_factory)
    assert summary is not None
    assert await stored(session_factory) == [(at(59), "not worn")]


def test_a_night_is_left_to_the_batch_that_has_all_of_it() -> None:
    night = replace(EMPTY_NIGHT, wake_date=date(2026, 11, 17))

    def unix(day: int, hour: int) -> int:
        return int(datetime(2026, 11, day, hour, tzinfo=NY).timestamp())

    assert _seen_whole(night, last=unix(17, 9), later_first=unix(13, 6), tz=NY)
    # This batch saw the whole night too; or the newer one lacks its evening.
    assert not _seen_whole(night, last=unix(17, 19), later_first=unix(13, 6), tz=NY)
    assert not _seen_whole(night, last=unix(17, 9), later_first=unix(16, 23), tz=NY)
    assert not _seen_whole(night, last=unix(17, 9), later_first=unix(20, 6), tz=NY)


EMPTY_NIGHT = NightMetrics(
    date(2026, 1, 1), "v", 0, 0, 0, None, None, None, None, None,
    None, 0, None, None, None, 0, None, 0, None,
)  # fmt: skip


def test_the_worker_hands_over_the_reason() -> None:
    missing = lost_data(Gap(T0, T0 + 600, 540, Cause.MISSING))
    assert (missing.started_at, missing.ended_at) == (at(0), at(600))
    assert missing.reason == "540 records missing"
    assert lost_data(Gap(T0, T0 + 600, 9000, Cause.BATTERY)).reason == "battery ran flat"


async def test_alerts_only_on_recent_lost_data(
    settings: Settings, http: httpx.AsyncClient, http_mock: respx.MockRouter
) -> None:
    settings = settings.model_copy(update={"ntfy_url": NTFY})
    route = http_mock.post(NTFY).mock(return_value=httpx.Response(200))
    now = at(10_000)
    missing = LostData(at(2000), at(2600), "540 records missing")
    old = LostData(at(-30 * 86400), at(-30 * 86400 + 900), "unexplained")

    assert await alert_lost_data(settings, [old], http=http, now=now) == []
    assert route.call_count == 0
    assert await alert_lost_data(settings, [missing, old], http=http, now=now) == [missing]
    assert route.call_count == 1
    request = route.calls[0].request
    assert request.headers["title"] == "tether: band data lost in 1 gap"
    assert "10 min (540 records missing)" in request.content.decode()
