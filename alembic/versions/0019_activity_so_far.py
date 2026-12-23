"""Activity counts the day so far: derived_metric_values (active, moderate and vigorous
minutes).

Revision ID: 0019
Revises: 0018

Active, moderate and vigorous minutes ran from one wake-up to the next, so a day had no
value until the following morning and the Today page's Activity ring could not show
today. The latest day now counts up to the newest record (at most 24 hours after its
wake-up), and becomes the full day once the next night is recorded; complete days are
unchanged. A day whose next night is missing also gets its first 24 hours, where it had
no value before. Every other metric is as in 0014. The materialized view is refreshed
after each import (`pipeline.store.refresh_derived`), so the day so far follows the
drains.
"""

from __future__ import annotations

from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | None = None
depends_on: str | None = None

MATERIALIZED = """
CREATE MATERIALIZED VIEW derived_metric_values AS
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
UNION ALL
SELECT n.wake_date, 'active_minutes', n.metrics_version,
       sum(CASE
           WHEN m.hr_mean >= 0.77 * x.used THEN 2
           WHEN m.hr_mean >= 0.64 * x.used THEN 1
           ELSE 0
       END)::float
FROM ble_nights n
LEFT JOIN ble_nights nx
  ON nx.metrics_version = n.metrics_version AND nx.wake_date = n.wake_date + 1
CROSS JOIN hr_max x
JOIN ble_minutes m
  ON m.minutes_version = (SELECT max(minutes_version) FROM ble_minutes)
 AND m.minute >= n.sleep_end
 AND m.minute < coalesce(nx.sleep_end, n.sleep_end + interval '24 hours')
WHERE x.used IS NOT NULL
GROUP BY n.wake_date, n.metrics_version
UNION ALL
SELECT n.wake_date, 'steps', n.metrics_version, sum(m.steps)::float
FROM ble_nights n
JOIN ble_nights nx
  ON nx.metrics_version = n.metrics_version AND nx.wake_date = n.wake_date + 1
JOIN ble_minutes m
  ON m.minutes_version = (SELECT max(minutes_version) FROM ble_minutes)
 AND m.minute >= n.sleep_end AND m.minute < nx.sleep_end
GROUP BY n.wake_date, n.metrics_version
UNION ALL
SELECT n.wake_date, 'moderate_minutes', n.metrics_version,
       count(*) FILTER (WHERE m.hr_mean >= 0.64 * x.used AND m.hr_mean < 0.77 * x.used)::float
FROM ble_nights n
LEFT JOIN ble_nights nx
  ON nx.metrics_version = n.metrics_version AND nx.wake_date = n.wake_date + 1
CROSS JOIN hr_max x
JOIN ble_minutes m
  ON m.minutes_version = (SELECT max(minutes_version) FROM ble_minutes)
 AND m.minute >= n.sleep_end
 AND m.minute < coalesce(nx.sleep_end, n.sleep_end + interval '24 hours')
WHERE x.used IS NOT NULL
GROUP BY n.wake_date, n.metrics_version
UNION ALL
SELECT n.wake_date, 'vigorous_minutes', n.metrics_version,
       count(*) FILTER (WHERE m.hr_mean >= 0.77 * x.used)::float
FROM ble_nights n
LEFT JOIN ble_nights nx
  ON nx.metrics_version = n.metrics_version AND nx.wake_date = n.wake_date + 1
CROSS JOIN hr_max x
JOIN ble_minutes m
  ON m.minutes_version = (SELECT max(minutes_version) FROM ble_minutes)
 AND m.minute >= n.sleep_end
 AND m.minute < coalesce(nx.sleep_end, n.sleep_end + interval '24 hours')
WHERE x.used IS NOT NULL
GROUP BY n.wake_date, n.metrics_version
UNION ALL
SELECT n.wake_date, 'sleep_efficiency', n.metrics_version,
       100 * max(a.value) * 3600 / nullif(sum(m.seconds_recorded), 0)
FROM ble_nights n
JOIN metric_values a
  ON a.day = n.wake_date AND a.version = n.metrics_version AND a.metric = 'asleep_hours'
JOIN ble_minutes m
  ON m.minutes_version = (SELECT max(minutes_version) FROM ble_minutes)
 AND m.minute >= date_trunc('minute', n.sleep_start) AND m.minute <= n.sleep_end
GROUP BY n.wake_date, n.metrics_version
UNION ALL
SELECT n.wake_date, 'midpoint_sd_minutes', n.metrics_version, r.sd
FROM ble_nights n
JOIN LATERAL (
    SELECT stddev_samp(mod(
               (extract(hour FROM mid) * 60 + extract(minute FROM mid))::int + 720, 1440
           )) AS sd,
           count(*) AS nights
    FROM (
        SELECT (p.sleep_start + (p.sleep_end - p.sleep_start) / 2)
               AT TIME ZONE (SELECT local_timezone FROM app_config) AS mid
        FROM ble_nights p
        WHERE p.metrics_version = n.metrics_version
          AND p.wake_date BETWEEN n.wake_date - 6 AND n.wake_date
    ) mids
) r ON r.nights >= 5
"""

