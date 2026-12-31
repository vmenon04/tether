"""Moving an install to another version, and back if the new one doesn't work. The new
version's own copy of this runs the update, from its folder in `releases/`, once
scripts/install_mac.sh has prepared it; until then the old version keeps running."""

from __future__ import annotations

import contextlib
import fcntl
import re
import shutil
import signal
import subprocess
import tempfile
import urllib.request
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from types import FrameType

from tether.mac.install import configure, link, place_app, wait_until_up
from tether.mac.launcher import migrate, wait_for_postgres
from tether.mac.layout import DATABASE, Layout, read_settings
from tether.mac.services import AGENTS, app_env, base_env, label
from tether.mac.setup import Launchctl, launchctl, start, stop

INSTALLER = "https://github.com/vmenon04/tether/releases/latest/download/install_mac.sh"
UP_SECONDS = 120.0
KEEP_BACKUPS = 2
STOP_SIGNALS = (signal.SIGHUP, signal.SIGTERM, signal.SIGINT)

type Up = Callable[[str, float, str], bool]


class Database:
    """Tether's database as a whole: copied to a file, and put back from one."""

    def __init__(self, layout: Layout) -> None:
        self.layout = layout
        self.env = {
            **base_env(layout),
            "PGPASSWORD": read_settings(layout.settings)["POSTGRES_PASSWORD"],
            "PGHOST": str(layout.run),
            "PGUSER": DATABASE,
        }

    def run(self, name: str, *arguments: str) -> None:
        command = [self.layout.postgres_program(name), *arguments]
        done = subprocess.run(  # noqa: S603
            command, env=self.env, capture_output=True, text=True, check=False
        )
        if done.returncode != 0:
            raise RuntimeError(f"{name} failed: {done.stderr.strip()}")

    def save(self, path: Path) -> None:
        path.parent.mkdir(mode=0o700, exist_ok=True)
        new = path.with_suffix(".new")
        self.run("pg_dump", "-Fc", "-d", DATABASE, "-f", str(new))
        new.chmod(0o600)
        new.replace(path)

    def restore(self, path: Path) -> None:
        """Into a second database first, so a restore that fails changes nothing."""
        second = f"{DATABASE}_restored"
        self.sql(f"DROP DATABASE IF EXISTS {second}", f"CREATE DATABASE {second}")
        self.run("pg_restore", "--exit-on-error", "-d", second, str(path))
        self.sql(
            f"DROP DATABASE {DATABASE} WITH (FORCE)",
            f"ALTER DATABASE {second} RENAME TO {DATABASE}",
        )

    def sql(self, *statements: str) -> None:
        each = [part for statement in statements for part in ("-c", statement)]
        self.run("psql", "-q", "-v", "ON_ERROR_STOP=1", "-d", "postgres", *each)


def migrate_now(layout: Layout) -> None:
    settings = read_settings(layout.settings)
    migrate(layout, {**base_env(layout), **app_env(layout, settings)})


def update(
    layout: Layout,
    program: Path,
    *,
    ctl: Launchctl = launchctl,
    database: Callable[[Layout], Database] = Database,
    apply_migrations: Callable[[Layout], None] = migrate_now,
    up: Up = wait_until_up,
) -> bool:
    """Switch to `program`. False: it didn't work, and the previous version is back."""
    old, new = layout.program.readlink(), program.name
    backup = layout.root / "backups" / f"before-{new}.dump"
    with no_drain(layout), no_backup(layout), stoppable():
        start(layout, ctl, ["postgres"])
        ready(layout)
        files = {path: path.read_bytes() for path in replaced_files(layout) if path.exists()}
        say("Saving a copy of the database")
        touched = False
        try:
            stop(ctl, names=[name for name in AGENTS if name != "postgres"])
            database(layout).save(backup)
            say(f"Switching from {old.name} to {new}")
            stop(ctl)
            record = configure(layout, program)
            start(layout, ctl, ["postgres"])
            ready(layout)
            touched = True
            apply_migrations(layout)
            start(layout, ctl)
            if not up(str(record["api_url"]), UP_SECONDS, new):
                raise RuntimeError(f"Tether {new} did not start; see the logs in {layout.logs}")
        except BaseException as error:  # also Ctrl-C: never leave it half done
            for number in STOP_SIGNALS:  # going back must not be interrupted
                signal.signal(number, signal.SIG_IGN)
            say(f"\nThe update failed: {error or type(error).__name__}")
            say(f"Going back to {old.name}")
            try:
                go_back(layout, old, files, database(layout) if touched else None, backup, ctl)
                back = up(str(record_url(layout)), UP_SECONDS, old.name)
            except BaseException as second:
                say(f"That failed too: {second}\nThe copy of your database is {backup}")
                raise SystemExit(1) from error
            if not back:
                say(f"Tether {old.name} did not start. The copy of your database is {backup}")
                raise SystemExit(1) from error
            say(f"Tether {old.name} is running again, with your data as it was.")
            return False
    tidy(layout, {old.name, new})
    return True


