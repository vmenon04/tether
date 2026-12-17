"""Band events and the wear views built on them. Synthetic frames only; no real data."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from sqlalchemy import select, text

from tether.capture.files import NOTIFICATIONS_FILE
from tether.capture.records import load_capture
from tether.db import SessionFactory
from tether.models import BleEvent
from tether.pipeline.store import store_events
from tether.protocol import decode as ble_decode
from tether.protocol.decode import BandEvent
from tether.protocol.vendor.whoop5 import synth

EVENTS_CHAR = "fd4b0004-cce1-4033-93ce-002d5875f58a"
DATA_CHAR = "fd4b0005-cce1-4033-93ce-002d5875f58a"
WRIST_ON, WRIST_OFF, BATTERY_LEVEL = 9, 10, 3

# 2026-06-10 12:00 New York time (EDT, UTC-4): local date 2026-06-10.
NOON = datetime(2026, 6, 10, 16, 0, tzinfo=UTC)


def at(minutes: float) -> int:
    return int((NOON + timedelta(minutes=minutes)).timestamp())


def event(number: int, unix: int) -> BandEvent:
    decoded = ble_decode.decode(synth.event(number, unix))
    assert decoded is not None
    parsed = ble_decode.band_event(decoded)
    assert parsed is not None
    return parsed


def write_capture(root: Path, frames: list[tuple[str, bytes]]) -> Path:
    directory = root / "20260610-120000-drain"
    directory.mkdir()
    path = directory / NOTIFICATIONS_FILE
    lines = [
        json.dumps({"t": 0.0, "dir": "rx", "char": char, "hex": frame.hex()})
        for char, frame in frames
    ]
    path.write_text("\n".join(lines) + "\n")
    return path


def test_wrist_event_decodes_with_its_name_and_time() -> None:
    parsed = event(WRIST_ON, at(0))
    assert parsed.event == WRIST_ON
    assert parsed.event_name == "WRIST_ON"
    assert parsed.unix_s == at(0)
    assert parsed.payload is None


def test_battery_event_keeps_its_decoded_payload() -> None:
    decoded = ble_decode.decode(synth.battery_event(soc_tenths=577, millivolts=3927))
    assert decoded is not None
    parsed = ble_decode.band_event(decoded)
    assert parsed is not None
    assert parsed.event_name == "BATTERY_LEVEL"
    assert parsed.payload is not None
    assert parsed.payload["soc_percent"] == 57.7
    assert parsed.payload["millivolts"] == 3927
    assert parsed.payload_hex  # every byte is kept


def test_a_record_is_not_an_event() -> None:
    decoded = ble_decode.decode(synth.r18())
    assert decoded is not None
    assert ble_decode.band_event(decoded) is None


def test_an_event_seen_live_and_in_history_loads_once(tmp_path: Path) -> None:
    frame = synth.event(WRIST_OFF, at(5))
    path = write_capture(
        tmp_path,
        [(EVENTS_CHAR, frame), (DATA_CHAR, frame), (DATA_CHAR, synth.r18())],
    )
    capture = load_capture([path, path])  # the same capture twice, as after a re-read
    assert [(e.event_name, e.unix_s) for e in capture.events] == [("WRIST_OFF", at(5))]
    assert len(capture.biometrics) == 1


async def test_events_are_stored_once(session_factory: SessionFactory) -> None:
    events = [event(WRIST_ON, at(0)), event(WRIST_OFF, at(30))]
    assert await store_events(session_factory, events, "decoder@1") == 2
    assert await store_events(session_factory, events, "decoder@1") == 0  # replay: no change
    assert await store_events(session_factory, events[:1], "decoder@2") == 1  # newer decoder
    async with session_factory() as session:
        rows = (await session.scalars(select(BleEvent).order_by(BleEvent.occurred_at))).all()
    assert [(r.event_name, r.decoder_version) for r in rows] == [
        ("WRIST_ON", "decoder@2"),
        ("WRIST_OFF", "decoder@1"),
    ]
    assert rows[0].occurred_at == NOON


async def add_minutes(session_factory: SessionFactory, offsets: range) -> None:
    async with session_factory() as session, session.begin():
        for offset in offsets:
            await session.execute(
                text(
                    "INSERT INTO ble_minutes (minute, minutes_version, decoder_version, "
                    "seconds_recorded, seconds_with_hr, rr_intervals, seconds_asleep, "
                    "seconds_still, seconds_walk, seconds_run, steps, steps_hw) "
                    "VALUES (:m, 'v', 'd', 60, 60, 0, 0, 60, 0, 0, 0, 0)"
                ),
                {"m": NOON + timedelta(minutes=offset)},
            )


async def wear_days(session_factory: SessionFactory) -> list[tuple[date, int, int]]:
    async with session_factory() as session:
        result = await session.execute(
            text(
                "SELECT local_date, minutes_recorded, minutes_worn FROM ble_wear_days "
                "ORDER BY local_date"
            )
        )
        return [(row[0], row[1], row[2]) for row in result]


async def test_wear_counts_recorded_minutes_between_on_and_off(
    session_factory: SessionFactory,
) -> None:
    await add_minutes(session_factory, range(0, 120))
    await store_events(
        session_factory,
        [
            event(WRIST_OFF, at(-60)),  # before any recorded minute
            event(WRIST_ON, at(10)),
            event(WRIST_OFF, at(40)),
            event(WRIST_ON, at(100)),  # still on when the records end
        ],
        "d",
    )
    # Worn: minutes 10..39 (30) and 100..119 (20).
    assert await wear_days(session_factory) == [(date(2026, 6, 10), 120, 50)]


async def test_minutes_before_the_first_wrist_event_are_not_worn(
    session_factory: SessionFactory,
) -> None:
    await add_minutes(session_factory, range(0, 60))
    await store_events(session_factory, [event(WRIST_ON, at(30))], "d")
    assert await wear_days(session_factory) == [(date(2026, 6, 10), 60, 30)]


async def test_a_capture_gap_adds_no_wear(session_factory: SessionFactory) -> None:
    await add_minutes(session_factory, range(0, 10))
    await add_minutes(session_factory, range(1440, 1450))  # the next day; nothing between
    await store_events(session_factory, [event(WRIST_ON, at(0))], "d")
    assert await wear_days(session_factory) == [
        (date(2026, 6, 10), 10, 10),
        (date(2026, 6, 11), 10, 10),
    ]


async def test_wear_periods_end_at_the_next_wrist_event(session_factory: SessionFactory) -> None:
    await store_events(
        session_factory,
        [event(WRIST_ON, at(0)), event(WRIST_ON, at(5)), event(WRIST_OFF, at(9))],
        "d",
    )
    async with session_factory() as session:
        result = await session.execute(
            text("SELECT started_at, ended_at FROM ble_wear_periods ORDER BY started_at")
        )
        periods = [(row[0], row[1]) for row in result]
    first, second = NOON, NOON + timedelta(minutes=5)
    assert periods == [(first, second), (second, NOON + timedelta(minutes=9))]
