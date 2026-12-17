"""A scripted WHOOP band behind a fake `bleak`, to run `scripts/band.py` without Bluetooth.

The fake sits at the bleak boundary (scanner and client), so tests that use it say what
goes over the air and what reaches the disk, not how the code in between is organised.
Frames are synthetic. Time is virtual: an event loop with nothing ready jumps to its next
timer, so waits of seconds or minutes cost nothing and always end in the same order.
"""

from __future__ import annotations

import asyncio
import json
import os
import selectors
import struct
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from tether.protocol.framing import check_frame
from tether.protocol.vendor.whoop5 import synth

SERVICE = "fd4b0001-cce1-4033-93ce-002d5875f58a"
COMMANDS = "fd4b0002-cce1-4033-93ce-002d5875f58a"
REPLIES = "fd4b0003-cce1-4033-93ce-002d5875f58a"
EVENTS = "fd4b0004-cce1-4033-93ce-002d5875f58a"
DATA = "fd4b0005-cce1-4033-93ce-002d5875f58a"
MEMFAULT = "fd4b0007-cce1-4033-93ce-002d5875f58a"
HEART_RATE = "00002a37-0000-1000-8000-00805f9b34fb"

HISTORY_START, HISTORY_END, HISTORY_COMPLETE = 1, 2, 3
FAILURE, SUCCESS, PENDING = 0, 1, 2
DELAY = 0.001  # seconds from a write to its first notification


def end_frame(token: bytes) -> bytes:
    body = bytes([49, 0, HISTORY_END]) + struct.pack("<IH", 1_790_000_000, 0) + bytes(4) + token
    return synth.wrap(body)


@dataclass
class Write:
    """One command the band received, and the state of the disk at that moment."""

    command: int
    sequence: int
    args: bytes  # zero padding included
    logged_first: bool  # its "tx" line was already in the capture file
    synced: frozenset[str]  # received bytes on disk at the last fsync


@dataclass
class Chunk:
    token: bytes
    frames: list[bytes]
    sent: list[str] = field(default_factory=list)  # the notifications it was split into


