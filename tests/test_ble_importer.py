"""The worker's capture watcher. Empty synthetic captures; no real data."""

from __future__ import annotations

import os
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from tether.capture.files import NOTIFICATIONS_FILE
from tether.db import SessionFactory
from tether.models import BleNight
from tether.pipeline.importer import CaptureWatcher, batches
from tether.pipeline.metrics import METRICS_VERSION

NY = ZoneInfo("America/New_York")
NOW = datetime(2026, 6, 11, 12, tzinfo=UTC)


def capture(root: Path, name: str, content: str = "") -> Path:
    directory = root / name
    directory.mkdir()
    path = directory / NOTIFICATIONS_FILE
    path.write_text(content)
    return path


def names(files: list[Path]) -> list[str]:
    return [path.parent.name for path in files]


async def test_imports_only_when_captures_change(
    tmp_path: Path, session_factory: SessionFactory
) -> None:
    watcher = CaptureWatcher(tmp_path, days=3, tz=NY)
    assert await watcher.check(session_factory, NOW) is None  # nothing copied yet

    capture(tmp_path, "20260610-080000-drain")
    capture(tmp_path, "20260601-080000-drain")
    # No night stored under the current metrics version: the first import reads every
    # capture, so past nights are recomputed.
    first = await watcher.check(session_factory, NOW)
    assert first is not None
    assert names(first.files) == ["20260601-080000-drain", "20260610-080000-drain"]

    capture(tmp_path, "20260611-080000-drain")
    second = await watcher.check(session_factory, NOW)
    assert second is not None  # the new one, and those within three days of it
    assert names(second.files) == ["20260610-080000-drain", "20260611-080000-drain"]
    assert await watcher.check(session_factory, NOW) is None  # unchanged

    path = tmp_path / "20260610-080000-drain" / NOTIFICATIONS_FILE
    path.write_text("\n")  # copied again, changed
    third = await watcher.check(session_factory, NOW)
    assert third is not None
    assert names(third.files) == ["20260610-080000-drain", "20260611-080000-drain"]


async def test_a_capture_still_being_written_is_left_alone(
    tmp_path: Path, session_factory: SessionFactory
) -> None:
    capture(tmp_path, "20260610-080000-drain")
    path = tmp_path / "20260610-080000-drain" / NOTIFICATIONS_FILE
    watcher = CaptureWatcher(tmp_path, days=3, tz=NY, settle_seconds=20)
    assert await watcher.check(session_factory, NOW) is None
    os.utime(path, (time.time() - 30,) * 2)
    settled = await watcher.check(session_factory, NOW)
    assert settled is not None
    assert names(settled.files) == ["20260610-080000-drain"]


async def test_a_capture_that_arrives_late_is_imported(
    tmp_path: Path, session_factory: SessionFactory
) -> None:
    await store_a_night(session_factory, METRICS_VERSION, 9)  # not a new install
    capture(tmp_path, "20260610-080000-drain")
    watcher = CaptureWatcher(tmp_path, days=3, tz=NY)
    assert await watcher.check(session_factory, NOW) is not None
    # Weeks old when it reaches the server, with older and newer captures around it.
    capture(tmp_path, "20260520-080000-drain")
    capture(tmp_path, "20260601-080000-drain")
    capture(tmp_path, "20260603-080000-drain")
    late = await watcher.check(session_factory, NOW)
    assert late is not None
    assert names(late.files) == [
        "20260520-080000-drain",
        "20260601-080000-drain",
        "20260603-080000-drain",
    ]
    # A restarted worker remembers: nothing is read again.
    assert await CaptureWatcher(tmp_path, days=3, tz=NY).check(session_factory, NOW) is None


async def test_after_an_upgrade_only_recent_captures_are_read(
    tmp_path: Path, session_factory: SessionFactory
) -> None:
    """The watcher that kept no record had imported everything older than its window."""
    await store_a_night(session_factory, METRICS_VERSION, 9)
    capture(tmp_path, "20260601-080000-drain")
    capture(tmp_path, "20260610-080000-drain")
    watcher = CaptureWatcher(tmp_path, days=3, tz=NY)
    first = await watcher.check(session_factory, NOW)
    assert first is not None
    assert names(first.files) == ["20260610-080000-drain"]
    assert await watcher.check(session_factory, NOW) is None


