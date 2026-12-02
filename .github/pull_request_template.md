## What and why

<!-- One concern per PR. Title in conventional form (feat:, fix:, docs:, chore:): it becomes the squash commit and the changelog line. -->

Closes #

## Checks

- [ ] `uv run ruff check . && uv run ruff format --check . && uv run mypy` pass (pytest runs in CI)
- [ ] A changed metric: registry updated, `scripts/compare_with_whoop.py ... --update-docs` and `scripts/gen_dashboards.py` rerun
- [ ] A new migration: hand-written, with a downgrade, and `refresh_derived` covers any new materialized view
- [ ] A visible change: screenshot below, approved before merging
- [ ] Nothing from `captures/`, `.env` or a WHOOP export is committed
