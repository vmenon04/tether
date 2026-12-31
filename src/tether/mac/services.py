"""The four services: what each one runs, with which environment."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from tether.mac.layout import DATABASE, Layout

# In the order they start. Nothing depends on the order: api and worker wait for Postgres.
SERVICES = ("postgres", "api", "worker", "grafana")
# launchd also runs `trim-logs` once a day.
TRIMMER = "logs"
AGENTS = (*SERVICES, TRIMMER)


def label(service: str) -> str:
    return f"local.tether.{service}"


@dataclass(frozen=True)
class Program:
    command: list[str]
    env: dict[str, str]


def app_env(layout: Layout, settings: Mapping[str, str]) -> dict[str, str]:
    """For api, worker and the migrations: the settings file, and what follows from the
    layout, which wins."""
    grafana = f"http://localhost:{settings['GRAFANA_PORT']}/grafana/"
    return {
        # Captures are written on this Mac, so new nights can appear within a minute or two.
        "CAPTURE_POLL_MINUTES": "1",
        "CAPTURE_SETTLE_SECONDS": "20",
        **settings,
        "POSTGRES_HOST": str(layout.run),
        "POSTGRES_USER": DATABASE,
        "POSTGRES_DB": DATABASE,
        "CAPTURES_DIR": str(layout.captures),
        "GRAFANA_URL": grafana,
        "ALLOWED_HOSTS": "localhost",
        "PYTHONUNBUFFERED": "1",
    }


def grafana_env(layout: Layout, settings: Mapping[str, str]) -> dict[str, str]:
    """As compose.yaml sets it, with this Mac's paths and only the passwords it needs."""
    shipped = layout.program / "grafana"
    return {
        "GF_SERVER_HTTP_ADDR": "127.0.0.1",
        "GF_SERVER_HTTP_PORT": settings["GRAFANA_PORT"],
        "GF_SERVER_DOMAIN": "localhost",
        "GF_SERVER_ENFORCE_DOMAIN": "true",
        "GF_SERVER_ROOT_URL": f"http://localhost:{settings['GRAFANA_PORT']}/grafana/",
        "GF_SERVER_SERVE_FROM_SUB_PATH": "true",
        "GF_SECURITY_ADMIN_PASSWORD": settings["GRAFANA_ADMIN_PASSWORD"],
        "GF_USERS_ALLOW_SIGN_UP": "false",
        "GF_ANALYTICS_REPORTING_ENABLED": "false",
        "GF_ANALYTICS_CHECK_FOR_UPDATES": "false",
        "GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES": "false",
        "GF_PLUGINS_PREINSTALL_DISABLED": "true",  # else it downloads plugins when it starts
        "GF_PLUGINS_PUBLIC_KEY_RETRIEVAL_DISABLED": "true",
        "GF_NEWS_NEWS_FEED_ENABLED": "false",
        "GF_SECURITY_DISABLE_GRAVATAR": "true",
        "GF_AUTH_ANONYMOUS_ENABLED": "true",
        "GF_AUTH_ANONYMOUS_ORG_ROLE": "Viewer",
        "GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH": str(
            shipped / "dashboards" / "band-health.json"
        ),
        "GF_PATHS_DATA": str(layout.grafana),
        "GF_PATHS_LOGS": str(layout.logs),
        "GF_PATHS_PLUGINS": str(layout.grafana / "plugins"),
        "GF_PATHS_PROVISIONING": str(shipped / "provisioning"),
        "GF_LOG_MODE": "console",  # launchd writes it to grafana.log
        "TETHER_DB_NAME": DATABASE,
        "TETHER_DB_ADDRESS": str(layout.run),
        "TETHER_DASHBOARDS_PATH": str(shipped / "dashboards"),
        "GRAFANA_DB_PASSWORD": settings["GRAFANA_DB_PASSWORD"],
    }


def program(service: str, layout: Layout, settings: Mapping[str, str]) -> Program:
    python = str(layout.python)
    if service == "postgres":
        return Program(
            [
                layout.postgres_program("postgres"),
                *("-D", str(layout.cluster)),
                *("-c", "listen_addresses="),  # no network port at all
                *("-c", f'unix_socket_directories="{layout.run}"'),
                *("-c", "unix_socket_permissions=0700"),
            ],
            {"LC_ALL": "en_US.UTF-8"},  # without a locale, Postgres refuses to start on a Mac
        )
    if service == "api":
        app = ["-m", "uvicorn", "tether.api.app:create_app", "--factory"]
        listen = ["--host", "127.0.0.1", "--port", settings["API_PORT"]]
        return Program([python, *app, *listen], app_env(layout, settings))
    if service == "worker":
        return Program([python, "-m", "tether.worker.main"], app_env(layout, settings))
    if service == "grafana":
        home = str(layout.grafana_home)
        return Program(
            [layout.grafana_program, "server", "--homepath", home, "--packaging=brew"],
            grafana_env(layout, settings),
        )
    raise ValueError(service)


def agent(name: str, layout: Layout) -> dict[str, Any]:
    """The launchd agent. It names no setting and no password: the launcher reads those."""
    log = str(layout.logs / f"{name}.log")
    tether_mac = [str(layout.python), "-m", "tether.mac"]
    if name == TRIMMER:
        return {
            "Label": label(name),
            "ProgramArguments": [*tether_mac, "trim-logs"],
            "StartInterval": 24 * 60 * 60,
            "StandardOutPath": log,
            "StandardErrorPath": log,
        }
    return {
        "Label": label(name),
        "ProgramArguments": [*tether_mac, "run", name],
        "WorkingDirectory": str(layout.program),
        "RunAtLoad": True,
        "KeepAlive": True,
        "ExitTimeOut": 60,
        "Umask": 0o077,
        "StandardOutPath": log,
        "StandardErrorPath": log,
    }


def base_env(home: Layout) -> dict[str, str]:
    """What every program gets besides its own: nothing else is inherited, so a variable set
    for some other program (DATABASE_URL, GF_...) can't reach Tether."""
    kept = {name: os.environ[name] for name in ("USER", "LOGNAME", "TMPDIR") if name in os.environ}
    return {**kept, "HOME": str(home.home), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}
