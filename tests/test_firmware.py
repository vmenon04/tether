import json
from pathlib import Path

from typer.testing import CliRunner

from tether.cli import app
from tether.firmware import (
    SHOWN_STRINGS,
    VERSION,
    compare_images,
    inspect_image,
    read_image,
)


def test_version_is_never_a_prefix_of_a_longer_number() -> None:
    assert VERSION.findall("fw 50.44.1.0, sdk 12.0.6.") == ["50.44.1.0", "12.0.6"]
    assert VERSION.findall("50.44.1.0w 1.2.3.4.5 v9.9.9") == []


def test_inspect_reports_identity_versions_and_markers(tmp_path: Path) -> None:
    path = tmp_path / "sample.zbin"
    path.write_bytes(
        b"opaque\x00WG50_r45\x00maverick\x00BLE: Stored certificate is valid\x0050.44.1.0\x00\x00"
        + "wide string".encode("utf-16le")
    )
    result = inspect_image(read_image(path))
    assert result["size_bytes"] == path.stat().st_size
    assert result["container"] == "unknown"
    assert result["versions_in_strings"] == ["50.44.1.0"]
    assert set(result["markers"]) == {"WG50_r45", "maverick", "certificate"}
    assert "wide string" in result["strings"]


def test_compare_sees_differences_past_the_shown_strings(tmp_path: Path) -> None:
    shared = b"\x00".join(b"shared-%05d" % i for i in range(SHOWN_STRINGS * 2))
    left, right = tmp_path / "left.bin", tmp_path / "right.bin"
    left.write_bytes(shared + b"\x00build 50.43.2.0")
    right.write_bytes(shared + b"\x00build 50.44.1.0\x00Lock state determined")
    diff = compare_images(read_image(left), read_image(right))
    assert diff["same_sha256"] is False
    assert diff["versions_only_left"] == ["50.43.2.0"]
    assert diff["versions_only_right"] == ["50.44.1.0"]
    assert diff["strings_only_left"] == ["build 50.43.2.0"]
    assert diff["strings_only_right"] == ["Lock state determined", "build 50.44.1.0"]


def test_cli_prints_json_and_refuses_a_missing_file(tmp_path: Path) -> None:
    path = tmp_path / "image.bin"
    path.write_bytes(b"PK\x03\x04 hello there")
    runner = CliRunner()
    ok = runner.invoke(app, ["firmware", "inspect", str(path)])
    assert ok.exit_code == 0
    assert json.loads(ok.output)["container"] == "ZIP archive"
    missing = runner.invoke(app, ["firmware", "compare", str(path), str(tmp_path / "nope")])
    assert missing.exit_code != 0
