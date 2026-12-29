"""Run Tether's services on a Mac without Docker.

python -m tether.mac prepare   # folders, settings, an empty database, launchd agents
python -m tether.mac start     # start the services, now and at every login
python -m tether.mac stop
python -m tether.mac status
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from tether.mac.launcher import run_service
from tether.mac.layout import Layout
from tether.mac.services import SERVICES
from tether.mac.setup import prepare, start, state, stop

# Option of `prepare` -> the setting it writes.
OPTIONS = {
    "timezone": "LOCAL_TIMEZONE",
    "hr_max": "HR_MAX_ESTIMATE",
    "api_port": "API_PORT",
    "grafana_port": "GRAFANA_PORT",
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tether-mac", description="Tether's services on a Mac.")
    commands = parser.add_subparsers(dest="command", required=True)
    preparing = commands.add_parser("prepare", help="create folders, settings and the database")
    preparing.add_argument("--timezone", help="the zone that defines a day (default: this Mac's)")
    preparing.add_argument("--hr-max", type=int, help="estimated maximum heart rate, for Strain")
    preparing.add_argument("--api-port", type=int)
    preparing.add_argument("--grafana-port", type=int)
    commands.add_parser("start", help="start the services, now and at every login")
    commands.add_parser("stop", help="stop the services until the next `start`")
    commands.add_parser("status", help="what launchd says about each service")
    running = commands.add_parser("run", help="run one service here, as its launchd agent does")
    running.add_argument("service", choices=SERVICES)
    args = parser.parse_args(argv)

    layout = Layout(Path.home())
    if args.command == "run":
        return run_service(args.service, layout)
    if args.command == "prepare":
        given = {setting: getattr(args, option) for option, setting in OPTIONS.items()}
        prepare(layout, {name: str(value) for name, value in given.items() if value is not None})
    elif args.command == "start":
        start(layout)
    elif args.command == "stop":
        stop()
    else:
        for service in SERVICES:
            print(f"{service}: {state(service)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
