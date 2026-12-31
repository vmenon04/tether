"""The last part of an install, once scripts/install_mac.sh has the packages and the program
in place; and removing it again."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import shlex
import shutil
import socket
import subprocess
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from tether.mac.layout import Layout, read_settings
from tether.mac.services import AGENTS, label
from tether.mac.setup import Launchctl, domain, launchctl, prepare, start, stop

OLD_DRAIN = "local.tether.auto-drain"  # the agent docs/band.md describes, for a server
START_SECONDS = 180.0

type Ask = Callable[[str], str]


@dataclass(frozen=True)
class Answers:
    """What the installer asked. None: not asked, so an earlier answer stays."""

    timezone: str | None = None
    age: int | None = None
    whoop_app: bool = False
    replace_drain: bool = False


def max_heart_rate(age: int) -> int:
    """208 - 0.7 x age (Tanaka et al. 2001)."""
    return round(208 - 0.7 * age)


def install(
    layout: Layout, program: Path, answers: Answers, ctl: Launchctl = launchctl
) -> dict[str, object]:
    """Set up `program`, a folder in `releases/`, and start it. Also repairs an install."""
    replace_old_drain(layout, answers.replace_drain, ctl)
    stop(ctl)
    record = configure(layout, program, answers)
    start(layout, ctl)
    return record


def configure(layout: Layout, program: Path, answers: Answers | None = None) -> dict[str, object]:
    """Make `program` the version in use, and write every file that belongs to a version.
    Settings, passwords and data that exist are kept. The services must be stopped."""
    answers = answers or Answers()
    layout.make_folders()
    link(layout.program, Path("releases") / program.name)

    existing = read_settings(layout.settings) if layout.settings.exists() else {}
    chosen = {}
    if answers.timezone:
        chosen["LOCAL_TIMEZONE"] = answers.timezone
    if answers.age:
        chosen["HR_MAX_ESTIMATE"] = str(max_heart_rate(answers.age))
    for name, first in (("API_PORT", 8000), ("GRAFANA_PORT", 3001)):
        if name not in existing:
            chosen[name] = str(free_port(first))
    prepare(layout, chosen)
    write_drain_config(layout, answers.whoop_app)
    write_command(layout)
    place_app(layout, program)
    settings = read_settings(layout.settings)
    record: dict[str, object] = {
        "schema": 1,
        "version": program.name,
        "api_url": f"http://localhost:{settings['API_PORT']}",
        "grafana_url": f"http://localhost:{settings['GRAFANA_PORT']}/grafana/",
    }
    write(layout.record, json.dumps(record, indent=2) + "\n")
    return record


def link(path: Path, target: Path) -> None:
    """Point a link somewhere, replacing it in one step."""
    new = path.with_name(path.name + ".new")
    new.unlink(missing_ok=True)
    new.symlink_to(target)
    new.replace(path)


def write(path: Path, text: str, mode: int = 0o600) -> None:
    new = path.with_name(path.name + ".new")
    new.write_text(text, encoding="utf-8")
    new.chmod(mode)
    new.replace(path)


def free_port(first: int) -> int:
    """The first port from `first` that nothing on this Mac uses."""
    for port in range(first, first + 100):
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                continue  # answers, whichever address it listens on
        with socket.socket() as probe:
            # As servers do: connections that closed a moment ago don't count.
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
        return port
    raise SystemExit(f"No free port from {first} to {first + 99}.")


def replace_old_drain(layout: Layout, allowed: bool, ctl: Launchctl) -> None:
    """An earlier automatic drain copies to a server. Two set-ups would compete for the band."""
    agent = layout.agents / f"{OLD_DRAIN}.plist"
    config = layout.drain_config
    to_server = config.exists() and json.loads(config.read_text(encoding="utf-8")).get("host")
    if not (agent.exists() or to_server):
        return
    if not allowed:
        raise SystemExit("This Mac drains to a server. Use --replace-drain to replace that.")
    ctl(["bootout", f"{domain()}/{OLD_DRAIN}"])
    agent.unlink(missing_ok=True)
    if config.exists():
        old = config.with_name("auto-drain-config.server.json")
        config.replace(old)
        print(f"The configuration of the old automatic drain is kept in {old}")


def write_drain_config(layout: Layout, whoop_app: bool) -> None:
    """For scripts/auto_drain.py. Restore puts the band's sync position back after a drain, so
    the WHOOP app still gets the same history; without the app it has no use."""
    if layout.drain_config.exists():
        return
    config = {
        "repo": str(layout.program),
        "python": ".venv/bin/python",
        "captures_dir": str(layout.captures),
        "restore": whoop_app,
    }
    write(layout.drain_config, json.dumps(config, indent=2) + "\n")


def set_whoop_app(layout: Layout, used: bool) -> None:
    """Whether the WHOOP app is still used with this band; see `write_drain_config`."""
    config = json.loads(layout.drain_config.read_text(encoding="utf-8"))
    write(layout.drain_config, json.dumps({**config, "restore": used}, indent=2) + "\n")


def write_command(layout: Layout) -> None:
    layout.command.parent.mkdir(parents=True, exist_ok=True)
    python = shlex.quote(str(layout.python))
    write(layout.command, f'#!/bin/sh\nexec {python} -m tether.mac "$@"\n', 0o755)


def place_app(layout: Layout, program: Path) -> None:
    """Put a version's app in ~/Applications, or remove the app if that version has none."""
    quit_app(layout)
    source = program / layout.app.name
    if source.exists():
        layout.app.parent.mkdir(exist_ok=True)
        new = layout.app.with_name(".Tether.app.new")
        shutil.rmtree(new, ignore_errors=True)
        shutil.copytree(source, new, symlinks=True)
        shutil.rmtree(layout.app, ignore_errors=True)
        new.rename(layout.app)
    else:
        shutil.rmtree(layout.app, ignore_errors=True)


