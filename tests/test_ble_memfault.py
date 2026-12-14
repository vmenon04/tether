"""Raw Memfault notifications and their grouping. Synthetic bytes only; no real data."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tether.ble.capture import MEMFAULT_CHARACTERISTIC, CaptureWriter
from tether.ble.memfault import (
    Notification,
    candidate_unix,
    group,
    read_memfault_file,
    read_notifications,
    summarize,
)

DATA = "fd4b0005-cce1-4033-93ce-002d5875f58a"


def note(n: int, data: bytes) -> Notification:
    return Notification(n, 1000.0 + n, data)


def test_writer_keeps_each_memfault_notification_with_its_length(tmp_path: Path) -> None:
    writer = CaptureWriter(tmp_path)
    writer.write("rx", MEMFAULT_CHARACTERISTIC, b"\x08abc")
    writer.write("rx", DATA, b"\xaa\x01")  # not Memfault: not copied
    writer.write("tx", MEMFAULT_CHARACTERISTIC, b"\x00")  # sent, not received: not copied
    writer.write("rx", MEMFAULT_CHARACTERISTIC, b"\x80de")
    writer.close()

    rows = [json.loads(line) for line in writer.memfault_path.read_text().splitlines()]
    assert [(r["n"], r["length"], r["hex"], r["char"]) for r in rows] == [
        (1, 4, "08616263", MEMFAULT_CHARACTERISTIC),
        (2, 3, "806465", MEMFAULT_CHARACTERISTIC),
    ]
    assert all(isinstance(r["t"], float) for r in rows)
    # The same notifications, with the same boundaries, from either file.
    from_file = read_memfault_file(writer.memfault_path)
    from_capture = read_notifications(writer.path)
    assert [(n.n, n.data) for n in from_file] == [(n.n, n.data) for n in from_capture]


def test_no_memfault_file_without_memfault_notifications(tmp_path: Path) -> None:
    writer = CaptureWriter(tmp_path)
    writer.write("rx", DATA, b"\xaa\x01")
    writer.close()
    assert not writer.memfault_path.exists()


def test_a_stored_length_that_does_not_match_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "memfault.jsonl"
    path.write_text(json.dumps({"n": 1, "t": 1.0, "char": "x", "length": 5, "hex": "0801"}) + "\n")
    with pytest.raises(ValueError, match="length 5 != 2"):
        read_memfault_file(path)


def test_grouping_follows_the_observed_continuation_bit() -> None:
    """The shape seen on 2026-12-14: 08, then 48+80, then 48+80."""
    notes = [
        note(1, b"\x08" + bytes(4)),
        note(2, b"\x48" + bytes(6)),
        note(3, b"\x80" + bytes(2)),
        note(4, b"\x48" + bytes(6)),
        note(5, b"\x80" + bytes(1)),
    ]
    messages = group(notes)
    assert [[n.n for n in m.notifications] for m in messages] == [[1], [2, 3], [4, 5]]
    assert not any(m.orphan for m in messages)
    assert sum(len(m.data) for m in messages) == sum(n.length for n in notes)  # nothing lost
    summary = summarize(notes)
    assert summary["notifications"] == 5
    assert summary["bytes"] == 5 + 7 + 3 + 7 + 2
    assert [m["first_bytes"] for m in summary["messages"]] == [["08"], ["48", "80"], ["48", "80"]]


def test_a_leading_continuation_is_kept_and_flagged() -> None:
    messages = group([note(1, b"\x80\x01"), note(2, b"\x08\x02"), note(3, b"\x80\x03")])
    assert [[n.n for n in m.notifications] for m in messages] == [[1], [2, 3]]
    assert messages[0].orphan
    assert not messages[1].orphan


def test_hints_are_strings_and_plausible_times_only() -> None:
    when = 1_797_266_447
    data = b"\x08hsoftware\x00\x1a" + when.to_bytes(4, "big") + b"\x1a\x00\x00\x00\x05"
    assert candidate_unix(data) == [when]
    message = summarize([note(1, data)])["messages"][0]
    assert message["strings"] == ["hsoftware"]
    assert message["candidate_unix"] == [when]
    assert message["hex"] == data.hex()
