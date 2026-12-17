"""What happened in one band session, rebuilt from its raw capture alone.

`diagnose` replays `notifications.jsonl` and names every command sent, every reply
and its result code, every transfer-state change (HISTORY_START, END, COMPLETE),
every event (battery level included) and every console line, and counts the history
records that arrived. It needs nothing but the capture, so it works on old captures
too, and on a capture whose run crashed.

It keeps two things apart that a drain used to report as one:

- the band ACCEPTING the history request (`SEND_HISTORICAL_DATA` answered SUCCESS), and
- a transfer actually STARTING (a HISTORY_START, or any history record, after it).

Since the membership ended the band accepts the request and then sends nothing
(issue #68); a drain that only checks the reply cannot see that.

Diagnostic only: nothing here sends anything, and nothing here decides whether a
drain succeeded.
"""

from __future__ import annotations

import io
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import Enum
from functools import cache
from pathlib import Path
from typing import IO, Any, TextIO, cast

from tether.ble import config_read, memfault
from tether.ble.capture import HEART_RATE_MEASUREMENT, MEMFAULT_CHARACTERISTIC, read_capture
from tether.ble.commands import (
    HISTORICAL_DATA_RESULT,
    META_HISTORY_COMPLETE,
    META_HISTORY_START,
    META_NAMES,
    PACKET_COMMAND,
    PACKET_CONSOLE_LOGS,
    PACKET_EVENT,
    PACKET_HISTORICAL_DATA,
    PACKET_METADATA,
    RESULT_NAMES,
    RESULT_PENDING,
    RESULT_SUCCESS,
    Command,
    DataRange,
    parse_data_range,
    parse_response,
)
from tether.ble.decode import band_event, decode
from tether.ble.framing import Reassembler
from tether.ble.vendor.whoop5 import schema

DIAGNOSTICS_FILE = "diagnostics.json"
OUTPUT_FILE = "output.log"

# Live events. The same events also arrive inside history, on the data channel.
EVENTS_CHARACTERISTIC = "fd4b0004-cce1-4033-93ce-002d5875f58a"
# History: records, events, console logs and the HISTORY_* states.
DATA_CHARACTERISTIC = "fd4b0005-cce1-4033-93ce-002d5875f58a"


class Outcome(Enum):
    """How a history request went, judged from the capture. In the JSON as the
    lower-case name, e.g. `accepted_but_no_transfer_started`."""

    NOT_REQUESTED = "no history was requested"
    NO_REPLY = "history was requested, and the band did not answer"
    REFUSED = "history was requested, and the band refused"
    ACCEPTED_BUT_NO_TRANSFER_STARTED = "the band accepted the request, but no transfer started"
    TRANSFER_STARTED_BUT_NO_RECORDS = "a transfer started, but no history records arrived"
    RECORDS_RECEIVED = "history records arrived"


@cache
def _command_names() -> dict[int, str]:
    table = schema()["commands"]  # also holds lists and notes under non-numeric keys
    names = {int(key): str(name) for key, name in table.items() if key.isdigit()}
    names.update({command.value: command.name for command in Command})
    names[HISTORICAL_DATA_RESULT] = "HISTORICAL_DATA_RESULT"
    return names


def command_name(number: int) -> str:
    return _command_names().get(number, f"UNKNOWN_{number}")


@dataclass(frozen=True)
class Step:
    """One line of the session's timeline. `t` is seconds since the capture began."""

    t: float
    kind: str  # command, reply, state, event, console
    text: str


