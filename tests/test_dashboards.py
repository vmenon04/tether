"""Every dashboard query runs as Grafana's read-only role.

This catches SQL errors and a table missing from GRAFANA_READABLE before Grafana does.
Grafana macros and variables are replaced with neutral SQL.
"""

from __future__ import annotations

import importlib.util
import json
import re
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import text

from tests.test_setup_db import PASSWORD, grafana_engine
from tether.config import Settings
from tether.db import SessionFactory
from tether.pipeline.metrics import METRICS_VERSION
from tether.setup_db import setup_database

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "gen_dashboards.py"
OUT = SCRIPT.parent.parent / "grafana" / "dashboards"


def load_generator() -> ModuleType:
    spec = importlib.util.spec_from_file_location("gen_dashboards", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def queries(board: dict[str, Any]) -> Iterator[tuple[str, str]]:
    for panel in board["panels"]:
        for target in panel.get("targets", []):
            yield panel["title"], target["rawSql"]
    for variable in board["templating"]["list"]:
        yield variable["name"], variable["query"]
    for note in board["annotations"]["list"]:
        yield note["name"], note["target"]["rawSql"]


def neutral(sql: str) -> str:
    sql = re.sub(r"\$__timeFilter\([^()]*(?:\([^()]*\)[^()]*)*\)", "TRUE", sql)
    return sql


DASHBOARDS = load_generator().DASHBOARDS
CASES = [
    pytest.param(sql, id=f"{name}: {title}")
    for name, board in DASHBOARDS.items()
    for title, sql in queries(board)
]


async def test_neutral_replaces_every_macro() -> None:
    for param in CASES:
        (sql,) = param.values
        assert "$" not in neutral(str(sql))


@pytest.mark.parametrize("sql", CASES)
async def test_query_runs_as_grafana(
    sql: str, session_factory: SessionFactory, settings: Settings, database_url: str
) -> None:
    await setup_database(
        session_factory, settings.model_copy(update={"grafana_db_password": SecretStr(PASSWORD)})
    )
    engine = grafana_engine(database_url)
    try:
        async with engine.connect() as conn:
            await conn.execute(text(neutral(sql)))
    finally:
        await engine.dispose()


@pytest.mark.parametrize("sql", CASES)
async def test_no_query_reads_the_whoop_archive(sql: str) -> None:
    assert not re.search(r"\b(cycles|sleeps|recoveries|workouts|daily_outcomes)\b", sql)


async def test_workout_markers_are_only_on_the_48_hour_charts() -> None:
    home = DASHBOARDS["band-health.json"]
    (workouts,) = home["annotations"]["list"]
    marked = [p["title"] for p in home["panels"] if p["id"] in workouts["filter"]["ids"]]
    assert len(marked) == 4
    assert all(", 48 h" in title for title in marked)
    assert workouts["filter"]["exclude"] is False


async def test_current_day_tiles_never_show_an_older_day(
    session_factory: SessionFactory, settings: Settings
) -> None:
    await setup_database(session_factory, settings)
    tiles = ("HRV last night", "Recovery this morning", "Strain yesterday", "Sleep last night")
    found = [(t, q) for t, q in queries(DASHBOARDS["band-health.json"]) if t.startswith(tiles)]
    assert len(found) == len(tiles)
    async with session_factory() as session, session.begin():
        # Stands in for the view, with every metric known a week ago and not since.
        await session.execute(
            text(
                "CREATE TEMP TABLE all_metric_values ON COMMIT DROP AS "
                "SELECT current_date - 7 AS day, m AS metric, :v AS version, 60.0 AS value "
                "FROM unnest(ARRAY['rmssd_sleep_ms', 'recovery', 'strain', 'asleep_hours']) AS m"
            ),
            {"v": METRICS_VERSION},
        )
        assert (await session.execute(text("SELECT count(*) FROM all_metric_values"))).scalar() == 4
        for title, sql in found:
            assert (await session.execute(text(sql))).scalar() is None, title


async def test_dashboard_files_match_the_generator_and_are_named_by_uid() -> None:
    files = {path.name: json.loads(path.read_text()) for path in OUT.glob("*.json")}
    assert files == json.loads(json.dumps(DASHBOARDS))
    assert all(name == f"{board['uid']}.json" for name, board in files.items())
    home = "/etc/grafana/dashboards/band-health.json"
    assert home in (SCRIPT.parent.parent / "compose.yaml").read_text()


def test_every_provisioning_variable_is_set_wherever_grafana_runs() -> None:
    """Grafana reads an unset variable as empty: no database, or no dashboards. The image
    also runs in stacks that set only the two required ones."""
    grafana = SCRIPT.parent.parent / "grafana"
    used = {
        name
        for path in (grafana / "provisioning").rglob("*.yaml")
        for name in re.findall(r"\$\{(\w+)\}", path.read_text())
    }
    defaults = {
        "TETHER_DB_ADDRESS": "db:5432",
        "TETHER_DASHBOARDS_PATH": "/etc/grafana/dashboards",
    }
    assert used == {"TETHER_DB_NAME", "GRAFANA_DB_PASSWORD", *defaults}
    image = (grafana / "Dockerfile").read_text()
    compose = (SCRIPT.parent.parent / "compose.yaml").read_text()
    for name, value in defaults.items():
        assert f"{name}={value}" in image
        assert f"{name}: {value}\n" in compose
    for name in used:
        assert f"      {name}: " in compose
