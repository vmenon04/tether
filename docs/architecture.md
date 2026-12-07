# Architecture

## Containers

| Container | Does |
| --- | --- |
| `db` | Postgres 16. All state, and the job queue: there is no Redis or broker. |
| `migrate` | Runs `alembic upgrade head` and `tether setup-db` (time zone, Grafana's read-only role) on every start, then exits. |
| `api` | FastAPI: `/status`, OAuth start and callback, the webhook receiver, `/healthz`, `/uptime`. Pages are server-rendered with Jinja and HTMX, with no JavaScript build step. |
| `worker` | APScheduler, from the same image as `api`. Refreshes the WHOOP token, processes webhook events, polls cycles and reconciles the last 7 days every 3 hours and imports band captures. With `WHOOP_SYNC=false` (after the membership ends) it schedules only the band jobs. |
| `grafana` | Provisioned dashboards (Health, All metrics, Data health), read through a role that can only `SELECT`. |

`api` and `grafana` listen on `127.0.0.1` only. Anything that reaches them from outside comes through your tunnel.

## Data flow

1. WHOOP posts a webhook. `api` verifies the HMAC signature against the raw body, inserts the event into `webhook_events` (deduplicated on `trace_id`) and returns 204. It does nothing else.
2. `worker` claims events with `FOR UPDATE SKIP LOCKED`, fetches the record from the WHOOP API and upserts it.
3. Cycles have no webhook, so the worker polls them. The same job re-fetches the trailing 7 days of every collection, which catches missed events, rescored records and deletions.
4. Band captures copied to the server are imported by the worker into nights, minutes, events and metric values.

## Decisions that matter

- **One process refreshes the token.** WHOOP's refresh tokens rotate, and of two simultaneous refreshes only one succeeds. The worker refreshes inside one transaction holding a Postgres advisory lock and saves the new pair in that transaction. A rejected refresh sets the token to "reauth required" and is never retried.
- **Raw first.** Every record is stored as `raw jsonb` plus typed columns, so the typed tables can always be rebuilt.
- **Idempotent writes.** Every write is an upsert keyed on WHOOP's ID. A newer `updated_at` wins, and replaying an event changes nothing.
- **Time.** Timestamps are UTC, and WHOOP's timezone offset is kept with each record. A day is a calendar date in `LOCAL_TIMEZONE`. The mapping from a day to WHOOP's outcome for it is defined once, in the `daily_outcomes` view.
- **Only scored data is compared.** `score_state` is stored, and only `SCORED` WHOOP rows are used.

## Tables

| Group | Tables |
| --- | --- |
| Plumbing | `oauth_token` (one row), `webhook_events`, `sync_runs`, `app_config` |
| WHOOP | `cycles`, `sleeps`, `recoveries` (keyed on the sleep), `workouts`; column names are WHOOP's field names from the OpenAPI spec |
| Band | `ble_nights` (each night's sleep period), `metric_values` (one row per day, metric and version; the metrics are declared in `registry.py`), `derived_metric_values` (Recovery, Strain and the other derived metrics, a materialized view refreshed after each import), `all_metric_values` (both together), `ble_minutes`, `ble_events`; views `ble_wear_periods`, `ble_wear_days` (see [band.md](band.md)) |
| Views | `daily_outcomes` |
