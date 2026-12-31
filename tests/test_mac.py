"""The native Mac services, with stand-ins for Homebrew's programs and launchctl. The `mac`
job in ci.yml runs the real ones."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import plistlib
import re
import signal
import socket
import stat
import subprocess
import sys
import termios
import threading
import time
from pathlib import Path

import pytest

from tether.band.autodrain import Config
from tether.config import Settings
from tether.db import database_url_from_env
from tether.mac import launcher
from tether.mac.install import Answers, draining, free_port, install, set_whoop_app, uninstall
from tether.mac.layout import Layout, local_timezone, read_settings, write_settings
from tether.mac.services import AGENTS, SERVICES, agent, app_env, base_env, grafana_env, program
from tether.mac.setup import create_cluster, prepare, start, state, stop, trim_logs
from tether.mac.update import INSTALLER, Database, check_for_update, update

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
        f"local.tether.{name}.plist" for name in AGENTS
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


@pytest.mark.parametrize("service", AGENTS)
def test_agents_and_command_lines_hold_no_password(layout: Layout, service: str) -> None:
    assert "secret" not in plistlib.dumps(agent(service, layout)).decode()
    if service in SERVICES:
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
    assert (settings.capture_poll_minutes, settings.capture_settle_seconds) == (1, 20)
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


def test_grafana_contacts_nobody_with_either_install(layout: Layout) -> None:
    """What docs/privacy.md says. Each of these is on in Grafana unless it is turned off."""
    compose = (REPO / "compose.yaml").read_text()
    env = grafana_env(layout, SETTINGS)
    for name, value in {
        "GF_ANALYTICS_REPORTING_ENABLED": "false",
        "GF_ANALYTICS_CHECK_FOR_UPDATES": "false",
        "GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES": "false",
        "GF_PLUGINS_PREINSTALL_DISABLED": "true",
        "GF_PLUGINS_PUBLIC_KEY_RETRIEVAL_DISABLED": "true",
        "GF_NEWS_NEWS_FEED_ENABLED": "false",
        "GF_SECURITY_DISABLE_GRAVATAR": "true",
    }.items():
        assert env[name] == value
        assert f'      {name}: "{value}"\n' in compose


def test_nothing_else_is_inherited(layout: Layout, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://elsewhere/db")
    assert "DATABASE_URL" not in base_env(layout)


# --- launchd ---------------------------------------------------------------------------------


class Launchd:
    """Agents leave a little after `bootout` returns, as with the real one."""

    def __init__(self, leaving: int = 2) -> None:
        self.leaving = leaving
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
        self.loaded[name] = -1 if verb == "bootstrap" else self.leaving
        return 0, ""


def test_start_loads_only_what_is_missing(layout: Layout) -> None:
    launchd = Launchd()
    launchd.loaded["api"] = -1
    start(layout, launchd)
    assert launchd.calls == [f"bootstrap {name}" for name in AGENTS if name != "api"]
    assert state("api", launchd) == "running"


def test_stop_unloads_postgres_last_and_waits(layout: Layout) -> None:
    launchd = Launchd()
    waits: list[float] = []
    start(layout, launchd)
    launchd.calls.clear()
    stop(launchd, waits.append)
    others = [f"bootout {name}" for name in AGENTS if name != "postgres"]
    assert launchd.calls == [*others, "bootout postgres"]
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


def test_a_large_log_is_emptied_in_place(layout: Layout) -> None:
    layout.make_folders()
    large, small = layout.logs / "api.log", layout.logs / "worker.log"
    small.write_text("short")
    with large.open("a") as writer:  # still open, as the api's is
        writer.write("x" * 200)
        writer.flush()
        trim_logs(layout, limit=100)
        writer.write("after")
    assert large.read_text() == "after"
    assert (layout.logs / "api.log.1").read_text() == "x" * 200
    assert small.read_text() == "short"


# --- install and uninstall -------------------------------------------------------------------


@pytest.fixture
def release(layout: Layout) -> Path:
    folder = layout.root / "releases" / "1.2.3"
    folder.mkdir(parents=True)
    return folder


def fake_app(program: Path) -> None:
    inside = program / "Tether.app" / "Contents"
    inside.mkdir(parents=True)
    (inside / "Info.plist").write_text(program.name)


def app_version(layout: Layout) -> str:
    return (layout.app / "Contents" / "Info.plist").read_text()


def test_the_app_comes_and_goes_with_the_install(layout: Layout, release: Path) -> None:
    fake_app(release)
    for _ in range(2):  # the second time replaces it
        install(layout, release, Answers("Europe/Paris"), Launchd())
        assert app_version(layout) == "1.2.3"
        assert [path.name for path in layout.app.parent.iterdir()] == ["Tether.app"]
    traces = layout.home / "traces"
    script(layout.app / "Contents" / "MacOS" / "Tether", f'echo "$*" > "{traces}"')
    other = layout.app.with_name("Other.app")
    other.mkdir()
    assert uninstall(layout, lambda question: "", ctl=Launchd())
    assert [path.name for path in layout.app.parent.iterdir()] == ["Other.app"]
    assert traces.read_text().strip() == "--remove-traces"


def test_install_sets_everything_up_and_starts_it(layout: Layout, release: Path) -> None:
    launchd = Launchd()
    record = install(layout, release, Answers("Europe/Paris", 40), launchd)
    assert layout.program.resolve() == release.resolve()
    settings = read_settings(layout.settings)
    assert settings["LOCAL_TIMEZONE"] == "Europe/Paris"
    assert settings["HR_MAX_ESTIMATE"] == "180"  # 208 - 0.7 x 40
    assert record["api_url"] == f"http://localhost:{settings['API_PORT']}"
    assert json.loads(layout.record.read_text()) == record
    assert layout.command.stat().st_mode & 0o111
    assert set(launchd.loaded) == set(AGENTS)


@pytest.mark.parametrize("whoop_app", [True, False])
def test_the_drain_configuration_suits_the_drain_script(
    layout: Layout, release: Path, whoop_app: bool
) -> None:
    install(layout, release, Answers("Europe/Paris", whoop_app=whoop_app), Launchd())
    config = Config.load(layout.drain_config)
    assert config.host is None
    assert config.captures_dir == str(layout.captures)
    assert config.python == str(layout.python)
    assert config.restore is whoop_app


def test_the_whoop_app_answer_can_change(layout: Layout, release: Path) -> None:
    install(layout, release, Answers("Europe/Paris"), Launchd())
    before = json.loads(layout.drain_config.read_text())
    set_whoop_app(layout, True)
    assert json.loads(layout.drain_config.read_text()) == {**before, "restore": True}
    set_whoop_app(layout, False)
    assert json.loads(layout.drain_config.read_text()) == before


def test_installing_again_keeps_the_answers(layout: Layout, release: Path) -> None:
    install(layout, release, Answers("Europe/Paris", 40, whoop_app=True), Launchd())
    before = (layout.settings.read_text(), layout.drain_config.read_text())
    install(layout, release, Answers(), Launchd())
    assert (layout.settings.read_text(), layout.drain_config.read_text()) == before


def test_a_drain_to_a_server_is_replaced_only_when_told(layout: Layout, release: Path) -> None:
    layout.drain_config.write_text('{"repo": "/old", "host": "server"}')
    layout.agents.mkdir(parents=True)
    old_agent = layout.agents / "local.tether.auto-drain.plist"
    old_agent.touch()
    launchd = Launchd()
    with pytest.raises(SystemExit, match="--replace-drain"):
        install(layout, release, Answers("Europe/Paris"), launchd)
    assert launchd.calls == []
    assert old_agent.exists()
    install(layout, release, Answers("Europe/Paris", replace_drain=True), launchd)
    assert not old_agent.exists()
    assert "bootout auto-drain" in launchd.calls
    assert "host" not in json.loads(layout.drain_config.read_text())
    kept = layout.root / "auto-drain-config.server.json"
    assert json.loads(kept.read_text())["host"] == "server"


def test_a_port_in_use_is_passed_over() -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        assert port < free_port(port) <= port + 99


def test_a_port_whose_server_just_stopped_is_free() -> None:
    """Otherwise uninstalling and installing again moves Tether to another address."""
    with socket.socket() as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # as uvicorn does
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        with socket.create_connection(("127.0.0.1", port)) as client:
            accepted, _ = server.accept()
            accepted.close()  # the server's side closes first, and lingers
            client.recv(1)
    assert free_port(port) == port


def test_uninstall_can_keep_the_data(layout: Layout, release: Path) -> None:
    launchd = Launchd(leaving=0)
    install(layout, release, Answers("Europe/Paris"), launchd)
    (layout.captures / "recording").touch()
    launchd.loaded.pop("logs")  # an agent that is already gone is no problem
    assert uninstall(layout, lambda question: "", ctl=launchd)
    assert launchd.loaded == {}
    assert list(layout.agents.iterdir()) == []
    assert not layout.command.exists()
    assert not layout.program.is_symlink()
    assert not release.exists()
    assert (layout.captures / "recording").exists()
    assert layout.cluster.exists()
    assert layout.settings.exists()


def test_deleting_the_data_needs_the_word(layout: Layout, release: Path) -> None:
    launchd = Launchd(leaving=0)
    install(layout, release, Answers("Europe/Paris"), launchd)
    replies = iter(["n", "yes", "n", "delete"])
    assert not uninstall(layout, lambda question: next(replies), ctl=launchd)
    assert set(launchd.loaded) == set(AGENTS)
    assert layout.cluster.exists()
    assert uninstall(layout, lambda question: next(replies), ctl=launchd)
    assert not layout.root.exists()
    assert not layout.logs.exists()


def test_uninstall_waits_for_a_drain(layout: Layout) -> None:
    layout.make_folders()
    assert not draining(layout)
    with (layout.root / "drain.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        with pytest.raises(SystemExit, match="drain is running"):
            uninstall(layout, lambda question: "", ctl=Launchd())
    assert not draining(layout)


# --- the installer script --------------------------------------------------------------------


@pytest.fixture(scope="module")
def dist(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The installer as a release has it, with a stand-in for the archive."""
    folder = tmp_path_factory.mktemp("dist")
    source = (REPO / "scripts" / "install_mac.sh").read_text()
    assert source.count('\nversion=""\nsha256=""\n') == 1
    (folder / "install_mac.sh").write_text(
        source.replace('\nversion=""\nsha256=""\n', '\nversion="1.2.3"\nsha256="abc"\n')
    )
    return folder


