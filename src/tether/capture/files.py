"""Capture files: the one format shared by the Mac that records the band and the server that
imports it. Writing, reading, naming and choosing them.

A capture is a JSON-lines file with one line per Bluetooth notification received
and per command sent, written before any reassembly or decoding:

    {"t": <unix seconds>, "dir": "rx" | "tx", "char": "<uuid>", "hex": "<bytes>"}

Notifications from the Memfault characteristic (fd4b0007) are also copied, one per
line, to `memfault.jsonl` with their length, so their boundaries survive on their own:

    {"n": <1, 2, ...>, "t": <unix seconds>, "char": "<uuid>", "length": <bytes>, "hex": "<bytes>"}

They are not WHOOP frames and are never put through WHOOP framing.

Captures contain biometric data and device identifiers. They live under
`captures/`, which is git-ignored, or in the folder CAPTURES_DIR names, and are never
committed.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import IO, Any
from zoneinfo import ZoneInfo

from tether.protocol.gatt import MEMFAULT_CHARACTERISTIC

NOTIFICATIONS_FILE = "notifications.jsonl"
MEMFAULT_FILE = "memfault.jsonl"

log = logging.getLogger(__name__)


class CaptureError(ValueError):
    """A capture line that is not JSON, other than a half-written last line."""


class CaptureWriter:
    """Appends notifications to disk, flushing each line so a crash loses nothing."""

    def __init__(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / NOTIFICATIONS_FILE
        self.memfault_path = directory / MEMFAULT_FILE
        self._file: IO[str] = self.path.open("a", encoding="utf-8")
        self._memfault: IO[str] | None = None  # opened on the first Memfault notification
        self.received = 0
        self.received_bytes = 0
        self.memfault_received = 0

    def write(self, direction: str, characteristic: str, data: bytes) -> None:
        now = time.time()
        line = {"t": now, "dir": direction, "char": characteristic, "hex": data.hex()}
        self._file.write(json.dumps(line) + "\n")
        self._file.flush()
        if direction == "rx":
            self.received += 1
            self.received_bytes += len(data)
            if characteristic.lower() == MEMFAULT_CHARACTERISTIC:
                self._write_memfault(now, characteristic, data)

    def _write_memfault(self, when: float, characteristic: str, data: bytes) -> None:
        if self._memfault is None:
            self._memfault = self.memfault_path.open("a", encoding="utf-8")
        self.memfault_received += 1
        line = {
            "n": self.memfault_received,
            "t": when,
            "char": characteristic,
            "length": len(data),
            "hex": data.hex(),
        }
        self._memfault.write(json.dumps(line) + "\n")
        self._memfault.flush()

    def sync(self) -> None:
        """Force everything written so far onto the disk. Call before acknowledging
        history: once acknowledged, the band will not send those records again."""
        self._file.flush()
        os.fsync(self._file.fileno())

    def close(self) -> None:
        self._file.close()
        if self._memfault is not None:
            self._memfault.close()


def read_capture(path: Path) -> Iterator[dict[str, Any]]:
    """Each line of a capture. A last line that does not parse is skipped: a capture
    still being written or copied can end part-way through one. A bad line anywhere
    else raises `CaptureError`."""
    bad: int | None = None  # a line that did not parse, held until we know it was the last
    with path.open(encoding="utf-8", errors="replace") as handle:
        for number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            if bad is not None:
                raise CaptureError(f"{path.parent.name}/{path.name}: line {bad} is not JSON")
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                bad = number
                continue
            yield row
    if bad is not None:
        log.warning("%s/%s: skipped a half-written last line", path.parent.name, path.name)


# Capture directories are named by `new_capture_directory` as YYYYMMDD-HHMMSS-<stage>, in the
# capturing computer's local time.
CAPTURE_NAME = re.compile(r"^(\d{8}-\d{6})-")


def captures_folder() -> Path:
    """Where this computer keeps its captures: CAPTURES_DIR, the folder the worker imports
    from, or `captures/` in the current directory."""
    return Path(os.environ.get("CAPTURES_DIR") or "captures").expanduser()


def new_capture_directory(stage: str) -> Path:
    name = datetime.now(UTC).astimezone().strftime("%Y%m%d-%H%M%S") + f"-{stage}"
    return captures_folder() / name


def capture_time(directory: Path, tz: ZoneInfo) -> datetime:
    """When a capture was taken: from its name (read in `tz`), or its modification time."""
    match = CAPTURE_NAME.match(directory.name)
    if match:
        return datetime.strptime(match.group(1), "%Y%m%d-%H%M%S").replace(tzinfo=tz)
    return datetime.fromtimestamp(directory.stat().st_mtime, UTC)


def captures_by_time(root: Path, tz: ZoneInfo) -> list[tuple[datetime, Path]]:
    """Every capture's notification file with when it was taken, oldest first."""
    found = [
        (capture_time(directory, tz), directory / NOTIFICATIONS_FILE)
        for directory in root.iterdir()
        if (directory / NOTIFICATIONS_FILE).is_file()
    ]
    return sorted(found)


def recent_captures(root: Path, since: datetime | None, tz: ZoneInfo) -> list[Path]:
    """Notification files of captures taken at or after `since` (all if None), oldest first.

    A capture only holds history recorded before it was taken, so a night ending at T
    is in no capture older than T. A re-read capture also holds older nights; those
    are recomputed only if they gain records (see `store_nights`).
    """
    return [path for taken, path in captures_by_time(root, tz) if since is None or taken >= since]


def since_days(days: int | None, now: datetime | None = None) -> datetime | None:
    if days is None:
        return None
    return (now or datetime.now(UTC)) - timedelta(days=days)


def describe_files(files: Iterable[Path]) -> str:
    names = [path.parent.name for path in files]
    return ", ".join(names) if names else "none"
