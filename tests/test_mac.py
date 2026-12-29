"""The native Mac services, with stand-ins for Homebrew's programs and launchctl. The `mac`
job in ci.yml runs the real ones."""

from __future__ import annotations

import plistlib
import re
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from tether.config import Settings
from tether.db import database_url_from_env
from tether.mac import launcher
from tether.mac.layout import Layout, local_timezone, read_settings, write_settings
from tether.mac.services import SERVICES, agent, app_env, base_env, grafana_env, program
from tether.mac.setup import create_cluster, prepare, start, state, stop

REPO = Path(__file__).resolve().parent.parent
SETTINGS = {
    "POSTGRES_PASSWORD": "pg-secret",
    "GRAFANA_DB_PASSWORD": "db-secret",
    "GRAFANA_ADMIN_PASSWORD": "admin-secret",
    "API_PORT": "8000",
    "GRAFANA_PORT": "3001",
    "LOCAL_TIMEZONE": "Europe/Paris",
}


def script(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)


@pytest.fixture
def layout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Layout:
    # pytest's folders are longer than a socket's path may be.
    monkeypatch.setattr("tether.mac.layout.SOCKET_LIMIT", 1000)
    layout = Layout(tmp_path / "home", brew=tmp_path / "brew")
    script(  # called as: initdb -D <folder> -U tether --pwfile <file> ...
        Path(layout.postgres_program("initdb")),
        f'mkdir "$2" && cp "$6" "{tmp_path}/password" && echo made >> "{tmp_path}/initdb.log"',
    )
    script(Path(layout.postgres_program("postgres")), f'cat > "{tmp_path}/sql"')
    return layout


def test_prepare_creates_everything_readable_only_by_its_owner(
    layout: Layout, tmp_path: Path
) -> None:
    prepare(layout, {"LOCAL_TIMEZONE": "Europe/Paris"})
    settings = read_settings(layout.settings)
    assert stat.S_IMODE(layout.settings.stat().st_mode) == 0o600
    assert stat.S_IMODE(layout.root.stat().st_mode) == 0o700
    assert layout.cluster.is_dir()
    assert (tmp_path / "password").read_text() == settings["POSTGRES_PASSWORD"]
    assert (tmp_path / "sql").read_text() == "CREATE DATABASE tether\n"
    assert {p.name for p in layout.agents.iterdir()} == {
        f"local.tether.{name}.plist" for name in SERVICES
    }


def test_preparing_again_keeps_the_database_and_the_passwords(
    layout: Layout, tmp_path: Path
) -> None:
    prepare(layout, {"LOCAL_TIMEZONE": "Europe/Paris"})
    before = read_settings(layout.settings)
    with layout.settings.open("a") as file:
        file.write("NTFY_URL=https://ntfy.example/a=b\n")
    prepare(layout, {"API_PORT": "8010"})
    after = read_settings(layout.settings)
    assert after == {**before, "API_PORT": "8010", "NTFY_URL": "https://ntfy.example/a=b"}
    assert (tmp_path / "initdb.log").read_text() == "made\n"  # once


def test_an_interrupted_database_is_made_again(layout: Layout) -> None:
    layout.make_folders()
    script(Path(layout.postgres_program("postgres")), "echo 'ERROR:  no' >&2")
    with pytest.raises(SystemExit, match="postgres failed"):
        create_cluster(layout, "x")
    assert not layout.cluster.exists()
    script(Path(layout.postgres_program("postgres")), "exit 0")
    create_cluster(layout, "x")
    assert layout.cluster.exists()


def test_a_home_folder_too_long_for_a_socket_is_refused(tmp_path: Path) -> None:
    layout = Layout(tmp_path / ("x" * 100))
    with pytest.raises(SystemExit, match="too long"):
        prepare(layout, {})
    assert not layout.root.exists()


def test_a_settings_line_without_a_value_is_named_but_not_shown(tmp_path: Path) -> None:
    path = tmp_path / "tether.env"
    path.write_text("# note\n\nPOSTGRES_PASSWORD hunter2\n")
    with pytest.raises(SystemExit) as error:
        read_settings(path)
    assert "POSTGRES_PASSWORD" in str(error.value)
    assert "hunter2" not in str(error.value)


def test_the_time_zone_comes_from_the_mac(tmp_path: Path) -> None:
    link = tmp_path / "localtime"
    link.symlink_to("/var/db/timezone/zoneinfo/America/Argentina/Ushuaia")
    assert local_timezone(link) == "America/Argentina/Ushuaia"


@pytest.mark.parametrize("service", SERVICES)
def test_agents_and_command_lines_hold_no_password(layout: Layout, service: str) -> None:
    assert "secret" not in plistlib.dumps(agent(service, layout)).decode()
    assert "secret" not in " ".join(program(service, layout, SETTINGS).command)


def test_postgres_has_no_network_port(layout: Layout) -> None:
    assert "listen_addresses=" in program("postgres", layout, SETTINGS).command


