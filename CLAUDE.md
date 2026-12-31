# Tether

Single-user, self-hosted: a WHOOP 5.0 band's own metrics, read over Bluetooth, plus a read-only archive of the owner's WHOOP API data. Experiments were retired on 2026-12-02 (git tag `experiments-final`); the WHOOP API integration (OAuth, webhooks, sync) on 2026-12-08 (git tag `whoop-api-final`). Docker Compose, locally or behind a tunnel. How it works: `docs/architecture.md`; user docs: `README.md`, `docs/mac.md`, `docs/docker.md`, `docs/deployment.md`, `docs/operations.md`, `CONTRIBUTING.md`, `docs/band.md`, `docs/firmware.md`, `docs/history-authorization.md`, `docs/whoop-comparison.md`, `docs/apple-health.md`, `docs/privacy.md` (keep it true: anything new that is stored, sent or contacted goes there). `docs/index.md` is the public overview of the methods, with citations, published with the other docs at docs.vasumenon.com/tether; keep every claim in it matched to the code and its source.

## Commands

```sh
uv sync                                   # install
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest                             # needs Docker running (testcontainers starts Postgres 16)
uv run pytest tests/test_band_freshness.py -k alert
uv run alembic revision -m "..."          # then write the migration by hand
docker compose up -d --build              # db, migrate, api, worker, grafana
uv run --group ble python scripts/band.py --help   # talk to the band (see the whoop-ble skill)
uv run tether ble-nights captures/*   # nightly metrics from Bluetooth captures; needs no database
./scripts/push_ble.sh                     # copy captures to the server; the worker imports them
uv run python scripts/auto_drain.py [--status]   # the automatic drain, as its launchd agent or systemd timer runs it (docs/band.md)
uv run python scripts/gen_dashboards.py   # regenerate grafana/dashboards/*.json
uv run python scripts/compare_with_whoop.py captures whoop.csv --update-docs docs/index.md --comparison-page docs/whoop-comparison.md  # after any metric change; --print-query for the export
```

Run ruff, mypy and pytest before every commit. Small commits, one concern each, conventional messages. No AI attribution anywhere. Do not push unless asked.

Changes reach `main` only through pull requests that pass CI (the ruleset requires the `check`, `secrets` and `images` jobs); PRs are squash-merged, so the PR title is the commit and must be conventional. Releases are never tagged by hand: release-please (`.github/workflows/release.yml`) keeps a release PR open, and merging it tags the version and publishes the images. Renovate then opens the deploy PR in homelab. Issues get one type label (bug, feature, docs, chore) and one area label (band, metrics, pipeline, today-page, integrations, mac-app); `parked` and `blocked` are statuses.

## Architecture rules

1. Two processes from one image: `api` (FastAPI), which reads the database only, and `worker` (APScheduler), which imports band captures and sends data-health alerts.
2. The WHOOP archive (`cycles`, `sleeps`, `recoveries`, `workouts`) is read-only: nothing in the app writes to it. Each record is `raw jsonb` plus typed columns; `score_state` is stored and only `SCORED` rows may reach analysis.
3. Timestamps are UTC (`timestamptz`) with WHOOP's `timezone_offset` kept. A day is a local calendar date (`LOCAL_TIMEZONE`, copied into `app_config` by `setup-db`). The day-to-outcome mapping lives only in the `daily_outcomes` view (migration 0003, replaced by 0006, which adds the 14:00 local wake cutoff, and by 0012, which drops its tags column); Grafana and the WHOOP comparison read the view and nothing re-derives it. To change the view, add a migration with the full `CREATE OR REPLACE VIEW`.
4. Config comes from env vars through `Settings`. The database URL is built from `POSTGRES_*` parts with `URL.create` (never by string interpolation), in `Settings.db_url` and Alembic alike. Never commit secrets. Never log tokens or an Authorization header.
5. Cloudflare Access protects every path. No login system in the app. Nothing public may read the database.
6. Code is split into `protocol`, `capture`, `band` and `pipeline` (`docs/architecture.md`). `mac` runs the same server under launchd without Docker (`docs/design/mac.md`); it uses the standard library only and imports no other part. Which part may import which is enforced by `tests/test_architecture.py`: the server never imports `band`, and only `band/` can reach the device.

## Conventions

- Column names on WHOOP archive tables are WHOOP's field names, score fields flattened; `sleep_needed.*` gets a `sleep_needed_` prefix. `start` and `end` need quoting in raw SQL. Rows with `deleted_at` set were deleted by WHOOP and are ignored.
- Migrations are hand-written; `tests/test_migrations.py` fails if they drift from the models.
- Functions take `Settings`, a session factory and an `httpx.AsyncClient` as arguments. No module-level engine or client.
- Tests use real Postgres and mock every outbound HTTP call with respx (`http_mock` fails on any unmocked request). WHOOP archive rows are written in tests by `tests/archive.py` from the builders in `tests/payloads.py`.
- Jobs are declared in `worker/main.py:build_scheduler`, in code, with no job store.
- Before touching anything under `src/tether/band`, `src/tether/protocol` or `scripts/band.py` read the `whoop-ble` skill. Only commands in `band/commands.py:ALLOWED` may be sent to the band, built by `build_allowed()`; adding one is the owner's decision. Captures go to `captures/` (git-ignored) and are never committed. Every computed metric is declared once in `pipeline/registry.py` (label, unit, method, validation status, headline or detail, WHOOP counterpart) and stored as rows of `metric_values` (day, metric, version); a new metric is a registry entry, not a column. Derived metrics (Recovery, Strain, activity, steps, sleep efficiency and regularity) are defined only in the materialized view `derived_metric_values` (latest definition: migration 0020); Detected workouts are defined only in the materialized view `ble_workouts` (migration 0015). After anything that changes nights, minutes or app_config, call `pipeline.store.refresh_derived`, which refreshes both. Read metrics through `all_metric_values`. Keep headline metrics to four or fewer (`tests/test_registry.py`). The methods page's metrics table and the All metrics dashboard are generated from the registry: after changing a metric, rerun `scripts/compare_with_whoop.py ... --update-docs docs/index.md` and `scripts/gen_dashboards.py`. Gaps in band history, with their cause, go to `ble_gaps`, found on import by `pipeline/gaps.py` from the record index and events, which `ble_minutes` lacks. Band events go to `ble_events`; wear time is defined only in the `ble_wear_periods` and `ble_wear_days` views (migration 0009), and nothing re-derives it. bleak lives in the optional `ble` dependency group (`uv run --group ble ...`), so the server image does not carry it.

## Dashboards

- Grafana dashboards are generated by `scripts/gen_dashboards.py`; edit the script, not the JSON. Grafana connects as `grafana_ro`, which `setup_db.py` grants `SELECT` on analysis tables only. A new table Grafana should read must be added to `GRAFANA_READABLE`.
