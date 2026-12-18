"""Offline inspection of firmware image files. Reads a file on disk; never talks to the band.

A string found in an image shows that the text is in the file, not that the code behind it
runs, is enabled, or is reachable. Nothing here parses, decompresses or verifies a vendor
container, and nothing builds or sends a firmware command (see `band/commands.py:NEVER`).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_STRING_CHARS = 256
MAX_STRINGS = 20_000
SHOWN_STRINGS = 200
ASCII_RUN = re.compile(rb"[ -~]{5,}")
UTF16LE_RUN = re.compile(rb"(?:[ -~]\x00){5,}")
# The lookarounds stop a match inside a longer number: "50.44.1.0x" yields nothing, not 50.44.1.
VERSION = re.compile(r"(?<![\w.])\d{1,3}\.\d{1,3}\.\d{1,3}(?:\.\d{1,3})?(?!\w|\.\d)")

# Public container formats only; a vendor format such as .zbin stays unknown.
MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"\x7fELF", "ELF executable"),
    (b"PK\x03\x04", "ZIP archive"),
    (b"\x1f\x8b", "gzip stream"),
    (b"BZh", "bzip2 stream"),
    (b"\xfd7zXZ\x00", "XZ stream"),
    (b"\x28\xb5\x2f\xfd", "Zstandard stream"),
    (b"UF2\n", "UF2 family image"),
)

# Text this project has seen from the band (hardware, Memfault software type, console
# lines behind issue #68). Matched case-insensitively.
MARKERS = (
    "WG50_r45",
    "maverick",
    "certificate",
    "Lock state",
    "hello_lock_timeout",
    "RTC timestamp",
    "SDK",
)

LIMITATIONS = (
    "String matches do not establish executable feature support or runtime behaviour.",
    "No vendor container parsing, decompression or signature verification was done.",
    "A SHA-256 digest identifies these bytes; it does not authenticate the publisher.",
)


@dataclass(frozen=True)
class Image:
    name: str
    size_bytes: int
    sha256: str
    container: str
    strings: tuple[str, ...]

    @property
    def versions(self) -> list[str]:
        return sorted({v for s in self.strings for v in VERSION.findall(s)})

    def markers(self) -> dict[str, list[str]]:
        found = {
            marker: [s for s in self.strings if marker.casefold() in s.casefold()][:20]
            for marker in MARKERS
        }
        return {marker: hits for marker, hits in found.items() if hits}


def _strings(data: bytes) -> tuple[str, ...]:
    """Printable ASCII runs, then UTF-16LE runs, deduplicated, at most MAX_STRINGS in all."""
    found: dict[str, None] = {}
    runs = [(m.group(), "ascii") for m in ASCII_RUN.finditer(data)]
    runs += [(m.group(), "utf-16le") for m in UTF16LE_RUN.finditer(data)]
    for raw, encoding in runs:
        value = raw.decode(encoding, errors="ignore").strip()[:MAX_STRING_CHARS]
        if value:
            found[value] = None
            if len(found) >= MAX_STRINGS:
                break
    return tuple(found)


def read_image(path: Path) -> Image:
    if not path.is_file():
        raise FileNotFoundError(f"not a file: {path}")
    data = path.read_bytes()
    container = next((name for magic, name in MAGIC if data.startswith(magic)), "unknown")
    return Image(
        name=path.name,
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        container=container,
        strings=_strings(data),
    )


def inspect_image(image: Image) -> dict[str, Any]:
    return {
        "path": image.name,
        "size_bytes": image.size_bytes,
        "sha256": image.sha256,
        "container": image.container,
        "versions_in_strings": image.versions,
        "string_count": len(image.strings),
        "strings": list(image.strings[:SHOWN_STRINGS]),
        "markers": image.markers(),
        "limitations": list(LIMITATIONS),
    }


def compare_images(left: Image, right: Image) -> dict[str, Any]:
    """Differences in identity, version strings and strings, over every string extracted."""
    left_strings, right_strings = set(left.strings), set(right.strings)
    left_versions, right_versions = set(left.versions), set(right.versions)
    only_left = sorted(left_strings - right_strings)
    only_right = sorted(right_strings - left_strings)
    return {
        "left": left.name,
        "right": right.name,
        "same_sha256": left.sha256 == right.sha256,
        "size_delta_bytes": right.size_bytes - left.size_bytes,
        "versions_only_left": sorted(left_versions - right_versions),
        "versions_only_right": sorted(right_versions - left_versions),
        "strings_only_left_count": len(only_left),
        "strings_only_right_count": len(only_right),
        "strings_only_left": only_left[:SHOWN_STRINGS],
        "strings_only_right": only_right[:SHOWN_STRINGS],
        "limitations": list(LIMITATIONS),
    }
