# vhoop

Single-user, self-hosted WHOOP archive plus the band's own metrics. Experiments were retired on 2026-12-02; their code is at the git tag `experiments-final`. Docker Compose, locally or behind a tunnel. How it works: `docs/architecture.md`; user docs: `README.md`, `docs/band.md`, `docs/whoop-comparison.md`. `docs/index.md` is the public overview of the methods, with citations, published with the other docs at docs.vasumenon.com/vhoop; keep every claim in it matched to the code and its source.

## Commands

```sh
uv sync                                   # install
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest                             # needs Docker running (testcontainers starts Postgres 16)
uv run pytest tests/test_events.py -k backoff
./scripts/gen_models.sh                   # regenerate src/vhoop/whoop/generated.py from the spec
uv run alembic revision -m "..."          # then write the migration by hand
docker compose up -d --build              # db, migrate, api, worker, grafana
docker compose exec worker vhoop backfill [--since YYYY-MM-DD]
docker compose exec worker vhoop sync [--days N]
uv run --group ble python scripts/ble_spike.py --help   # talk to the band (see the whoop-ble skill)
uv run vhoop ble-nights captures/*   # nightly metrics from Bluetooth captures; needs no database
./scripts/push_ble.sh                     # copy captures to the server; the worker imports them
uv run python scripts/auto_drain.py [--status]   # the automatic drain, as its launchd agent runs it (docs/band.md)
uv run python scripts/gen_dashboards.py   # regenerate grafana/dashboards/*.json
uv run python scripts/compare_with_whoop.py captures whoop.csv --update-docs docs/index.md --comparison-page docs/whoop-comparison.md  # after any metric change; --print-query for the export
```

Run ruff, mypy and pytest before every commit. Small commits, one concern each, conventional messages. No AI attribution anywhere. Do not push unless asked.

Changes reach `main` only through pull requests that pass CI (the ruleset requires the `check`, `secrets` and `images` jobs); PRs are squash-merged, so the PR title is the commit and must be conventional. Releases are never tagged by hand: release-please (`.github/workflows/release.yml`) keeps a release PR open, and merging it tags the version and publishes the images. Renovate then opens the deploy PR in homelab. Issues get one type label (bug, feature, docs, chore) and one area label (band, metrics, pipeline, today-page, integrations, mac-app); `parked` and `blocked` are statuses.

## Architecture rules

