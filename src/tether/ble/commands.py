"""The only commands this project may send to the band, and their reply layouts.

Safety rule: a command is sent only if it is in ALLOWED, and only with the
exact argument bytes listed there. There is no way to pass free arguments.
Adding a command here is a decision for the owner of the band, not a refactor.

Numbers and layouts: LeonardSEO/wearable5.0 (`protocol/whoop5_protocol.json`,
`re/probe_read_pointer.py`) and ryanbr/noop. What has been checked on the
owner's band is in the `whoop-ble` skill.
"""

from __future__ import annotations

import struct
import time
from dataclasses import dataclass
from enum import IntEnum

from tether.ble.framing import FrameError, build_frame, check_frame

PACKET_COMMAND = 35
PACKET_COMMAND_RESPONSE = 36
PACKET_REALTIME_DATA = 40
PACKET_REALTIME_RAW_DATA = 43
PACKET_HISTORICAL_DATA = 47
PACKET_EVENT = 48
PACKET_METADATA = 49
PACKET_CONSOLE_LOGS = 50

PACKET_NAMES = {
    35: "COMMAND",
    36: "COMMAND_RESPONSE",
    40: "REALTIME_DATA",
    43: "REALTIME_RAW_DATA",
    47: "HISTORICAL_DATA",
    48: "EVENT",
    49: "METADATA",
    50: "CONSOLE_LOGS",
    51: "REALTIME_IMU_DATA_STREAM",
    52: "HISTORICAL_IMU_DATA_STREAM",
}

META_HISTORY_START = 1
META_HISTORY_END = 2
META_HISTORY_COMPLETE = 3
META_NAMES = {1: "HISTORY_START", 2: "HISTORY_END", 3: "HISTORY_COMPLETE"}

RESULT_NAMES = {0: "FAILURE", 1: "SUCCESS", 2: "PENDING", 3: "UNSUPPORTED"}
RESULT_SUCCESS = 1
RESULT_PENDING = 2


class Command(IntEnum):
    GET_CLOCK = 11
    ABORT_HISTORICAL_TRANSMITS = 20
    SEND_HISTORICAL_DATA = 22
    GET_BATTERY_LEVEL = 26
    GET_DATA_RANGE = 34
    GET_HELLO = 145


# Command -> the one argument string it may carry. All of these only read.
# SEND_HISTORICAL_DATA starts a transfer but consumes nothing: the band's trim
# position moves only on HISTORICAL_DATA_RESULT (23), which is deliberately absent.
# The clock is set only through build_set_clock (command 10), never from here.
ALLOWED: dict[Command, bytes] = {
    Command.GET_HELLO: b"\x01",
    Command.GET_CLOCK: b"\x00",
    Command.GET_BATTERY_LEVEL: b"\x00",
    Command.GET_DATA_RANGE: b"\x00",
    Command.SEND_HISTORICAL_DATA: b"\x00",
    Command.ABORT_HISTORICAL_TRANSMITS: b"\x00",
}

# Never sent by this project, whatever else changes: these can wipe, brick, lock or
# reconfigure a band. Listed so that a test can prove none of them is ever allowed.
NEVER: dict[int, str] = {
    25: "FORCE_TRIM",
    29: "REBOOT_STRAP",
    32: "POWER_CYCLE_STRAP",
    33: "SET_READ_POINTER",
    36: "START_FIRMWARE_LOAD",
    37: "LOAD_FIRMWARE_DATA",
    38: "PROCESS_FIRMWARE_IMAGE",
    39: "SET_LED_DRIVE",
    41: "SET_TIA_GAIN",
    43: "SET_BIAS_OFFSET",
    45: "ENTER_BLE_DFU",
    52: "SET_DP_TYPE",
    53: "FORCE_DP_TYPE",
    61: "SET_AFE_PARAMETERS",
    66: "SET_ALARM_TIME",
    77: "SET_ADVERTISING_NAME_HARVARD",
    99: "RESET_FUEL_GAUGE",
    100: "CALIBRATE_CAPSENSE",
    119: "SET_DEVICE_CONFIG_VALUE",
    120: "SET_FF_VALUE",
    131: "SET_RESEARCH_PACKET",
    140: "SET_ADVERTISING_NAME",
    # The gen4 firmware-load trio. OpenStrap marks these inert on a gen5 band; left here
    # because nothing needs them. The gen5 sequence 142/143/83/144 has owner-gated builders
    # below (144, the irreversible install, is the heaviest and is double-confirmed).
    146: "SET_CLOCK",  # wearable5.0's name only, untested; the clock is set with 10
    155: "START_CERTIFICATE_TRANSFER",
    156: "LOAD_CERTIFICATE",
    157: "VERIFY_CERTIFICATE",
    158: "PROCESS_CERTIFICATE",
    159: "LOCK_DEVICE",
}

