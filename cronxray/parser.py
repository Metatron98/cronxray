"""Parse crontab files in user and system dialects."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .expr import CronError, CronExpr, parse_cron_expr

ENV_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
ENV_SPACED_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s+=(.*)$")

MISSING_NEWLINE = "CRON009"
ENV_SPACED = "CRON008"
UNESCAPED_PERCENT = "CRON006"
TRAILING_COMMENT = "CRON007"
INVALID_LINE = "CRON001"


@dataclass
class Job:
    source: str
    lineno: int
    raw: str
    dialect: str
    expr_raw: str
    expr: Optional[CronExpr] = None
    parse_error: Optional[str] = None
    user: Optional[str] = None
    command: str = ""
    macro: Optional[str] = None

    @property
    def schedule_key(self) -> str:
        if self.expr is not None:
            return self.expr.canonical
        return self.expr_raw


@dataclass
class EnvAssign:
    source: str
    lineno: int
    name: str
    value: str
    raw: str
    spaced: bool = False


@dataclass
class ParsedFile:
    source: str
    dialect: str
    jobs: List[Job] = field(default_factory=list)
    env: List[EnvAssign] = field(default_factory=list)
    issues: List[dict] = field(default_factory=list)
    ends_with_newline: bool = True
    last_lineno: int = 0

    def env_value(self, name: str, default: Optional[str] = None) -> Optional[str]:
        value = default
        for item in self.env:
            if item.name == name:
                value = item.value
        return value


def detect_dialect(path: str) -> str:
    """Guess whether a crontab file is in system (user column) dialect."""
    base = os.path.basename(path)
    parent = os.path.basename(os.path.dirname(os.path.abspath(path)))
    if base == "crontab" or parent in ("cron.d", "cron.hourly", "cron.daily", "cron.weekly", "cron.monthly"):
        return "system"
    return "user"


def strip_quotes(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def has_unescaped_percent(command: str) -> bool:
    i = 0
    while i < len(command):
        ch = command[i]
        if ch == "\\" and i + 1 < len(command):
            i += 2
            continue
        if ch == "%":
            return True
        i += 1
    return False


def parse_crontab_text(
    text: str,
    source: str,
    dialect: str = "user",
) -> ParsedFile:
    """Parse crontab text. `dialect` is 'user' or 'system'."""
    if dialect not in ("user", "system"):
        raise ValueError(f"unknown dialect: {dialect}")

    parsed = ParsedFile(source=source, dialect=dialect)
    parsed.ends_with_newline = (text == "" or text.endswith("\n"))
    lines = text.splitlines()
    parsed.last_lineno = len(lines)

    for idx, raw_line in enumerate(lines, start=1):
        line = raw_line.rstrip("\r")
        if line.strip() == "":
            continue
        if line.lstrip().startswith("#"):
            continue

        env_match = ENV_RE.match(line)
        spaced_match = None if env_match else ENV_SPACED_RE.match(line)
        if env_match or spaced_match:
            m = env_match or spaced_match
            assert m is not None
            name, value = m.group(1), strip_quotes(m.group(2))
            spaced = spaced_match is not None
            parsed.env.append(
                EnvAssign(
                    source=source, lineno=idx, name=name, value=value, raw=line, spaced=spaced
                )
            )
            if spaced:
                parsed.issues.append(
                    {
                        "rule": ENV_SPACED,
                        "lineno": idx,
                        "data": {"name": name, "value": value},
                    }
                )
            continue

        stripped_line = line.strip()
        jobs_from_line = _parse_job_line(stripped_line, source, idx, dialect, parsed)
        if jobs_from_line is not None:
            parsed.jobs.append(jobs_from_line)

    return parsed


def _split_tokens(text: str, maxsplit: int) -> List[str]:
    return text.split(None, maxsplit)


def _parse_job_line(
    line: str,
    source: str,
    lineno: int,
    dialect: str,
    parsed: ParsedFile,
) -> Optional[Job]:
    if line.startswith("@"):
        token = line.split(None, 1)[0]
        macro = token.lower()
        rest = line[len(token):].strip()
        if dialect == "system":
            parts = rest.split(None, 1)
            user = parts[0] if parts else None
            command = parts[1] if len(parts) > 1 else ""
            if user is None or command == "":
                parsed.issues.append(
                    {
                        "rule": INVALID_LINE,
                        "lineno": lineno,
                        "data": {
                            "kind": "MACRO_USER",
                            "macro": macro.lstrip("@"),
                            "line_report": repr(line),
                        },
                    }
                )
                return None
        else:
            user = None
            command = rest
        if command == "":
            parsed.issues.append(
                {
                    "rule": INVALID_LINE,
                    "lineno": lineno,
                    "data": {
                        "kind": "MACRO_CMD",
                        "macro": macro.lstrip("@"),
                        "line_report": repr(line),
                    },
                }
            )
            return None
        job = Job(
            source=source,
            lineno=lineno,
            raw=line,
            dialect=dialect,
            expr_raw=token,
            user=user,
            command=command,
            macro=macro,
        )
        if macro == "@reboot":
            return job
        try:
            job.expr = parse_cron_expr(token)
        except CronError as exc:
            job.parse_error = str(exc)
        return job

    if dialect == "system":
        parts = _split_tokens(line, 6)
        needed = 7
    else:
        parts = _split_tokens(line, 5)
        needed = 6

    if len(parts) < needed:
        # A line that looks like a job but with too few fields (e.g. 4 fields)
        # is usually a typo; flag it instead of silently ignoring.
        if len(parts) >= 2 and any(ch.isdigit() or ch in "*" for ch in parts[0]):
            parsed.issues.append(
                {
                    "rule": INVALID_LINE,
                    "lineno": lineno,
                    "data": {"kind": "SHORT", "line_report": repr(line)},
                }
            )
        return None

    expr_raw = " ".join(parts[:5])
    if dialect == "system":
        user = parts[5]
        command = parts[6]
    else:
        user = None
        command = parts[5]

    job = Job(
        source=source,
        lineno=lineno,
        raw=line,
        dialect=dialect,
        expr_raw=expr_raw,
        user=user,
        command=command.strip(),
    )
    try:
        job.expr = parse_cron_expr(expr_raw)
    except CronError as exc:
        job.parse_error = str(exc)
    return job


def parse_crontab_file(path: str, dialect: Optional[str] = None) -> ParsedFile:
    with open(path, "rb") as fh:
        data = fh.read()
    text = data.decode("utf-8", errors="replace")
    if dialect is None or dialect == "auto":
        dialect = detect_dialect(path)
    return parse_crontab_text(text, source=path, dialect=dialect)