PREVIOUS = """
CREATE MATERIALIZED VIEW derived_metric_values AS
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
UNION ALL
SELECT n.wake_date, 'active_minutes', n.metrics_version,
       sum(CASE
           WHEN m.hr_mean >= 0.77 * x.used THEN 2
           WHEN m.hr_mean >= 0.64 * x.used THEN 1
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
GROUP BY n.wake_date, n.metrics_version
UNION ALL
SELECT n.wake_date, 'steps', n.metrics_version, sum(m.steps)::float
FROM ble_nights n
JOIN ble_nights nx
  ON nx.metrics_version = n.metrics_version AND nx.wake_date = n.wake_date + 1
JOIN ble_minutes m
  ON m.minutes_version = (SELECT max(minutes_version) FROM ble_minutes)
 AND m.minute >= n.sleep_end AND m.minute < nx.sleep_end
GROUP BY n.wake_date, n.metrics_version
UNION ALL
SELECT n.wake_date, 'moderate_minutes', n.metrics_version,
       count(*) FILTER (WHERE m.hr_mean >= 0.64 * x.used AND m.hr_mean < 0.77 * x.used)::float
FROM ble_nights n
JOIN ble_nights nx
  ON nx.metrics_version = n.metrics_version AND nx.wake_date = n.wake_date + 1
CROSS JOIN hr_max x
JOIN ble_minutes m
  ON m.minutes_version = (SELECT max(minutes_version) FROM ble_minutes)
 AND m.minute >= n.sleep_end AND m.minute < nx.sleep_end
WHERE x.used IS NOT NULL
GROUP BY n.wake_date, n.metrics_version
UNION ALL
SELECT n.wake_date, 'vigorous_minutes', n.metrics_version,
       count(*) FILTER (WHERE m.hr_mean >= 0.77 * x.used)::float
FROM ble_nights n
JOIN ble_nights nx
  ON nx.metrics_version = n.metrics_version AND nx.wake_date = n.wake_date + 1
CROSS JOIN hr_max x
JOIN ble_minutes m
  ON m.minutes_version = (SELECT max(minutes_version) FROM ble_minutes)
 AND m.minute >= n.sleep_end AND m.minute < nx.sleep_end
WHERE x.used IS NOT NULL
GROUP BY n.wake_date, n.metrics_version
UNION ALL
SELECT n.wake_date, 'sleep_efficiency', n.metrics_version,
       100 * max(a.value) * 3600 / nullif(sum(m.seconds_recorded), 0)
FROM ble_nights n
JOIN metric_values a
  ON a.day = n.wake_date AND a.version = n.metrics_version AND a.metric = 'asleep_hours'
JOIN ble_minutes m
  ON m.minutes_version = (SELECT max(minutes_version) FROM ble_minutes)
 AND m.minute >= date_trunc('minute', n.sleep_start) AND m.minute <= n.sleep_end
GROUP BY n.wake_date, n.metrics_version
UNION ALL
SELECT n.wake_date, 'midpoint_sd_minutes', n.metrics_version, r.sd
FROM ble_nights n
JOIN LATERAL (
    SELECT stddev_samp(mod(
               (extract(hour FROM mid) * 60 + extract(minute FROM mid))::int + 720, 1440
           )) AS sd,
           count(*) AS nights
    FROM (
        SELECT (p.sleep_start + (p.sleep_end - p.sleep_start) / 2)
               AT TIME ZONE (SELECT local_timezone FROM app_config) AS mid
        FROM ble_nights p
        WHERE p.metrics_version = n.metrics_version
          AND p.wake_date BETWEEN n.wake_date - 6 AND n.wake_date
    ) mids
) r ON r.nights >= 5
"""

ALL = """
CREATE VIEW all_metric_values AS
SELECT day, metric, version, value FROM metric_values
UNION ALL
SELECT day, metric, version, value FROM derived_metric_values
"""


def _replace(definition: str) -> None:
    op.execute("DROP VIEW all_metric_values")
    op.execute("DROP MATERIALIZED VIEW derived_metric_values")
    op.execute(definition)
    op.execute(
        "CREATE UNIQUE INDEX ux_derived_metric_values "
        "ON derived_metric_values (day, metric, version)"
    )
    op.execute(ALL)


def upgrade() -> None:
    _replace(MATERIALIZED)


def downgrade() -> None:
    _replace(PREVIOUS)
