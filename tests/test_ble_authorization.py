"""Authorization and storage evidence across captures. Synthetic frames only; no real data."""

from __future__ import annotations

import json
import struct
from pathlib import Path

from tether.capture import authorization as auth
from tether.capture.files import NOTIFICATIONS_FILE
from tether.protocol.vendor.whoop5 import synth

DATA = "fd4b0005-cce1-4033-93ce-002d5875f58a"
REPLIES = "fd4b0003-cce1-4033-93ce-002d5875f58a"
T0 = 1_796_000_000


def console(text: str, unix: int, sequence: int = 1) -> bytes:
    payload = b"\x01" + text.encode("latin1") + b"\x00"
    return synth.wrap(
        bytes([50, sequence, 2, 0]) + struct.pack("<IHH", unix, 0, len(payload)) + payload
    )


def capture(root: Path, name: str, frames: list[tuple[str, bytes]]) -> Path:
    directory = root / name
    directory.mkdir()
    path = directory / NOTIFICATIONS_FILE
    path.write_text(
        "".join(
            json.dumps({"t": float(i), "dir": "rx", "char": char, "hex": frame.hex()}) + "\n"
            for i, (char, frame) in enumerate(frames)
        )
    )
    return path


def test_console_lines_join_fragments_split_mid_line(tmp_path: Path) -> None:
    path = capture(
        tmp_path,
        "a",
        [
            (DATA, console(" 21,   2970: Flash: certif", T0)),
            (
                DATA,
                console("icate counter at boot: 3887305 sec, recovered: 1\n 21, 3000: BLE", T0 + 5),
            ),
            (DATA, console("_CMD: Lock state determined\n", T0 + 9)),
        ],
    )
    assert auth.console_lines(path) == [
        (T0, " 21,   2970: Flash: certificate counter at boot: 3887305 sec, recovered: 1"),
        (T0 + 5, " 21, 3000: BLE_CMD: Lock state determined"),
    ]


def test_events_are_classified_with_boot_uptime_and_value(tmp_path: Path) -> None:
    log = (
        " 17, 100: BLE_CMD: load cert successful: index - 0, packet length - 220\n"
        " 17, 101: BLE_CMD: verify cert successful: length - 350, counter - 3888000 \n"
        " 17, 102: BLE_CMD: process certificate successful: length - 350, counter - 3888000 \n"
        " 17, 103: Flash: certificate counter set to 3888000 sec.\n"
        " 17, 104: BLE: Lock status updated to UNLOCKED.\n"
        " 17, 105: BLE: Stored certificate is valid\n"
        " 17, 106: nandio: NAND Flash SPI clock: 32000000.\n"  # clock, not a lock
        " 17, 107: Flash: block 7 erased\n"  # block, not a lock
    )
    events = auth.auth_events(capture(tmp_path, "a", [(DATA, console(log, T0))]))
    assert [(e.kind, e.boot, e.uptime_ms, e.value) for e in events] == [
        ("certificate_loaded", 17, 100, None),
        ("certificate_verified", 17, 101, 3888000),
        ("certificate_processed", 17, 102, 3888000),
        ("other", 17, 103, None),
        ("lock_status", 17, 104, "UNLOCKED"),
        ("certificate_valid", 17, 105, None),
    ]
    assert all(e.capture == "a" for e in events)


def test_the_same_line_in_two_captures_is_one_event(tmp_path: Path) -> None:
    line = " 23, 2980: Flash: certificate counter at boot: 3502097 sec, recovered: 1\n"
    first = capture(tmp_path, "a", [(DATA, console(line, T0))])
    again = capture(tmp_path, "b", [(DATA, console(line, T0))])
    events = auth.collect([first, again])
    assert len(events) == 1
    assert events[0].capture == "a"


def test_counter_runs_out_from_the_newest_reading_and_checks_its_rate(tmp_path: Path) -> None:
    log = [
        (" 21, 1: Flash: certificate counter at boot: 3887305 sec, recovered: 1\n", T0),
        (" 22, 1: Flash: certificate counter at boot: 3882632 sec, recovered: 1\n", T0 + 4689),
        # A reload resets the counter upwards: not a rate check.
        (" 22, 9: BLE_CMD: verify cert successful: length - 350, counter - 3888000\n", T0 + 5000),
        (" 23, 1: Flash: certificate counter at boot: 3500000 sec, recovered: 1\n", T0 + 393_000),
    ]
    path = capture(tmp_path, "a", [(DATA, console(text, when)) for text, when in log])
    result = auth.counter_runs_out(auth.collect([path]))
    assert result is not None
    assert result["from_boot"] == 23
    assert result["runs_out_unix"] == T0 + 393_000 + 3_500_000
    assert result["consistency"] == [
        {"boots": [21, 22], "counter_fell_s": 4673, "band_time_passed_s": 4689},
        {"boots": [22, 23], "counter_fell_s": 388000, "band_time_passed_s": 388000},
    ]
    assert auth.counter_runs_out([]) is None


def test_storage_points_trim_and_ring_lap(tmp_path: Path) -> None:
    hour = 3600
    paths = [
        capture(tmp_path, "1", [(REPLIES, synth.data_range(41000, 41000, newest=T0))]),
        capture(tmp_path, "2", [(REPLIES, synth.data_range(42000, 42064, newest=T0 + hour))]),
        capture(tmp_path, "3", [(REPLIES, synth.data_range(42200, 42064, newest=T0 + 2 * hour))]),
        capture(tmp_path, "4", [(REPLIES, synth.data_range(42400, 42064, newest=T0 + 3 * hour))]),
        capture(tmp_path, "5", [(DATA, console("no range here\n", T0))]),
    ]
    points = [p for p in map(auth.first_range, paths) if p is not None]
    assert [p.capture for p in points] == ["1", "2", "3", "4"]
    assert points[-1].pending == 42400 - 42064
    assert auth.trim_unchanged_since(points) == "2"
    lap = auth.ring_lap(points)
    assert lap is not None
    assert lap["pages_per_hour"] == 200.0
    assert lap["rate_from"] == ["3", "4"]
    free = 131072 - (42400 - 42064)
    assert lap["free_pages"] == free
    assert lap["reaches_trim_unix"] == int(T0 + 3 * hour + free / 200 * hour)


def test_no_projection_without_enough_history() -> None:
    point = auth.RangePoint("1", 0, 10, 0, 1, 131072, 0, T0)
    assert auth.ring_lap([point]) is None
    assert auth.ring_lap([point, point]) is None  # no time passed
    assert auth.trim_unchanged_since([point]) is None
