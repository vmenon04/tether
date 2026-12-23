"""Nightly metrics computed from the band's own Bluetooth records. See the `whoop-ble` skill."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    Float,
    Index,
    Integer,
    SmallInteger,
    Text,
    false,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from tether.models.base import Base


class BleNight(Base):
    """One night's sleep period, as found by one version of `pipeline.metrics`.

    Keyed by wake date and metrics version, so results from different definitions sit
    side by side and are never mixed. The night's measures are in `metric_values`.
    Written only by `pipeline.store.store_nights`.
    """

    __tablename__ = "ble_nights"

    wake_date: Mapped[date] = mapped_column(Date, primary_key=True)
    metrics_version: Mapped[str] = mapped_column(Text, primary_key=True)
    decoder_version: Mapped[str] = mapped_column(Text)
    sleep_start: Mapped[datetime]
    sleep_end: Mapped[datetime]
    seconds_recorded: Mapped[int] = mapped_column(Integer)  # seconds asleep with a record
    computed_at: Mapped[datetime] = mapped_column(server_default=func.now())


class MetricValue(Base):
    """One value of one metric in `registry.METRICS` for one day, as computed by one
    version. Absent when the metric had no value. `basis_seconds` is how much data
    it rests on: a recomputation from less data never replaces it. Written only by
    `pipeline.store.store_nights`."""

    __tablename__ = "metric_values"
    __table_args__ = (Index("ix_metric_values_metric_version_day", "metric", "version", "day"),)

    day: Mapped[date] = mapped_column(Date, primary_key=True)  # a night's wake date
    metric: Mapped[str] = mapped_column(Text, primary_key=True)
    version: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[float] = mapped_column(Float)
    basis_seconds: Mapped[int] = mapped_column(Integer)
    decoder_version: Mapped[str] = mapped_column(Text)
    computed_at: Mapped[datetime] = mapped_column(server_default=func.now())


class BleMinute(Base):
    """One minute of the band's per-second records, as summarised by one version of
    `pipeline.minutes`. Written only by `pipeline.store.store_minutes`."""

    __tablename__ = "ble_minutes"

    minute: Mapped[datetime] = mapped_column(primary_key=True)
    minutes_version: Mapped[str] = mapped_column(Text, primary_key=True)
    decoder_version: Mapped[str] = mapped_column(Text)
    seconds_recorded: Mapped[int] = mapped_column(Integer)
    seconds_with_hr: Mapped[int] = mapped_column(Integer)
    hr_mean: Mapped[float | None] = mapped_column(Float)
    hr_min: Mapped[int | None] = mapped_column(Integer)
    hr_max: Mapped[int | None] = mapped_column(Integer)
    rr_intervals: Mapped[int] = mapped_column(Integer)
    band_state: Mapped[str | None] = mapped_column(Text)
    seconds_asleep: Mapped[int] = mapped_column(Integer)
    seconds_still: Mapped[int] = mapped_column(Integer)
    seconds_walk: Mapped[int] = mapped_column(Integer)
    seconds_run: Mapped[int] = mapped_column(Integer)
    steps: Mapped[int] = mapped_column(Integer)
    steps_hw: Mapped[int] = mapped_column(Integer)
    accel_mean_g: Mapped[float | None] = mapped_column(Float)
    skin_temp_c: Mapped[float | None] = mapped_column(Float)
    computed_at: Mapped[datetime] = mapped_column(server_default=func.now())


class BleEvent(Base):
    """One event the band logged: wrist on or off, charging, battery level, boot and more.

    Keyed by the band's time, sub-second field and event number, so draining the same
    history twice stores it once. Written only by `pipeline.store.store_events`. Wear time is
    derived from these rows in the `ble_wear_periods` and `ble_wear_days` views
    (migration 0009); nothing else re-derives it.
    """

    __tablename__ = "ble_events"
    # The wear views look up the latest wrist event (WRIST_ON 9, WRIST_OFF 10) per minute.
    __table_args__ = (
        Index("ix_ble_events_wrist", "occurred_at", postgresql_where=text("event IN (9, 10)")),
    )

    occurred_at: Mapped[datetime] = mapped_column(primary_key=True)
    subsec: Mapped[int] = mapped_column(Integer, primary_key=True)
    event: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    event_name: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any] | None]
    payload_hex: Mapped[str] = mapped_column(Text)
    decoder_version: Mapped[str] = mapped_column(Text)
    imported_at: Mapped[datetime] = mapped_column(server_default=func.now())


class BleImportedCapture(Base):
    """A capture file the worker has imported, by its path under the captures folder and
    its size and modification time then. A file with no row, or a different size or time,
    is imported at the next check, however old it is. `failed`: it could not be read; it
    is tried again when it changes or the worker restarts. Written only by
    `pipeline.importer.CaptureWatcher`."""

    __tablename__ = "ble_imported_captures"

    path: Mapped[str] = mapped_column(Text, primary_key=True)
    size: Mapped[int] = mapped_column(BigInteger)
    mtime_ns: Mapped[int] = mapped_column(BigInteger)
    failed: Mapped[bool] = mapped_column(Boolean, server_default=false())
    imported_at: Mapped[datetime] = mapped_column(server_default=func.now())


class BleGap(Base):
    """A stretch of band history with no per-second record, and its cause (`pipeline.gaps`).

    Keyed by the last record before the gap. Written only by `pipeline.store.store_gaps`,
    which replaces every gap inside the span an import read, so a gap a later drain
    fills disappears.
    """

    __tablename__ = "ble_gaps"

    started_at: Mapped[datetime] = mapped_column(primary_key=True)
    ended_at: Mapped[datetime]
    missing_records: Mapped[int] = mapped_column(Integer)
    cause: Mapped[str] = mapped_column(Text)
    decoder_version: Mapped[str] = mapped_column(Text)
    detected_at: Mapped[datetime] = mapped_column(server_default=func.now())
