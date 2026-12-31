# Architecture

## Containers

| Container | Does |
| --- | --- |
| `db` | Postgres 16. All state. |
| `migrate` | Runs `alembic upgrade head` and `tether setup-db` (time zone, Grafana's read-only role, derived metrics) on every start, then exits. |
| `api` | FastAPI: the home page, `/api/today` (its main numbers as JSON), `/trends`, `/api/health-export` (finished nights for Apple Health, [apple-health.md](apple-health.md)), `/health` (a redirect to Grafana), `/healthz`, `/uptime`. It reads the database only. Pages are server-rendered with Jinja and HTMX, with no JavaScript build step. |
| `worker` | APScheduler, from the same image as `api`. Imports band captures and sends the band-freshness reminder. |
| `grafana` | Provisioned dashboards (Health, All metrics, Data health), read through a role that can only `SELECT`. |

`api` and `grafana` listen on `127.0.0.1` only. Anything that reaches them from outside comes through your tunnel.

## Code

One Python package, `src/tether`, split by what each part may touch:

| Part | Holds | May import |
| --- | --- | --- |
| `protocol/` | The band's frames, packets, Bluetooth IDs and record decoders, and the vendored decoder. Turns bytes into facts; reads no file and sends nothing. | Nothing from `tether` |
| `capture/` | The capture file format, folder names, and the offline analysis: `report`, `authorization`, diagnostics. | `protocol` |
| `band/` | Everything that talks to the band from a Mac or Linux machine: the command allowlist and builders, connection, session, stages, drain, autodrain, firmware staging, and the `scripts/band.py` command line. | `protocol`, `capture` |
| `pipeline/` | Captures to stored data: nightly metrics, minutes, events, the metric registry and the import job. | `protocol`, `capture`, `models`, `db` |
| `firmware.py` | Offline inspection of firmware image files. | Nothing from `tether` |
| `api/`, `worker/`, `setup_db.py` | The server. | `pipeline` and the shared modules (`config`, `db`, `models`, `log`, `health`, `notify`); never `band` |
| `mac/` | Runs the server on a Mac without Docker: launchd agents for Postgres, `api`, `worker` and Grafana, and the `tether-mac` command. `scripts/install_mac.sh` installs it ([design](design/mac.md)). | Nothing: it starts the other programs |
| `macapp/` (Swift, outside `src/`) | The menu-bar app: shows `/api/today` and the server's pages, computes nothing, and starts `scripts/auto_drain.py`, its only way to reach the band. | Nothing: it reads `install.json`, the drain's files and the server |
| `cli.py` | The `tether` command. | Anything; from `band` only the offline staging plan |

`tests/test_architecture.py` enforces this table, and also that only `band/commands.py` builds a frame, only `band/connection.py` imports bleak, only `band/firmware_live.py` can build the firmware install, and that `protocol`, `capture` and `band` need nothing installed but Python (and bleak). bleak lives in the optional `ble` dependency group, so the server image does not carry it.

## Data flow

1. A Mac or Linux machine drains the band over Bluetooth into a capture directory (`scripts/band.py drain`, or the automatic drain), and `scripts/push_ble.sh` copies it to the server.
2. The worker imports new captures into nights, minutes, events and metric values, then refreshes the derived metrics.
3. The WHOOP archive is read-only. The code that filled it (OAuth, webhooks, reconciliation) was retired on 2026-12-08 and is at the git tag `whoop-api-final`.

## The WHOOP archive

Recovery, sleep, cycles and workouts from the WHOOP API, collected while the owner was a member and kept read-only, with the full raw payloads. The band's metrics are compared with them ([whoop-comparison.md](whoop-comparison.md)).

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
| Band | `ble_nights` (each night's sleep period), `metric_values` (one row per day, metric and version; the metrics are declared in `pipeline/registry.py`), `derived_metric_values` (Recovery, Strain and the other derived metrics, a materialized view refreshed after each import), `all_metric_values` (both together), `ble_minutes`, `ble_events`, `ble_gaps` (gaps in band history and their cause), `ble_imported_captures` (which capture files the worker has imported); views `ble_wear_periods`, `ble_wear_days`, `ble_workouts` (detected workouts, materialized), `hr_max` (see [band.md](band.md)) |
| Views | `daily_outcomes` |

## Documents

| Document | For |
| --- | --- |
| [README](../README.md) | What Tether is, and how to install it |
| [mac.md](mac.md) | Installing and using it on a Mac |
| [docker.md](docker.md) | Installing it with Docker, on Linux or a home server |
| [deployment.md](deployment.md) | Putting it online behind a login |
| [operations.md](operations.md) | Logs, updates, backups and restore, notifications, uptime |
| [CONTRIBUTING](../CONTRIBUTING.md) | Development, CI and releases |
| [band.md](band.md) | Reading the band over Bluetooth: drains, captures, the clock, automatic drains |
| [privacy.md](privacy.md) | What happens to a user's data |
| [firmware.md](firmware.md) | Inspecting firmware images, and the owner-gated staging and install procedure |
| [history-authorization.md](history-authorization.md) | The record of when the band withheld history, December 2026 |
| [whoop-comparison.md](whoop-comparison.md) | The band's metrics compared with WHOOP's |
| [index.md](index.md) | The methods, with citations |