@dataclass
class Diagnosis:
    started_at: float | None = None
    seconds: float | None = None
    notifications: Counter[str] = field(default_factory=Counter)  # per characteristic
    notification_bytes: Counter[str] = field(default_factory=Counter)
    timeline: list[Step] = field(default_factory=list)
    commands_sent: Counter[str] = field(default_factory=Counter)
    replies: Counter[str] = field(default_factory=Counter)  # "NAME: RESULT"
    states: Counter[str] = field(default_factory=Counter)
    events: Counter[str] = field(default_factory=Counter)
    battery: dict[str, Any] | None = None  # the last BATTERY_LEVEL event
    console_text: str = ""
    history_records: int = 0  # data records (packet type 47): the part that holds metrics
    data_channel_frames: int = 0  # everything that came as history, records or not
    history_record_bytes: int = 0
    history_requests: int = 0
    history_replies: list[str] = field(default_factory=list)
    transfer_started: bool = False
    complete: bool = False
    aborted: bool = False
    ranges: list[DataRange] = field(default_factory=list)
    undecodable_bytes: int = 0
    # Seconds since the capture began, for the stall diagnosis.
    accepted_at: float | None = None  # first SUCCESS reply to SEND_HISTORICAL_DATA
    transfer_started_at: float | None = None  # first history-channel frame after a request
    aborted_at: float | None = None
    replies_after_accept: int = 0  # proof the band kept answering on the command channel
    live_events_after_accept: int = 0
    # Counted straight from the raw lines, never through WHOOP framing (memfault.py).
    memfault: dict[str, Any] = field(default_factory=dict)
    # Replies to configuration reads (121, 128), parsed by config_read.py.
    config_reads: list[config_read.ConfigRead] = field(default_factory=list)

    @property
    def memfault_notifications(self) -> int:
        return int(self.memfault.get("notifications", 0))

    @property
    def memfault_bytes(self) -> int:
        return int(self.memfault.get("bytes", 0))

    @property
    def accepted(self) -> bool:
        return "SUCCESS" in self.history_replies

    @property
    def request_status(self) -> str:
        """not_sent, no_reply, accepted or refused: the band's answer, nothing more."""
        if not self.history_requests:
            return "not_sent"
        if self.accepted:
            return "accepted"
        return "refused" if self.history_replies else "no_reply"

    @property
    def outcome(self) -> Outcome:
        if not self.history_requests:
            return Outcome.NOT_REQUESTED
        if self.history_records:
            return Outcome.RECORDS_RECEIVED
        if self.transfer_started:
            return Outcome.TRANSFER_STARTED_BUT_NO_RECORDS
        if self.accepted:
            return Outcome.ACCEPTED_BUT_NO_TRANSFER_STARTED
        if self.history_replies:
            return Outcome.REFUSED
        return Outcome.NO_REPLY

    @property
    def ended(self) -> str:
        """How the transfer ended, as far as the capture shows."""
        if not self.history_requests:
            return "no transfer"
        if self.complete:
            return "the band reported HISTORY_COMPLETE"
        if self.aborted:
            return "aborted by this Mac (ABORT_HISTORICAL_TRANSMITS sent)"
        return "neither completed nor aborted: the connection ended first"

    @property
    def stall(self) -> dict[str, Any]:
        """Why a transfer did not start, as far as the capture can say. Names what was
        observed; it does not claim a cause such as an authorization check."""
        pending = self.range_before.pages_behind if self.range_before else None
        verdict: str
        if not self.history_requests:
            verdict = "no_request"
        elif not self.accepted:
            verdict = "request_not_accepted"
        elif self.transfer_started:
            verdict = "started"
        elif pending is None:
            verdict = "not_started_pending_unknown"
        elif pending == 0:
            verdict = "not_started_nothing_pending"
        else:
            verdict = "withheld_with_history_pending"
        waited = None
        if self.accepted_at is not None and not self.transfer_started:
            end = self.aborted_at if self.aborted_at is not None else self.seconds
            waited = round((end or 0.0) - self.accepted_at, 3)
        to_start = None
        if self.accepted_at is not None and self.transfer_started_at is not None:
            to_start = round(self.transfer_started_at - self.accepted_at, 3)
        return {
            "verdict": verdict,
            "accepted_at_s": self.accepted_at,
            "transfer_started_at_s": self.transfer_started_at,
            "seconds_to_start": to_start,
            "waited_without_start_s": waited,
            "aborted_at_s": self.aborted_at,
            "pending_pages_at_start": pending,
            "history_channel_silent": self.data_channel_frames == 0,
            "replies_after_accept": self.replies_after_accept,
            "live_events_after_accept": self.live_events_after_accept,
            "band_responsive_after_accept": bool(
                self.replies_after_accept or self.live_events_after_accept
            ),
        }

    @property
    def range_before(self) -> DataRange | None:
        return self.ranges[0] if self.ranges else None

    @property
    def range_after(self) -> DataRange | None:
        return self.ranges[-1] if len(self.ranges) > 1 else None

    def to_json(self) -> dict[str, Any]:
        before, after = self.range_before, self.range_after
        return {
            "outcome": self.outcome.name.lower(),
            "outcome_text": self.outcome.value,
            "request_status": self.request_status,
            "history_requests": self.history_requests,
            "history_request_replies": self.history_replies,
            "transfer_started": self.transfer_started,
            "history_records_received": self.history_records,
            "history_record_bytes": self.history_record_bytes,
            "data_channel_frames": self.data_channel_frames,
            "completed": self.complete,
            "aborted": self.aborted,
            "ended": self.ended,
            "range_before": asdict(before) if before else None,
            "range_after": asdict(after) if after else None,
            "trim_moved_pages": _moved(before, after, "trim_page"),
            "write_moved_pages": _moved(before, after, "write_page"),
            "started_at": self.started_at,
            "seconds": self.seconds,
            "notifications": dict(self.notifications),
            "notification_bytes": dict(self.notification_bytes),
            "transfer_stall": self.stall,
            "console_evidence": console_evidence(self.console_text),
            "memfault_notifications": self.memfault_notifications,
            "memfault_bytes": self.memfault_bytes,
            "memfault": self.memfault,
            "config_reads": [_config_json(read) for read in self.config_reads],
            "commands_sent": dict(self.commands_sent),
            "replies": dict(self.replies),
            "states": dict(self.states),
            "events": dict(self.events),
            "battery": self.battery,
            "undecodable_bytes": self.undecodable_bytes,
            "timeline": [asdict(step) for step in self.timeline],
            "console": self.console_text,
        }


