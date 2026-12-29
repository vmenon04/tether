"""Which part of tether may import which. The rules and their reasons are in issue #81.

Read from the source, so an import inside a function counts too.
"""

from __future__ import annotations

import ast
import sys
from graphlib import TopologicalSorter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent / "src" / "tether"

# Every package or module directly under src/tether, and the others it may import.
MAY_IMPORT: dict[str, set[str]] = {
    "protocol": set(),
    "capture": {"protocol"},
    "band": {"protocol", "capture"},
    "firmware": set(),
    "pipeline": {"protocol", "capture", "models", "db"},
    "db": set(),
    "models": set(),
    "log": set(),
    "config": {"db"},
    "notify": {"config"},
    "health": {"config", "db", "notify"},
    "setup_db": {"pipeline", "config", "db", "models"},
    "api": {"pipeline", "config", "db", "log"},
    "mac": set(),  # starts the other programs, never imports them
    "worker": {"pipeline", "health", "config", "db", "log"},
    "cli": {
        "band",
        "firmware",
        "capture",
        "pipeline",
        "protocol",
        "config",
        "db",
        "log",
        "setup_db",
    },
}
# These work with nothing installed but Python. bleak is checked on its own below.
STANDARD_LIBRARY_ONLY = ("protocol", "capture", "band", "firmware", "mac")


def imports(source: str) -> set[str]:
    """Every module or name imported by absolute path, e.g. `tether.band.commands.ALLOWED`."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            found |= {f"{node.module}.{alias.name}" for alias in node.names}
    return found


def parts(names: set[str]) -> set[str]:
    """The parts of tether among some imports: `tether.band.commands` is `band`."""
    return {name.split(".")[1] for name in names if name.startswith("tether.")}


def files(part: str) -> list[Path]:
    return sorted((ROOT / part).rglob("*.py")) or [ROOT / f"{part}.py"]


def imports_of(part: str) -> set[str]:
    return {name for path in files(part) for name in imports(path.read_text(encoding="utf-8"))}


def importing(name: str) -> set[str]:
    """The files that import something called `name`, wherever it comes from."""
    return {
        str(path.relative_to(ROOT))
        for path in ROOT.rglob("*.py")
        if any(name in found.split(".") for found in imports(path.read_text(encoding="utf-8")))
    }


def test_every_part_has_a_rule() -> None:
    present = {p.stem for p in ROOT.glob("*.py")} | {p.parent.name for p in ROOT.glob("*/*.py")}
    assert present - {"__init__"} == set(MAY_IMPORT)


@pytest.mark.parametrize("part", MAY_IMPORT)
def test_a_part_imports_only_what_it_may(part: str) -> None:
    assert parts(imports_of(part)) - {part} <= MAY_IMPORT[part]


def test_the_rules_allow_no_circle() -> None:
    list(TopologicalSorter(MAY_IMPORT).static_order())  # raises CycleError


@pytest.mark.parametrize("part", STANDARD_LIBRARY_ONLY)
def test_device_and_file_code_needs_no_installed_package(part: str) -> None:
    packages = {name.split(".")[0] for name in imports_of(part)}
    assert packages - sys.stdlib_module_names <= {"tether", "bleak"}


def test_only_the_command_module_builds_frames() -> None:
    assert importing("build_frame") == {"band/commands.py"}


def test_only_the_live_firmware_module_can_build_the_install() -> None:
    assert importing("build_firmware_commit") == {"band/firmware_live.py"}


def test_the_session_has_no_firmware_method() -> None:
    from tether.band.session import Session

    assert not [name for name in vars(Session) if "firmware" in name]


def test_only_the_connection_module_imports_bleak() -> None:
    assert importing("bleak") == {"band/connection.py"}


def test_the_server_command_line_takes_only_the_offline_plan_from_the_band_side() -> None:
    cli = {name for name in imports_of("cli") if "band" in parts({name})}
    assert cli == {
        "tether.band.firmware_stage.plan_stage",
        "tether.band.firmware_stage.summarize_plan",
    }


def test_imports_inside_functions_count() -> None:
    source = "def f():\n    from tether.band import commands\n    import tether.db\n"
    assert parts(imports(source)) == {"band", "db"}
