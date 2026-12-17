"""What a run prints, shown in the terminal and kept as `output.log` in its capture directory."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any, TextIO, cast

OUTPUT_FILE = "output.log"


class OutputLog:
    """Everything a run prints, stdout and stderr, one timestamped line each.

    Lines are held in memory until `attach` names the capture directory (the run
    prints before it has one: the scan, connection attempts), then written there as
    `output.log` and flushed line by line, so a crash keeps what came before it.
    """

    def __init__(self) -> None:
        self._held: list[str] = []
        self._file: IO[str] | None = None
        self._partial: dict[str, str] = {"stdout": "", "stderr": ""}

    def stream(self, name: str, original: TextIO) -> TextIO:
        return cast(TextIO, _Tee(self, name, original))

    def attach(self, directory: Path) -> None:
        if self._file is not None:
            return
        self._file = (directory / OUTPUT_FILE).open("a", encoding="utf-8")
        for line in self._held:
            self._file.write(line)
        self._file.flush()
        self._held.clear()

    def write(self, name: str, text: str) -> None:
        buffered = self._partial[name] + text
        *complete, self._partial[name] = buffered.split("\n")
        for line in complete:
            self._emit(name, line)

    def close(self) -> None:
        for name, rest in self._partial.items():
            if rest:
                self._emit(name, rest)
            self._partial[name] = ""
        if self._file is not None:
            self._file.close()
            self._file = None

    def _emit(self, name: str, line: str) -> None:
        stamp = datetime.now(UTC).astimezone().isoformat(timespec="milliseconds")
        entry = f"{stamp} {name} {line}\n"
        if self._file is None:
            self._held.append(entry)
        else:
            self._file.write(entry)
            self._file.flush()


class _Tee(io.TextIOBase):
    """A text stream that writes to the terminal as before and to an OutputLog."""

    def __init__(self, log: OutputLog, name: str, original: TextIO) -> None:
        self._log, self._name, self._original = log, name, original

    def write(self, text: str) -> int:
        self._original.write(text)
        self._log.write(self._name, text)
        return len(text)

    def flush(self) -> None:
        self._original.flush()

    def isatty(self) -> bool:
        return self._original.isatty()

    def fileno(self) -> int:
        return self._original.fileno()


# Everything printed in this run, copied into the capture directory once there is one.
OUTPUT = OutputLog()


def say(text: str = "") -> None:
    print(text, flush=True)


def stamp(unix_s: int) -> str:
    if not 1_600_000_000 <= unix_s <= 2_200_000_000:
        return f"no usable time ({unix_s})"
    return datetime.fromtimestamp(unix_s, UTC).astimezone().strftime("%Y-%m-%d %H:%M:%S")


def write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
