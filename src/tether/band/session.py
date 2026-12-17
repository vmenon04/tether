"""One connection to the band: records everything received, sends only what
`tether.band.commands` can build."""

from __future__ import annotations

import argparse
import asyncio
import time
from pathlib import Path
from typing import Any

from tether.band.commands import (
    FIRMWARE_COMMIT,
    FIRMWARE_LOAD_DATA,
    FIRMWARE_START_LOAD,
    FIRMWARE_VERIFY,
    SET_CLOCK,
    build_allowed,
    build_config_read,
    build_firmware_commit,
    build_firmware_load_data,
    build_firmware_start_load,
    build_firmware_verify,
    build_history_ack,
    build_set_clock,
    build_trim_restore,
    build_trim_rewind,
)
from tether.band.connection import (
    PAIRING_HELP,
    PAIRING_MODE,
    STALE_BOND_HELP,
    StaleBondError,
    connect,
    describe_services,
    find_band,
)
from tether.band.output import OUTPUT, say, stamp, write_json
from tether.capture.files import CaptureWriter, new_capture_directory
from tether.protocol.framing import Reassembler
from tether.protocol.gatt import (
    COMMAND_CHARACTERISTIC,
    MEMFAULT_CHARACTERISTIC,
    NOTIFY_CHARACTERISTICS,
)
from tether.protocol.packets import (
    GET_DEVICE_CONFIG_VALUE,
    META_HISTORY_END,
    RESULT_PENDING,
    Command,
    CommandResponse,
    DataRange,
    Hello,
    metadata_type,
    parse_data_range,
    parse_hello,
    parse_response,
)


