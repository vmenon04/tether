"""One row per day, metric and version: `metric_values`.

Revision ID: 0010
Revises: 0009

The night's measures move out of `ble_nights` columns into rows of `metric_values`,
keyed by day (a night's wake date), metric (a key of `registry.METRICS`) and version.
A new metric then needs an entry in the registry, not a migration. `ble_nights` keeps
the night itself: its sleep period and how many seconds asleep it rests on.

Existing values are copied over unchanged; `asleep_hours` is `seconds_recorded / 3600`
(under ble-nightly-1 and -2 that is the seconds recorded in the band's own sleep
window). The downgrade puts the columns back from the rows.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | None = None
depends_on: str | None = None

# Each moved column, as (metric key, SQL for its value, column type for the downgrade).
MOVED = (
    ("rmssd_sleep_ms", "rmssd_sleep_ms", sa.Float()),
    ("resting_hr_median", "resting_hr_median", sa.Float()),
    ("respiratory_rate", "respiratory_rate", sa.Float()),
    ("skin_temp_mean_c", "skin_temp_mean_c", sa.Float()),
    ("spo2_mean", "spo2_mean", sa.Float()),
    ("rmssd_fixed_ms", "rmssd_fixed_ms", sa.Float()),
    ("rmssd_segment_median_ms", "rmssd_segment_median_ms", sa.Float()),
    ("resting_hr_lowest_segment", "resting_hr_lowest_segment", sa.Float()),
    ("rr_coverage", "rr_coverage", sa.Float()),
    ("rr_corrected_share", "rr_corrected_share", sa.Float()),
    ("rr_quality_ok", "rr_quality_ok::int::float", sa.Boolean()),
    ("rmssd_segments", "rmssd_segments", sa.Integer()),
    ("respiratory_windows", "respiratory_windows", sa.Integer()),
    ("spo2_windows", "spo2_windows", sa.Integer()),
)
# Columns that were NOT NULL, with what a night without a row gets back on downgrade.
COUNTS = {"rmssd_segments", "respiratory_windows", "spo2_windows"}


def upgrade() -> None:
    op.create_table(
        "metric_values",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("metric", sa.Text(), primary_key=True),
        sa.Column("version", sa.Text(), primary_key=True),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("basis_seconds", sa.Integer(), nullable=False),
        sa.Column("decoder_version", sa.Text(), nullable=False),
        sa.Column(
            "computed_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_metric_values_metric_version_day", "metric_values", ["metric", "version", "day"]
    )
    for key, expression in [("asleep_hours", "seconds_recorded / 3600.0")] + [
        (key, expression) for key, expression, _ in MOVED
    ]:
        op.execute(
            "INSERT INTO metric_values "
            "(day, metric, version, value, basis_seconds, decoder_version, computed_at) "
            f"SELECT wake_date, '{key}', metrics_version, {expression}, seconds_recorded, "
            "decoder_version, computed_at FROM ble_nights "
            f"WHERE {expression} IS NOT NULL"
        )
    for _, column, _ in MOVED:
        op.drop_column("ble_nights", column.split("::")[0])


def downgrade() -> None:
    for key, column, kind in MOVED:
        name = column.split("::")[0]
        op.add_column("ble_nights", sa.Column(name, kind, nullable=True))
        cast = "::int::boolean" if isinstance(kind, sa.Boolean) else ""
        cast = "::int" if isinstance(kind, sa.Integer) else cast
        op.execute(
            f"UPDATE ble_nights n SET {name} = v.value{cast} FROM metric_values v "
            f"WHERE v.day = n.wake_date AND v.version = n.metrics_version "
            f"AND v.metric = '{key}'"
        )
        if name in COUNTS:
            op.execute(f"UPDATE ble_nights SET {name} = 0 WHERE {name} IS NULL")
            op.alter_column("ble_nights", name, nullable=False)
    op.drop_index("ix_metric_values_metric_version_day", table_name="metric_values")
    op.drop_table("metric_values")
