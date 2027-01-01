"""Parse and lint systemd .timer units."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .rules import Finding, LintOptions, make_finding

TRIGGER_KEYS = {
    "OnCalendar", "OnActiveSec", "OnBootSec", "OnStartupSec",
    "OnUnitActiveSec", "OnUnitInactiveSec", "OnSuccessSec", "OnFailureSec",
}
SHORTHANDS = {
    "minutely", "hourly", "daily", "monthly", "weekly", "yearly",
    "quarterly", "semiannually", "annually",
}
DOW_WORDS = r"(?:mon|tue|wed|thu|fri|sat|sun|monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
DOW_ITEM = rf"{DOW_WORDS}(?:\.\.{DOW_WORDS})?"
DOW_RE = re.compile(rf"^{DOW_ITEM}(?:,{DOW_ITEM})*$", re.IGNORECASE)
DATE_CHARS_RE = re.compile(r"^[0-9*][0-9*\-.,~]*$")
TIME_CHARS_RE = re.compile(r"^[0-9*][0-9*:.,/~]*$")
TZ_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_+\-/]*$")


@dataclass
class TimerFile:
    source: str
    on_calendar: List[Tuple[str, int]] = field(default_factory=list)
    triggers: List[Tuple[str, str, int]] = field(default_factory=list)
    unit: Optional[str] = None
    persistent: Optional[str] = None
    wanted_by: Optional[str] = None
    sections_seen: List[str] = field(default_factory=list)


def parse_timer_text(text: str, source: str) -> TimerFile:
    tf = TimerFile(source=source)
    section = ""
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            if section not in tf.sections_seen:
                tf.sections_seen.append(section)
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if section == "Timer" and key in TRIGGER_KEYS:
            tf.triggers.append((key, value, lineno))
            if key == "OnCalendar":
                tf.on_calendar.append((value, lineno))
            continue
        if section == "Timer" and key == "Persistent":
            tf.persistent = value
        elif section == "Timer" and key == "Unit":
            tf.unit = value
        elif section == "Install" and key == "WantedBy":
            tf.wanted_by = value
    return tf


def parse_timer_file(path: str) -> TimerFile:
    with open(path, "rb") as fh:
        text = fh.read().decode("utf-8", errors="replace")
    return parse_timer_text(text, source=path)


def _valid_date_token(tok: str) -> bool:
    if not DATE_CHARS_RE.match(tok):
        return False
    if re.search(r"\d{5,}", tok):
        return False
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", tok)
    if m:
        month, day = int(m.group(2)), int(m.group(3))
        return 1 <= month <= 12 and 1 <= day <= 31
    m = re.fullmatch(r"(\d{2})-(\d{2})", tok)
    if m:
        month, day = int(m.group(1)), int(m.group(2))
        return 1 <= month <= 12 and 1 <= day <= 31
    return True


def _valid_time_component(comp: str, hi: int) -> bool:
    if comp == "" or comp == "*":
        return True
    for item in comp.split(","):
        base = item.split("/", 1)[0]
        if base in ("", "*"):
            continue
        if ".." in base:
            ends = base.split("..")
            if len(ends) != 2:
                return False
            for e in ends:
                if e == "*":
                    continue
                if not e.isdigit() or int(e) > hi:
                    return False
            continue
        if not base.isdigit() or int(base) > hi:
            return False
    return True


def _valid_time_token(tok: str) -> bool:
    if not TIME_CHARS_RE.match(tok):
        return False
    parts = tok.split(":")
    if len(parts) > 3:
        return False
    limits = [23, 59, 59]
    for i, part in enumerate(parts):
        if not _valid_time_component(part, limits[i]):
            return False
    return True


def is_valid_oncalendar(value: str) -> bool:
    value = value.strip()
    if not value:
        return False
    if value.lower() in SHORTHANDS:
        return True
    tokens = value.split()
    if not tokens or len(tokens) > 4:
        return False

    matched = 0
    idx = 0
    if DOW_RE.match(tokens[idx]):
        idx += 1
        matched += 1
    if idx < len(tokens) and _valid_date_token(tokens[idx]) and not _valid_time_token(tokens[idx]):
        idx += 1
        matched += 1
    if idx < len(tokens) and _valid_time_token(tokens[idx]):
        idx += 1
        matched += 1
    if idx < len(tokens) and TZ_RE.match(tokens[idx]):
        idx += 1
    return matched >= 1 and idx == len(tokens)


def lint_timer(timer: TimerFile, lang: str = "zh", opts: Optional[LintOptions] = None) -> List[Finding]:
    opts = opts or LintOptions()
    findings: List[Finding] = []

    if not timer.triggers:
        findings.append(make_finding("TIMER001", timer.source, 1, lang))

    for value, lineno in timer.on_calendar:
        if not is_valid_oncalendar(value):
            findings.append(make_finding("TIMER002", timer.source, lineno, lang, value=value))

    if timer.on_calendar and (timer.persistent is None or timer.persistent.lower() not in ("true", "yes", "1", "on")):
        line = timer.on_calendar[0][1]
        findings.append(make_finding("TIMER004", timer.source, line, lang))

    if opts.check_files:
        unit = timer.unit or os.path.basename(timer.source).removesuffix(".timer") + ".service"
        if not unit.endswith(".service"):
            unit = unit + ".service"
        candidates = [os.path.join(os.path.dirname(timer.source), unit)]
        if os.path.isabs(timer.source):
            candidates += [
                os.path.join("/etc/systemd/system", unit),
                os.path.join("/usr/lib/systemd/system", unit),
                os.path.join("/lib/systemd/system", unit),
            ]
        if not any(os.path.exists(c) for c in candidates):
            findings.append(make_finding("TIMER003", timer.source, 1, lang, unit=unit))

    if timer.wanted_by is None or not timer.wanted_by.strip():
        findings.append(make_finding("TIMER005", timer.source, 1, lang))

    findings.sort(key=lambda f: (f.line, f.rule))
    return findings
