"""The stages that take no history from the band: scan, hr, status, clock, config and peek.
Only `clock` changes anything on it."""

from __future__ import annotations

import argparse
import asyncio
import time
from typing import Any

from tether.band.connection import (
    NOT_FOUND,
    STALE_BOND_HELP,
    StaleBondError,
    connect,
    describe_services,
    discover,
    find_band,
    read_device_information,
)
from tether.band.output import say, write_json
from tether.band.reports import finish
from tether.band.session import open_session
from tether.capture.files import CaptureWriter, new_capture_directory
from tether.protocol.config_read import parse as parse_config_read
from tether.protocol.gatt import HEART_RATE_MEASUREMENT, SERVICE, parse_heart_rate_measurement
from tether.protocol.packets import (
    META_HISTORY_COMPLETE,
    META_HISTORY_END,
    META_NAMES,
    RESULT_PENDING,
    Command,
    DataRange,
)


async def stage_scan(args: argparse.Namespace) -> int:
    say(f"Scanning for {args.timeout:.0f} s ...")
    bands = await discover(args.timeout)
    if not bands:
        say(NOT_FOUND)
        return 2
    for device, advertisement in bands:
        offers = SERVICE in [str(u).lower() for u in (advertisement.service_uuids or [])]
        say(
            f"{advertisement.local_name or device.name}: signal {advertisement.rssi} dBm, "
            f"advertises the WHOOP 5 service: {'yes' if offers else 'no'}"
        )
    return 0


async def stage_hr(args: argparse.Namespace) -> int:
    device = await find_band(args.timeout)
    if device is None:
        return 2
    try:
        client = await connect(device, args.timeout)
    except StaleBondError:
        say(STALE_BOND_HELP)
        return 3
    if client is None:
        return 3
    directory = new_capture_directory("hr")
    writer = CaptureWriter(directory)
    try:
        write_json(directory / "gatt.json", describe_services(client))
        info = await read_device_information(client)
        write_json(directory / "device.json", info)
        for name, value in info.items():
            shown = value[:3] + "..." if name == "serial" and len(value) > 3 else value
            say(f"  {name}: {shown}")

        latest: dict[str, Any] = {}

        def on_heart_rate(characteristic: Any, data: bytearray) -> None:
            raw = bytes(data)
            writer.write("rx", str(characteristic.uuid).lower(), raw)
            measurement = parse_heart_rate_measurement(raw)
            if measurement is not None:
                latest["hr"] = measurement.heart_rate
                latest["rr"] = latest.get("rr", 0) + len(measurement.rr_raw)

        await client.start_notify(HEART_RATE_MEASUREMENT, on_heart_rate)
        say(f"Recording the standard heart-rate stream for {args.seconds} s (no pairing) ...")
        for elapsed in range(0, args.seconds, 10):
            await asyncio.sleep(min(10, args.seconds - elapsed))
            say(
                f"  {min(elapsed + 10, args.seconds):>4} s: {writer.received} notifications, "
                f"latest {latest.get('hr', '?')} bpm, {latest.get('rr', 0)} R-R intervals so far"
            )
        await client.stop_notify(HEART_RATE_MEASUREMENT)
    finally:
        await client.disconnect()
        writer.close()
    return finish(directory)


CLOCK_LATCHED_SECONDS = 5


async def stage_clock(args: argparse.Namespace) -> int:
    opened = await open_session(args, "clock")
    if opened is None:
        return 3
    client, session, directory = opened
    try:
        before = await session.hello()
        if before is None:
            say("No clock in the hello reply, so the clock was not touched.")
            return 4
        clock = await session.ask(Command.GET_CLOCK)
        say(
            f"GET_CLOCK: {clock.result_name}, body {clock.body.hex()}"
            if clock
            else "GET_CLOCK: no reply"
        )
        drift = int(time.time()) - before.unix_s
        say(f"The band's clock is {drift:+d} s from this Mac's.")
        if args.check or abs(drift) <= args.max_drift:
            say("Not setting it." if args.check else "Close enough; not setting it.")
            return 0
        say("Setting the band's clock to this Mac's time ...")
        response = await session.set_clock()
        say(f"SET_CLOCK: {response.result_name if response else 'no reply'}")
        await asyncio.sleep(2)
        after = await session.hello()
        clock = await session.ask(Command.GET_CLOCK)
        say(
            f"GET_CLOCK: {clock.result_name}, body {clock.body.hex()}"
            if clock
            else "GET_CLOCK: no reply"
        )
        if after is None:
            say("No hello reply afterwards, so the new clock is not confirmed.")
            return 6
        drift = int(time.time()) - after.unix_s
        if abs(drift) > CLOCK_LATCHED_SECONDS:
            say(f"The clock did not take: still {drift:+d} s off. Nothing else was changed.")
            return 6
        say(f"The band's clock is set ({drift:+d} s). It should store data again from now.")
        return 0
    finally:
        if client.is_connected:
            await client.disconnect()
        session.writer.close()
        finish(directory)  # summary and diagnostics; the exit code is the one returned above