def go_back(
    layout: Layout,
    old: Path,
    files: dict[Path, bytes],
    database: Database | None,
    backup: Path,
    ctl: Launchctl,
) -> None:
    stop(ctl)
    link(layout.program, old)
    for path, content in files.items():
        path.write_bytes(content)
    for path in replaced_files(layout):
        if path not in files:  # the new version added it
            path.unlink(missing_ok=True)
    place_app(layout, layout.program.resolve())
    start(layout, ctl, ["postgres"])
    ready(layout)
    if database:
        database.restore(backup)
    start(layout, ctl, [name for name in AGENTS if agent_file(layout, name).exists()])


def agent_file(layout: Layout, name: str) -> Path:
    return layout.agents / f"{label(name)}.plist"


def replaced_files(layout: Layout) -> list[Path]:
    """What `configure` writes and the old version's copy may differ in."""
    agents = [agent_file(layout, name) for name in AGENTS]
    return [*agents, layout.record, layout.command, layout.settings]


def record_url(layout: Layout) -> str:
    return f"http://localhost:{read_settings(layout.settings)['API_PORT']}"


def ready(layout: Layout) -> None:
    if not wait_for_postgres(layout):
        raise RuntimeError(f"Postgres did not start; see {layout.logs / 'postgres.log'}")


def tidy(layout: Layout, keep: set[str]) -> None:
    """Keep this version, the one before it, and the newest backups."""
    for folder in (layout.root / "releases").iterdir():
        if folder.name not in keep:
            shutil.rmtree(folder, ignore_errors=True)
    backups = sorted(
        (layout.root / "backups").glob("before-*.dump"), key=lambda path: path.stat().st_mtime
    )
    for path in backups[:-KEEP_BACKUPS]:
        path.unlink()


@contextlib.contextmanager
def no_drain(layout: Layout) -> Iterator[None]:
    """Wait for a running drain, and let none start: this is scripts/auto_drain.py's lock."""
    with (layout.root / "drain.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            say("Waiting for the band to be read. This can take a while; Ctrl-C is safe here.")
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


@contextlib.contextmanager
def no_backup(layout: Layout) -> Iterator[None]:
    """The same for `tether-mac backup`, which runs from the version being replaced."""
    with (layout.root / "backup.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            say("Waiting for a backup to finish.")
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


@contextlib.contextmanager
def stoppable() -> Iterator[None]:
    """A closed terminal or a request to stop goes back to the old version, like Ctrl-C."""

    def stop_now(number: int, frame: FrameType | None) -> None:
        raise KeyboardInterrupt("stopped")

    before = {number: signal.signal(number, stop_now) for number in STOP_SIGNALS}
    try:
        yield
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)


def say(text: str) -> None:
    with contextlib.suppress(OSError):  # the terminal may be gone
        print(text, flush=True)


# --- `tether-mac update` ---------------------------------------------------------------------


def fetch(url: str) -> str:
    with urllib.request.urlopen(url, timeout=30) as response:  # noqa: S310
        text: str = response.read().decode("utf-8")
        return text


def run_script(path: Path, arguments: Sequence[str]) -> int:
    return subprocess.run(["/bin/bash", str(path), *arguments], check=False).returncode  # noqa: S603


def check_for_update(
    layout: Layout,
    *,
    get: Callable[[str], str] = fetch,
    run: Callable[[Path, Sequence[str]], int] = run_script,
) -> int:
    """Get the newest release's installer, and run it if it is for a newer version."""
    installed = layout.program.readlink().name
    try:
        script = get(INSTALLER)
    except OSError as error:
        say(f"Could not check for a new version: {error}")
        return 1
    found = re.search(r'^version="(\d+\.\d+\.\d+)"$', script, re.MULTILINE)
    if not found:
        say("Could not check for a new version: the newest release has no Mac installer.")
        return 1
    if numbers(found[1]) <= numbers(installed):
        say(f"Tether {installed} is the newest version.")
        return 0
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "install_mac.sh"
        path.write_text(script, encoding="utf-8")
        return run(path, ["--yes"])


def numbers(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", version))
