"""Generate Grafana dashboard JSON. Edit this file, not the JSON.

uv run python scripts/gen_dashboards.py
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tether.config import Settings
from tether.pipeline.metrics import METRICS_VERSION
from tether.pipeline.minutes import MINUTES_VERSION
from tether.pipeline.registry import ALL, METRICS

DS = {"type": "postgres", "uid": "tether-pg"}
OUT = Path(__file__).resolve().parent.parent / "grafana" / "dashboards"

Panel = dict[str, Any]


def target(sql: str, fmt: str = "table") -> dict[str, Any]:
    return {"datasource": DS, "rawSql": sql, "format": fmt, "rawQuery": True, "refId": "A"}


STALE_HOURS = Settings.model_fields["band_stale_hours"].default
HISTORY_DAYS = Settings.model_fields["band_history_days"].default


def stat(
    title: str,
    sql: str,
    *,
    unit: str = "none",
    steps: list[tuple[float | None, str]],
    decimals: int = 0,
) -> Panel:
    return {
        "type": "stat",
        "title": title,
        "datasource": DS,
        "targets": [target(sql)],
        "fieldConfig": {
            "defaults": {
                "unit": unit,
                "decimals": decimals,
                "noValue": "none",
                # Missing is not bad: without this, "none" takes the lowest step's color.
                "mappings": [
                    {
                        "type": "special",
                        "options": {
                            "match": "null",
                            "result": {"text": "none", "color": "#8e8e8e"},
                        },
                    }
                ],
                "thresholds": {
                    "mode": "absolute",
                    "steps": [{"value": value, "color": color} for value, color in steps],
                },
            },
            "overrides": [],
        },
        "options": {
            "colorMode": "value",
            "graphMode": "none",
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
        },
    }


def series(title: str, sql: str, *, bars: bool = False, unit: str = "none", **custom: Any) -> Panel:
    return {
        "type": "timeseries",
        "title": title,
        "datasource": DS,
        "targets": [target(sql, "time_series")],
        "fieldConfig": {
            "defaults": {
                "unit": unit,
                "custom": {
                    "drawStyle": "bars" if bars else "line",
                    "fillOpacity": 60 if bars else 0,
                    "showPoints": "never" if bars else "always",
                    "pointSize": 4,
                    "spanNulls": False,
                    **custom,
                },
            },
            "overrides": [],
        },
        "options": {"legend": {"displayMode": "list", "placement": "bottom"}},
    }


def table(title: str, sql: str) -> Panel:
    return {
        "type": "table",
        "title": title,
        "datasource": DS,
        "targets": [target(sql)],
        "fieldConfig": {"defaults": {}, "overrides": []},
        "options": {"cellHeight": "sm"},
    }


def about(panel: Panel, text: str) -> Panel:
    """The panel with `text` in its info tooltip: titles stay short, detail is a hover away."""
    return {**panel, "description": text}


def state_timeline(title: str, sql: str, colors: dict[str, str]) -> Panel:
    return {
        "type": "state-timeline",
        "title": title,
        "datasource": DS,
        "targets": [target(sql)],
        "fieldConfig": {
            "defaults": {
                "mappings": [
                    {
                        "type": "value",
                        "options": {
                            value: {"color": color, "index": index}
                            for index, (value, color) in enumerate(colors.items())
                        },
                    }
                ],
                "color": {"mode": "thresholds"},
                "thresholds": {"mode": "absolute", "steps": [{"value": None, "color": "text"}]},
            },
            "overrides": [],
        },
        "options": {"mergeValues": True, "showValue": "never", "rowHeight": 0.8},
    }


def annotation(name: str, sql: str, color: str, panels: list[Panel]) -> dict[str, Any]:
    """Markers drawn on these panels only (they need their ids, so call `layout` first)."""
    return {
        "name": name,
        "datasource": DS,
        "enable": True,
        "iconColor": color,
        "rawQuery": sql,
        "target": target(sql) | {"refId": "Anno"},
        "filter": {"exclude": False, "ids": [panel["id"] for panel in panels]},
    }


def layout(rows: list[tuple[int, list[Panel]]]) -> list[Panel]:
    """Each row is (height, panels). Panels share the 24-column width equally."""
    placed: list[Panel] = []
    y = 0
    for height, panels in rows:
        width = 24 // len(panels)
        for index, panel in enumerate(panels):
            placed.append(
                {
                    **panel,
                    "id": len(placed) + 1,
                    "gridPos": {"h": height, "w": width, "x": index * width, "y": y},
                }
            )
        y += height
    return placed


def dashboard(
    uid: str,
    title: str,
    panels: list[Panel],
    *,
    days: int,
    variables: list[dict[str, Any]] | None = None,
    annotations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "annotations": {"list": annotations or []},
        "templating": {"list": variables or []},
        "uid": uid,
        "title": title,
        "tags": ["tether"],
        "timezone": "browser",
        "schemaVersion": 39,
        "editable": False,
        "refresh": "5m",
        "time": {"from": f"now-{days}d", "to": "now"},
        "panels": panels,
    }


# Band metrics are shown for the current metrics version only: regenerate after a bump.
BAND = f"ble_nights WHERE metrics_version = '{METRICS_VERSION}'"
MINUTES = f"ble_minutes WHERE minutes_version = '{MINUTES_VERSION}'"
# Band events (ble_events): BATTERY_LEVEL carries a decoded `soc_percent`. Wear time
# comes from the ble_wear_days view (migration 0009) and is not re-derived here.
BATTERY_EVENT = 3
BATTERY = "(payload->>'soc_percent')::float"
LOCAL_DAY = "(minute AT TIME ZONE (SELECT local_timezone FROM app_config))::date::timestamp"
# Grafana draws a gap, not a line, where minutes are missing.
GAPS = {"insertNulls": 120_000}
WAKE = "(local_date + 1)::timestamp"


def values_of(key: str) -> str:
    """A registered metric's rows under the current version (see `registry`)."""
    assert key in METRICS, key
    return f"all_metric_values WHERE metric = '{key}' AND version = '{METRICS_VERSION}'"