# Reading commands that raise battery drain or shrink the history buffer. Not allowed
# yet; each needs an explicit opt-in before it is added to ALLOWED.
OPT_IN_LATER: dict[int, str] = {
    81: "START_RAW_DATA",
    96: "ENTER_HIGH_FREQ_SYNC",
    105: "TOGGLE_IMU_MODE_HISTORICAL",
    106: "TOGGLE_IMU_MODE",
    107: "ENABLE_OPTICAL_DATA",
    108: "TOGGLE_OPTICAL_MODE",
    153: "TOGGLE_PERSISTENT_R20",
    154: "TOGGLE_PERSISTENT_R21",
}


class CommandNotAllowedError(Exception):
    pass


def build_allowed(command: int, sequence: int) -> bytes:
    """The frame for an allowed command. Raises for anything not in ALLOWED."""
    try:
        allowed = Command(command)
        args = ALLOWED[allowed]
    except (ValueError, KeyError):
        name = NEVER.get(command) or OPT_IN_LATER.get(command) or "unknown"
        raise CommandNotAllowedError(
            f"command {command} ({name}) is not on the allowlist"
        ) from None
    return build_frame(bytes([PACKET_COMMAND, sequence & 0xFF, allowed]) + args)


SET_CLOCK = 10
# The Mac's own clock must look like a real date before it is copied to the band:
# 2026-01-01 at the earliest, and within the band's unsigned 32-bit seconds.
_SANE_CLOCK = (1_767_225_600, 0xFFFF_FFFF)


def build_set_clock(sequence: int) -> bytes:
    """Set the band's clock to this computer's clock, now.

    A band whose battery ran flat restarts with its clock at 2000-01-01, and then
    refuses to store anything ("RTC timestamp ... is invalid; not saving data to
    flash"). The WHOOP app used to fix that on every connect; this does the same.

    Command 10 with the Unix seconds (u32 LE) and four zero bytes: the form ryanbr/noop
    sends to a WHOOP 5 and confirmed on hardware (the band acknowledged it and history
    resumed). whoop-vault also uses command 10. Approved by the band's owner on
    2026-12-14. It takes no time argument: it can only copy the current clock, and
    refuses if that clock does not look like a real date.
    """
    now = int(time.time())
    if not _SANE_CLOCK[0] <= now <= _SANE_CLOCK[1]:
        raise CommandNotAllowedError(f"this computer's clock ({now}) does not look right")
    return build_frame(
        bytes([PACKET_COMMAND, sequence & 0xFF, SET_CLOCK]) + struct.pack("<I", now) + bytes(4)
    )


GET_DEVICE_CONFIG_VALUE = 121
# The only key 121 may ask for. Approved by the band's owner on 2026-12-15 for one
# supervised read, to see what a 50.44.1.0 configuration reply looks like.
CONFIG_READ_KEYS = ("hello_lock_timeout_100ms",)
_CONFIG_REVISION = 1
_CONFIG_KEY_FIELD = 32


