"""Parser for Postilion ATM device-message traces.

Postilion's realtime office writes one block per message exchanged with a
device, e.g.::

    [Aug 24 12h27:41.960] - Message to [00020004, 00020004, Heritage ATM] [10.97.93.19,64470] (online delivery)
    [None       n   001 M] : 'message class' = [4]
    [Fix:'0'__  b   003 M] : 'next state id' = *[30]
    ...
    REPEAT: 'repeat print'
      iteration 0:
        [None       ans 001 M] : 'printer flag' = [0]
    END

Every field line carries its own format spec in brackets:

===========  =============================================================
``None``     no padding
``Fix:'c'``  fixed length, padded with ``c``
``VAR:..0xNN`` variable length, terminated by separator ``0xNN`` (0x1C = FS,
             0x1D = GS)
``n``/``b``/``an``/``ans``  numeric / binary / alphanumeric / alphanumeric
             with specials
``NNN``      declared length in bytes
``M``/``O``  mandatory / optional
===========  =============================================================

Values render as ``[value]`` when present and ``<not set>`` when absent; a
leading ``*`` means the office substituted the value it logged (masked PAN and
track data show as ``[****...]``).

This module only decodes the trace format itself. The field *names* come from
the device message definition Postilion loaded for the terminal - for NDC ATMs
those are the NDC message fields, and :data:`NDC_ANNOTATIONS` documents the
handful of values we can state without the (proprietary) NDC reference manual.
Values we cannot source are left un-annotated rather than guessed; extend the
tables below as your site's spec is confirmed.
"""

import re
from dataclasses import dataclass, field as dataclass_field

_HEADER_RE = re.compile(
    r"^\[(?P<timestamp>[^\]]+)\]\s*-\s*Message\s+(?P<direction>to|from)\s+"
    r"\[(?P<endpoint>[^\]]*)\]"
    r"(?:\s*\[(?P<address>[^\]]*)\])?"
    r"(?:\s*\((?P<note>[^)]*)\))?",
    re.IGNORECASE,
)
_FIELD_RE = re.compile(r"^\s*\[(?P<spec>[^\]]+)\]\s*:\s*'(?P<name>[^']*)'\s*=\s*(?P<value>.*?)\s*$")
_REPEAT_RE = re.compile(r"^\s*REPEAT:\s*'(?P<name>[^']*)'\s*$")
_ITERATION_RE = re.compile(r"^\s*iteration\s+(?P<index>\d+)\s*:\s*$")
_END_RE = re.compile(r"^\s*END\s*$")

_NOT_SET = "<not set>"


@dataclass
class Field:
    """A single field line, with the format spec Postilion printed alongside it."""

    name: str
    value: str | None
    spec: str
    padding: str | None = None
    data_type: str | None = None
    length: int | None = None
    mandatory: bool | None = None
    substituted: bool = False

    @property
    def is_set(self) -> bool:
        return self.value is not None

    @property
    def is_masked(self) -> bool:
        return bool(self.value) and set(self.value) == {"*"}

    @property
    def display_value(self) -> str:
        if self.value is None:
            return "<not set>"
        if self.is_masked:
            return f"<masked, {len(self.value)} chars>"
        return self.value


@dataclass
class Repeat:
    """A ``REPEAT``/``END`` block; each iteration holds its own copy of the fields."""

    name: str
    iterations: list[list[Field]] = dataclass_field(default_factory=list)


@dataclass
class TraceMessage:
    timestamp: str
    direction: str
    endpoint_parts: list[str]
    host: str | None = None
    port: int | None = None
    note: str | None = None
    fields: list[Field] = dataclass_field(default_factory=list)
    repeats: list[Repeat] = dataclass_field(default_factory=list)

    @property
    def to_terminal(self) -> bool:
        """True for host -> terminal ("Message to"), False for terminal -> host."""
        return self.direction == "to"

    @property
    def terminal_id(self) -> str | None:
        return self.endpoint_parts[0] if self.endpoint_parts else None

    @property
    def terminal_name(self) -> str | None:
        return self.endpoint_parts[-1] if len(self.endpoint_parts) > 1 else None

    def field(self, name: str) -> Field | None:
        for f in self.fields:
            if f.name == name:
                return f
        return None

    def get(self, name: str) -> str | None:
        f = self.field(name)
        return f.value if f else None


