"""Decoding of band frames, kept separate from capture so it can be re-run.

Raw frames are the record of truth. Anything decoded from them carries
DECODER_VERSION, so a better decoder can reprocess old frames and the two sets
of results can be told apart.

The decoder itself is vendored (see `vendor/whoop5/VENDORED.md`). How far each
field can be trusted is in the `whoop-ble` skill.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from tether.protocol.packets import PACKET_EVENT
from tether.protocol.vendor.whoop5 import FrameError, decode_frame

# Upstream commit of the vendored decoder. Change it whenever the vendored files change.
DECODER_VERSION = "whoop5@4361d069"

LAYOUT_BIOMETRIC = 18


def decode(frame: bytes) -> dict[str, Any] | None:
    """Every field the decoder knows for one complete frame, or None if it is not valid."""
    try:
        decoded: dict[str, Any] = decode_frame(frame)
    except FrameError:
        return None
    return decoded


@dataclass(frozen=True)
class Biometric:
    """One per-second history record (layout 18), reduced to what the metrics use."""

    unix_s: int
    record_index: int
    heart_rate: int  # 0 when the band has no reading
    rr_ms: tuple[int, ...]  # milliseconds, as sent
    band_state: str | None  # WAKE, STILL, SLEEP or UP
    skin_temp_c: float | None
    spo2_percent: int | None  # byte 82 when it holds 70..100; see the skill before trusting it
    # Daytime fields. Counters reset to 0 (see the skill); count only their increases.
    activity_class: str | None = None  # still, walk or run
    dynamic_accel_g: float | None = None  # movement intensity
    step_counter: int | None = None  # noop and johga agree on this field
    hw_step_counter: int | None = None  # undocumented second counter; resets mid-wear
    # Gravity vector in g, the band's own estimate of orientation (layout 18, offset 45).
    # The sleep period and sustained inactivity are derived from its z-angle.
    gravity_x_g: float | None = None
    gravity_y_g: float | None = None
    gravity_z_g: float | None = None


def biometric(decoded: dict[str, Any]) -> Biometric | None:
    """A decoded frame as a Biometric, or None if it is not a layout-18 record."""
    if decoded.get("layout") != LAYOUT_BIOMETRIC or decoded.get("unix_s") is None:
        return None
    skin = decoded.get("skin_temp_c")
    spo2 = decoded.get("spo2_percent")
    return Biometric(
        unix_s=int(decoded["unix_s"]),
        record_index=int(decoded["record_index"]),
        heart_rate=int(decoded.get("heart_rate") or 0),
        rr_ms=tuple(int(v) for v in decoded.get("rr_ms") or ()),
        band_state=decoded.get("band_state"),
        skin_temp_c=float(skin) if skin is not None else None,
        spo2_percent=int(spo2) if spo2 is not None else None,
        activity_class=decoded.get("activity_class"),
        dynamic_accel_g=_float(decoded.get("dynamic_accel_g")),
        step_counter=_int(decoded.get("step_counter")),
        hw_step_counter=_int(decoded.get("hw_step_counter")),
        gravity_x_g=_float(decoded.get("gravity_x_g")),
        gravity_y_g=_float(decoded.get("gravity_y_g")),
        gravity_z_g=_float(decoded.get("gravity_z_g")),
    )


def _float(value: Any) -> float | None:
    return float(value) if value is not None else None


def _int(value: Any) -> int | None:
    return int(value) if value is not None else None


@dataclass(frozen=True)
class BandEvent:
    """One event frame (packet type 48): wrist on or off, charging, battery level, boot.

    Event numbers and names come from the vendored schema; most payloads are not
    decoded, so `payload_hex` keeps every byte. `subsec` is the band's sub-second
    field, kept as sent: its unit is not documented.
    """

    unix_s: int
    subsec: int
    event: int
    event_name: str
    payload: dict[str, Any] | None  # decoded fields, only where the schema has them
    payload_hex: str


def band_event(decoded: dict[str, Any]) -> BandEvent | None:
    """A decoded frame as a BandEvent, or None if it is not an event with a time."""
    if decoded.get("packet_type") != PACKET_EVENT or decoded.get("unix_s") is None:
        return None
    payload = decoded.get("payload")
    return BandEvent(
        unix_s=int(decoded["unix_s"]),
        subsec=int(decoded.get("subsec") or 0),
        event=int(decoded["event"]),
        event_name=str(decoded["event_name"]),
        payload=dict(payload) if payload else None,
        payload_hex=str(decoded.get("payload_hex") or ""),
    )
