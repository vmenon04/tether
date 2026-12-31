"""`tether-mac`: Tether on a Mac without Docker. `install` is the last step of
scripts/install_mac.sh, or `switch` if another version is installed; `run` and `trim-logs`
are what the launchd agents call."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from tether.mac import backup, restore
from tether.mac.install import (
    Answers,
    install,
    on_path,
    open_app,
    set_whoop_app,
    uninstall,
    wait_until_up,
)
from tether.mac.launcher import run_service
from tether.mac.layout import Layout
from tether.mac.services import SERVICES
from tether.mac.setup import start, state, stop, trim_logs
from tether.mac.update import check_for_update, record_url, update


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
    if open_app(layout):
        print("The Tether icon in the menu bar shows your numbers.")
    command = "tether-mac" if on_path(layout.command.parent) else str(layout.command)
    print(f"To stop or remove it: {command} --help")
    return 0


def finish_update(layout: Layout) -> int:
    program = Path(sys.prefix).resolve().parent
    updated = update(layout, program)
    open_app(layout)
    if not updated:
        return 1
    print(f"\nTether {program.name} is running: {record_url(layout)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tether-mac", description="Tether on this Mac.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="what launchd says about each service")
    commands.add_parser("start", help="start the services, now and at every login")
    commands.add_parser("stop", help="stop the services until the next `start`")
    commands.add_parser("update", help="move to the newest release; asks GitHub which that is")
    removing = commands.add_parser("uninstall", help="remove Tether; asks whether to keep the data")
    data = removing.add_mutually_exclusive_group()
    data.add_argument("--keep-data", dest="delete_data", action="store_false", default=None)
    data.add_argument("--delete-data", dest="delete_data", action="store_true", default=None)
    whoop = commands.add_parser(
        "whoop-app", help="say if you still use the WHOOP app with the band"
    )
    whoop.add_argument("used", choices=("yes", "no"))
    backing = commands.add_parser("backup", help="copy the recordings, encrypted, to a folder")
    backing.add_argument(
        "action",
        choices=("now", "on", "off", "status", "words", "keep-words"),
        nargs="?",
        default="now",
    )
    backing.add_argument("folder", type=Path, nargs="?", help="with `on`: where backups go")
    backing.add_argument(
        "--keep-words",
        action="store_true",
        help="with `on`: put the recovery words in the folder too, so it opens without them",
    )
    backing.add_argument("--json", action="store_true", help="with `on`: used by the app")
    restoring = commands.add_parser("restore", help="bring recordings back from a backup")
    restoring.add_argument("folder", type=Path, help="where the backup is")
    restoring.add_argument("--json", action="store_true", help="used by the app")
    installing = commands.add_parser("install", help="used by the installer")
    installing.add_argument("--timezone", help="the zone that defines a day (default: this Mac's)")
    installing.add_argument("--age", type=int, help="estimates the maximum heart rate, for Strain")
    installing.add_argument("--whoop-app", action="store_true")
    installing.add_argument("--replace-drain", action="store_true")
    commands.add_parser("switch", help="used by the installer: update to this version")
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
    if args.command == "switch":
        return finish_update(layout)
    if args.command == "update":
        return check_for_update(layout)
    if args.command == "uninstall":
        return 0 if uninstall(layout, input, delete_data=args.delete_data) else 1
    if args.command == "backup":
        return backup.command(
            layout, args.action, args.folder, keep_words=args.keep_words, as_json=args.json
        )
    if args.command == "restore":
        return restore.command(layout, args.folder, input, as_json=args.json)
    if args.command == "whoop-app":
        set_whoop_app(layout, args.used == "yes")
    elif args.command == "trim-logs":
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
