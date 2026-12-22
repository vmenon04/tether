"""Finding the band and connecting to it. The only module that imports bleak, always inside a
function, because bleak is optional (the `ble` dependency group). Sends no command."""

from __future__ import annotations

import argparse
import asyncio
from typing import Any

from tether.band.output import say
from tether.protocol.gatt import DEVICE_INFORMATION, SERVICE

NOT_FOUND = """\
No WHOOP band found. It only advertises when no other device is connected to it.
  1. On the phone: force-quit the WHOOP app and turn Bluetooth off.
  2. Tap the band firmly several times until its light flashes blue.
  3. Run this again straight away."""


PERMISSION_HELP = """\
Bluetooth did not answer. macOS is probably waiting for permission, or refused it.
  Open System Settings, Privacy & Security, Bluetooth, and switch on the terminal
  app you are running this from. Then quit and reopen that terminal and try again."""


PAIRING_HELP = """\
The band did not let this computer read its data channels. It holds one bond at a time.
  1. On the phone: force-quit the WHOOP app and turn Bluetooth off.
  2. On a Mac: System Settings, Bluetooth, and forget any WHOOP entry. Then tap the band
     until it flashes blue, run this again, and accept the pairing prompt.
  3. On Linux nothing pairs on its own: tap the band until it flashes blue, pair it with
     bluetoothctl (docs/band.md, Automatic drains), then run this again."""


STALE_BOND_HELP = """\
This Mac still holds a bond the band has since deleted: re-pairing the WHOOP app replaces
  it, since the band keeps only one. macOS will not pair again on its own, and nothing here
  can remove a bond for it.
  1. On the Mac: System Settings, Bluetooth, WHOOP, Forget This Device.
  2. Run this again (with the band flashing blue if it asks)."""


PAIRING_MODE = """\
The data channels need a bond, and the band only accepts one in pairing mode.
  1. Phone: WHOOP app force-quit, Bluetooth off.
  2. Tap the band firmly and repeatedly until its light flashes blue.
Press Enter as soon as it is flashing ..."""


def bleak_installed() -> bool:
    try:
        import bleak  # noqa: F401
    except ImportError:
        return False
    return True


def is_whoop(device: Any, advertisement: Any) -> bool:
    uuids = [str(u).lower() for u in (advertisement.service_uuids or [])]
    name = (advertisement.local_name or device.name or "").upper()
    return SERVICE in uuids or name.startswith("WHOOP")


async def find_band(scan_seconds: float) -> Any:
    from bleak import BleakScanner

    say(f"Scanning for up to {scan_seconds:.0f} s ...")
    device = await BleakScanner.find_device_by_filter(is_whoop, timeout=scan_seconds)
    if device is None:
        say(NOT_FOUND)
        return None
    say(f"Found {device.name or 'unnamed band'}")
    return device


async def discover(seconds: float) -> list[tuple[Any, Any]]:
    """Every band heard in `seconds`, each with its advertisement."""
    from bleak import BleakScanner

    found = await BleakScanner.discover(timeout=seconds, return_adv=True)
    return [(d, adv) for d, adv in found.values() if is_whoop(d, adv)]


class StaleBondError(Exception):
    """macOS refused to connect because the band discarded this Mac's bond."""


async def connect(device: Any, connect_seconds: float) -> Any:
    from bleak import BleakClient

    client = BleakClient(device, timeout=connect_seconds)
    try:
        await client.connect()
    except Exception as exc:
        # CBErrorDomain code 14, CBErrorPeerRemovedPairingInformation. Retrying can't help.
        if "Code=14" in str(exc) or "Peer removed pairing information" in str(exc):
            raise StaleBondError from exc
        say(f"Could not connect: {type(exc).__name__}: {exc}")
        return None
    say("Connected")
    return client


def describe_services(client: Any) -> list[dict[str, Any]]:
    table = []
    for service in client.services:
        for characteristic in service.characteristics:
            table.append(
                {
                    "service": str(service.uuid),
                    "characteristic": str(characteristic.uuid),
                    "properties": list(characteristic.properties),
                }
            )
    return table


async def read_device_information(client: Any) -> dict[str, str]:
    info: dict[str, str] = {}
    for name, uuid in DEVICE_INFORMATION.items():
        try:
            value = await asyncio.wait_for(client.read_gatt_char(uuid), timeout=10)
        except Exception as exc:
            info[name] = f"unreadable ({type(exc).__name__})"
            continue
        info[name] = bytes(value).decode("utf-8", errors="replace").strip("\x00 ")
    return info


async def run_stage(stage: Any, args: argparse.Namespace) -> int:
    """Run a stage, but first make sure Bluetooth answers at all: without permission
    macOS leaves the first scan hanging for ever with no message."""
    from bleak import BleakScanner

    try:
        await asyncio.wait_for(BleakScanner.discover(timeout=1.0), timeout=20)
    except TimeoutError:
        say(PERMISSION_HELP)
        return 5
    except Exception as exc:
        say(f"Bluetooth is not available: {type(exc).__name__}: {exc}")
        say(PERMISSION_HELP)
        return 5
    result: int = await stage(args)
    return result
