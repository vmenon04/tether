"""Maximum heart rate, Recovery and Strain, defined here and only here.

Revision ID: 0011
Revises: 0010

- `app_config.hr_max_estimate`: HR_MAX_ESTIMATE, copied in by setup-db.
- `hr_max`: the maximum heart rate in use: the higher of the estimate and the highest
  full-minute mean the band has recorded in a minute with at least 55 seconds of heart
  rate, so single-second spikes never raise it.
- `derived_metric_values`: metrics computed from stored values, per metrics version:
  - recovery: last night's ln RMSSD as a z-score against the previous 7 nights (at
    least 5 of them), the rolling-baseline approach of HRV-guided monitoring
    (Plews et al. 2013). 0 is usual; negative is below the baseline.
  - strain: Edwards's TRIMP (Edwards 1993) from one wake-up to the next: each minute
    scores 1 to 5 for 50-60, 60-70, 70-80, 80-90 and 90-100% of `hr_max`. Only days
    the band recorded for at least 95% of.
  A day is keyed by its wake date: recovery by the night that ended it, strain by the
  day that started with it.
- `all_metric_values`: `metric_values` and `derived_metric_values` together, what the
  dashboards read.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | None = None
depends_on: str | None = None

HR_MAX = """
CREATE VIEW hr_max AS
SELECT a.hr_max_estimate AS estimate,
       o.observed,
       o.observed_at,
       greatest(a.hr_max_estimate, o.observed) AS used
FROM app_config a
LEFT JOIN LATERAL (
    SELECT ceil(hr_mean)::int AS observed, minute AS observed_at
    FROM ble_minutes
    WHERE seconds_with_hr >= 55 AND hr_mean IS NOT NULL
    ORDER BY hr_mean DESC, minute
    LIMIT 1
) o ON true
"""

DERIVED = """
CREATE VIEW derived_metric_values AS
WITH hrv AS (
    SELECT day, version, ln(value) AS v
    FROM metric_values
    WHERE metric = 'rmssd_sleep_ms' AND value > 0
)
SELECT h.day, 'recovery'::text AS metric, h.version, (h.v - b.mean) / b.sd AS value
FROM hrv h
JOIN LATERAL (
    SELECT avg(p.v) AS mean, stddev_samp(p.v) AS sd, count(*) AS nights
    FROM hrv p
    WHERE p.version = h.version AND p.day BETWEEN h.day - 7 AND h.day - 1
) b ON b.nights >= 5 AND b.sd > 0
UNION ALL
SELECT n.wake_date, 'strain', n.metrics_version,
       sum(CASE
           WHEN m.hr_mean >= 0.9 * x.used THEN 5
           WHEN m.hr_mean >= 0.8 * x.used THEN 4
           WHEN m.hr_mean >= 0.7 * x.used THEN 3
           WHEN m.hr_mean >= 0.6 * x.used THEN 2
           WHEN m.hr_mean >= 0.5 * x.used THEN 1
           ELSE 0
       END)::float
FROM ble_nights n
JOIN ble_nights nx
  ON nx.metrics_version = n.metrics_version AND nx.wake_date = n.wake_date + 1
CROSS JOIN hr_max x
JOIN ble_minutes m
  ON m.minutes_version = (SELECT max(minutes_version) FROM ble_minutes)
 AND m.minute >= n.sleep_end AND m.minute < nx.sleep_end
WHERE x.used IS NOT NULL
GROUP BY n.wake_date, n.metrics_version, n.sleep_end, nx.sleep_end
HAVING sum(m.seconds_recorded) >= 0.95 * extract(epoch FROM nx.sleep_end - n.sleep_end)
"""

ALL = """
CREATE VIEW all_metric_values AS
SELECT day, metric, version, value FROM metric_values
UNION ALL
SELECT day, metric, version, value FROM derived_metric_values
"""


def upgrade() -> None:
    op.add_column("app_config", sa.Column("hr_max_estimate", sa.SmallInteger(), nullable=True))
    op.execute(HR_MAX)
    op.execute(DERIVED)
    op.execute(ALL)


def downgrade() -> None:
    op.execute("DROP VIEW all_metric_values")
    op.execute("DROP VIEW derived_metric_values")
    op.execute("DROP VIEW hr_max")
    op.drop_column("app_config", "hr_max_estimate")