def run_installer(
    dist: Path, home: Path, *args: str, system: str = "Darwin arm64 15.2", free_gb: int = 50
) -> subprocess.CompletedProcess[str]:
    """Runs the script piped, with stand-ins for the programs that describe the Mac."""
    kernel, machine, release = system.split()
    fakes = home / "fakes"
    script(fakes / "uname", f'[ "$1" = -s ] && echo {kernel} || echo {machine}')
    script(fakes / "sw_vers", f"echo {release}")
    script(fakes / "df", f"echo header; echo disk 0 0 {free_gb * 1024 * 1024} 0%")
    script(fakes / "id", "echo 501")
    script(fakes / "brew", f'echo "$@" >> "{home}/brew.log"; [ "$1" = list ]')
    script(fakes / "curl", "exit 22")
    return subprocess.run(  # noqa: S603
        ["/bin/bash", "-s", "--", *args],
        input=(dist / "install_mac.sh").read_text(),
        env={"HOME": str(home), "PATH": f"{fakes}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
        start_new_session=True,  # no terminal to ask in
    )


@pytest.mark.parametrize(
    ("system", "free_gb", "message"),
    [
        ("Linux x86_64 0", 50, "Elsewhere, use Docker"),
        ("Darwin x86_64 15.2", 50, "Apple Silicon Mac on macOS 15"),
        ("Darwin arm64 14.4.1", 50, "Apple Silicon Mac on macOS 15"),
        ("Darwin arm64 26.1", 3, "this Mac has 3 GB"),
    ],
)
def test_an_unsuitable_mac_is_refused_before_anything_changes(
    dist: Path, tmp_path: Path, system: str, free_gb: int, message: str
) -> None:
    done = run_installer(dist, tmp_path, "--yes", system=system, free_gb=free_gb)
    assert done.returncode == 1
    assert message in done.stderr
    assert {p.name for p in tmp_path.iterdir()} == {"fakes"}


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--age", "7"], "from 10 to 110"),
        (["--age", "08x"], "from 10 to 110"),
        (["--timezone", "../../etc/passwd"], "Unknown time zone"),
        (["--timezone"], "needs a value"),
        (["--nope"], "Unknown option"),
        ([], "no terminal"),
        (["--yes"], "could not be downloaded"),
    ],
)
def test_the_installer_says_what_is_wrong(
    dist: Path, tmp_path: Path, args: list[str], message: str
) -> None:
    done = run_installer(dist, tmp_path, *args)
    assert done.returncode == 1
    assert message in done.stderr


