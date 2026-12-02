"""Workouts detected from heart rate: the materialized view `ble_workouts`.

Revision ID: 0015
Revises: 0014

A workout is a bout of at least 10 minutes at moderate intensity or above, allowing
interruptions of up to 2 minutes below it. The bout rule is the one used for
accelerometry in NHANES (Troiano et al. 2008); the intensity is ACSM's moderate band,
from 64% of the maximum heart rate (Garber et al. 2011), the same threshold as active
minutes. Each bout spans its first to its last minute at that intensity, interruptions
included, and carries:

- `minutes`: the span; `active_minutes`: its minutes at moderate intensity or above;
  `vigorous_minutes`: at 77% or above.
- `hr_mean` and `hr_peak`: the mean and highest minute mean over the span.
- `trimp`: Edwards's TRIMP over the span, the same zones as Strain (Edwards 1993).
- `day`: the local calendar date the bout started on.

Detected from the latest minutes version and `hr_max.used`. There are no sport names:
heart rate alone can't tell them apart. Refreshed with the derived metrics
(`ble.store.refresh_derived`).
"""

from __future__ import annotations

from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | None = None
depends_on: str | None = None

WORKOUTS = """
CREATE MATERIALIZED VIEW ble_workouts AS
WITH x AS (
    SELECT used FROM hr_max WHERE used IS NOT NULL
), m AS (
    SELECT minute, hr_mean
    FROM ble_minutes
    WHERE minutes_version = (SELECT max(minutes_version) FROM ble_minutes)
      AND hr_mean IS NOT NULL
), hits AS (
    SELECT m.minute, m.minute - lag(m.minute) OVER (ORDER BY m.minute) AS gap
    FROM m CROSS JOIN x
    WHERE m.hr_mean >= 0.64 * x.used
), numbered AS (
    -- A gap of 3 minutes between minutes at intensity is 2 minutes below it.
    SELECT minute,
           sum(CASE WHEN gap IS NULL OR gap > interval '3 minutes' THEN 1 ELSE 0 END)
               OVER (ORDER BY minute) AS bout
    FROM hits
), bouts AS (
    SELECT min(minute) AS started_at, max(minute) + interval '1 minute' AS ended_at
    FROM numbered
    GROUP BY bout
    HAVING max(minute) - min(minute) >= interval '9 minutes'
)
SELECT (b.started_at AT TIME ZONE (SELECT local_timezone FROM app_config))::date AS day,
       b.started_at,
       b.ended_at,
       count(*)::int AS minutes,
       count(*) FILTER (WHERE m.hr_mean >= 0.64 * x.used)::int AS active_minutes,
       count(*) FILTER (WHERE m.hr_mean >= 0.77 * x.used)::int AS vigorous_minutes,
       avg(m.hr_mean)::float AS hr_mean,
       max(m.hr_mean)::float AS hr_peak,
       sum(CASE
           WHEN m.hr_mean >= 0.9 * x.used THEN 5
           WHEN m.hr_mean >= 0.8 * x.used THEN 4
           WHEN m.hr_mean >= 0.7 * x.used THEN 3
           WHEN m.hr_mean >= 0.6 * x.used THEN 2
           WHEN m.hr_mean >= 0.5 * x.used THEN 1
           ELSE 0
       END)::float AS trimp
FROM bouts b
CROSS JOIN x
JOIN m ON m.minute >= b.started_at AND m.minute < b.ended_at
GROUP BY b.started_at, b.ended_at
"""


def upgrade() -> None:
    op.execute(WORKOUTS)
    op.execute("CREATE UNIQUE INDEX ux_ble_workouts ON ble_workouts (started_at)")
    op.execute("CREATE INDEX ix_ble_workouts_day ON ble_workouts (day)")


def downgrade() -> None:
    op.execute("DROP MATERIALIZED VIEW ble_workouts")