async def stage_status(args: argparse.Namespace) -> int:
    opened = await open_session(args, "status")
    if opened is None:
        return 3
    client, session, directory = opened
    try:
        await session.hello()
        battery = await session.ask(Command.GET_BATTERY_LEVEL)
        if battery is None:
            say("battery: no reply")
        else:
            say(f"battery: {battery.result_name}, reply body {battery.body.hex()}")
        first = await session.data_range("first")
        started = time.monotonic()
        say(f"Waiting {args.gap} s to measure how fast the band writes history ...")
        await asyncio.sleep(args.gap)
        second = await session.data_range("second")
        elapsed = time.monotonic() - started
        if first is not None and second is not None and first.total_pages:
            pages = (second.write_page - first.write_page) % first.total_pages
            per_hour = pages / elapsed * 3600
            say(f"  {pages} pages written in {elapsed:.0f} s, about {per_hour:.0f} pages an hour")
            if per_hour > 0:
                megabytes_per_day = per_hour * 24 * 4096 / 1e6
                days = first.total_pages / (per_hour * 24)
                say(
                    f"  at 4 KB a page: about {megabytes_per_day:.0f} MB a day, "
                    f"ring holds about {days:.1f} days (rough: one short sample)"
                )
    finally:
        await client.disconnect()
        session.writer.close()
    return finish(directory)


CONFIG_FILE = "config_read.json"


def _range_json(data_range: DataRange | None) -> dict[str, Any] | None:
    if data_range is None:
        return None
    return {
        "write_page": data_range.write_page,
        "trim_page": data_range.trim_page,
        "write_wrap": data_range.write_wrap,
        "total_pages": data_range.total_pages,
    }


async def stage_config(args: argparse.Namespace) -> int:
    """One supervised configuration read (121) of an approved key, with hello and the
    history range read before and after to show whether anything else changed."""
    opened = await open_session(args, "config")
    if opened is None:
        return 3
    client, session, directory = opened
    record: dict[str, Any] = {"key": args.key}
    try:
        seen = len(session.responses)
        await session.hello()
        hello_before = next(
            (
                r
                for r in session.responses[seen:]
                if r.command == Command.GET_HELLO and r.result != RESULT_PENDING
            ),
            None,
        )
        range_before = await session.data_range("before")
        say(f"Reading configuration key {args.key} (command 121) ...")
        replies = await session.config_read(args.key)
        if not replies:
            say("121: no reply. A timeout does not show the key or command is missing.")
        for response in replies:
            parsed = parse_config_read(response)
            assert parsed is not None
            say(
                f"121: {response.result_name}, body {len(response.body)} bytes: "
                f"{parsed.status.name} ({parsed.status.value})"
            )
            say(f"  body {response.body.hex()}")
            if parsed.key is not None:
                say(f"  key echo {parsed.key!r}")
            if parsed.value is not None:
                say(f"  value {parsed.value!r}")
            if parsed.problem:
                say(f"  problem: {parsed.problem}")
        record["replies"] = [
            {
                "result": r.result,
                "result_name": r.result_name,
                "body_length": len(r.body),
                **{
                    k: (v.name if k == "status" else v)
                    for k, v in vars(parse_config_read(r)).items()
                    if k in ("status", "revision", "key", "value", "number", "problem", "body_hex")
                },
            }
            for r in replies
        ]
        await asyncio.sleep(2)
        seen = len(session.responses)
        await session.hello()
        hello_after = next(
            (
                r
                for r in session.responses[seen:]
                if r.command == Command.GET_HELLO and r.result != RESULT_PENDING
            ),
            None,
        )
        range_after = await session.data_range("after")
        record["hello_before"] = hello_before.body.hex() if hello_before else None
        record["hello_after"] = hello_after.body.hex() if hello_after else None
        record["range_before"] = _range_json(range_before)
        record["range_after"] = _range_json(range_after)
        if hello_before and hello_after:
            # Battery (1-2), clock (6-9) and their neighbours move on their own.
            changed = [
                i
                for i, (a, b) in enumerate(zip(hello_before.body, hello_after.body, strict=False))
                if a != b
            ]
            record["hello_bytes_changed"] = changed
            say(f"hello bytes that changed: {changed or 'none'}")
        if range_before and range_after:
            same_trim = range_after.trim_page == range_before.trim_page
            record["trim_unchanged"] = same_trim
            say("Trim page unchanged." if same_trim else "WARNING: trim page moved. Report this.")
    finally:
        await client.disconnect()
        session.writer.close()
    write_json(directory / CONFIG_FILE, record)
    return finish(directory, extra={"config_read": record})


async def stage_peek(args: argparse.Namespace) -> int:
    opened = await open_session(args, "peek")
    if opened is None:
        return 3
    client, session, directory = opened
    try:
        await session.hello()
        before = await session.data_range("before")
        if before is None:
            say("No history range, so not requesting history.")
            return 4
        say("Requesting history. The first burst is recorded and NOT acknowledged ...")
        seen = len(session.metadata)
        await session.send(Command.SEND_HISTORICAL_DATA)
        deadline = time.monotonic() + args.burst_timeout
        ended = None
        while time.monotonic() < deadline and ended is None:
            await asyncio.sleep(0.1)
            for meta in session.metadata[seen:]:
                if meta in (META_HISTORY_END, META_HISTORY_COMPLETE):
                    ended = meta
        say(
            f"Burst ended with {META_NAMES.get(ended, 'a timeout') if ended else 'a timeout'}; "
            f"{session.frames} frames so far"
        )
        await session.send(Command.ABORT_HISTORICAL_TRANSMITS)
        await asyncio.sleep(1.5)
        after = await session.data_range("after")
        if after is not None:
            if after.trim_page == before.trim_page:
                say("Trim page unchanged: nothing was consumed, the WHOOP app loses nothing.")
            else:
                say(
                    f"WARNING: trim page moved from {before.trim_page} to {after.trim_page}. "
                    "Stop here and report this."
                )
    finally:
        await client.disconnect()
        session.writer.close()
    return finish(directory)
