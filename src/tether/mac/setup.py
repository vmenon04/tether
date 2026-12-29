"""Creates what the services need, and loads and unloads their launchd agents. Every step can
be repeated: what exists already is kept."""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Collection, Mapping
from pathlib import Path

from tether.mac.layout import DATABASE, Layout, write_settings
from tether.mac.services import AGENTS, agent, base_env, label

LOG_LIMIT_BYTES = 10_000_000
STOP_WAIT_SECONDS = 70.0  # a little over the agents' ExitTimeOut

# Runs a launchctl command; returns its exit code and what it printed.
type Launchctl = Callable[[list[str]], tuple[int, str]]


def launchctl(arguments: list[str]) -> tuple[int, str]:
    done = subprocess.run(  # noqa: S603
        ["/bin/launchctl", *arguments], capture_output=True, text=True, check=False
    )
    return done.returncode, done.stdout + done.stderr


def prepare(layout: Layout, chosen: Mapping[str, str]) -> None:
    """Folders, settings, an empty database and the agents' files. Starts nothing."""
    layout.make_folders()
    settings = write_settings(layout, chosen)
    create_cluster(layout, settings["POSTGRES_PASSWORD"])
    for service in AGENTS:
        with (layout.agents / f"{label(service)}.plist").open("wb") as file:
            plistlib.dump(agent(service, layout), file)


def create_cluster(layout: Layout, password: str) -> None:
    """Tether's own Postgres data. Built beside its final place and renamed, so a half-made
    one is never used."""
    if layout.cluster.exists():
        return
    new = layout.root / "postgres.new"
    if new.exists():  # left by a run that was interrupted; it never held data
        shutil.rmtree(new)
    env = {**base_env(layout), "LC_ALL": "en_US.UTF-8"}
    with tempfile.NamedTemporaryFile("w", dir=layout.root) as secret:  # readable only by you
        secret.write(password)
        secret.flush()
        run(
            [
                layout.postgres_program("initdb"),
                *("-D", str(new), "-U", DATABASE, "--pwfile", secret.name),
                *("--auth=scram-sha-256", "--encoding=UTF8", "--locale=en_US.UTF-8"),
            ],
            env,
        )
    # Single-user mode needs no running server.
    single = [layout.postgres_program("postgres"), "--single", "-D", str(new), "postgres"]
    run(single, env, f"CREATE DATABASE {DATABASE}\n")
    new.rename(layout.cluster)


def run(command: list[str], env: dict[str, str], text: str = "") -> None:
    done = subprocess.run(  # noqa: S603
        command, env=env, input=text, capture_output=True, text=True, check=False
    )
    # Single-user Postgres exits 0 even when a statement fails.
    if done.returncode != 0 or "ERROR:" in done.stderr:
        name = Path(command[0]).name
        raise SystemExit(f"{name} failed ({done.returncode}):\n{done.stderr.strip()}")


def domain() -> str:
    return f"gui/{os.getuid()}"


def loaded(service: str, ctl: Launchctl = launchctl) -> bool:
    return ctl(["print", f"{domain()}/{label(service)}"])[0] == 0


def start(layout: Layout, ctl: Launchctl = launchctl, names: Collection[str] = AGENTS) -> None:
    """Load every agent that isn't loaded. They then start at every login too."""
    for service in names:
        if loaded(service, ctl):
            continue
        path = str(layout.agents / f"{label(service)}.plist")
        code, output = ctl(["bootstrap", domain(), path])
        if code != 0:
            raise SystemExit(f"launchd did not start {service}: {output.strip()}")


def stop(
    ctl: Launchctl = launchctl,
    wait: Callable[[float], None] = time.sleep,
    names: Collection[str] = AGENTS,
) -> None:
    """Unload the agents, Postgres last, and wait until each is gone: launchd returns before
    the program has ended, and can't load an agent that is still leaving."""
    for service in sorted(names, key=lambda name: name == "postgres"):
        if not loaded(service, ctl):
            continue
        ctl(["bootout", f"{domain()}/{label(service)}"])
        waited = 0.0
        while loaded(service, ctl):
            if waited >= STOP_WAIT_SECONDS:
                raise SystemExit(f"{service} did not stop.")
            wait(0.5)
            waited += 0.5


def state(service: str, ctl: Launchctl = launchctl) -> str:
    """launchd's word for it, such as "running", or "not loaded"."""
    code, output = ctl(["print", f"{domain()}/{label(service)}"])
    if code != 0:
        return "not loaded"
    for line in output.splitlines():
        name, _, value = line.strip().partition(" = ")
        if name == "state":
            return value
    return "unknown"


def trim_logs(layout: Layout, limit: int = LOG_LIMIT_BYTES) -> None:
    """Empty each log over the limit, keeping its contents as `<name>.log.1`. The file itself
    stays: launchd and the programs hold it open, and append to it."""
    for log in sorted(layout.logs.glob("*.log")):
        if log.stat().st_size > limit:
            shutil.copy2(log, log.with_name(log.name + ".1"))
            os.truncate(log, 0)