1. Two processes from one image: `api` (FastAPI) and `worker` (APScheduler). Only the worker calls the WHOOP API or refreshes tokens. One exception: `api` does the one-time authorization-code exchange in `/oauth/callback`.
2. Refresh tokens rotate. Every read-then-write of `oauth_token` happens in one transaction holding `TOKEN_LOCK_KEY` (`pg_advisory_xact_lock`), and the new pair is written in that transaction. A rejected refresh sets `status = 'reauth_required'`, alerts once and is never retried with the same token.
3. The webhook handler reads raw bytes, verifies `X-WHOOP-Signature` (base64 HMAC-SHA256 of timestamp + raw body, client secret as key, constant-time), rejects timestamps more than 5 minutes off, inserts into `webhook_events` (`ON CONFLICT (trace_id) DO NOTHING`) and returns 204. Nothing else.
4. The worker claims events with `FOR UPDATE SKIP LOCKED`, fetches, upserts. Backoff, max attempts, error on the row. `.deleted` events soft-delete.
5. A v2 recovery webhook carries the sleep UUID. Recoveries are keyed on `sleep_id`. There is no recovery-by-sleep endpoint: fetch the sleep, then `GET /v2/cycle/{cycle_id}/recovery`.
6. Cycles have no webhook. The reconcile job polls them and re-fetches the trailing 7 days of every collection. It is the safety net; never remove it.
7. Every record is stored as `raw jsonb` plus typed columns. Every write is an idempotent upsert keyed on the WHOOP ID. `score_state` is stored; only `SCORED` rows may reach analysis.
8. All WHOOP data calls go through `WhoopClient`, which handles `X-RateLimit-*` and 429.
9. Timestamps are UTC (`timestamptz`) with WHOOP's `timezone_offset` kept. A day is a local calendar date (`LOCAL_TIMEZONE`, copied into `app_config` by `setup-db`). The day-to-outcome mapping lives only in the `daily_outcomes` view (migration 0003, replaced by 0006, which adds the 14:00 local wake cutoff, and by 0012, which drops its tags column); Grafana and the WHOOP comparison read the view and nothing re-derives it. To change the view, add a migration with the full `CREATE OR REPLACE VIEW`.
10. Config comes from env vars through `Settings`. The database URL is built from `POSTGRES_*` parts with `URL.create` (never by string interpolation), in `Settings.db_url` and Alembic alike. Never commit secrets. Never log tokens, the client secret or an Authorization header.
11. Cloudflare Access protects every path except `/webhooks/whoop` and the static `/privacy` page (WHOOP's app registration needs a public privacy URL). No login system in the app. Nothing public may read the database.

## Conventions

- Column names on WHOOP tables are WHOOP's field names, score fields flattened; `sleep_needed.*` gets a `sleep_needed_` prefix. `start` and `end` need quoting in raw SQL.
- WHOOP field names come from `whoop/generated.py` (generated from `.claude/skills/whoop-api/reference/openapi.json`). Never edit it or hand-type field names.
- Upsert rule (`ingest/upsert.py`): newer `updated_at` overwrites; equal `updated_at` overwrites only if the payload differs or the row was soft-deleted; older is ignored. An exact replay changes nothing.
- Deletes are soft (`deleted_at`). Deleting a sleep also deletes its recovery. A later fetch that returns the record revives it.
- Reconciliation soft-deletes sleeps, recoveries and workouts inside the window that WHOOP no longer returns, skipping the first day of the window, the last hour, and any collection that came back empty.
- Migrations are hand-written; `tests/test_migrations.py` fails if they drift from the models.
- Functions take `Settings`, a session factory and an `httpx.AsyncClient` as arguments. No module-level engine or client.
- Tests use real Postgres and mock every outbound HTTP call with respx (`whoop_mock` fails on any unmocked request). Payload builders are in `tests/payloads.py`.
- Jobs are declared in `worker/main.py:build_scheduler`, in code, with no job store.
- Before touching WHOOP code read the `whoop-api` skill. Where a skill is stricter than the docs, the skill wins.
- Before touching anything under `src/vhoop/ble` or `scripts/ble_spike.py` read the `whoop-ble` skill. Only commands in `ble/commands.py:ALLOWED` may be sent to the band, built by `build_allowed()`; adding one is the owner's decision. Captures go to `captures/` (git-ignored) and are never committed. Every computed metric is declared once in `registry.py` (label, unit, method, validation status, headline or detail, WHOOP counterpart) and stored as rows of `metric_values` (day, metric, version); a new metric is a registry entry, not a column. Derived metrics (Recovery, Strain, activity, steps, sleep efficiency and regularity) are defined only in the materialized view `derived_metric_values` (latest definition: migration 0013, materialized in 0014); Detected workouts are defined only in the materialized view `ble_workouts` (migration 0015). After anything that changes nights, minutes or app_config, call `ble.store.refresh_derived`, which refreshes both. Read metrics through `all_metric_values`. Keep headline metrics to four or fewer (`tests/test_registry.py`). The methods page's metrics table and the All metrics dashboard are generated from the registry: after changing a metric, rerun `scripts/compare_with_whoop.py ... --update-docs docs/index.md` and `scripts/gen_dashboards.py`. Gaps in band history (with their cause) go to `ble_gaps`, found on import by `ble/gaps.py` from the record index and events, which `ble_minutes` lacks. Band events go to `ble_events`; wear time is defined only in the `ble_wear_periods` and `ble_wear_days` views (migration 0009), and nothing re-derives it. bleak lives in the optional `ble` dependency group (`uv run --group ble ...`), so the server image does not carry it.

## Dashboards

- Grafana dashboards are generated by `scripts/gen_dashboards.py`; edit the script, not the JSON. Grafana connects as `grafana_ro`, which `setup_db.py` grants `SELECT` on analysis tables only. A new table Grafana should read must be added to `GRAFANA_READABLE`.
