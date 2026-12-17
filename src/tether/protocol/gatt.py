"""The Bluetooth characteristics this project uses on a WHOOP 5.0 band."""

from __future__ import annotations

SERVICE = "fd4b0001-cce1-4033-93ce-002d5875f58a"
COMMAND_CHARACTERISTIC = "fd4b0002-cce1-4033-93ce-002d5875f58a"
RESPONSE_CHARACTERISTIC = "fd4b0003-cce1-4033-93ce-002d5875f58a"
# Live events. The same events also arrive inside history, on the data channel.
EVENTS_CHARACTERISTIC = "fd4b0004-cce1-4033-93ce-002d5875f58a"
# History: records, events, console logs and the HISTORY_* states.
DATA_CHARACTERISTIC = "fd4b0005-cce1-4033-93ce-002d5875f58a"
# Memfault diagnostics: not WHOOP framing. Recorded raw.
MEMFAULT_CHARACTERISTIC = "fd4b0007-cce1-4033-93ce-002d5875f58a"

# The channels a session subscribes to, in this order.
NOTIFY_CHARACTERISTICS = (RESPONSE_CHARACTERISTIC, EVENTS_CHARACTERISTIC, DATA_CHARACTERISTIC)

HEART_RATE_MEASUREMENT = "00002a37-0000-1000-8000-00805f9b34fb"

# Device Information Service strings worth knowing.
DEVICE_INFORMATION = {
    "manufacturer": "00002a29-0000-1000-8000-00805f9b34fb",
    "model": "00002a24-0000-1000-8000-00805f9b34fb",
    "serial": "00002a25-0000-1000-8000-00805f9b34fb",
    "hardware": "00002a27-0000-1000-8000-00805f9b34fb",
    "firmware": "00002a26-0000-1000-8000-00805f9b34fb",
    "software": "00002a28-0000-1000-8000-00805f9b34fb",
}