def last_value(key: str) -> str:
    return f"SELECT value FROM {values_of(key)} ORDER BY day DESC LIMIT 1"


TODAY = "(now() AT TIME ZONE (SELECT local_timezone FROM app_config))::date"


def value_on(key: str, day: str) -> str:
    """The metric's value on one day, or none: never an older day's shown as current."""
    return f"SELECT max(value) FROM {values_of(key)} AND day = {day}"


def band(key: str) -> str:
    """A registered metric's value for each day, from the band alone."""
    return (
        f"SELECT day::timestamp AS time, 'Band' AS metric, value "
        f"FROM {values_of(key)} AND $__timeFilter(day::timestamp) ORDER BY 1"
    )


def night_table(keys: list[str]) -> str:
    """One row per night: its sleep period and the given metrics side by side."""
    columns = ", ".join(
        f"round((max(v.value) FILTER (WHERE v.metric = '{k}'))::numeric, "
        f"{METRICS[k].decimals}) AS {k}"
        for k in keys
    )
    return (
        f"SELECT n.wake_date, n.sleep_start, n.sleep_end, {columns}, n.decoder_version, "
        "n.computed_at FROM ble_nights n LEFT JOIN metric_values v "
        "ON v.day = n.wake_date AND v.version = n.metrics_version "
        f"WHERE n.metrics_version = '{METRICS_VERSION}' "
        "GROUP BY n.wake_date, n.sleep_start, n.sleep_end, n.decoder_version, n.computed_at "
        "ORDER BY n.wake_date DESC LIMIT 30"
    )


def last_days(panel: Panel, days: int = 2) -> Panel:
    """Show this panel over the last `days` days, whatever the dashboard's range."""
    return panel | {"timeFrom": f"{days}d"}


TEXT = [(None, "text")]