def _config_json(read: config_read.ConfigRead) -> dict[str, Any]:
    data = asdict(read)
    data["status"] = read.status.name
    return data


def _moved(before: DataRange | None, after: DataRange | None, name: str) -> int | None:
    if before is None or after is None or not before.total_pages:
        return None
    return int((getattr(after, name) - getattr(before, name)) % before.total_pages)


def diagnose(path: Path) -> Diagnosis:
    """Replay one capture file (`notifications.jsonl`)."""
    result = Diagnosis()
    streams: dict[str, Reassembler] = {}
    requested = False
    console: list[str] = []
    for line in read_capture(path):
        when = float(line["t"])
        if result.started_at is None:
            result.started_at = when
        t = round(when - result.started_at, 3)
        result.seconds = t
        characteristic = str(line["char"]).lower()
        data = bytes.fromhex(line["hex"])

        if line["dir"] == "tx":
            if len(data) < 11 or data[8] != PACKET_COMMAND:
                result.timeline.append(Step(t, "command", f"unrecognised write {data.hex()}"))
                continue
            number, sequence = data[10], data[9]
            name = command_name(number)
            result.commands_sent[name] += 1
            if number == HISTORICAL_DATA_RESULT:
                continue  # one per chunk; counted, not listed
            if number == Command.SEND_HISTORICAL_DATA:
                result.history_requests += 1
                requested = True
            elif number == Command.ABORT_HISTORICAL_TRANSMITS:
                result.aborted = True
                if requested and result.aborted_at is None:
                    result.aborted_at = t
            result.timeline.append(Step(t, "command", f"sent {name} ({number}), seq {sequence}"))
            continue

        result.notifications[characteristic] += 1
        result.notification_bytes[characteristic] += len(data)
        if characteristic == MEMFAULT_CHARACTERISTIC:
            continue  # counted from the raw lines below, never framed
        if characteristic == HEART_RATE_MEASUREMENT:
            continue
        for frame in streams.setdefault(characteristic, Reassembler()).feed(data):
            live = characteristic == EVENTS_CHARACTERISTIC
            if characteristic == DATA_CHARACTERISTIC:
                result.data_channel_frames += 1
                if requested:
                    result.transfer_started = True
                    if result.transfer_started_at is None:
                        result.transfer_started_at = t
            _frame(result, frame, t, requested=requested, live=live, console=console)
    result.undecodable_bytes = sum(stream.discarded for stream in streams.values())
    result.console_text = "".join(console)
    result.memfault = memfault.summarize(memfault.read_notifications(path))
    result.config_reads = config_read.reads_in(path)
    return result