def build_config_read(key: str, sequence: int) -> bytes:
    """Read one device configuration value (command 121, GET_DEVICE_CONFIG_VALUE).

    Request body as ryanbr/noop documents it for firmware 50.42.1.0: revision 1, then
    the key as at most 31 ASCII characters, NUL-terminated and zero-filled to 32 bytes.
    Only a key in CONFIG_READ_KEYS is accepted, so this builds exactly one frame.
    121 is not in ALLOWED and `build_allowed` still refuses it. Feature flags (128)
    and the key-name enumeration (115 to 118) are not built anywhere.
    """
    if key not in CONFIG_READ_KEYS:
        raise CommandNotAllowedError(f"configuration key {key!r} is not approved for reading")
    raw = key.encode("ascii")
    field = raw + bytes(_CONFIG_KEY_FIELD - len(raw))
    return build_frame(
        bytes([PACKET_COMMAND, sequence & 0xFF, GET_DEVICE_CONFIG_VALUE, _CONFIG_REVISION]) + field
    )


# --- firmware image staging (DESTRUCTIVE, owner-gated) ------------------------------------
#
# The gen5 image-update sequence, from OpenStrap's `lib/src/firmware_update.dart`
# (AGPL; the byte layout is reproduced here, no code copied). Confirmed by that project
# on a gen5 band; by this project's labels that is ONE SOURCE, unconfirmed on the owner's
# band. OpenStrap classes start-load and load-data as destructive (they write the band's
# flash, with no documented bound on what they overwrite), and verify as the only
# harmless step (it only checks what is already staged).
#
# Staging (142/143/83) writes an image into the band's flash but does NOT install it: only
# the commit (144, PROCESS_FIRMWARE_IMAGE) installs. Staging was approved by the owner on
# 2026-12-16 and ran on the band (verify SUCCESS); the commit was approved on the same day,
# separately, after the owner was told it is irreversible from the host, can brick the band
# if the older firmware will not boot, and would likely destroy the still-recoverable
# withheld history and the lock/certificate evidence. The commit is NOT proven to restore
# history. `build_firmware_commit` exists so a downgrade the owner has decided on can be
# sent safely; `scripts/band.py firmware-stage --commit` sends it only after a same-session
# verify SUCCESS and a second typed confirmation. None of 142/143/83/144 is in ALLOWED, so
# `build_allowed` still refuses every one of them.
FIRMWARE_START_LOAD = 142
FIRMWARE_LOAD_DATA = 143
FIRMWARE_VERIFY = 83
FIRMWARE_COMMIT = 144
_FIRMWARE_REVISION = 0x01
FIRMWARE_CHUNK_BYTES = 128  # OpenStrap's chunk; a framed write then fits a typical ATT MTU
_FIRMWARE_MAX_CHUNK = 255  # the load-data length field is one byte


def build_firmware_start_load(sequence: int) -> bytes:
    """Begin staging a firmware image (command 142). DESTRUCTIVE: writes band flash.

    Body is the single revision byte. Does not install anything; see the section note.
    """
    return build_frame(
        bytes([PACKET_COMMAND, sequence & 0xFF, FIRMWARE_START_LOAD, _FIRMWARE_REVISION])
    )


def build_firmware_load_data(offset: int, data: bytes, sequence: int) -> bytes:
    """Stage one chunk of the image at `offset` (command 143). DESTRUCTIVE: writes band flash.

    Body: revision, offset (u32 LE), length (u8), then 1..255 bytes. `plan_stage` in
    firmware_stage.py slices the image into FIRMWARE_CHUNK_BYTES chunks and assigns offsets;
    this builder refuses an empty or over-long chunk or an offset outside u32.
    """
    if not 1 <= len(data) <= _FIRMWARE_MAX_CHUNK:
        raise CommandNotAllowedError(
            f"a firmware chunk is 1 to {_FIRMWARE_MAX_CHUNK} bytes, got {len(data)}"
        )
    if not 0 <= offset <= 0xFFFF_FFFF:
        raise CommandNotAllowedError(f"firmware offset {offset} is outside u32")
    header = bytes([PACKET_COMMAND, sequence & 0xFF, FIRMWARE_LOAD_DATA, _FIRMWARE_REVISION])
    return build_frame(header + struct.pack("<I", offset) + bytes([len(data)]) + data)