# The home page. Every dashboard shows the band alone; the comparison with WHOOP's archive
# is in docs/whoop-comparison.md.
HOME_PANELS = layout(
    [
        (
            4,
            [
                stat(
                    "HRV last night (ms)",
                    value_on("rmssd_sleep_ms", TODAY),
                    unit="ms",
                    steps=TEXT,
                ),
                about(
                    stat(
                        "Recovery this morning",
                        value_on("recovery", TODAY),
                        steps=[(None, "red"), (-1, "orange"), (0, "green")],
                        decimals=1,
                    ),
                    "z-score of last night's HRV against your 7-night baseline.",
                ),
                about(
                    stat(
                        "Strain yesterday",
                        value_on("strain", f"{TODAY} - 1"),
                        steps=TEXT,
                    ),
                    "TRIMP, over the last full day.",
                ),
                stat(
                    "Sleep last night (h)",
                    value_on("asleep_hours", TODAY),
                    unit="h",
                    steps=TEXT,
                    decimals=1,
                ),
                about(
                    stat(
                        "Steps today",
                        f"SELECT coalesce(sum(steps), 0) FROM {MINUTES} "
                        f"AND (minute AT TIME ZONE (SELECT local_timezone FROM app_config))::date = {TODAY}",
                        steps=TEXT,
                    ),
                    "Up to the last band sync.",
                ),
                stat(
                    "Days since sync",
                    f"SELECT current_date - max(wake_date) FROM {BAND}",
                    steps=[(None, "green"), (2, "orange"), (4, "red")],
                ),
            ],
        ),
        (
            4,
            [
                last_days(
                    about(
                        state_timeline(
                            "Band state, 48 h",
                            f"SELECT minute AS time, band_state AS state FROM {MINUTES} "
                            "AND $__timeFilter(minute) ORDER BY 1",
                            {
                                "SLEEP": "dark-blue",
                                "STILL": "light-blue",
                                "WAKE": "green",
                                "UP": "orange",
                            },
                        ),
                        "Asleep, still, awake or up, each minute.",
                    )
                )
            ],
        ),
        (
            8,
            [
                last_days(
                    about(
                        series(
                            "Heart rate, 48 h (bpm)",
                            'SELECT minute AS time, hr_mean AS "mean", hr_min AS "min", hr_max AS "max" '
                            f"FROM {MINUTES} AND $__timeFilter(minute) ORDER BY 1",
                            **GAPS,
                        ),
                        "Mean, lowest and highest each minute.",
                    )
                )
            ],
        ),
        (
            7,
            [
                last_days(
                    about(
                        series(
                            "Activity, 48 h",
                            "SELECT date_bin('15 minutes', minute, TIMESTAMPTZ '2000-01-01') AS time, "
                            "sum(seconds_walk) / 60.0 AS walking, sum(seconds_run) / 60.0 AS running "
                            f"FROM {MINUTES} AND $__timeFilter(minute) GROUP BY 1 ORDER BY 1",
                            bars=True,
                            stacking={"mode": "normal"},
                        ),
                        "Minutes walking and running, per 15 minutes.",
                    )
                ),
                last_days(
                    series(
                        "Skin temperature, 48 h (C)",
                        f"SELECT minute AS time, skin_temp_c AS skin FROM {MINUTES} "
                        "AND $__timeFilter(minute) ORDER BY 1",
                        **GAPS,
                    )
                ),
            ],
        ),
        (
            8,
            [
                about(
                    series(
                        "Recovery (z)",
                        band("recovery"),
                    ),
                    "z-score of each night's HRV against the 7 nights before.",
                ),
                series(
                    "Strain (TRIMP)",
                    band("strain"),
                ),
            ],
        ),
        (
            8,
            [
                about(
                    series(
                        "HRV (ms)",
                        band("rmssd_sleep_ms"),
                        unit="ms",
                    ),
                    "RMSSD while asleep.",
                ),
                about(
                    series(
                        "Resting heart rate (bpm)",
                        band("resting_hr_median"),
                    ),
                    "Median while asleep.",
                ),
            ],
        ),
        (
            8,
            [
                about(
                    series(
                        "Sleep (h)",
                        band("asleep_hours"),
                        unit="h",
                    ),
                    "Hours asleep.",
                ),
                about(
                    series(
                        "Respiratory rate (/min)",
                        band("respiratory_rate"),
                    ),
                    "Breaths per minute while asleep.",
                ),
            ],
        ),
        (
            8,
            [
                series(
                    "Steps",
                    f"SELECT {LOCAL_DAY} AS time, sum(steps) AS steps "
                    f"FROM {MINUTES} AND $__timeFilter(minute) GROUP BY 1 ORDER BY 1",
                    bars=True,
                ),
                about(
                    series(
                        "Active minutes",
                        f"SELECT {LOCAL_DAY} AS time, sum(seconds_walk) / 60.0 AS walking, "
                        "sum(seconds_run) / 60.0 AS running "
                        f"FROM {MINUTES} AND $__timeFilter(minute) GROUP BY 1 ORDER BY 1",
                        bars=True,
                        stacking={"mode": "normal"},
                    ),
                    "Walking or running, per day.",
                ),
            ],
        ),
        (
            8,
            [
                about(
                    series(
                        "Skin temperature (C)",
                        band("skin_temp_mean_c"),
                    ),
                    "Overnight mean.",
                ),
                about(
                    series(
                        "Blood oxygen (%)",
                        band("spo2_mean"),
                    ),
                    "The band field it comes from is disputed between sources.",
                ),
            ],
        ),
    ]
)
HOME = dashboard(
    "band-health",
    "Health",
    HOME_PANELS,
    days=30,
    annotations=[
        # On the 48-hour charts only: over 30 days they are just clutter.
        annotation(
            "Detected workouts",
            "SELECT started_at AS time, ended_at AS timeend, "
            "minutes || ' min, peak ' || round(hr_peak) || ' bpm' AS text FROM ble_workouts "
            "WHERE $__timeFilter(started_at)",
            "orange",
            [panel for panel in HOME_PANELS if "timeFrom" in panel],
        )
    ],
)