@dataclass
class FakeBand:
    """The band's state and how it behaves. Change the fields to script a failure."""

    in_range: bool = True
    battery: float = 90.0
    clock_offset: int = 0  # seconds the band's clock is from this computer's
    chunks: int = 3  # unsynced history chunks
    trim: int = 4990
    write_page: int = 5000
    wrap: int = 1
    total: int = 131072
    answers_range: bool = True
    serves: bool = True  # False: accepts history requests and sends nothing
    completes: bool = True  # False: falls silent after the last chunk
    restores: bool = True  # False: ignores a trim position
    drop_after_acks: int | None = None  # disconnect part-way through the chunk after this many
    ack_error_after: int | None = None  # the link fails on the acknowledgement after this many
    connect_error: str | None = None
    subscribe_error: str | None = None
    results: dict[int, int] = field(default_factory=dict)  # command -> result code
    fail_chunk_at: int | None = None  # firmware offset whose load-data fails

    connections: int = 0
    writes: list[Write] = field(default_factory=list)
    served: list[Chunk] = field(default_factory=list)
    acknowledged: list[bytes] = field(default_factory=list)
    positions: list[tuple[int, int]] = field(default_factory=list)
    subscribed: list[str] = field(default_factory=list)
    client: FakeClient | None = None
    synced: frozenset[str] = frozenset()

    def sent(self) -> list[tuple[int, bytes]]:
        """Every command received, with its arguments as padded on the wire."""
        return [(w.command, w.args) for w in self.writes]

    def commands(self) -> list[int]:
        return [w.command for w in self.writes]

    # --- what the band does with a command ---------------------------------------------------

    def receive(self, frame: bytes) -> None:
        check_frame(frame)
        assert frame[8] == 35, "not a command"
        sequence, command, args = frame[9], frame[10], frame[11:-4]
        lines = capture_lines()
        self.writes.append(
            Write(
                command,
                sequence,
                args,
                bool(lines) and lines[-1]["dir"] == "tx" and lines[-1]["hex"] == frame.hex(),
                self.synced,
            )
        )
        result = self.results.get(command, SUCCESS)
        if command == 143 and struct.unpack_from("<I", args, 1)[0] == self.fail_chunk_at:
            result = FAILURE
        if command == 23:
            self._history_result(args)
            return
        if command == 34 and not self.answers_range:
            return
        if command in (34, 145):
            self._reply(command, sequence, PENDING, bytes(1))
        self._reply(command, sequence, result, self._body(command, args))
        if command == 22 and self.serves:
            self._serve()

    def _body(self, command: int, args: bytes) -> bytes:
        now = int(time.time()) + self.clock_offset
        if command == 145:
            body = bytearray(107)
            struct.pack_into("<I", body, 1, round(self.battery * 10))
            struct.pack_into("<I", body, 6, now)
            body[91:94] = bytes([50, 41, 1])
            return bytes(body)
        if command == 34:
            body = bytearray(65)
            struct.pack_into(
                "<5I", body, 5, self.trim, self.write_page, self.trim, self.wrap, self.total
            )
            struct.pack_into("<I", body, 41, 1_790_000_000)
            struct.pack_into("<I", body, 57, 1_790_000_123)
            return bytes(body)
        if command == 10:
            self.clock_offset = struct.unpack_from("<I", args)[0] - int(time.time())
        if command == 11:
            return struct.pack("<IH", now, 0)
        if command == 121:
            return args[:33] + b"0".ljust(32, b"\x00")
        return b"\x5a"

    def _history_result(self, args: bytes) -> None:
        token = args[1:9]
        if self.served and token == self.served[-1].token:
            if len(self.acknowledged) == self.ack_error_after:
                raise OSError("link lost")
            self.acknowledged.append(token)
            self.trim += 2
            if len(self.acknowledged) < self.chunks:
                self._serve()
            elif self.completes:
                self._notify(DATA, synth.short_metadata(HISTORY_COMPLETE))
            return
        assert token not in {chunk.token for chunk in self.served}, "a chunk acknowledged late"
        page, wrap = struct.unpack("<II", token)
        self.positions.append((page, wrap))
        if self.restores:
            self.trim = page
            if len(self.acknowledged) < self.chunks:
                self._serve()

    def _serve(self) -> None:
        number = len(self.served)
        record = synth.record(18, 124, {}, index=number, unix=1_790_000_000 + number)
        chunk = Chunk(b"TOKEN%03d" % number, [synth.short_metadata(HISTORY_START), record])
        cut = self.drop_after_acks is not None and len(self.acknowledged) == self.drop_after_acks
        if not cut:
            chunk.frames.append(end_frame(chunk.token))
        self.served.append(chunk)
        for frame in chunk.frames:
            for at in range(0, len(frame), 50):  # a record spans several notifications
                chunk.sent.append(frame[at : at + 50].hex())
                self._notify(DATA, frame[at : at + 50])
        if cut:
            asyncio.get_running_loop().call_later(DELAY, self._disconnect)

    def _disconnect(self) -> None:
        assert self.client is not None
        self.client.is_connected = False

    def _reply(self, command: int, origin: int, result: int, body: bytes) -> None:
        self._notify(REPLIES, synth.wrap(bytes([36, 9, command, origin, result]) + body))

    def _notify(self, uuid: str, data: bytes) -> None:
        assert self.client is not None
        asyncio.get_running_loop().call_later(DELAY, self.client.deliver, uuid, data)


def capture_lines() -> list[dict[str, Any]]:
    """The newest capture file under the current directory, as it is on disk right now."""
    files = sorted(Path("captures").glob("*/notifications.jsonl"), key=lambda p: p.stat().st_mtime)
    if not files:
        return []
    return [json.loads(line) for line in files[-1].read_text(encoding="utf-8").splitlines()]