def build_firmware_verify(sequence: int) -> bytes:
    """Ask the band to verify the staged image (command 83). Harmless: checks, writes nothing.

    A SUCCESS result means the band accepts the staged bytes. It is not an install, and
    OpenStrap notes it is not proof the image would run. Nothing here sends the commit (144).
    """
    return build_frame(
        bytes([PACKET_COMMAND, sequence & 0xFF, FIRMWARE_VERIFY, _FIRMWARE_REVISION])
    )


def build_firmware_commit(sequence: int) -> bytes:
    """Install the staged image (command 144). IRREVERSIBLE: this is the downgrade itself.

    Body is the single revision byte. OpenStrap: it cannot be undone from the host, and a
    SUCCESS reply only means the staged bytes were accepted and checksummed, not that the
    image now runs. Sent only by `scripts/band.py firmware-stage --commit`, after a
    same-session verify SUCCESS and a second typed confirmation. Never add it to ALLOWED.
    """
    return build_frame(
        bytes([PACKET_COMMAND, sequence & 0xFF, FIRMWARE_COMMIT, _FIRMWARE_REVISION])
    )


HISTORICAL_DATA_RESULT = 23
_END_TOKEN = slice(21, 29)


def build_history_ack(history_end_frame: bytes, sequence: int) -> bytes:
    """Acknowledge one history chunk by echoing the token of its own HISTORY_END frame.

    This MOVES THE BAND'S TRIM POSITION: the acknowledged records are gone for every
    other client, the WHOOP app included. Send it only after the chunk is safely on disk.

    The token can come from nowhere else. Command 23 with any other position rewinds
    or skips the band's history, which is why it is not in ALLOWED and why this
    function takes the band's frame and not a page number.
    """
    try:
        check_frame(history_end_frame)
    except FrameError as exc:
        raise CommandNotAllowedError(f"not a valid frame: {exc}") from None
    if metadata_type(history_end_frame) != META_HISTORY_END or len(history_end_frame) < 33:
        raise CommandNotAllowedError("an acknowledgement needs the band's HISTORY_END frame")
    token = history_end_frame[_END_TOKEN]
    return build_frame(
        bytes([PACKET_COMMAND, sequence & 0xFF, HISTORICAL_DATA_RESULT, 0x01]) + token
    )


# --- replies ------------------------------------------------------------------------------

_RESPONSE_BODY = 13  # frame offset of a command response's body


@dataclass(frozen=True)
class CommandResponse:
    command: int
    origin_sequence: int
    result: int
    body: bytes

    @property
    def result_name(self) -> str:
        return RESULT_NAMES.get(self.result, f"result {self.result}")


def parse_response(frame: bytes) -> CommandResponse | None:
    """`frame` as a command response, or None if it is another packet type."""
    if len(frame) < _RESPONSE_BODY + 4 or frame[8] != PACKET_COMMAND_RESPONSE:
        return None
    return CommandResponse(frame[10], frame[11], frame[12], frame[_RESPONSE_BODY:-4])


@dataclass(frozen=True)
class DataRange:
    """Where the band's history ring stands. Pages are 4 KB of flash."""

    read_page: int
    write_page: int
    trim_page: int
    write_wrap: int
    total_pages: int
    trim_clock: int
    newest_clock: int

    @property
    def pages_behind(self) -> int | None:
        """Pages written but not yet acknowledged by any client."""
        if not self.total_pages:
            return None
        return (self.write_page - self.trim_page) % self.total_pages


def build_trim_restore(original: DataRange, sequence: int) -> bytes:
    """Put the band's trim position back where `original` says it was.

    Used after a drain so the WHOOP app still receives everything: the band serves
    history from trim, and the app syncs on from wherever trim is. This is command 23
    with a position instead of a fresh token. It only takes effect during a transfer,
    after a HISTORY_END (LeonardSEO/wearable5.0, FINDINGS 17, firmware 50.43.2.0).

    Approved by the band's owner on 2026-11-12 for restoring the position read at the
    start of the same drain. It takes the DataRange the band reported, not a page
    number, so it cannot be pointed anywhere else.
    """
    page, total = original.trim_page, original.total_pages
    # A trim page above the write head was written on the previous pass of the ring.
    wrap = original.write_wrap if page <= original.write_page else original.write_wrap - 1
    if not total or page >= total or wrap < 0:
        raise CommandNotAllowedError("the recorded history range is not usable for a restore")
    return build_frame(
        bytes([PACKET_COMMAND, sequence & 0xFF, HISTORICAL_DATA_RESULT, 0x01])
        + struct.pack("<II", page, wrap)
    )