BAND_QUALITY_ROWS: list[tuple[int, list[Panel]]] = [
    (
        4,
        [
            stat(
                "Days since last band night",
                f"SELECT current_date - max(wake_date) FROM {BAND}",
                steps=[(None, "green"), (2, "orange"), (4, "red")],
            ),
            about(
                stat(
                    "Beats corrected",
                    last_value("rr_corrected_share"),
                    unit="percentunit",
                    steps=[(None, "green"), (0.05, "red")],
                ),
                "Last night. Over 5% means poor HRV quality.",
            ),
            stat(
                "Hours since last record",
                f"SELECT extract(epoch FROM now() - max(minute)) / 3600 FROM {MINUTES}",
                unit="h",
                # Orange when the stale-band alert fires; red within a week of the band
                # overwriting undrained history.
                steps=[
                    (None, "green"),
                    (STALE_HOURS, "orange"),
                    ((HISTORY_DAYS - 7) * 24, "red"),
                ],
            ),
            stat(
                "Battery now",
                f"SELECT {BATTERY} FROM ble_events WHERE event = {BATTERY_EVENT} "
                "ORDER BY occurred_at DESC LIMIT 1",
                unit="percent",
                steps=[(None, "red"), (20, "orange"), (40, "green")],
            ),
        ],
    ),
    (
        8,
        [
            series(
                "Hours recorded and worn",
                "SELECT local_date::timestamp AS time, minutes_recorded / 60.0 AS recorded, "
                "minutes_worn / 60.0 AS worn FROM ble_wear_days "
                "WHERE $__timeFilter(local_date::timestamp) ORDER BY 1",
                bars=True,
                unit="h",
            ),
            series(
                "Band battery",
                f"SELECT occurred_at AS time, {BATTERY} AS battery FROM ble_events "
                f"WHERE event = {BATTERY_EVENT} AND $__timeFilter(occurred_at) ORDER BY 1",
                unit="percent",
            ),
        ],
    ),
    (
        8,
        [
            series(
                "Share of day recorded",
                f"SELECT {LOCAL_DAY} AS time, sum(seconds_recorded) / 86400.0 AS recorded "
                f"FROM {MINUTES} AND $__timeFilter(minute) GROUP BY 1 ORDER BY 1",
                bars=True,
                unit="percentunit",
            ),
            about(
                series(
                    "Beats corrected per night",
                    "SELECT day::timestamp AS time, value AS corrected "
                    f"FROM {values_of('rr_corrected_share')} AND $__timeFilter(day::timestamp) "
                    "ORDER BY 1",
                    bars=True,
                    unit="percentunit",
                ),
                "Over 5% means poor HRV quality.",
            ),
        ],
    ),
    (
        8,
        [
            about(
                table(
                    "Gaps in band history",
                    'SELECT started_at AS "Started", ended_at AS "Ended", '
                    'round(extract(epoch FROM ended_at - started_at) / 60) AS "Minutes", '
                    'cause AS "Cause", missing_records AS "Records missing" FROM ble_gaps '
                    "WHERE $__timeFilter(started_at) ORDER BY started_at DESC",
                ),
                "Battery ran flat, records missing and unexplained mean lost data; the rest are expected.",
            )
        ],
    ),
    (
        8,
        [
            table(
                "Band nights",
                night_table(
                    [
                        "asleep_hours",
                        "rr_coverage",
                        "rr_corrected_share",
                        "rr_quality_ok",
                        "rmssd_sleep_ms",
                        "rmssd_fixed_ms",
                        "resting_hr_median",
                        "respiratory_rate",
                        "respiratory_windows",
                        "spo2_mean",
                        "skin_temp_mean_c",
                    ]
                ),
            )
        ],
    ),
]