def parse_trace(text: str) -> list[TraceMessage]:
    """Parse every message block in a trace excerpt. Unrecognised lines are ignored."""
    messages: list[TraceMessage] = []
    current: TraceMessage | None = None
    repeat: Repeat | None = None

    for line in text.splitlines():
        header = _HEADER_RE.match(line)
        if header:
            current = _message_from_header(header)
            repeat = None
            messages.append(current)
            continue

        if current is None:
            continue

        if _END_RE.match(line):
            repeat = None
            continue

        repeat_start = _REPEAT_RE.match(line)
        if repeat_start:
            repeat = Repeat(name=repeat_start["name"])
            current.repeats.append(repeat)
            continue

        iteration = _ITERATION_RE.match(line)
        if iteration and repeat is not None:
            repeat.iterations.append([])
            continue

        field_match = _FIELD_RE.match(line)
        if not field_match:
            continue
        parsed = _field_from_match(field_match)
        if repeat is not None:
            if not repeat.iterations:
                repeat.iterations.append([])
            repeat.iterations[-1].append(parsed)
        else:
            current.fields.append(parsed)

    return messages


def _message_from_header(match: re.Match[str]) -> TraceMessage:
    endpoint_parts = [part.strip() for part in (match["endpoint"] or "").split(",") if part.strip()]
    host, port = None, None
    if match["address"]:
        address = match["address"].split(",")
        host = address[0].strip() or None
        if len(address) > 1 and address[1].strip().isdigit():
            port = int(address[1].strip())
    return TraceMessage(
        timestamp=match["timestamp"].strip(),
        direction=match["direction"].lower(),
        endpoint_parts=endpoint_parts,
        host=host,
        port=port,
        note=(match["note"] or "").strip() or None,
    )


def _field_from_match(match: re.Match[str]) -> Field:
    spec = match["spec"].strip()
    tokens = spec.split()
    padding = tokens[0] if len(tokens) > 0 else None
    data_type = tokens[1] if len(tokens) > 1 else None
    length = int(tokens[2]) if len(tokens) > 2 and tokens[2].isdigit() else None
    mandatory = {"M": True, "O": False}.get(tokens[3]) if len(tokens) > 3 else None

    raw = match["value"]
    substituted = raw.startswith("*")
    if substituted:
        raw = raw[1:]
    if raw == _NOT_SET:
        value = None
    elif raw.startswith("[") and raw.endswith("]"):
        value = raw[1:-1]
    else:
        value = raw

    return Field(
        name=match["name"],
        value=value,
        spec=spec,
        padding=padding,
        data_type=data_type,
        length=length,
        mandatory=mandatory,
        substituted=substituted,
    )


# --- Interpretation -------------------------------------------------------
#
# Only values that can be stated from the trace itself or from publicly
# documented NDC behaviour are mapped here. Anything else (notably the
# transaction reply 'function id') is reported as-is: look it up in the NDC
# reference manual for the terminal rather than trusting a guess.

MESSAGE_CLASSES_TO_TERMINAL = {
    "1": "Terminal Command",
    "2": "Data (customisation) Command",
    "3": "Interactive Transaction Response",
    "4": "Transaction Reply Command",
}

PRINTER_FLAGS = {
    "0": "do not print",
    "1": "journal printer",
    "2": "receipt printer",
}

RETAIN_CARD = {
    "0": "do not retain - card returned to the customer",
    "1": "retain card",
}

NOTE_FIELDS = ("notes 1", "notes 2", "notes 3", "notes 4")


def annotate(name: str, value: str | None, message: TraceMessage) -> str | None:
    """Plain-language meaning for a known field value, or None when unmapped."""
    if value is None:
        return None
    if name == "message class" and message.to_terminal:
        return MESSAGE_CLASSES_TO_TERMINAL.get(value)
    if name == "next state id":
        return f"terminal moves to state {value.zfill(3)}"
    if name in NOTE_FIELDS:
        cassette = name.split()[-1]
        count = int(value) if value.isdigit() else None
        if count == 0:
            return f"no notes from cassette {cassette}"
        if count is not None:
            return f"{count} note(s) from cassette {cassette}"
        return None
    if name == "printer flag":
        return PRINTER_FLAGS.get(value)
    if name == "retain card":
        return RETAIN_CARD.get(value)
    if name == "trans serial number":
        return f"TSN {value.zfill(4)}"
    return None


