"""The worker's capture watcher. Empty synthetic captures; no real data."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from whoop_lab.ble.capture import NOTIFICATIONS_FILE
from whoop_lab.ble.importer import CaptureWatcher
from whoop_lab.ble.metrics import METRICS_VERSION
from whoop_lab.db import SessionFactory
from whoop_lab.models import BleNight

NY = ZoneInfo("America/New_York")
NOW = datetime(2026, 6, 11, 12, tzinfo=UTC)


def capture(root: Path, name: str, content: str = "") -> Path:
    directory = root / name
    directory.mkdir()
    path = directory / NOTIFICATIONS_FILE
    path.write_text(content)
    return path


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
    assert [path.parent.name for path in first.files] == [
        "20260601-080000-drain",
        "20260610-080000-drain",
    ]

    capture(tmp_path, "20260611-080000-drain")
    second = await watcher.check(session_factory, NOW)
    assert second is not None  # after that, only the last three days
    assert [path.parent.name for path in second.files] == [
        "20260610-080000-drain",
        "20260611-080000-drain",
    ]
    assert await watcher.check(session_factory, NOW) is None  # unchanged


async def test_a_missing_directory_is_not_an_error(session_factory: SessionFactory) -> None:
    watcher = CaptureWatcher(Path("/nonexistent/captures"), days=3, tz=NY)
    assert await watcher.check(session_factory, NOW) is None


async def test_a_new_metrics_version_recomputes_the_nights_it_lacks(
    tmp_path: Path, session_factory: SessionFactory
) -> None:
    """Nights stored under an older version and missing under the current one mean the
    first import reads every capture, even if some nights were already recomputed."""
    start = datetime(2026, 6, 1, 4, tzinfo=UTC)
    async with session_factory() as session, session.begin():
        for version, day in (("ble-nightly-0", 1), ("ble-nightly-0", 9), (METRICS_VERSION, 9)):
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
    capture(tmp_path, "20260601-080000-drain")
    capture(tmp_path, "20260610-080000-drain")
    first = await CaptureWatcher(tmp_path, days=3, tz=NY).check(session_factory, NOW)
    assert first is not None
    assert len(first.files) == 2  # 1 June is missing under the current version