DATA_HEALTH = dashboard(
    "band-data-health",
    "Data health",
    layout(BAND_QUALITY_ROWS),
    days=30,
)


def metric_panel(key: str) -> Panel:
    """One registered metric over time, from the band alone."""
    metric = METRICS[key]
    sql = (
        f'SELECT day::timestamp AS time, value AS "{metric.label}" '
        f"FROM {values_of(key)} AND $__timeFilter(day::timestamp) ORDER BY 1"
    )
    panel = series(f"{metric.label} ({metric.unit})", sql)
    return {**panel, "description": f"{metric.method}. Method: {metric.status}."}


# Every registered metric, headlines first, two to a row: the details live here so the
# home page can stay short. Generated from the registry; nothing to add by hand.
ORDERED = [m.key for m in ALL]
HR_MAX_ROW: tuple[int, list[Panel]] = (
    4,
    [
        about(
            stat("Max heart rate (bpm)", "SELECT used FROM hr_max", steps=TEXT),
            "The higher of the estimate and the highest clean minute.",
        ),
        stat("Estimate from age (bpm)", "SELECT estimate FROM hr_max", steps=TEXT),
        about(
            stat(
                "Highest clean minute (bpm)",
                "SELECT observed FROM hr_max",
                steps=TEXT,
            ),
            "Raises the maximum if higher than the estimate.",
        ),
    ],
)
ALL_METRICS = dashboard(
    "band-all-metrics",
    "All metrics",
    layout(
        [HR_MAX_ROW]
        + [(8, [metric_panel(k) for k in ORDERED[i : i + 2]]) for i in range(0, len(ORDERED), 2)]
    ),
    days=30,
)

# Each file is named after its dashboard's uid. Grafana remembers provisioned dashboards by
# file path and refuses a new uid under an old path: it logs an error and keeps serving the
# old dashboard. So a new uid always needs a new file name, which this guarantees.
# The home dashboard's file name is also in compose.yaml and in any other deployment
# (GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH).
DASHBOARDS = {f"{board['uid']}.json": board for board in (HOME, DATA_HEALTH, ALL_METRICS)}


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for name, body in DASHBOARDS.items():
        (OUT / name).write_text(json.dumps(body, indent=2) + "\n")
        print(f"wrote {OUT / name}")