async def test_an_unreadable_capture_is_not_read_again_until_it_changes(
    tmp_path: Path, session_factory: SessionFactory
) -> None:
    capture(tmp_path, "20260610-080000-drain", "{oops\n{}\n")
    watcher = CaptureWatcher(tmp_path, days=3, tz=NY)
    first = await watcher.check(session_factory, NOW)
    assert first is not None
    assert names(first.skipped) == ["20260610-080000-drain"]
    assert await watcher.check(session_factory, NOW) is None
    # A restart (a deploy, perhaps with a fix) tries it once more.
    restarted = CaptureWatcher(tmp_path, days=3, tz=NY)
    again = await restarted.check(session_factory, NOW)
    assert again is not None
    assert names(again.files) == ["20260610-080000-drain"]
    assert await restarted.check(session_factory, NOW) is None


async def test_a_capture_that_reads_after_a_restart_is_no_longer_failed(
    tmp_path: Path, session_factory: SessionFactory
) -> None:
    await store_a_night(session_factory, METRICS_VERSION, 9)
    path = capture(tmp_path, "20260610-080000-drain", "{oops\n{}\n")
    assert await CaptureWatcher(tmp_path, days=3, tz=NY).check(session_factory, NOW) is not None
    # Readable now, with the same size and time: as if the decoding had been fixed.
    stat = path.stat()
    path.write_text("\n" * stat.st_size)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    fixed = await CaptureWatcher(tmp_path, days=3, tz=NY).check(session_factory, NOW)
    assert fixed is not None
    assert fixed.skipped == []
    assert await CaptureWatcher(tmp_path, days=3, tz=NY).check(session_factory, NOW) is None


async def test_a_missing_directory_is_not_an_error(session_factory: SessionFactory) -> None:
    watcher = CaptureWatcher(Path("/nonexistent/captures"), days=3, tz=NY)
    assert await watcher.check(session_factory, NOW) is None


async def test_a_new_metrics_version_recomputes_the_nights_it_lacks(
    tmp_path: Path, session_factory: SessionFactory
) -> None:
    """Nights stored under an older version and missing under the current one mean the
    first import reads every capture, even if some nights were already recomputed."""
    for version, day in (("ble-nightly-0", 1), ("ble-nightly-0", 9), (METRICS_VERSION, 9)):
        await store_a_night(session_factory, version, day)
    capture(tmp_path, "20260601-080000-drain")
    capture(tmp_path, "20260610-080000-drain")
    first = await CaptureWatcher(tmp_path, days=3, tz=NY).check(session_factory, NOW)
    assert first is not None
    assert len(first.files) == 2  # 1 June is missing under the current version


def taken_on(*days: int) -> list[tuple[datetime, Path]]:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    return [(start + timedelta(days=day), Path(str(day))) for day in days]


def grouped(*days: int) -> list[list[int]]:
    found = batches(taken_on(*days), timedelta(days=3))
    return [[int(path.name) for path in group] for group in found]


def test_old_captures_are_read_in_overlapping_groups_newest_first() -> None:
    assert grouped() == []
    assert grouped(5) == [[5]]
    assert grouped(0, 1, 2) == [[0, 1, 2]]
    groups = grouped(*range(365))
    assert groups[0] == list(range(354, 365))
    assert groups[-1][0] == 0
    assert max(len(group) for group in groups) <= 11
    for day in range(362):  # captures up to three days apart are in some group together
        assert any(day in group and day + 3 in group for group in groups)


def test_groups_reach_across_a_pause() -> None:
    assert grouped(0, 1, 100, 101) == [[100, 101], [1, 100], [0, 1]]
    assert grouped(0, 50, 100) == [[50, 100], [0, 50]]
    assert grouped(7, 7, 7) == [[7, 7, 7]]


async def test_a_long_history_is_imported_whole(
    tmp_path: Path, session_factory: SessionFactory
) -> None:
    for month in range(1, 6):
        for day in (1, 8, 15, 22):
            capture(tmp_path, f"2026{month:02}{day:02}-080000-drain")
    watcher = CaptureWatcher(tmp_path, days=3, tz=NY)
    summary = await watcher.check(session_factory, NOW)
    assert summary is not None
    assert len(summary.files) == 20
    assert await watcher.check(session_factory, NOW) is None


async def store_a_night(session_factory: SessionFactory, version: str, day: int) -> None:
    start = datetime(2026, 6, 1, 4, tzinfo=UTC)
    async with session_factory() as session, session.begin():
        session.add(
            BleNight(
                wake_date=date(2026, 6, day),
                metrics_version=version,
                decoder_version="decoder@1",
                sleep_start=start,
                sleep_end=start,
                seconds_recorded=1,
            )
        )