def test_the_app_accepts_the_environment_it_gets(
    layout: Layout, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = app_env(layout, SETTINGS)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    settings = Settings(_env_file=None)
    assert settings.db_url.host == str(layout.run)
    assert database_url_from_env(env) == settings.db_url
    assert settings.captures_dir == layout.captures
    assert settings.hosts is not None
    assert "evil.example" not in settings.hosts


def test_grafana_gets_every_variable_the_provisioning_uses(layout: Layout) -> None:
    used = {
        name
        for path in (REPO / "grafana" / "provisioning").rglob("*.yaml")
        for name in re.findall(r"\$\{(\w+)\}", path.read_text())
    }
    env = grafana_env(layout, SETTINGS)
    assert used <= set(env)
    assert "pg-secret" not in env.values()  # the owner's password is not Grafana's business


def test_nothing_else_is_inherited(layout: Layout, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://elsewhere/db")
    assert "DATABASE_URL" not in base_env(layout)


# --- launchd ---------------------------------------------------------------------------------


class Launchd:
    """Agents leave a little after `bootout` returns, as with the real one."""

    def __init__(self) -> None:
        self.loaded: dict[str, int] = {}  # agent -> `print`s left until it is gone; -1: stays
        self.calls: list[str] = []

    def __call__(self, arguments: list[str]) -> tuple[int, str]:
        verb = arguments[0]
        name = arguments[-1].rsplit("/", 1)[-1].removesuffix(".plist")
        name = name.removeprefix("local.tether.")
        if verb == "print":
            left = self.loaded.get(name, 0)
            if left == 0:
                self.loaded.pop(name, None)
                return 113, "Could not find service"
            if left > 0:
                self.loaded[name] = left - 1
            return 0, "x = {\n\tstate = running\n\tpid = 7\n}"
        self.calls.append(f"{verb} {name}")
        self.loaded[name] = -1 if verb == "bootstrap" else 2
        return 0, ""


def test_start_loads_only_what_is_missing(layout: Layout) -> None:
    launchd = Launchd()
    launchd.loaded["api"] = -1
    start(layout, launchd)
    assert launchd.calls == ["bootstrap postgres", "bootstrap worker", "bootstrap grafana"]
    assert state("api", launchd) == "running"


def test_stop_unloads_postgres_last_and_waits(layout: Layout) -> None:
    launchd = Launchd()
    waits: list[float] = []
    start(layout, launchd)
    launchd.calls.clear()
    stop(launchd, waits.append)
    assert launchd.calls == ["bootout api", "bootout worker", "bootout grafana", "bootout postgres"]
    assert waits
    assert launchd.loaded == {}
    assert state("api", launchd) == "not loaded"


# --- the launcher ----------------------------------------------------------------------------


def test_migrations_run_before_setup_and_a_failure_stops_the_service(
    layout: Layout, tmp_path: Path
) -> None:
    layout.make_folders()
    script(layout.python, f'echo "$@" >> "{tmp_path}/ran"')
    launcher.migrate(layout, {})
    ran = (tmp_path / "ran").read_text().splitlines()
    assert ran == ["-m alembic upgrade head", "-m tether.cli setup-db"]
    script(layout.python, "exit 1")
    with pytest.raises(subprocess.CalledProcessError):
        launcher.migrate(layout, {})


def test_the_modules_that_are_started_can_be_run() -> None:
    """`-m` on a module without a main block does nothing, and says nothing."""
    for module in ("cli", "worker/main", "mac/__main__"):
        source = (REPO / "src" / "tether" / f"{module}.py").read_text()
        assert '\nif __name__ == "__main__":\n' in source


def test_api_gives_up_if_postgres_never_answers(
    layout: Layout, monkeypatch: pytest.MonkeyPatch
) -> None:
    layout.make_folders()
    write_settings(layout, SETTINGS)
    script(Path(layout.postgres_program("pg_isready")), "exit 2")
    monkeypatch.setattr(launcher.wait_for_postgres, "__defaults__", (0.0,))
    assert launcher.run_service("api", layout) == 1


def postgres_stand_in(folder: Path) -> list[str]:
    """Ignores SIGTERM, as Postgres in effect does while clients are connected, and ends on
    SIGINT. Creates `up` in the folder once it is ready."""
    path = folder / "postgres.py"
    path.write_text(
        "import signal, sys, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "signal.signal(signal.SIGINT, lambda *a: sys.exit(0))\n"
        f"open({str(folder / 'up')!r}, 'w').close()\n"
        "time.sleep(60)\n"
    )
    return [sys.executable, str(path)]


def wait_until_up(folder: Path) -> None:
    for _ in range(100):
        if (folder / "up").exists():
            return
        time.sleep(0.1)
    raise AssertionError("the stand-in never started")


def test_a_request_to_stop_reaches_postgres_as_a_fast_shutdown(tmp_path: Path) -> None:
    code = (
        "import sys; from tether.mac.launcher import supervise_postgres;"
        f"sys.exit(supervise_postgres({postgres_stand_in(tmp_path)!r}, {{}}))"
    )
    process = subprocess.Popen([sys.executable, "-c", code])  # noqa: S603
    try:
        wait_until_up(tmp_path)
        process.terminate()
        assert process.wait(timeout=10) == 0
    finally:
        process.kill()


@pytest.mark.parametrize("ours", [True, False])
def test_only_a_postgres_left_on_this_data_is_stopped(tmp_path: Path, ours: bool) -> None:
    cluster = tmp_path / "postgres data"
    cluster.mkdir()
    data = cluster if ours else tmp_path / "another"
    process = subprocess.Popen([*postgres_stand_in(tmp_path), "-D", str(data)])  # noqa: S603
    try:
        wait_until_up(tmp_path)
        (cluster / "postmaster.pid").write_text(f"{process.pid}\n{cluster}\n")
        if ours:  # the test is its parent, and must collect it for it to be gone
            collector = threading.Thread(target=process.wait)
            collector.start()
            launcher.stop_leftover(cluster)
            collector.join(timeout=10)
            assert process.returncode == 0
        else:
            launcher.stop_leftover(cluster)
            assert process.poll() is None
    finally:
        process.kill()


def test_no_leftover_postgres_is_the_usual_case(tmp_path: Path) -> None:
    launcher.stop_leftover(tmp_path)