def test_the_installer_leaves_a_server_drain_and_other_versions_alone(
    dist: Path, tmp_path: Path
) -> None:
    root = Layout(tmp_path).root
    root.mkdir(parents=True)
    (root / "auto-drain-config.json").write_text('{"repo": "/x", "host": "server"}')
    assert "--replace-drain" in run_installer(dist, tmp_path, "--yes").stderr
    (root / "current").symlink_to("releases/1.10.0")  # newer than 1.2.3
    assert "Tether 1.10.0 is installed" in run_installer(dist, tmp_path, "--yes").stderr
    assert not (tmp_path / "brew.log").exists()


def test_an_installer_that_was_cut_off_does_nothing(dist: Path, tmp_path: Path) -> None:
    source = (dist / "install_mac.sh").read_text()
    cut = tmp_path / "cut"
    cut.mkdir()
    (cut / "install_mac.sh").write_text(source[: source.rindex('main "$@"')])
    done = run_installer(cut, tmp_path, "--yes")
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


def test_the_questions_and_what_becomes_of_the_answers(dist: Path, tmp_path: Path) -> None:
    """Piped into bash, with a terminal: the questions must not read the script itself."""
    assert run_installer(dist, tmp_path, "--nope").returncode == 1  # makes the stand-ins
    script(tmp_path / "fakes" / "uv", "exit 0")
    python = tmp_path / "tether-1.2.3" / ".venv" / "bin" / "python"
    script(python, f'printf "%s\\n" "$@" > "{tmp_path}/given"')
    # There already, in the wanted version, so it is not downloaded.
    wanted = re.search(r"name=(\S+) wanted=(\S+)\n", (dist / "install_mac.sh").read_text())
    assert wanted
    plugin = Layout(tmp_path).grafana / "plugins" / wanted[1] / "plugin.json"
    plugin.parent.mkdir(parents=True)
    plugin.write_text(json.dumps({"info": {"version": wanted[2]}}, indent=2))
    archive = tmp_path / "tether-1.2.3.tar.gz"
    subprocess.run(  # noqa: S603
        ["/usr/bin/env", "tar", "-czf", str(archive), "-C", str(tmp_path), "tether-1.2.3"],
        check=True,
    )
    source = (dist / "install_mac.sh").read_text().replace('sha256="abc"', 'sha256=""')

    ours, theirs = os.openpty()
    shown: list[bytes] = []

    def read_screen() -> None:
        # On a Mac, closing a terminal waits until what it shows has been read.
        with contextlib.suppress(OSError):
            while text := os.read(ours, 4096):
                shown.append(text)

    reader = threading.Thread(target=read_screen, daemon=True)
    reader.start()
    # Typed ahead: go on, a wrong zone, a right one, a wrong age, a right one, WHOOP app: yes.
    os.write(ours, b"y\nMars/Olympus\nEurope/Paris\nold\n40\ny\n")
    done = subprocess.run(  # noqa: S603
        ["/bin/bash", "-s", "--", "--from", str(archive)],
        input=source,
        env={"HOME": str(tmp_path), "PATH": f"{tmp_path}/fakes:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
        start_new_session=True,
        preexec_fn=lambda: fcntl.ioctl(theirs, termios.TIOCSCTTY, 0),
    )
    os.close(theirs)
    reader.join(timeout=10)
    os.close(ours)
    assert "Not a time zone name" in b"".join(shown).decode()
    assert done.returncode == 0, done.stderr
    given = (tmp_path / "given").read_text().split()
    expected = "-m tether.mac install --timezone Europe/Paris --age 40 --whoop-app"
    assert given == expected.split()

    (Layout(tmp_path).root / "current").symlink_to("releases/1.0.0")
    done = run_installer(dist, tmp_path, "--yes")  # the program is already unpacked
    assert done.returncode == 0, done.stderr
    assert (tmp_path / "given").read_text().split() == ["-m", "tether.mac", "switch"]


# --- update ----------------------------------------------------------------------------------


class Updating:
    """An install of 1.2.3 with 1.3.0 prepared beside it, and a record of what happens."""

    def __init__(self, layout: Layout) -> None:
        self.layout, self.launchd = layout, Launchd(leaving=0)
        self.events: list[str] = []
        script(Path(layout.postgres_program("pg_isready")), "exit 0")
        for name in ("1.2.3", "1.3.0"):
            (layout.root / "releases" / name).mkdir(parents=True)
        install(layout, layout.root / "releases" / "1.2.3", Answers("Europe/Paris"), self.launchd)
        # The old version's agent, which differs from the new one's.
        self.agent = layout.agents / "local.tether.api.plist"
        self.agent.write_text("as 1.2.3 wrote it")

    def run(self, *, migration: BaseException | None = None, starts: bool = True) -> bool:
        events, layout, launchd = self.events, self.layout, self.launchd

        class Recorder(Database):
            def save(self, path: Path) -> None:
                assert "api" not in launchd.loaded  # nothing writes meanwhile
                assert "postgres" in launchd.loaded
                events.append("save")
                path.parent.mkdir(exist_ok=True)
                path.touch()

            def restore(self, path: Path) -> None:
                assert set(launchd.loaded) == {"postgres"}
                events.append(f"restore {path.name}")

        def migrate(layout: Layout) -> None:
            assert set(launchd.loaded) == {"postgres"}
            assert draining(layout)  # the drain's lock is held
            events.append("migrate")
            if migration:
                raise migration

        def up(url: str, seconds: float, version: str) -> bool:
            assert set(launchd.loaded) == set(AGENTS)
            events.append(f"up {version}")
            return starts or version == "1.2.3"

        return update(
            layout,
            layout.root / "releases" / "1.3.0",
            ctl=launchd,
            database=Recorder,
            apply_migrations=migrate,
            up=up,
        )

    def version(self) -> str:
        assert json.loads(self.layout.record.read_text())["version"] == (
            self.layout.program.readlink().name
        )
        return self.layout.program.readlink().name


@pytest.fixture
def updating(layout: Layout) -> Updating:
    return Updating(layout)


def test_an_update_switches_and_keeps_the_version_before(updating: Updating) -> None:
    releases = updating.layout.root / "releases"
    (releases / "1.0.0").mkdir()
    fake_app(releases / "1.3.0")
    settings = updating.layout.settings.read_text()
    assert updating.run()
    assert updating.events == ["save", "migrate", "up 1.3.0"]
    assert updating.version() == "1.3.0"
    assert app_version(updating.layout) == "1.3.0"
    assert updating.agent.read_bytes().startswith(b"<?xml")
    assert updating.layout.settings.read_text() == settings
    assert {p.name for p in releases.iterdir()} == {"1.2.3", "1.3.0"}
    assert not draining(updating.layout)


@pytest.mark.parametrize(
    ("migration", "starts"),
    [(RuntimeError("no"), True), (KeyboardInterrupt(), True), (None, False)],
)
def test_a_failed_update_puts_everything_back(
    updating: Updating, migration: BaseException | None, starts: bool
) -> None:
    handler = signal.getsignal(signal.SIGTERM)
    for name in ("1.2.3", "1.3.0"):
        fake_app(updating.layout.root / "releases" / name)
    assert not updating.run(migration=migration, starts=starts)
    assert updating.events[-2:] == ["restore before-1.3.0.dump", "up 1.2.3"]
    assert updating.version() == "1.2.3"
    assert app_version(updating.layout) == "1.2.3"
    assert updating.agent.read_text() == "as 1.2.3 wrote it"
    assert set(updating.launchd.loaded) == set(AGENTS)
    assert signal.getsignal(signal.SIGTERM) == handler


def test_a_failure_before_the_switch_leaves_the_database_alone(
    updating: Updating, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*args: object) -> None:
        raise OSError("No space left on device")

    monkeypatch.setattr("tether.mac.update.configure", full)
    assert not updating.run()
    assert updating.events == ["save", "up 1.2.3"]
    assert updating.version() == "1.2.3"


def test_the_password_is_not_on_a_command_line(layout: Layout, tmp_path: Path) -> None:
    layout.make_folders()
    write_settings(layout, SETTINGS)
    for name in ("psql", "pg_restore"):
        script(Path(layout.postgres_program(name)), f'echo "$PGPASSWORD: $*" >> "{tmp_path}/ran"')
    Database(layout).restore(tmp_path / "dump")
    for line in (tmp_path / "ran").read_text().splitlines():
        password, _, arguments = line.partition(": ")
        assert password == "pg-secret"
        assert "secret" not in arguments


@pytest.mark.parametrize(("newest", "ran"), [("1.2.3", False), ("1.2.2", False), ("1.10.0", True)])
def test_update_runs_only_a_newer_installer(
    updating: Updating, newest: str, ran: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    runs: list[str] = []

    def get(url: str) -> str:
        assert url == INSTALLER
        return f'set -e\nversion="{newest}"\n'

    def run(path: Path, arguments: object) -> int:
        runs.append(path.read_text())
        return 0

    assert check_for_update(updating.layout, get=get, run=run) == 0
    assert bool(runs) is ran
    assert ("is the newest version" in capsys.readouterr().out) is not ran


def test_update_without_a_connection_or_an_installer(updating: Updating) -> None:
    def offline(url: str) -> str:
        raise OSError("no route")

    assert check_for_update(updating.layout, get=offline) == 1
    assert check_for_update(updating.layout, get=lambda url: "<html>") == 1
