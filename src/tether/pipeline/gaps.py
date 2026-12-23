"""Gaps in the band's history (issue #9): stretches with no per-second record, and why.

The band writes a layout-18 record every second while it records, numbered by
`record_index`. Two kinds of hole are possible, and the captures tell them apart
(whoop-ble skill, "Gaps"):

- **The band did not record.** The time jumps but the index does not: the band numbers
  only what it records. Seen while it is off the wrist (it stops at WRIST_OFF and starts
  again at WRIST_ON, charging or not) and for 10 to 70 minutes after it restarts, which
  entering pairing mode does.
- **Records are missing.** The index jumps: the band numbered records that never
  reached a capture, because they were lost in transfer or overwritten before a drain.

A flat battery is its own case. The band restarts with its clock lost (RTC_LOST), keeps
numbering records but stores none until the clock is set, so the index jumps by every
second it went without a clock. Its cause is the battery, not the transfer.

Only gaps of `MIN_GAP_SECONDS` or more are kept; a restart alone stops recording for
10 to 70 seconds.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise

from tether.protocol.decode import BandEvent, Biometric

MIN_GAP_SECONDS = 120
# A restart this close before a gap starts explains it. Observed: 7 to 20 seconds.
RESTART_WINDOW_SECONDS = 60
# An event this soon after the last record still belongs before the gap: the band logs
# WRIST_OFF and RTC_LOST 1 to 3 seconds after its last record.
LATE_SECONDS = 5
# Taking the band off for the charger: CHARGING_ON came 6 to 7 seconds before WRIST_OFF, or
# up to 2 minutes after it.
CHARGING_WINDOW_SECONDS = 120

CHARGING_ON = 7
WRIST_ON = 9
WRIST_OFF = 10
RTC_LOST = 13
BOOT = 15


class Cause(StrEnum):
    BATTERY = "battery ran flat"  # the clock was lost; nothing stored until it was set
    MISSING = "records missing"  # numbered by the band, never drained
    RESTART = "paused after a restart"  # pairing mode restarts the band
    CHARGING = "charging off the wrist"
    NOT_WORN = "not worn"  # off the wrist: nothing to record
    UNEXPLAINED = "unexplained"

    @property
    def is_loss(self) -> bool:
        """Data the band should have had and we don't: worth an alert."""
        return self in (Cause.BATTERY, Cause.MISSING, Cause.UNEXPLAINED)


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

    `records` and `events` as `capture.records.load_capture` returns them: sorted by
    time, each once. Only gaps between the first and the last record are found.
    """
    gaps = []
    for before, after in pairwise(records):
        if after.unix_s - before.unix_s < min_seconds:
            continue
        missing = max(after.record_index - before.record_index - 1, 0)
        gaps.append(
            Gap(before.unix_s, after.unix_s, missing, _cause(before, after, missing, events))
        )
    return gaps


def _cause(before: Biometric, after: Biometric, missing: int, events: Sequence[BandEvent]) -> Cause:
    start, end = before.unix_s, after.unix_s

    def seen(event: int, since: int, until: int) -> bool:
        return any(e.event == event and since <= e.unix_s <= until for e in events)

    if seen(RTC_LOST, start - RESTART_WINDOW_SECONDS, end):
        return Cause.BATTERY
    if missing:
        return Cause.MISSING
    # A restart logs a short WRIST_ON/WRIST_OFF blip, so it is checked before the wrist.
    if seen(BOOT, start - RESTART_WINDOW_SECONDS, start + LATE_SECONDS):
        return Cause.RESTART
    wrist = [
        e for e in events if e.event in (WRIST_ON, WRIST_OFF) and e.unix_s <= start + LATE_SECONDS
    ]
    if wrist and wrist[-1].event == WRIST_OFF:
        off = wrist[-1].unix_s
        charging = seen(CHARGING_ON, off - CHARGING_WINDOW_SECONDS, off + CHARGING_WINDOW_SECONDS)
        return Cause.CHARGING if charging else Cause.NOT_WORN
    return Cause.UNEXPLAINED