def _frame(
    result: Diagnosis,
    frame: bytes,
    t: float,
    *,
    requested: bool,
    live: bool,
    console: list[str],
) -> None:
    packet = frame[8]
    if packet == PACKET_HISTORICAL_DATA:
        result.history_records += 1
        result.history_record_bytes += len(frame)
        if requested:
            result.transfer_started = True
        return
    response = parse_response(frame)
    if response is not None:
        if result.accepted_at is not None and t > result.accepted_at:
            result.replies_after_accept += 1
        name = command_name(response.command)
        result_name = RESULT_NAMES.get(response.result, f"RESULT_{response.result}")
        result.replies[f"{name}: {result_name}"] += 1
        text = f"reply to {name} ({response.command}), seq {response.origin_sequence}"
        text += f": {result_name} ({response.result})"
        if response.command == Command.SEND_HISTORICAL_DATA and response.result != RESULT_PENDING:
            result.history_replies.append(result_name)
            if response.result == RESULT_SUCCESS:
                text += ", request accepted; waiting for a transfer to start"
                if result.accepted_at is None:
                    result.accepted_at = t
        if response.command == Command.GET_DATA_RANGE:
            pages = parse_data_range(response.body)
            if pages is not None:
                result.ranges.append(pages)
                text += (
                    f", trim {pages.trim_page}, write {pages.write_page},"
                    f" {pages.pages_behind} pages unsynced"
                )
        if response.command != HISTORICAL_DATA_RESULT:  # one per chunk; counted only
            result.timeline.append(Step(t, "reply", text))
        return
    if packet == PACKET_METADATA and len(frame) >= 15:
        meta = frame[10]
        name = META_NAMES.get(meta, f"METADATA_{meta}")
        result.states[name] += 1
        if meta == META_HISTORY_START and requested:
            result.transfer_started = True
        if meta == META_HISTORY_COMPLETE:
            result.complete = True
        # Each chunk is a START and an END: list only the first of each and the end.
        if result.states[name] == 1 or meta == META_HISTORY_COMPLETE:
            result.timeline.append(Step(t, "state", name))
        return
    if packet == PACKET_EVENT:
        decoded = decode(frame)
        event = band_event(decoded) if decoded is not None else None
        if event is None:
            result.events["undecoded"] += 1
            return
        result.events[event.event_name] += 1
        text = event.event_name
        if event.event_name == "BATTERY_LEVEL" and event.payload:
            newest = result.battery is None or event.unix_s >= result.battery["unix_s"]
            if newest:  # history replays older events; keep the newest by band time
                result.battery = {"unix_s": event.unix_s, **event.payload}
            percent, millivolts = event.payload.get("soc_percent"), event.payload.get("millivolts")
            text += f" {percent}% {millivolts} mV"
        if live and result.accepted_at is not None:
            result.live_events_after_accept += 1
        if live:  # events replayed from history are counted, not listed
            result.timeline.append(Step(t, "event", f"{text} (band time {event.unix_s})"))
        return
    if packet == PACKET_CONSOLE_LOGS:
        decoded = decode(frame)
        if decoded is not None and decoded.get("text"):
            console.append(str(decoded["text"]))


# Console lines worth counting when a transfer stalls. Console logs arrive INSIDE
# history, so they describe earlier sessions, and none arrive when no transfer starts.
_EVIDENCE = {
    "certificate_valid": re.compile(r"Stored certificate is valid"),
    "certificate_other": re.compile(r"certificate(?! is valid)", re.IGNORECASE),
    "lock_or_authorization": re.compile(
        r"\b(lock(ed|ing)?|unlock(ed)?|entitle\w*|authori[sz]\w*|unauthori[sz]\w*)\b",
        re.IGNORECASE,
    ),
    "rtc_invalid_not_saving": re.compile(r"is invalid; not saving data to flash"),
    "transfer_start_acknowledged": re.compile(r"hist transfer start response ack"),
    "pull_stats": re.compile(r"PullStats:"),
}
_EXAMPLE_KEYS = ("certificate_valid", "certificate_other", "lock_or_authorization", "pull_stats")


