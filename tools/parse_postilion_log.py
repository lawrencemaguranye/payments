#!/usr/bin/env python3
"""Triage Postilion realtime logs.

Postilion's PostCard authorizers emit two very different things that both look
like "a stack trace" to grep:

1. Synthetic debug traces. ``PostCardCommandCentre.debugOutput`` constructs a
   bare ``new Exception()`` purely to capture a call stack for the debug log.
   Nothing was thrown and nothing failed. These dominate a verbose log.
2. Real failures. A genuine throwable with a message and/or a non-Exception
   type, e.g. a chained ``SQLServerException``.

Grepping for ``Exception`` conflates the two. This tool splits them apart,
correlates entries that were logged without a switch key back to the last
transaction seen on the same thread, and reports stored-proc bind-parameter
counts so that application/database signature drift is visible.

Stdlib only, so it runs without the project venv:

    python tools/parse_postilion_log.py switch.log
    python tools/parse_postilion_log.py switch.log --only real
    python tools/parse_postilion_log.py switch.log --json > triage.json
    cat switch.log | python tools/parse_postilion_log.py -
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------

# [Aug 18 14h55:49.921] - [AUTHSDK] CALL STORED PROC otp_get_crd_and_acc_w_bal
HEADER_RE = re.compile(
    r"^\[(?P<ts>[A-Za-z]{3}\s+\d{1,2}\s+\d{1,2}h\d{2}:\d{2}(?:\.\d{1,6})?)\]\s*(?P<rest>.*)$"
)
HOUR_RE = re.compile(r"(\d{1,2})h(\d{2})")
TAG_RE = re.compile(r"\[([^\]]+)\]")
THREAD_TAG_RE = re.compile(r"(?i)^(?:thread|pool|worker|processor)[-_ ]")

STACK_MARKER_RE = re.compile(r"^\s*stack trace\s*$", re.I)
THROWABLE_RE = re.compile(
    r"^(?P<type>(?:[\w$]+\.)*[\w$]*(?:Exception|Error|Throwable))"
    r"(?::\s*(?P<msg>.*))?$"
)
CAUSED_BY_RE = re.compile(r"^\s*Caused by:\s*(?P<rest>.*)$")
FRAME_RE = re.compile(
    r"^\s*at\s+(?P<cls>[\w$.]+)\.(?P<method>[\w$<>]+)\((?P<src>[^)]*)\)\s*$"
)

CALL_DEBUG_RE = re.compile(r"CALL STORED PROC\s+(?P<name>[\w$#.]+)", re.I)
CALL_SQL_RE = re.compile(
    r"\{\s*call\s+(?P<name>[\w$#.]+)\s*\((?P<args>[^)]*)\)\s*\}", re.I
)
NO_SWITCH_KEY_RE = re.compile(r"[\(\[]\s*no switch key\s*[\)\]]", re.I)
SWITCH_KEY_RE = re.compile(
    r"[\(\[]\s*switch\s*key\s*[:=]?\s*(?P<key>[^\)\]]+?)\s*[\)\]]", re.I
)
ERROR_EVENT_RE = re.compile(r"\b(?:Error|Warning)\s+event\s+(?P<num>\d+)", re.I)

# SQL Server signature-drift messages.
TOO_MANY_ARGS_RE = re.compile(
    r"Procedure or function\s+'?(?P<proc>[\w$#.\[\]]+?)'?\s+has too many arguments specified",
    re.I,
)
MISSING_ARG_RE = re.compile(
    r"Procedure or function\s+'?(?P<proc>[^']+?)'?\s+expects parameter\s+'(?P<param>[^']+)'"
    r",\s*which was not supplied",
    re.I,
)

# Methods that build a throwable purely to capture a stack for logging.
DEBUG_EMITTERS = {
    "debugOutput",
    "debugoutput",
    "dumpStack",
    "printStackTrace",
    "logStack",
    "traceStack",
}

# Frames that are plumbing rather than application logic.
INFRA_PREFIXES = (
    "java.",
    "javax.",
    "com.microsoft.sqlserver",
    "oracle.jdbc",
    "postilion.realtime.sdk.jdbc",
    "postilion.postcard.InfrastructureToolbox",
    "postilion.postcard.authorizers.PostCardCommandCentre",
)

PLAIN = "plain"
SYNTHETIC = "synthetic-debug"
REAL = "real-exception"
AMBIGUOUS = "ambiguous-trace"


# ---------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------


@dataclass
class Frame:
    cls: str
    method: str
    source: str

    @property
    def label(self) -> str:
        return f"{self.cls}.{self.method}({self.source})"

    @property
    def is_infra(self) -> bool:
        return self.cls.startswith(INFRA_PREFIXES)


@dataclass
class Trace:
    type: str
    message: str | None
    frames: list[Frame] = field(default_factory=list)
    caused_by: list[str] = field(default_factory=list)

    @property
    def top_frame(self) -> Frame | None:
        return self.frames[0] if self.frames else None

    @property
    def origin_frame(self) -> Frame | None:
        """First frame that is not a logging emitter."""
        for frame in self.frames:
            if frame.method not in DEBUG_EMITTERS:
                return frame
        return None

    @property
    def business_frame(self) -> Frame | None:
        """First frame that is application logic rather than plumbing."""
        for frame in self.frames:
            if frame.method in DEBUG_EMITTERS or frame.is_infra:
                continue
            return frame
        return None


@dataclass
class Entry:
    line_no: int
    raw_timestamp: str
    timestamp: datetime | None
    message: str
    tags: list[str] = field(default_factory=list)
    thread: str | None = None
    subsystem: str | None = None
    switch_key: str | None = None
    switch_key_absent: bool = False
    event: int | None = None
    proc: str | None = None
    bind_count: int | None = None
    trace: Trace | None = None
    body: list[str] = field(default_factory=list)
    # Filled in by correlate().
    group: str | None = None
    correlation: str = "none"
    confidence: str = "none"

    @property
    def kind(self) -> str:
        trace = self.trace
        if trace is None:
            return PLAIN
        if trace.caused_by:
            return REAL
        if trace.type != "java.lang.Exception":
            return REAL
        if trace.message:
            return REAL
        top = trace.top_frame
        if top is not None and top.method in DEBUG_EMITTERS:
            return SYNTHETIC
        return AMBIGUOUS

    @property
    def when(self) -> str:
        return self.raw_timestamp or "?"

    def summary(self) -> str:
        if self.trace is not None:
            head = self.trace.type.rsplit(".", 1)[-1]
            if self.trace.message:
                head = f"{head}: {self.trace.message}"
            return head
        return self.message

    def to_dict(self) -> dict:
        data = {
            "line_no": self.line_no,
            "timestamp": self.raw_timestamp,
            "kind": self.kind,
            "subsystem": self.subsystem,
            "thread": self.thread,
            "switch_key": self.switch_key,
            "switch_key_absent": self.switch_key_absent,
            "event": self.event,
            "proc": self.proc,
            "bind_count": self.bind_count,
            "message": self.message,
            "group": self.group,
            "correlation": self.correlation,
            "confidence": self.confidence,
        }
        if self.trace is not None:
            data["trace"] = {
                "type": self.trace.type,
                "message": self.trace.message,
                "caused_by": self.trace.caused_by,
                "top_frame": self.trace.top_frame.label if self.trace.top_frame else None,
                "origin_frame": (
                    self.trace.origin_frame.label if self.trace.origin_frame else None
                ),
                "business_frame": (
                    self.trace.business_frame.label if self.trace.business_frame else None
                ),
                "depth": len(self.trace.frames),
            }
        return data


@dataclass
class Finding:
    severity: str
    title: str
    detail: str
    evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "severity": self.severity,
            "title": self.title,
            "detail": self.detail,
            "evidence": self.evidence,
        }


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def parse_timestamp(raw: str, year: int) -> datetime | None:
    normalised = HOUR_RE.sub(r"\1:\2", raw.strip())
    normalised = re.sub(r"\s+", " ", normalised)
    for fmt in ("%b %d %H:%M:%S.%f", "%b %d %H:%M:%S"):
        try:
            return datetime.strptime(f"{year} {normalised}", f"%Y {fmt}")
        except ValueError:
            continue
    return None


def _split_tags(rest: str) -> tuple[list[str], str]:
    """Peel leading [TAG] tokens (and a separating dash) off the message."""
    text = rest.strip()
    if text.startswith("-"):
        text = text[1:].strip()
    tags: list[str] = []
    while True:
        match = TAG_RE.match(text)
        if not match:
            break
        tags.append(match.group(1).strip())
        text = text[match.end() :].strip()
        if text.startswith("-"):
            text = text[1:].strip()
    return tags, text


def _parse_trace(lines: list[str]) -> Trace | None:
    trace: Trace | None = None
    expecting_header = False
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if STACK_MARKER_RE.match(line):
            expecting_header = True
            continue

        frame_match = FRAME_RE.match(line)
        if frame_match and trace is not None:
            trace.frames.append(
                Frame(
                    cls=frame_match.group("cls"),
                    method=frame_match.group("method"),
                    source=frame_match.group("src"),
                )
            )
            continue

        caused_match = CAUSED_BY_RE.match(line)
        if caused_match and trace is not None:
            trace.caused_by.append(caused_match.group("rest").strip())
            expecting_header = False
            continue

        throwable_match = THROWABLE_RE.match(stripped)
        if throwable_match and (trace is None or expecting_header):
            msg = throwable_match.group("msg")
            trace = Trace(
                type=throwable_match.group("type"),
                message=msg.strip() if msg and msg.strip() else None,
            )
            expecting_header = False
    return trace


def _build_entry(line_no: int, header_line: str, body: list[str], year: int) -> Entry:
    match = HEADER_RE.match(header_line)
    assert match is not None  # only called on header lines
    raw_ts = match.group("ts")
    tags, message = _split_tags(match.group("rest"))

    entry = Entry(
        line_no=line_no,
        raw_timestamp=raw_ts,
        timestamp=parse_timestamp(raw_ts, year),
        message=message,
        tags=tags,
        body=body,
    )

    for tag in tags:
        if THREAD_TAG_RE.match(tag):
            entry.thread = tag
        elif entry.subsystem is None:
            entry.subsystem = tag

    # The stored-proc name, switch key and event code may appear on the header
    # line or on any continuation line before the trace.
    blob = "\n".join([message, *body])

    key_match = SWITCH_KEY_RE.search(blob)
    if NO_SWITCH_KEY_RE.search(blob):
        entry.switch_key_absent = True
    elif key_match:
        entry.switch_key = key_match.group("key").strip()

    event_match = ERROR_EVENT_RE.search(blob)
    if event_match:
        entry.event = int(event_match.group("num"))

    sql_match = CALL_SQL_RE.search(blob)
    if sql_match:
        entry.proc = sql_match.group("name")
        entry.bind_count = sql_match.group("args").count("?")
    else:
        debug_match = CALL_DEBUG_RE.search(blob)
        if debug_match:
            entry.proc = debug_match.group("name")

    entry.trace = _parse_trace(body)
    return entry


def parse_log(text: str, year: int | None = None) -> tuple[list[Entry], int]:
    """Split a log into entries. Returns (entries, preamble_line_count)."""
    year = year or datetime.now().year
    lines = text.splitlines()

    entries: list[Entry] = []
    preamble = 0
    header_line: str | None = None
    header_no = 0
    body: list[str] = []

    for idx, line in enumerate(lines, start=1):
        if HEADER_RE.match(line):
            if header_line is not None:
                entries.append(_build_entry(header_no, header_line, body, year))
            header_line, header_no, body = line, idx, []
        elif header_line is None:
            if line.strip():
                preamble += 1
        else:
            body.append(line)

    if header_line is not None:
        entries.append(_build_entry(header_no, header_line, body, year))

    _apply_year_rollover(entries, year)
    return entries, preamble


def _apply_year_rollover(entries: list[Entry], year: int) -> None:
    """Postilion timestamps carry no year; bump it when the clock goes backwards."""
    offset = 0
    previous: datetime | None = None
    for entry in entries:
        if entry.timestamp is None:
            continue
        stamped = entry.timestamp.replace(year=year + offset)
        if previous is not None and stamped < previous - timedelta(days=180):
            offset += 1
            stamped = stamped.replace(year=year + offset)
        entry.timestamp = stamped
        previous = stamped


# ---------------------------------------------------------------------------
# Correlation
# ---------------------------------------------------------------------------


def correlate(entries: list[Entry], window_ms: int = 2000) -> None:
    """Attach switch-key-less entries to the last keyed entry on their thread.

    Entries logged below the transaction context (``prepareStoredProc`` and
    friends) carry ``(no switch key)``. When the log format includes a thread
    tag the association is reliable; without one it is time-adjacency only and
    is reported at low confidence.
    """
    window = timedelta(milliseconds=window_ms)
    last_by_thread: dict[str, Entry] = {}
    last_any: Entry | None = None

    for entry in entries:
        if entry.switch_key:
            entry.group = entry.switch_key
            entry.correlation = "direct"
            entry.confidence = "high"
            if entry.thread:
                last_by_thread[entry.thread] = entry
            last_any = entry
            continue

        if entry.thread and entry.thread in last_by_thread:
            candidate, confidence = last_by_thread[entry.thread], "high"
        else:
            candidate, confidence = last_any, "low"

        if candidate is None:
            entry.correlation = "orphan"
            continue
        if entry.timestamp is None or candidate.timestamp is None:
            entry.correlation = "orphan"
            continue
        if entry.timestamp - candidate.timestamp > window:
            entry.correlation = "orphan"
            continue

        entry.group = candidate.switch_key
        entry.correlation = "inferred"
        entry.confidence = confidence


# ---------------------------------------------------------------------------
# Findings
# ---------------------------------------------------------------------------


def _normalise_proc(name: str) -> str:
    return name.strip().strip("[]").rsplit(".", 1)[-1].lower()


def analyse(entries: list[Entry]) -> list[Finding]:
    findings: list[Finding] = []

    # Bind counts observed per proc, from the {call proc(?,?,...)} debug lines.
    binds: dict[str, set[int]] = defaultdict(set)
    bind_example: dict[str, Entry] = {}
    for entry in entries:
        if entry.proc and entry.bind_count is not None:
            key = _normalise_proc(entry.proc)
            binds[key].add(entry.bind_count)
            bind_example.setdefault(key, entry)

    # Rule 1: SQL Server signature drift.
    for entry in entries:
        if entry.kind != REAL or entry.trace is None or not entry.trace.message:
            continue
        message = entry.trace.message

        too_many = TOO_MANY_ARGS_RE.search(message)
        missing = MISSING_ARG_RE.search(message)
        if not (too_many or missing):
            continue

        proc = (too_many or missing).group("proc")
        key = _normalise_proc(proc)
        evidence = [f"line {entry.line_no} [{entry.when}] {message}"]
        observed = sorted(binds.get(key, ()))
        if observed:
            counts = ", ".join(str(count) for count in observed)
            example = bind_example[key]
            evidence.append(
                f"line {example.line_no} bound {counts} parameter(s) to {proc}"
            )
            hint = (
                f"The SDK bound {counts} parameter(s); the procedure in the database "
                f"declares fewer."
            )
        else:
            hint = (
                "Enable the AUTHSDK stored-proc debug output to capture the "
                f"{{call {proc}(?,...)}} line and compare its '?' count against "
                "sys.parameters."
            )

        direction = "more" if too_many else "fewer"
        findings.append(
            Finding(
                severity="critical",
                title=f"Stored-procedure signature drift: {proc}",
                detail=(
                    f"The application sent {direction} arguments than {proc} declares in "
                    f"the database. {hint} This means the deployed application version and "
                    "the database schema version are out of step - the schema upgrade "
                    "scripts for the running release were not applied, only partially "
                    "applied, or the datasource points at a database/schema holding an "
                    "older copy of the procedure. Verify with: SELECT COUNT(*) FROM "
                    f"sys.parameters WHERE object_id = OBJECT_ID('{proc}');"
                ),
                evidence=evidence,
            )
        )

    # Rule 2: the same proc called with differing bind counts in one log.
    for proc, counts in sorted(binds.items()):
        if len(counts) > 1:
            findings.append(
                Finding(
                    severity="warning",
                    title=f"Inconsistent bind-parameter count: {proc}",
                    detail=(
                        f"{proc} was prepared with {len(counts)} different parameter "
                        f"counts ({', '.join(str(c) for c in sorted(counts))}) in this "
                        "log. Expect this only if the code path legitimately uses "
                        "different overloads; otherwise it points at mixed application "
                        "versions behind the same database."
                    ),
                )
            )

    # Rule 3: debug tracing left on.
    synthetic = [entry for entry in entries if entry.kind == SYNTHETIC]
    if len(synthetic) >= 10:
        findings.append(
            Finding(
                severity="info",
                title=f"Verbose debug tracing is on ({len(synthetic)} synthetic traces)",
                detail=(
                    "Each of these lines allocates a throwable and walks the whole stack "
                    "purely to log it. At production transaction rates this is a "
                    "measurable throughput cost; turn the debug level down once the "
                    "investigation is finished."
                ),
            )
        )

    # Rule 4: unattributable entries.
    orphans = [
        entry
        for entry in entries
        if entry.switch_key_absent and entry.correlation == "orphan"
    ]
    if orphans:
        findings.append(
            Finding(
                severity="info",
                title=f"{len(orphans)} entr(y/ies) could not be tied to a switch key",
                detail=(
                    "No keyed entry was found on the same thread inside the correlation "
                    "window. Widen it with --window, or include the log lines either side "
                    "of the excerpt."
                ),
                evidence=[f"line {entry.line_no} [{entry.when}] {entry.message[:80]}" for entry in orphans[:5]],
            )
        )

    return findings


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}


def render_text(
    entries: list[Entry],
    findings: list[Finding],
    source: str,
    preamble: int,
    only: str,
    limit: int,
) -> str:
    out: list[str] = []
    counts = Counter(entry.kind for entry in entries)

    out.append(f"Postilion log triage - {source}")
    out.append("=" * 72)
    out.append(f"Entries parsed : {len(entries)}")
    if preamble:
        out.append(f"Unparsed lines : {preamble} (before the first timestamped entry)")
    stamped = [entry for entry in entries if entry.timestamp]
    if stamped:
        out.append(f"Time span      : {stamped[0].when} -> {stamped[-1].when}")
    out.append("")

    out.append("Classification")
    out.append("-" * 72)
    for kind, label in (
        (REAL, "real exceptions"),
        (AMBIGUOUS, "ambiguous traces"),
        (SYNTHETIC, "synthetic debug traces"),
        (PLAIN, "plain entries (no trace)"),
    ):
        out.append(f"  {counts.get(kind, 0):>6}  {label}")
    out.append("")

    if findings:
        out.append("Findings")
        out.append("-" * 72)
        for finding in sorted(findings, key=lambda f: SEVERITY_ORDER[f.severity]):
            out.append(f"  [{finding.severity.upper()}] {finding.title}")
            for chunk in _wrap(finding.detail, 68):
                out.append(f"      {chunk}")
            for item in finding.evidence:
                out.append(f"      - {item}")
            out.append("")

    selected = [entry for entry in entries if only == "all" or entry.kind == only]
    interesting = [entry for entry in selected if entry.kind in (REAL, AMBIGUOUS)]
    if interesting:
        out.append("Real / ambiguous entries")
        out.append("-" * 72)
        for entry in interesting[:limit]:
            key = entry.switch_key or (
                f"~{entry.group}" if entry.group else "unattributed"
            )
            out.append(f"  [{entry.when}] line {entry.line_no}  ({entry.kind}, key={key})")
            out.append(f"      {entry.summary()}")
            if entry.trace and entry.trace.business_frame:
                out.append(f"      from {entry.trace.business_frame.label}")
            for cause in entry.trace.caused_by if entry.trace else []:
                out.append(f"      caused by {cause}")
        if len(interesting) > limit:
            out.append(f"  ... {len(interesting) - limit} more (raise --limit)")
        out.append("")

    procs = Counter(
        _normalise_proc(entry.proc) for entry in entries if entry.proc
    )
    if procs:
        bind_map: dict[str, set[int]] = defaultdict(set)
        for entry in entries:
            if entry.proc and entry.bind_count is not None:
                bind_map[_normalise_proc(entry.proc)].add(entry.bind_count)
        out.append("Stored procedures")
        out.append("-" * 72)
        width = max(len(name) for name in procs)
        for name, count in procs.most_common():
            seen = sorted(bind_map.get(name, ()))
            binds = ", ".join(str(value) for value in seen) if seen else "-"
            out.append(f"  {name.ljust(width)}  calls={count:<5} bind params={binds}")
        out.append("")

    correlations = Counter(entry.correlation for entry in entries)
    out.append("Switch-key correlation")
    out.append("-" * 72)
    out.append(f"  {correlations.get('direct', 0):>6}  carried a switch key")
    out.append(f"  {correlations.get('inferred', 0):>6}  inferred from thread/time adjacency")
    out.append(f"  {correlations.get('orphan', 0):>6}  unattributable")
    low = sum(
        1
        for entry in entries
        if entry.correlation == "inferred" and entry.confidence == "low"
    )
    if low:
        out.append(
            f"  note: {low} inference(s) at low confidence - the log carries no thread "
            "tag, so these rest on timestamp adjacency alone."
        )
    return "\n".join(out)


def _wrap(text: str, width: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current: list[str] = []
    for word in words:
        if current and sum(len(w) + 1 for w in current) + len(word) > width:
            lines.append(" ".join(current))
            current = []
        current.append(word)
    if current:
        lines.append(" ".join(current))
    return lines


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Triage Postilion realtime logs: separate synthetic debug "
        "traces from real failures and correlate entries by switch key.",
    )
    parser.add_argument("logfile", help="path to the log file, or - for stdin")
    parser.add_argument(
        "--only",
        choices=["all", REAL, SYNTHETIC, AMBIGUOUS, PLAIN],
        default="all",
        help="restrict the detail listing to one classification (default: all)",
    )
    parser.add_argument(
        "--window",
        type=int,
        default=2000,
        help="correlation window in milliseconds (default: 2000)",
    )
    parser.add_argument(
        "--year",
        type=int,
        default=None,
        help="year to assume, since Postilion timestamps omit it (default: current)",
    )
    parser.add_argument(
        "--limit", type=int, default=20, help="max entries to list (default: 20)"
    )
    parser.add_argument("--json", action="store_true", help="emit JSON instead of a report")
    parser.add_argument(
        "--fail-on-real",
        action="store_true",
        help="exit 1 if any real exception was found (for monitoring hooks)",
    )
    args = parser.parse_args(argv)

    if args.logfile == "-":
        text, source = sys.stdin.read(), "<stdin>"
    else:
        path = Path(args.logfile)
        if not path.is_file():
            parser.error(f"no such file: {path}")
        text, source = path.read_text(encoding="utf-8", errors="replace"), str(path)

    entries, preamble = parse_log(text, year=args.year)
    correlate(entries, window_ms=args.window)
    findings = analyse(entries)

    if args.json:
        payload = {
            "source": source,
            "entries_parsed": len(entries),
            "unparsed_lines": preamble,
            "counts": dict(Counter(entry.kind for entry in entries)),
            "findings": [finding.to_dict() for finding in findings],
            "entries": [
                entry.to_dict()
                for entry in entries
                if args.only == "all" or entry.kind == args.only
            ],
        }
        print(json.dumps(payload, indent=2))
    else:
        print(render_text(entries, findings, source, preamble, args.only, args.limit))

    if args.fail_on_real and any(entry.kind == REAL for entry in entries):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
