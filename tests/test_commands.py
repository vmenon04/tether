"""The command allowlist and every named builder: what may be sent to the band, and that
nothing else can be built."""

from __future__ import annotations

import struct

import pytest

from tests.frames import metadata_frame, record_frame
from tether.band import commands
from tether.band.commands import (
    ALLOWED,
    NEVER,
    OPT_IN_LATER,
    CommandNotAllowedError,
    build_allowed,
    build_firmware_load_data,
    build_firmware_start_load,
    build_firmware_verify,
    build_history_ack,
    build_set_clock,
    build_trim_restore,
    build_trim_rewind,
    rewind_page,
)
from tether.protocol.framing import check_frame
from tether.protocol.packets import (
    Command,
    DataRange,
)


def test_only_the_six_reading_commands_are_allowed() -> None:
    assert {int(command) for command in ALLOWED} == {11, 20, 22, 26, 34, 145}


@pytest.mark.parametrize("command", sorted(NEVER))
def test_destructive_and_configuration_commands_are_refused(command: int) -> None:
    with pytest.raises(CommandNotAllowedError, match=NEVER[command]):
        build_allowed(command, sequence=1)


@pytest.mark.parametrize("command", sorted(OPT_IN_LATER))
def test_battery_draining_streams_are_refused_until_opted_in(command: int) -> None:
    with pytest.raises(CommandNotAllowedError):
        build_allowed(command, sequence=1)


def test_every_command_number_outside_the_allowlist_is_refused() -> None:
    allowed = {int(command) for command in ALLOWED}
    for command in range(256):
        if command in allowed:
            check_frame(build_allowed(command, sequence=7))
        else:
            with pytest.raises(CommandNotAllowedError):
                build_allowed(command, sequence=7)


