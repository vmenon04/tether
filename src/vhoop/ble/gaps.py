"""Gaps in the band's history (issue #9): stretches with no per-second record, and why.

The band writes a layout-18 record every second while it records, numbered by
`record_index`. Two kinds of hole are possible, and the captures tell them apart
(whoop-ble skill, "Gaps"):

- **The band did not record.** The time jumps but the index does not: the band numbers
  only what it records. Seen when it is off the wrist (it stops at WRIST_OFF and starts
  again at WRIST_ON) and for 10 to 50 minutes after it restarts, which entering pairing
  mode does.
- **Records are missing.** The index jumps: the band numbered records that never
  reached a capture, because they were lost in transfer or overwritten before a drain.

Only gaps of `MIN_GAP_SECONDS` or more are kept; a restart alone stops recording for
10 to 70 seconds.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise

from vhoop.ble.decode import BandEvent, Biometric

MIN_GAP_SECONDS = 120
# A restart this close before a gap starts explains it. Observed: 7 to 20 seconds.
RESTART_WINDOW_SECONDS = 60

WRIST_ON = 9
WRIST_OFF = 10
BOOT = 15


class Cause(StrEnum):
    NOT_WORN = "not worn"  # off the wrist: nothing to record
    RESTART = "paused after a restart"  # pairing mode restarts the band
    MISSING = "records missing"  # numbered by the band, never drained
    UNEXPLAINED = "unexplained"

    @property
    def is_loss(self) -> bool:
        """Data the band should have had and we don't: worth an alert."""
        return self in (Cause.MISSING, Cause.UNEXPLAINED)


@dataclass(frozen=True)
class Gap:
    start_unix: int  # the last record before the gap
    end_unix: int  # the first record after it
    missing_records: int  # record indexes skipped across the gap
    cause: Cause

    @property
    def seconds(self) -> int:
        return self.end_unix - self.start_unix


def find_gaps(
    records: Sequence[Biometric],
    events: Sequence[BandEvent],
    min_seconds: int = MIN_GAP_SECONDS,
) -> list[Gap]:
    """Every gap of at least `min_seconds` between consecutive records, oldest first.

    `records` and `events` as `decode.load_capture` returns them: sorted by time, each
    once. Only gaps between the first and the last record are found.
    """
    wrist = [e for e in events if e.event in (WRIST_ON, WRIST_OFF)]
    boots = [e.unix_s for e in events if e.event == BOOT]
    gaps = []
    for before, after in pairwise(records):
        if after.unix_s - before.unix_s < min_seconds:
            continue
        missing = max(after.record_index - before.record_index - 1, 0)
        gaps.append(
            Gap(before.unix_s, after.unix_s, missing, _cause(before, missing, wrist, boots))
        )
    return gaps


def _cause(
    before: Biometric, missing: int, wrist: Sequence[BandEvent], boots: Sequence[int]
) -> Cause:
    if missing:
        return Cause.MISSING
    start = before.unix_s
    # A restart logs a short WRIST_ON/WRIST_OFF blip, so it is checked first.
    if any(start - RESTART_WINDOW_SECONDS <= boot <= start + 5 for boot in boots):
        return Cause.RESTART
    last = None
    for event in wrist:  # sorted: the last wrist event up to a few seconds after the start
        if event.unix_s > start + 5:
            break
        last = event
    if last is not None and last.event == WRIST_OFF:
        return Cause.NOT_WORN
    return Cause.UNEXPLAINED
