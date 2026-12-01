"""Active minutes and steps per day, from one wake-up to the next.

Revision ID: 0013
Revises: 0012

Adds `active_minutes` to `derived_metric_values`: from one wake-up to the next, each
minute at 64-76% of the maximum heart rate (the `hr_max` view) counts once, and each
at 77% or more twice. Those are ACSM's moderate and vigorous bands (Garber et al.
2011), and WHO counts a vigorous minute as two moderate ones against its 150 to 300
minutes a week (Bull et al. 2020). Unlike strain, a day counts whatever the band
recorded: a gap can only leave minutes out, never add them.

Also adds `sleep_efficiency` (time asleep over the minutes recorded in the sleep
period, in %), `midpoint_sd_minutes` (the standard deviation of the sleep midpoint,
in minutes after noon local time so midnight does not wrap, over the last 7 nights
with at least 5), `moderate_minutes` and `vigorous_minutes`, the two bands counted separately
(each minute once), and `steps`: the band's step counter's increases over the same day (see
`ble.minutes`). On 17 days it matched WHOOP's own daily step counts within 2%.

The view is restated in full; recovery and strain are unchanged from 0011.
"""

from __future__ import annotations

from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | None = None
depends_on: str | None = None

PREVIOUS = """
CREATE OR REPLACE VIEW derived_metric_values AS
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

DERIVED = (
    PREVIOUS.rstrip()
    + """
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
)


def upgrade() -> None:
    op.execute(DERIVED)


def downgrade() -> None:
    op.execute(PREVIOUS)