class Session:
    """One connection: records everything received and sends only allowed commands."""

    def __init__(self, client: Any, writer: CaptureWriter, *, memfault: bool = False) -> None:
        self.client = client
        self.writer = writer
        self.memfault = memfault
        self.sequence = 0
        self.streams = {uuid: Reassembler() for uuid in NOTIFY_CHARACTERISTICS}
        self.responses: list[CommandResponse] = []
        self.metadata: list[int] = []
        self.end_frames: list[bytes] = []
        self.chunk_ended = asyncio.Event()
        self.frames = 0

    def on_notification(self, characteristic: Any, data: bytearray) -> None:
        uuid = str(characteristic.uuid).lower()
        raw = bytes(data)
        self.writer.write("rx", uuid, raw)  # to disk first, whatever happens next
        stream = self.streams.get(uuid)
        if stream is None:
            return
        for frame in stream.feed(raw):
            self.frames += 1
            response = parse_response(frame)
            if response is not None:
                self.responses.append(response)
            meta = metadata_type(frame)
            if meta is not None:
                self.metadata.append(meta)
                if meta == META_HISTORY_END:
                    self.end_frames.append(frame)
                    self.chunk_ended.set()

    async def subscribe(self) -> None:
        for uuid in NOTIFY_CHARACTERISTICS:
            await self.client.start_notify(uuid, self.on_notification)
        if self.memfault:
            # Recorded raw (on_notification has no reassembler for it). Optional: a band
            # without it, or one that refuses, still gets its session.
            try:
                await self.client.start_notify(MEMFAULT_CHARACTERISTIC, self.on_notification)
            except Exception as exc:
                say(f"fd4b0007 not recorded: {type(exc).__name__}: {exc}")
            else:
                say("Recording fd4b0007 (Memfault diagnostics) as well.")

    async def send(self, command: Command) -> int:
        self.sequence = (self.sequence + 1) & 0xFF
        frame = build_allowed(command, self.sequence)  # raises unless on the allowlist
        self.writer.write("tx", COMMAND_CHARACTERISTIC, frame)
        await self.client.write_gatt_char(COMMAND_CHARACTERISTIC, frame, response=True)
        return self.sequence

    async def acknowledge(self, history_end_frame: bytes) -> None:
        """Tell the band a chunk is safely stored. The band then forgets it."""
        self.sequence = (self.sequence + 1) & 0xFF
        await self.write(build_history_ack(history_end_frame, self.sequence))

    async def write(self, frame: bytes) -> None:
        self.writer.write("tx", COMMAND_CHARACTERISTIC, frame)
        await self.client.write_gatt_char(COMMAND_CHARACTERISTIC, frame, response=True)

    async def start_transfer(self) -> bool:
        """Start a history transfer and wait for its first HISTORY_END. A trim move is
        only accepted at that point. Returns False if the band never serves a chunk."""
        for attempt in range(1, 5):
            self.chunk_ended.clear()
            await self.send(Command.SEND_HISTORICAL_DATA)
            try:
                await asyncio.wait_for(self.chunk_ended.wait(), timeout=20)
            except TimeoutError:
                # Nothing unsynced to serve yet. The band writes a page every 15 s or so.
                await self.send(Command.ABORT_HISTORICAL_TRANSMITS)
                say(f"  attempt {attempt}: the band has no chunk to serve yet, waiting 20 s")
                await asyncio.sleep(20)
                continue
            return True
        return False

    async def rewind(self, current: DataRange, pages_back: int) -> bool:
        """Move trim back so already-synced history is served again."""
        if not await self.start_transfer():
            return False
        self.sequence = (self.sequence + 1) & 0xFF
        await self.write(build_trim_rewind(current, pages_back, self.sequence))
        return True

    async def restore_trim(self, original: DataRange) -> bool:
        """Put trim back to `original` and check it. The band only accepts this during
        a transfer, after a HISTORY_END, so one is started first."""
        for attempt in range(1, 4):
            if not await self.start_transfer():
                return False
            self.sequence = (self.sequence + 1) & 0xFF
            await self.write(build_trim_restore(original, self.sequence))
            await asyncio.sleep(1)
            await self.send(Command.ABORT_HISTORICAL_TRANSMITS)
            await asyncio.sleep(1.5)
            after = await self.data_range("after restore")
            if after is not None and after.trim_page == original.trim_page:
                return True
            say(f"  restore attempt {attempt}: trim is not back yet")
        return False

    async def ask(
        self, command: Command, *, wait_seconds: float = 8.0, min_body: int = 0
    ) -> CommandResponse | None:
        """Send and wait for the reply. `min_body` skips a short PENDING reply."""
        seen = len(self.responses)
        await self.send(command)
        return await self.reply(command, seen, wait_seconds=wait_seconds, min_body=min_body)

    async def reply(
        self, command: int, seen: int, *, wait_seconds: float = 8.0, min_body: int = 0
    ) -> CommandResponse | None:
        """The first final reply to `command` among responses after the first `seen`."""
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            for response in self.responses[seen:]:
                # Several commands answer twice: PENDING first, then the real reply.
                final = response.result != RESULT_PENDING
                if response.command == command and final and len(response.body) >= min_body:
                    return response
            await asyncio.sleep(0.05)
        return None

    async def hello(self) -> Hello | None:
        response = await self.ask(Command.GET_HELLO)
        if response is None:
            say("hello: no reply")
            return None
        hello = parse_hello(response.body)
        say(f"hello: {response.result_name}, reply body {len(response.body)} bytes")
        if hello is not None:
            say(f"  battery {hello.battery_percent:.1f}%, band clock {stamp(hello.unix_s)}")
            say(f"  firmware {hello.firmware or 'not in this reply'}")
        return hello

    async def set_clock(self) -> CommandResponse | None:
        """Set the band's clock to this Mac's time (command 10) and wait for the reply."""
        seen = len(self.responses)
        self.sequence = (self.sequence + 1) & 0xFF
        await self.write(build_set_clock(self.sequence))
        return await self.reply(SET_CLOCK, seen)

    async def config_read(self, key: str) -> list[CommandResponse]:
        """Read one approved configuration key (121) and return every reply to it,
        PENDING included, waiting a little after the final one for anything late."""
        seen = len(self.responses)
        self.sequence = (self.sequence + 1) & 0xFF
        await self.write(build_config_read(key, self.sequence))
        await self.reply(GET_DEVICE_CONFIG_VALUE, seen, wait_seconds=10)
        await asyncio.sleep(2)
        return [r for r in self.responses[seen:] if r.command == GET_DEVICE_CONFIG_VALUE]

    async def firmware_start_load(self) -> CommandResponse | None:
        """Begin staging a firmware image (142). DESTRUCTIVE; installs nothing."""
        seen = len(self.responses)
        self.sequence = (self.sequence + 1) & 0xFF
        await self.write(build_firmware_start_load(self.sequence))
        return await self.reply(FIRMWARE_START_LOAD, seen)

    async def firmware_load_data(self, offset: int, data: bytes) -> CommandResponse | None:
        """Stage one chunk at `offset` (143). DESTRUCTIVE; installs nothing."""
        seen = len(self.responses)
        self.sequence = (self.sequence + 1) & 0xFF
        await self.write(build_firmware_load_data(offset, data, self.sequence))
        return await self.reply(FIRMWARE_LOAD_DATA, seen, wait_seconds=5)

    async def firmware_verify(self) -> CommandResponse | None:
        """Ask the band to verify the staged image (83). Checks only; writes nothing."""
        seen = len(self.responses)
        self.sequence = (self.sequence + 1) & 0xFF
        await self.write(build_firmware_verify(self.sequence))
        return await self.reply(FIRMWARE_VERIFY, seen, wait_seconds=30)

    async def firmware_commit(self) -> CommandResponse | None:
        """Install the staged image (144). IRREVERSIBLE; the downgrade itself."""
        seen = len(self.responses)
        self.sequence = (self.sequence + 1) & 0xFF
        await self.write(build_firmware_commit(self.sequence))
        return await self.reply(FIRMWARE_COMMIT, seen, wait_seconds=30)

    async def data_range(self, label: str) -> DataRange | None:
        response = await self.ask(Command.GET_DATA_RANGE, min_body=65)
        if response is None:
            say(f"history range ({label}): no complete reply")
            return None
        data_range = parse_data_range(response.body)
        if data_range is None:
            return None
        say(
            f"history range ({label}): write page {data_range.write_page}, "
            f"trim page {data_range.trim_page}, wrap {data_range.write_wrap}, "
            f"ring {data_range.total_pages} pages"
        )
        say(
            f"  unsynced backlog {data_range.pages_behind} pages; "
            f"newest page written {stamp(data_range.newest_clock)}; "
            f"trim at {stamp(data_range.trim_clock)}"
        )
        return data_range