def console_evidence(text: str) -> dict[str, Any]:
    """Counts of the lines above, with up to five distinct examples of the rarer kinds."""
    counts = dict.fromkeys(_EVIDENCE, 0)
    examples: dict[str, list[str]] = {key: [] for key in _EXAMPLE_KEYS}
    for line in text.splitlines():
        for key, pattern in _EVIDENCE.items():
            if pattern.search(line):
                counts[key] += 1
                body = re.sub(r"^\s*\d+,\s*\d+:\s*", "", line).strip()
                if key in examples and body not in examples[key] and len(examples[key]) < 5:
                    examples[key].append(body)
    return {
        "note": "console logs arrive inside history and describe earlier sessions; "
        "none arrive when no transfer starts",
        "console_lines": len(text.splitlines()),
        "counts": counts,
        "examples": {key: lines for key, lines in examples.items() if lines},
    }


def render(result: Diagnosis, *, timeline_limit: int = 60) -> str:
    """Plain text for the terminal. The full timeline and console are in the JSON."""
    lines = [f"Outcome: {result.outcome.value}."]
    if result.history_requests:
        replies = ", ".join(result.history_replies) or "none"
        lines.append(
            f"  SEND_HISTORICAL_DATA sent {result.history_requests}x; replies: {replies}; "
            f"transfer started: {'yes' if result.transfer_started else 'no'}"
        )
        lines.append(
            f"  history records received: {result.history_records}"
            f" ({result.history_record_bytes} bytes), of {result.data_channel_frames} frames"
            f" on the data channel; ended: {result.ended}"
        )
    stall = result.stall
    if stall["verdict"] not in ("no_request", "started"):
        lines.append(
            f"  stall: {stall['verdict']}; waited {stall['waited_without_start_s']} s after the"
            f" accept with {stall['pending_pages_at_start']} pages pending; history channel"
            f" {'silent' if stall['history_channel_silent'] else 'active'}; band still"
            f" answering: {'yes' if stall['band_responsive_after_accept'] else 'no'}"
        )
    elif stall["verdict"] == "started":
        lines.append(f"  transfer started {stall['seconds_to_start']} s after the accept")
    before, after = result.range_before, result.range_after
    if before is not None:
        lines.append(_range_line("range before", before))
    if after is not None:
        lines.append(_range_line("range after ", after))
        trim, write = _moved(before, after, "trim_page"), _moved(before, after, "write_page")
        lines.append(f"  trim moved {trim} pages, write head moved {write} pages")
    if result.battery is not None:
        lines.append(
            f"newest battery event: {result.battery.get('soc_percent')}%,"
            f" {result.battery.get('millivolts')} mV"
        )
    if result.events:
        lines.append(
            "events: " + ", ".join(f"{name} x{n}" for name, n in sorted(result.events.items()))
        )
    if result.memfault_notifications:
        messages = result.memfault.get("messages", [])
        lines.append(
            f"fd4b0007 (Memfault, raw): {result.memfault_notifications} notifications,"
            f" {result.memfault_bytes} bytes, {len(messages)} messages"
        )
        for entry in result.memfault.get("decoded", []):
            lines.append("  " + memfault.describe(entry))
    for read in result.config_reads:
        shown = f"value {read.value!r}" if read.value is not None else read.status.value
        lines.append(
            f"configuration read ({read.command}, {read.namespace}): "
            f"key {read.key!r}, {read.status.name}: {shown}"
            + (f" ({read.problem})" if read.problem else "")
        )
    if result.console_text:
        evidence = console_evidence(result.console_text)
        found = ", ".join(f"{key} {n}" for key, n in evidence["counts"].items() if n)
        lines.append(
            f"console: {evidence['console_lines']} lines (earlier sessions)"
            + (f"; {found}" if found else "")
        )
    lines.append("timeline (s since the first write or notification):")
    steps = result.timeline
    for step in steps[:timeline_limit]:
        lines.append(f"  {step.t:9.3f}  {step.kind:<7} {step.text}")
    if len(steps) > timeline_limit:
        lines.append(f"  ... {len(steps) - timeline_limit} more in {DIAGNOSTICS_FILE}")
    return "\n".join(lines)


def _range_line(label: str, pages: DataRange) -> str:
    return (
        f"{label}: read {pages.read_page}, trim {pages.trim_page}, write {pages.write_page}"
        f" (wrap {pages.write_wrap}), {pages.pages_behind} pages unsynced"
    )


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