class FakeClient:
    def __init__(self, band: FakeBand) -> None:
        self.band = band
        self.is_connected = False
        self.callbacks: dict[str, Callable[[Any, bytearray], None]] = {}
        self.services = [
            SimpleNamespace(
                uuid=SERVICE, characteristics=[SimpleNamespace(uuid=DATA, properties=["notify"])]
            )
        ]

    async def connect(self) -> None:
        if self.band.connect_error:
            raise OSError(self.band.connect_error)
        self.band.client = self
        self.band.connections += 1
        self.is_connected = True

    async def disconnect(self) -> None:
        self.is_connected = False

    async def start_notify(self, uuid: str, callback: Callable[[Any, bytearray], None]) -> None:
        if self.band.subscribe_error:
            raise OSError(self.band.subscribe_error)
        self.band.subscribed.append(uuid)
        self.callbacks[uuid] = callback
        if uuid == HEART_RATE:
            for _ in range(3):
                self.deliver(uuid, b"\x10\x3c\xe8\x03")  # 60 bpm, one interval of 1000

    async def stop_notify(self, uuid: str) -> None:
        del self.callbacks[uuid]

    async def read_gatt_char(self, uuid: str) -> bytes:
        return b"TEST123"

    async def write_gatt_char(self, uuid: str, data: bytes, response: bool) -> None:
        assert uuid == COMMANDS
        assert response
        assert self.is_connected
        self.band.receive(bytes(data))

    def deliver(self, uuid: str, data: bytes) -> None:
        if self.is_connected and uuid in self.callbacks:
            self.callbacks[uuid](SimpleNamespace(uuid=uuid), bytearray(data))


def _bleak(band: FakeBand) -> ModuleType:
    device = SimpleNamespace(name="WHOOP TEST", address="0")
    advertisement = SimpleNamespace(service_uuids=[SERVICE], local_name="WHOOP TEST", rssi=-50)

    class BleakScanner:
        @staticmethod
        async def discover(timeout: float, return_adv: bool = False) -> Any:  # noqa: ASYNC109
            return {"0": (device, advertisement)} if band.in_range else {}

        @staticmethod
        async def find_device_by_filter(
            matches: Callable[[Any, Any], bool],
            timeout: float,  # noqa: ASYNC109
        ) -> Any:
            return device if band.in_range and matches(device, advertisement) else None

    module = ModuleType("bleak")
    module.__dict__["BleakScanner"] = BleakScanner
    module.__dict__["BleakClient"] = lambda _device, timeout: FakeClient(band)
    return module


class _Clock:
    """The real clock plus every wait that was skipped."""

    def __init__(self) -> None:
        self.real = time.monotonic
        self.skipped = 0.0

    def __call__(self) -> float:
        return self.real() + self.skipped


class _VirtualSelector(selectors.DefaultSelector):
    """Instead of waiting for the next timer, moves the clock to it."""

    def __init__(self, clock: _Clock) -> None:
        super().__init__()
        self.clock = clock

    def select(self, timeout: float | None = None) -> list[tuple[selectors.SelectorKey, int]]:
        if timeout is None:
            return super().select(None)
        ready = super().select(0)
        if not ready and timeout > 0:
            self.clock.skipped += timeout
        return ready


def install(band: FakeBand, monkeypatch: pytest.MonkeyPatch) -> None:
    """Put the fake `bleak`, the virtual clock and the fsync probe in place."""
    monkeypatch.setitem(sys.modules, "bleak", _bleak(band))

    clock, real_fsync = _Clock(), os.fsync
    monkeypatch.setattr(time, "monotonic", clock)
    monkeypatch.setattr(
        asyncio.events, "new_event_loop", lambda: asyncio.SelectorEventLoop(_VirtualSelector(clock))
    )

    async def inline(function: Callable[..., Any], *args: Any) -> Any:
        return function(*args)  # no thread: a virtual clock cannot wait for one

    monkeypatch.setattr(asyncio, "to_thread", inline)

    def fsync(fd: int) -> None:
        real_fsync(fd)
        band.synced = frozenset(r["hex"] for r in capture_lines() if r["dir"] == "rx")

    monkeypatch.setattr(os, "fsync", fsync)