async def open_session(args: argparse.Namespace, stage: str) -> tuple[Any, Session, Path] | None:
    """Scan, connect and subscribe, trying a few times: the band drops a connection
    that asks for its data channels unless it is in pairing mode."""
    if not args.no_prompt:
        await asyncio.to_thread(input, PAIRING_MODE)
    for attempt in range(1, args.attempts + 1):
        say(f"Attempt {attempt} of {args.attempts}")
        device = await find_band(args.timeout)
        if device is None:
            return None
        try:
            client = await connect(device, args.timeout)
        except StaleBondError:
            say(STALE_BOND_HELP)
            return None
        if client is None:
            await asyncio.sleep(2)
            continue
        directory = new_capture_directory(stage)
        writer = CaptureWriter(directory)
        session = Session(client, writer, memfault=getattr(args, "memfault", False))
        say("Subscribing to the data channels. Accept the pairing prompt if macOS shows one ...")
        try:
            await asyncio.wait_for(session.subscribe(), timeout=args.pair_timeout)
        except Exception as exc:
            say(f"Could not subscribe: {type(exc).__name__}: {exc}")
            writer.close()
            writer.path.unlink(missing_ok=True)
            directory.rmdir()
            try:
                await client.disconnect()
            except Exception as disconnect_error:
                say(f"  (already disconnected: {type(disconnect_error).__name__})")
            await asyncio.sleep(2)
            continue
        OUTPUT.attach(directory)
        write_json(directory / "gatt.json", describe_services(client))
        return client, session, directory
    say(PAIRING_HELP)
    return None
