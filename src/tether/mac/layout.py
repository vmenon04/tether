"""Where a Mac install keeps its files, and its settings."""

from __future__ import annotations

import os
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

DATABASE = "tether"  # the database and the role that owns it
# macOS allows 103 bytes for a socket's path; Postgres names it .s.PGSQL.<port>.
SOCKET_NAME = ".s.PGSQL.5432"
SOCKET_LIMIT = 103


@dataclass(frozen=True)
class Layout:
    home: Path
    brew: Path = Path("/opt/homebrew")

    @property
    def root(self) -> Path:
        return self.home / "Library" / "Application Support" / "tether"

    @property
    def logs(self) -> Path:
        return self.home / "Library" / "Logs" / "tether"

    @property
    def agents(self) -> Path:
        return self.home / "Library" / "LaunchAgents"

    @property
    def program(self) -> Path:
        """The version in use: a link to a folder in `releases/`."""
        return self.root / "current"

    @property
    def python(self) -> Path:
        return self.program / ".venv" / "bin" / "python"

    @property
    def captures(self) -> Path:
        return self.root / "captures"

    @property
    def cluster(self) -> Path:
        return self.root / "postgres"

    @property
    def run(self) -> Path:
        """Postgres's socket and the migration lock."""
        return self.root / "run"

    @property
    def grafana(self) -> Path:
        return self.root / "grafana"

    @property
    def settings(self) -> Path:
        return self.root / "tether.env"

    @property
    def record(self) -> Path:
        """Version and addresses, for the menu-bar app."""
        return self.root / "install.json"

    @property
    def drain_config(self) -> Path:
        """As `folders` in scripts/auto_drain.py has it."""
        return self.root / "auto-drain-config.json"

    @property
    def app(self) -> Path:
        """The menu-bar app."""
        return self.home / "Applications" / "Tether.app"

    @property
    def command(self) -> Path:
        return self.home / ".local" / "bin" / "tether-mac"

    def postgres_program(self, name: str) -> str:
        return str(self.brew / "opt" / "postgresql@16" / "bin" / name)

    @property
    def grafana_home(self) -> Path:
        return self.brew / "opt" / "grafana" / "share" / "grafana"

    @property
    def grafana_program(self) -> str:
        return str(self.brew / "opt" / "grafana" / "bin" / "grafana")

    def make_folders(self) -> None:
        length = len(os.fsencode(self.run / SOCKET_NAME))
        if length > SOCKET_LIMIT:
            raise SystemExit(
                f"The home folder's path is too long for a Postgres socket ({length} bytes, "
                f"the limit is {SOCKET_LIMIT}): {self.run / SOCKET_NAME}"
            )
        for folder in (self.root, self.logs, self.captures, self.run, self.grafana):
            folder.mkdir(parents=True, exist_ok=True)
            folder.chmod(0o700)
        self.agents.mkdir(parents=True, exist_ok=True)


def read_settings(path: Path) -> dict[str, str]:
    """NAME=value lines. The value is everything after the first `=`, taken literally."""
    found = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            name, separator, value = line.partition("=")
            if not separator:
                raise SystemExit(f"{path}: not a NAME=value line: {name.split()[0]}")
            found[name.strip()] = value.strip()
    return found


def local_timezone(link: Path = Path("/etc/localtime")) -> str:
    """The Mac's own time zone, which it keeps as a link into the zone database."""
    _, found, name = str(link.readlink()).partition("zoneinfo/")
    if not found:
        raise SystemExit("Could not read this Mac's time zone. Pass --timezone.")
    return name


def write_settings(layout: Layout, chosen: Mapping[str, str]) -> dict[str, str]:
    """Create the settings file, or add what it lacks. Passwords are generated once; what is
    there already stays, unless `chosen` changes it."""
    existing = read_settings(layout.settings) if layout.settings.exists() else {}
    settings = {
        "POSTGRES_PASSWORD": secrets.token_hex(24),
        "GRAFANA_DB_PASSWORD": secrets.token_hex(24),
        "GRAFANA_ADMIN_PASSWORD": secrets.token_hex(24),
        "API_PORT": "8000",
        "GRAFANA_PORT": "3001",
        **existing,
        **chosen,
    }
    if "LOCAL_TIMEZONE" not in settings:
        settings["LOCAL_TIMEZONE"] = local_timezone()
    if settings != existing:
        text = "# Tether's settings and passwords. Restart Tether after changing them.\n"
        text += "".join(f"{name}={value}\n" for name, value in settings.items())
        # Created readable only by its owner, and replaced whole.
        new = layout.settings.with_suffix(".new")
        new.unlink(missing_ok=True)
        with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
            file.write(text)
        new.replace(layout.settings)
    return settings