def quit_app(layout: Layout) -> None:
    pattern = str(layout.app / "Contents" / "MacOS" / "Tether")
    subprocess.run(["/usr/bin/pkill", "-f", pattern], check=False)  # noqa: S603


def remove_app(layout: Layout) -> None:
    quit_app(layout)
    program = layout.app / "Contents" / "MacOS" / "Tether"
    if program.exists():  # it takes back its login item and preferences itself
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run([program, "--remove-traces"], check=False, timeout=15)  # noqa: S603
    shutil.rmtree(layout.app, ignore_errors=True)


def open_app(layout: Layout) -> bool:
    """In the background. It can fail without harm: nobody may be logged in at the screen."""
    if not layout.app.exists():
        return False
    command = ["/usr/bin/open", "-g", str(layout.app)]
    return subprocess.run(command, capture_output=True, check=False).returncode == 0  # noqa: S603


def wait_until_up(url: str, seconds: float = START_SECONDS, version: str | None = None) -> bool:
    """Whether the api answers in time, from its database, and as `version` if given."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/api/today", timeout=5) as answer:  # noqa: S310
                if version in (None, json.load(answer).get("version")):
                    return True
        except (OSError, ValueError):
            pass
        time.sleep(1)
    return False


def uninstall(
    layout: Layout, ask: Ask, *, delete_data: bool | None = None, ctl: Launchctl = launchctl
) -> bool:
    """Remove Tether. `delete_data` None: ask. Deleting also needs the word typed. False if
    the answer was not to go on; nothing is changed then."""
    if draining(layout):
        raise SystemExit("A drain is running. Wait for it to finish, then run this again.")
    if delete_data is None:
        delete_data = ask("Keep your data for a later install? [Y/n] ").strip().lower() in (
            "n",
            "no",
        )
    if delete_data:
        print(
            f"This deletes everything in {layout.root}: the recordings from the band, the\n"
            "database and the settings. The band itself holds only about three weeks."
        )
        if ask("Type delete to go on: ").strip() != "delete":
            print("Nothing was changed.")
            return False
    backups = backup_folder(layout)
    words = sorted((layout.root / "recovery-words").glob("*.txt")) if delete_data else []
    opened_by = {path.stem: path.read_text(encoding="utf-8").strip() for path in words}
    stop(ctl)
    for name in AGENTS:
        (layout.agents / f"{label(name)}.plist").unlink(missing_ok=True)
    layout.command.unlink(missing_ok=True)
    remove_app(layout)
    if delete_data:
        shutil.rmtree(layout.root)
        shutil.rmtree(layout.logs, ignore_errors=True)
    else:
        layout.program.unlink(missing_ok=True)
        layout.record.unlink(missing_ok=True)
        shutil.rmtree(layout.root / "releases", ignore_errors=True)
        print(f"Your data is still in {layout.root}")
    if backups:
        print(f"Your backups were left: {backups}")
    if opened_by:
        print("Save these recovery words now. Nobody can open the backups without them:")
        for name, text in opened_by.items():
            print(f"  {name}: {text.replace('-', ' ')}")
    print(
        "Homebrew's packages were left. If nothing else uses them:\n"
        "  brew uninstall postgresql@16 grafana uv" + (" age" if backups else "")
    )
    return True


def backup_folder(layout: Layout) -> str | None:
    """Where `tether-mac backup` copies to, if it is on."""
    try:
        config = json.loads((layout.root / "backup-config.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    return str(config["folder"])


def draining(layout: Layout) -> bool:
    """Whether scripts/auto_drain.py holds its lock."""
    lock = layout.root / "drain.lock"
    if not lock.exists():
        return False
    with lock.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def on_path(folder: Path) -> bool:
    return str(folder) in os.environ.get("PATH", "").split(os.pathsep)
