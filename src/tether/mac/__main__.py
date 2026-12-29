"""`tether-mac`: Tether on a Mac without Docker. `install` is the last step of
scripts/install_mac.sh; `run` and `trim-logs` are what the launchd agents call."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from tether.mac.install import Answers, install, on_path, uninstall, wait_until_up
from tether.mac.launcher import run_service
from tether.mac.layout import Layout
from tether.mac.services import SERVICES
from tether.mac.setup import start, state, stop, trim_logs


def finish_install(layout: Layout, answers: Answers) -> int:
    # Run from the new version's own folder: releases/<version>/.venv/bin/python.
    record = install(layout, Path(sys.prefix).resolve().parent, answers)
    print("Starting Tether")
    url = str(record["api_url"])
    if not wait_until_up(url):
        print(f"Tether did not start. See the logs in {layout.logs}", file=sys.stderr)
        return 1
    print(f"\nTether {record['version']} is running: {url}")
    print(f"Dashboards: {record['grafana_url']}")
    command = "tether-mac" if on_path(layout.command.parent) else str(layout.command)
    print(f"To stop or remove it: {command} --help")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tether-mac", description="Tether on this Mac.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="what launchd says about each service")
    commands.add_parser("start", help="start the services, now and at every login")
    commands.add_parser("stop", help="stop the services until the next `start`")
    removing = commands.add_parser("uninstall", help="remove Tether; asks whether to keep the data")
    data = removing.add_mutually_exclusive_group()
    data.add_argument("--keep-data", dest="delete_data", action="store_false", default=None)
    data.add_argument("--delete-data", dest="delete_data", action="store_true", default=None)
    installing = commands.add_parser("install", help="used by the installer")
    installing.add_argument("--timezone", help="the zone that defines a day (default: this Mac's)")
    installing.add_argument("--age", type=int, help="estimates the maximum heart rate, for Strain")
    installing.add_argument("--whoop-app", action="store_true")
    installing.add_argument("--replace-drain", action="store_true")
    running = commands.add_parser("run", help="used by launchd: run one service")
    running.add_argument("service", choices=SERVICES)
    commands.add_parser("trim-logs", help="used by launchd: empty logs that have grown large")
    args = parser.parse_args(argv)

    layout = Layout(Path.home())
    if args.command == "run":
        return run_service(args.service, layout)
    if args.command == "install":
        answers = Answers(args.timezone, args.age, args.whoop_app, args.replace_drain)
        return finish_install(layout, answers)
    if args.command == "uninstall":
        return 0 if uninstall(layout, input, delete_data=args.delete_data) else 1
    if args.command == "trim-logs":
        trim_logs(layout)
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
