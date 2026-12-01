"""Events the band logs, and wear time derived from them.

Revision ID: 0009
Revises: 0008

`ble_events` holds one row per event frame (wrist on or off, charging, battery level,
boot and the rest), keyed so a re-drained event is stored once.

Wear time is defined here and only here:

- `ble_wear_periods`: each WRIST_ON starts a period that ends at the next wrist event
  (on or off). The band logs a short on/off pair when it boots; those become periods
  of a few seconds. A period still open has no end.
- `ble_wear_days`: per local day (app_config.local_timezone), the minutes the band
  recorded (any row in ble_minutes) and how many of those were worn. A recorded minute
  is worn when the latest wrist event before the minute ends is WRIST_ON, the same
  rule as the periods at minute resolution. Only recorded minutes count, so a period
  that runs across a capture gap adds nothing for the gap. Before the first wrist
  event the state is unknown and counts as not worn.

Grafana reads both views and ble_events without payload_hex (see setup_db).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | None = None
depends_on: str | None = None

TS = sa.DateTime(timezone=True)

# Event numbers from the vendored schema (vendor/whoop5/whoop5_protocol.json).
WRIST_ON = 9
WRIST_OFF = 10

WEAR_PERIODS = f"""
CREATE VIEW ble_wear_periods AS
WITH wrist AS (
    SELECT occurred_at, subsec, event,
           lead(occurred_at) OVER (ORDER BY occurred_at, subsec, event) AS next_at
    FROM ble_events
    WHERE event IN ({WRIST_ON}, {WRIST_OFF})
)
SELECT occurred_at AS started_at, next_at AS ended_at
FROM wrist
WHERE event = {WRIST_ON}
"""

WEAR_DAYS = f"""
CREATE VIEW ble_wear_days AS
WITH cfg AS (
    SELECT local_timezone AS tz FROM app_config WHERE id = 1
),
recorded AS (
    SELECT DISTINCT minute FROM ble_minutes
)
SELECT (r.minute AT TIME ZONE cfg.tz)::date AS local_date,
       count(*) AS minutes_recorded,
       count(*) FILTER (WHERE w.event = {WRIST_ON}) AS minutes_worn
FROM recorded r
CROSS JOIN cfg
LEFT JOIN LATERAL (
    SELECT e.event FROM ble_events e
    WHERE e.event IN ({WRIST_ON}, {WRIST_OFF}) AND e.occurred_at < r.minute + interval '1 minute'
    ORDER BY e.occurred_at DESC, e.subsec DESC, e.event DESC
    LIMIT 1
) w ON TRUE
GROUP BY 1
"""


def upgrade() -> None:
    op.create_table(
        "ble_events",
        sa.Column("occurred_at", TS, nullable=False),
        sa.Column("subsec", sa.Integer(), nullable=False),
        sa.Column("event", sa.SmallInteger(), nullable=False),
        sa.Column("event_name", sa.Text(), nullable=False),
        sa.Column("payload", JSONB(), nullable=True),
        sa.Column("payload_hex", sa.Text(), nullable=False),
        sa.Column("decoder_version", sa.Text(), nullable=False),
        sa.Column("imported_at", TS, server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("occurred_at", "subsec", "event", name="pk_ble_events"),
    )
    op.create_index(
        "ix_ble_events_wrist",
        "ble_events",
        ["occurred_at"],
        postgresql_where=sa.text(f"event IN ({WRIST_ON}, {WRIST_OFF})"),
    )
    op.execute(WEAR_PERIODS)
    op.execute(WEAR_DAYS)


def downgrade() -> None:
    op.execute("DROP VIEW ble_wear_days")
    op.execute("DROP VIEW ble_wear_periods")
    op.drop_index("ix_ble_events_wrist", table_name="ble_events")
    op.drop_table("ble_events")
