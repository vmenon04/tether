# Architecture

## Containers

| Container | Does |
| --- | --- |
| `db` | Postgres 16. All state. |
| `migrate` | Runs `alembic upgrade head` and `tether setup-db` (time zone, Grafana's read-only role, derived metrics) on every start, then exits. |
| `api` | FastAPI: the home page, `/health` (a redirect to Grafana), `/healthz`, `/uptime`. It reads the database only. Pages are server-rendered with Jinja and HTMX, with no JavaScript build step. |
| `worker` | APScheduler, from the same image as `api`. Imports band captures and sends the band-freshness reminder. |
| `grafana` | Provisioned dashboards (Health, All metrics, Data health), read through a role that can only `SELECT`. |

`api` and `grafana` listen on `127.0.0.1` only. Anything that reaches them from outside comes through your tunnel.

## Data flow

1. A Mac drains the band over Bluetooth into a capture directory (`scripts/band.py drain`, or the automatic drain), and `scripts/push_ble.sh` copies it to the server.
2. The worker imports new captures into nights, minutes, events and metric values, then refreshes the derived metrics.
3. The WHOOP archive is read-only. The code that filled it (OAuth, webhooks, reconciliation) was retired on 2026-12-08 and is at the git tag `whoop-api-final`.

## Decisions that matter

- **Raw first.** Every WHOOP record is stored as `raw jsonb` plus typed columns, so the typed tables can always be rebuilt. Band captures are kept as files.
- **Idempotent imports.** Re-importing a capture changes nothing: rows are keyed on day, metric and version, or on the band's own record keys.
- **Time.** Timestamps are UTC. A day is a calendar date in `LOCAL_TIMEZONE`. The mapping from a day to WHOOP's outcome for it is defined once, in the `daily_outcomes` view.
- **Only scored data is compared.** `score_state` is stored, and only `SCORED` WHOOP rows are used.

## Tables

| Group | Tables |
| --- | --- |
| Config | `app_config` |
| WHOOP archive | `cycles`, `sleeps`, `recoveries` (keyed on the sleep), `workouts`; column names are WHOOP's field names |
| Band | `ble_nights` (each night's sleep period), `metric_values` (one row per day, metric and version; the metrics are declared in `pipeline/registry.py`), `derived_metric_values` (Recovery, Strain and the other derived metrics, a materialized view refreshed after each import), `all_metric_values` (both together), `ble_minutes`, `ble_events`; views `ble_wear_periods`, `ble_wear_days` (see [band.md](band.md)) |
| Views | `daily_outcomes` |