def test_the_clock_is_set_to_this_computers_time_and_nothing_else(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Command 10 exists only as build_set_clock, which copies the current time."""
    monkeypatch.setattr("tether.band.commands.time.time", lambda: 1_797_262_200.7)
    frame = build_set_clock(sequence=2)
    check_frame(frame)
    assert frame.hex() == "aa0110000001e0d123020a780b206b0000000000f15dabe0"
    assert frame[8:11] == bytes([35, 2, 10])
    assert struct.unpack_from("<I", frame, 11) == (1_797_262_200,)
    assert frame[15:20] == bytes(5)  # four zero bytes, then padding
    with pytest.raises(CommandNotAllowedError):
        build_allowed(10, sequence=2)


@pytest.mark.parametrize("bad_clock", [0.0, 946_937_829.0, 2.0**32])
def test_the_clock_is_not_copied_from_a_computer_whose_own_clock_is_wrong(
    monkeypatch: pytest.MonkeyPatch, bad_clock: float
) -> None:
    monkeypatch.setattr("tether.band.commands.time.time", lambda: bad_clock)
    with pytest.raises(CommandNotAllowedError):
        build_set_clock(sequence=2)


def test_get_clock_carries_only_its_fixed_argument() -> None:
    assert build_allowed(Command.GET_CLOCK, sequence=3).hex() == "aa0108000001e67123030b005eb87172"


def test_the_history_acknowledgement_cannot_be_built_from_a_number() -> None:
    """Command 23 moves the band's trim position. It exists only as build_history_ack,
    which echoes the band's own token and cannot name an arbitrary position."""
    with pytest.raises(CommandNotAllowedError):
        build_allowed(23, sequence=1)


def test_acknowledgement_echoes_the_token_of_a_real_history_end_frame() -> None:
    token = bytes.fromhex("41b6010010000000")
    ack = build_history_ack(metadata_frame(2, token), sequence=9)
    check_frame(ack)
    assert ack[8:12] == bytes([35, 9, 23, 1])
    assert ack[12:20] == token
    assert len(ack) == 24


@pytest.mark.parametrize(
    "frame",
    [
        metadata_frame(1),  # HISTORY_START
        metadata_frame(3),  # HISTORY_COMPLETE
        record_frame(18, 1, 1_790_000_000),
        metadata_frame(2)[:-1] + b"\x00",  # damaged
        b"",
    ],
)
def test_acknowledgement_is_refused_without_a_valid_history_end_frame(frame: bytes) -> None:
    with pytest.raises(CommandNotAllowedError):
        build_history_ack(frame, sequence=1)


def test_restore_names_the_trim_page_and_wrap_the_band_reported() -> None:
    original = DataRange(5145, 5229, 5143, 0, 131072, 1_790_000_000, 1_790_001_000)
    frame = build_trim_restore(original, sequence=4)
    check_frame(frame)
    assert frame[8:12] == bytes([35, 4, 23, 1])
    assert struct.unpack_from("<II", frame, 12) == (5143, 0)
    # After the ring has wrapped, a trim page above the write head is one pass older.
    wrapped = DataRange(0, 100, 130000, 7, 131072, 0, 0)
    assert struct.unpack_from("<II", build_trim_restore(wrapped, 1), 12) == (130000, 6)
    behind = DataRange(0, 9000, 8000, 7, 131072, 0, 0)
    assert struct.unpack_from("<II", build_trim_restore(behind, 1), 12) == (8000, 7)


@pytest.mark.parametrize(
    "unusable",
    [
        DataRange(0, 100, 50, 0, 0, 0, 0),  # no ring size
        DataRange(0, 100, 200000, 3, 131072, 0, 0),  # page outside the ring
        DataRange(0, 100, 500, 0, 131072, 0, 0),  # above the write head on the first pass
    ],
)
def test_restore_refuses_a_range_it_cannot_trust(unusable: DataRange) -> None:
    with pytest.raises(CommandNotAllowedError):
        build_trim_restore(unusable, sequence=1)


def test_rewind_goes_back_from_the_write_head_and_stops_at_what_the_band_holds() -> None:
    fresh = DataRange(5229, 5229, 5229, 0, 131072, 0, 0)  # ring not yet wrapped, all synced
    assert rewind_page(fresh, 3640) == (1589, 0)
    assert rewind_page(fresh, 99999) == (0, 0)  # nothing exists before page 0
    frame = build_trim_rewind(fresh, 3640, sequence=6)
    check_frame(frame)
    assert frame[8:12] == bytes([35, 6, 23, 1])
    assert struct.unpack_from("<II", frame, 12) == (1589, 0)

    wrapped = DataRange(0, 500, 500, 4, 131072, 0, 0)
    assert rewind_page(wrapped, 2000) == (131072 - 1500, 3)  # behind the head: previous pass
    assert rewind_page(wrapped, 300) == (200, 4)
    assert rewind_page(wrapped, 10**9) == ((500 - (131072 - 1024)) % 131072, 3)


def test_rewind_refuses_a_position_that_is_not_older_than_trim() -> None:
    unsynced = DataRange(0, 5229, 5143, 0, 131072, 0, 0)  # 86 pages not yet synced
    for pages_back in (0, -5, 50, 86):
        with pytest.raises(CommandNotAllowedError):
            rewind_page(unsynced, pages_back)
    assert rewind_page(unsynced, 87) == (5142, 0)


def test_firmware_staging_builders_match_the_documented_layout() -> None:
    """142/143/83 build the gen5 staging frames; the commit (144) has no builder."""
    start = build_firmware_start_load(sequence=1)
    check_frame(start)
    assert start[8:12] == bytes([35, 1, 142, 0x01])

    chunk = bytes(range(128))
    data = build_firmware_load_data(offset=256, data=chunk, sequence=2)
    check_frame(data)
    assert data[8:12] == bytes([35, 2, 143, 0x01])
    assert struct.unpack_from("<I", data, 12) == (256,)  # offset, u32 LE
    assert data[16] == 128  # length byte
    assert data[17 : 17 + 128] == chunk

    verify = build_firmware_verify(sequence=3)
    check_frame(verify)
    assert verify[8:12] == bytes([35, 3, 83, 0x01])


@pytest.mark.parametrize("bad", [b"", bytes(256)])
def test_firmware_load_data_refuses_a_chunk_outside_one_to_255_bytes(bad: bytes) -> None:
    with pytest.raises(CommandNotAllowedError):
        build_firmware_load_data(offset=0, data=bad, sequence=1)


def test_firmware_load_data_refuses_an_offset_outside_u32() -> None:
    with pytest.raises(CommandNotAllowedError):
        build_firmware_load_data(offset=2**32, data=b"\x00", sequence=1)


def test_firmware_commit_builds_only_through_its_named_builder_and_never_via_allowlist() -> None:
    """The install (144) has a dedicated builder but is not on the allowlist, and is not in
    NEVER (it moved to the gated builder, like staging and the clock)."""
    commit = commands.build_firmware_commit(sequence=4)
    check_frame(commit)
    assert commit[8:12] == bytes([35, 4, 144, 0x01])
    assert 144 not in NEVER
    for command in (142, 143, 83, 144):  # none is on the allowlist
        assert command not in {int(c) for c in ALLOWED}
        with pytest.raises(CommandNotAllowedError):
            build_allowed(command, sequence=1)


def test_no_list_overlaps_another() -> None:
    allowed = {int(command) for command in ALLOWED}
    assert not allowed & set(NEVER)
    assert not allowed & set(OPT_IN_LATER)
    assert not set(NEVER) & set(OPT_IN_LATER)


def test_allowed_commands_carry_only_their_fixed_argument() -> None:
    frame = build_allowed(Command.SEND_HISTORICAL_DATA, sequence=5)
    assert frame[8:12] == bytes([35, 5, 22, 0])
    assert len(frame) == 16
    assert not hasattr(commands, "build_command")  # no path that takes free arguments
