"""Offline parser for configuration-read replies: commands 121 and 128.

This module only READS replies already in a capture; it builds nothing. Neither
command is in ALLOWED. The one 121 request this project may send is built by
`band.commands.build_config_read`, for the keys the owner approved (2026-12-15).

Layout, as ryanbr/noop documents it (`PROTOCOL_CONFIGURATION.md`), version-bounded to
firmware **50.42.1.0**. Nothing here is confirmed on 50.44.1.0.

    121 GET_DEVICE_CONFIG_VALUE     128 GET_FF_VALUE (feature flags, same layout)
    request body:  [revision 1][key: 32 bytes, at most 31 ASCII + NUL, zero-filled]
    reply body:    65 bytes, failures included
                   [revision][key echo: 32 bytes][value: 32 bytes, ASCII, NUL-padded]
    result 1       success; the value is ASCII: "0", "1", "2", an unsigned decimal, or one
                   with one decimal place. Its meaning depends on the key.
    result 1 with an all-zero value
                   a storage-slot read failure, or a fallback, not a confirmed value
    result 0 with the key echoed and an all-zero value
                   unknown key, value-read error or formatting failure
    result 0 with 64 zero bytes after the revision (no key echo)
                   unsupported request revision

noop's warnings, kept here: a timeout does not prove a key or command is missing; a
value counts only with result 1 and an echoed key matching the one asked for.

Commands 115/116 (device keys) and 117/118 (feature flags) enumerate key NAMES only,
never values, and move a cursor shared between requests.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from tether.ble.capture import read_capture
from tether.ble.framing import Reassembler
from tether.protocol.packets import (
    GET_DEVICE_CONFIG_VALUE,
    RESULT_PENDING,
    RESULT_SUCCESS,
    CommandResponse,
    parse_response,
)

GET_FF_VALUE = 128
CONFIG_READS = {GET_DEVICE_CONFIG_VALUE: "device_config", GET_FF_VALUE: "feature_flag"}
BODY_LENGTH = 65
FIELD = 32
_KEY = slice(1, 1 + FIELD)
_VALUE = slice(1 + FIELD, 1 + 2 * FIELD)
_NUMBER = re.compile(r"^\d+(\.\d)?$")
_KEY_TEXT = re.compile(r"^[\x21-\x7e]+$")


class Status(Enum):
    VALUE = "the band returned a value"
    ZERO_VALUE = "result 1 with an all-zero value: a read failure or fallback, not a value"
    KEY_REJECTED = "result 0 for this key: unknown key, or the value could not be read"
    UNSUPPORTED_REVISION = "result 0 with no key echo: the request revision is unsupported"
    PENDING = "a PENDING reply; the final reply comes separately"
    MALFORMED = "the reply does not match the documented layout"


@dataclass(frozen=True)
class ConfigRead:
    command: int
    namespace: str  # device_config or feature_flag
    result: int
    status: Status
    revision: int | None
    key: str | None  # as echoed by the band
    value: str | None  # ASCII as sent, only for Status.VALUE
    number: float | None  # the value as a number, when it is one
    problem: str | None  # why MALFORMED
    body_hex: str

    def answers(self, key: str) -> bool:
        """True only for a real value for exactly `key` (noop: result 1 and a matching key)."""
        return self.status is Status.VALUE and self.key == key


def _ascii_field(field: bytes) -> tuple[str | None, str | None]:
    """The NUL-terminated ASCII text at the start of a field, or a reason it isn't."""
    end = field.find(b"\x00")
    if end < 0:
        return None, "no NUL terminator"
    if any(field[end:]):
        return None, "bytes after the NUL terminator"
    try:
        return field[:end].decode("ascii"), None
    except UnicodeDecodeError:
        return None, "not ASCII"


def parse(response: CommandResponse) -> ConfigRead | None:
    """A reply to 121 or 128 as a ConfigRead; None for any other command."""
    namespace = CONFIG_READS.get(response.command)
    if namespace is None:
        return None
    body = response.body

    def make(
        status: Status,
        *,
        key: str | None = None,
        value: str | None = None,
        number: float | None = None,
        problem: str | None = None,
    ) -> ConfigRead:
        revision = body[0] if body else None
        return ConfigRead(
            response.command,
            namespace,
            response.result,
            status,
            revision,
            key,
            value,
            number,
            problem,
            body.hex(),
        )

    if response.result == RESULT_PENDING:
        return make(Status.PENDING)
    if response.result not in (0, RESULT_SUCCESS):
        return make(
            Status.MALFORMED,
            problem=f"result {response.result} ({response.result_name}), body {len(body)} bytes",
        )
    # Bodies are padded to a multiple of 4 by the framing, so allow trailing zeros.
    if len(body) < BODY_LENGTH or any(body[BODY_LENGTH:]):
        return make(Status.MALFORMED, problem=f"body is {len(body)} bytes, not {BODY_LENGTH}")
    key_field, value_field = body[_KEY], body[_VALUE]
    if response.result == 0 and not any(body[1:BODY_LENGTH]):
        return make(Status.UNSUPPORTED_REVISION)
    key, problem = _ascii_field(key_field)
    if key is None or not key or not _KEY_TEXT.match(key):
        return make(Status.MALFORMED, problem=f"key field: {problem or 'empty or not printable'}")
    if not any(value_field):
        status = Status.ZERO_VALUE if response.result == RESULT_SUCCESS else Status.KEY_REJECTED
        return make(status, key=key)
    if response.result == 0:
        return make(Status.MALFORMED, key=key, problem="result 0 with a non-zero value")
    value, problem = _ascii_field(value_field)
    if value is None or not value:
        return make(Status.MALFORMED, key=key, problem=f"value field: {problem or 'empty'}")
    number = float(value) if _NUMBER.match(value) else None
    return make(Status.VALUE, key=key, value=value, number=number)


def reads_in(path: Path) -> list[ConfigRead]:
    """Every reply to 121 or 128 in one capture, in order, PENDING replies included."""
    found = []
    stream = Reassembler()
    for row in read_capture(path):
        if row["dir"] != "rx" or not str(row["char"]).lower().startswith("fd4b0003"):
            continue
        for frame in stream.feed(bytes.fromhex(row["hex"])):
            response = parse_response(frame)
            if response is not None:
                parsed = parse(response)
                if parsed is not None:
                    found.append(parsed)
    return found