# Never rewind into the part of a wrapped ring that is about to be overwritten.
_REWIND_MARGIN_PAGES = 1024


def rewind_page(current: DataRange, pages_back: int) -> tuple[int, int]:
    """The (page, wrap) that lies `pages_back` pages behind the write head, clamped to
    history the band still holds. Raises if that is not older than trim."""
    total = current.total_pages
    if not total or pages_back <= 0:
        raise CommandNotAllowedError("nothing to rewind to")
    # On the first pass of the ring only pages 0..write exist.
    first_pass = current.write_wrap == 0
    held = current.write_page if first_pass else total - _REWIND_MARGIN_PAGES
    back = min(pages_back, held)
    behind = current.pages_behind or 0
    if back <= behind:
        raise CommandNotAllowedError("that is not older than the current sync position")
    page = (current.write_page - back) % total
    wrap = current.write_wrap if page <= current.write_page else current.write_wrap - 1
    return page, wrap


def build_trim_rewind(current: DataRange, pages_back: int, sequence: int) -> bytes:
    """Move trim BACK so the band serves history it has already given to the WHOOP app.

    The band keeps trimmed pages on flash until the ring overwrites them, so this
    re-reads old nights without taking anything from the app, provided trim is put
    back afterwards with build_trim_restore. Same mechanism and evidence as the
    restore. Always follow it with a restore to the range read before rewinding.

    Status: the owner approved the restore, but has not explicitly approved this
    rewind. `band.py drain --reread-hours` explains it and asks before sending.
    """
    page, wrap = rewind_page(current, pages_back)
    return build_frame(
        bytes([PACKET_COMMAND, sequence & 0xFF, HISTORICAL_DATA_RESULT, 0x01])
        + struct.pack("<II", page, wrap)
    )


def parse_data_range(body: bytes) -> DataRange | None:
    """The final (SUCCESS) GET_DATA_RANGE body. None if it is the short PENDING reply."""
    if len(body) < 65:
        return None
    read_page, write_page, trim_page, write_wrap, total_pages = struct.unpack_from("<5I", body, 5)
    (trim_clock,) = struct.unpack_from("<I", body, 41)
    (newest_clock,) = struct.unpack_from("<I", body, 57)
    return DataRange(
        read_page, write_page, trim_page, write_wrap, total_pages, trim_clock, newest_clock
    )


@dataclass(frozen=True)
class Hello:
    battery_percent: float
    unix_s: int
    firmware: str | None


def parse_hello(body: bytes) -> Hello | None:
    if len(body) < 10:
        return None
    (battery_tenths,) = struct.unpack_from("<I", body, 1)
    (unix_s,) = struct.unpack_from("<I", body, 6)
    firmware = None
    if len(body) >= 98:
        major, minor, patch = body[91], body[92], body[93]
        (build,) = struct.unpack_from("<I", body, 94)
        firmware = f"{major}.{minor}.{patch}.{build}"
    return Hello(battery_tenths / 10.0, unix_s, firmware)


@dataclass(frozen=True)
class RecordHeader:
    """The header shared by historical (47) and realtime raw (43) data records."""

    packet_type: int
    layout: int
    record_index: int
    unix_s: int


def parse_record_header(frame: bytes) -> RecordHeader | None:
    if len(frame) < 25 or frame[8] not in (PACKET_HISTORICAL_DATA, PACKET_REALTIME_RAW_DATA):
        return None
    record_index, unix_s = struct.unpack_from("<II", frame, 11)
    return RecordHeader(frame[8], frame[9], record_index, unix_s)


def metadata_type(frame: bytes) -> int | None:
    """HISTORY_START / END / COMPLETE for a metadata frame, None for anything else."""
    if len(frame) < 15 or frame[8] != PACKET_METADATA:
        return None
    return frame[10]