def dispensed_notes(message: TraceMessage) -> int | None:
    """Total notes the reply instructs the terminal to dispense, if the field set is present."""
    counts = []
    for name in NOTE_FIELDS:
        value = message.get(name)
        if value is None or not value.isdigit():
            continue
        counts.append(int(value))
    return sum(counts) if counts else None


def summarise(message: TraceMessage) -> list[str]:
    """Derived observations that span several fields."""
    lines = []
    total = dispensed_notes(message)
    if total is not None:
        lines.append(
            "no cash dispense requested (all cassette counts are zero)"
            if total == 0
            else f"dispense of {total} note(s) requested"
        )
    printer_flags = [
        f.value
        for repeat in message.repeats
        if repeat.name == "repeat print"
        for iteration in repeat.iterations
        for f in iteration
        if f.name == "printer flag"
    ]
    if printer_flags and all(value == "0" for value in printer_flags):
        lines.append("nothing printed (every printer flag is 0)")
    masked = [f.name for f in message.fields if f.is_masked]
    if masked:
        lines.append(f"masked in the trace: {', '.join(masked)}")
    return lines


# --- Rendering ------------------------------------------------------------


def format_message(message: TraceMessage, show_unset: bool = False) -> str:
    """Render one message as an annotated, human-readable block."""
    arrow = "host -> terminal" if message.to_terminal else "terminal -> host"
    endpoint = message.terminal_id or "unknown terminal"
    if message.terminal_name and message.terminal_name != endpoint:
        endpoint = f"{endpoint} ({message.terminal_name})"
    where = f" at {message.host}:{message.port}" if message.host else ""
    note = f" [{message.note}]" if message.note else ""
    lines = [f"{message.timestamp}  {arrow}  {endpoint}{where}{note}"]

    message_class = message.get("message class")
    if message_class and message.to_terminal:
        name = MESSAGE_CLASSES_TO_TERMINAL.get(message_class, "unmapped message class")
        lines.append(f"NDC {name} (message class {message_class})")

    rows = [f for f in message.fields if show_unset or f.is_set]
    lines.extend(_format_rows(rows, message, indent="  "))

    for repeat in message.repeats:
        for index, iteration in enumerate(repeat.iterations):
            lines.append(f"  {repeat.name}[{index}]")
            rows = [f for f in iteration if show_unset or f.is_set]
            lines.extend(_format_rows(rows, message, indent="    "))

    for observation in summarise(message):
        lines.append(f"  * {observation}")
    return "\n".join(lines)


def _format_rows(fields: list[Field], message: TraceMessage, indent: str) -> list[str]:
    if not fields:
        return []
    width = max(len(f.name) for f in fields)
    lines = []
    for f in fields:
        meaning = annotate(f.name, f.value, message)
        suffix = f"  -> {meaning}" if meaning else ""
        lines.append(f"{indent}{f.name.ljust(width)}  {f.display_value}{suffix}")
    return lines


def message_to_dict(message: TraceMessage) -> dict:
    """JSON-serialisable form, for feeding a message into downstream diagnosis."""
    return {
        "timestamp": message.timestamp,
        "direction": message.direction,
        "terminal_id": message.terminal_id,
        "terminal_name": message.terminal_name,
        "host": message.host,
        "port": message.port,
        "note": message.note,
        "message_class": message.get("message class"),
        "fields": [_field_to_dict(f, message) for f in message.fields],
        "repeats": [
            {
                "name": repeat.name,
                "iterations": [[_field_to_dict(f, message) for f in it] for it in repeat.iterations],
            }
            for repeat in message.repeats
        ],
        "observations": summarise(message),
    }


def _field_to_dict(f: Field, message: TraceMessage) -> dict:
    return {
        "name": f.name,
        "value": f.value,
        "set": f.is_set,
        "masked": f.is_masked,
        "substituted": f.substituted,
        "spec": {
            "padding": f.padding,
            "type": f.data_type,
            "length": f.length,
            "mandatory": f.mandatory,
        },
        "meaning": annotate(f.name, f.value, message),
    }
