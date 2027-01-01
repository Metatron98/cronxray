"""Rule catalog and linting engine for cron files and systemd timers."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, asdict
from datetime import datetime
from typing import Dict, List, Optional, Sequence

from .expr import CronError, next_runs
from .parser import ParsedFile, Job, has_unescaped_percent
from . import parser as parser_mod

SEVERITY_ORDER = {"info": 1, "warning": 2, "error": 3}

SHELL_KEYWORDS = {"if", "for", "while", "until", "case", "test", "[", "cd", "exec", "set", "export", ".", "echo", "printf", "date", "true", "false"}
INTERPRETERS = {"sh", "bash", "dash", "zsh", "ksh", "python", "python3", "perl", "ruby", "node", "php", "pwsh"}
ENV_PREFIX_RE = re.compile(r"^(?:[A-Za-z_][A-Za-z0-9_]*=(?:\"[^\"]*\"|'[^']*'|\S*)\s+)+")

MESSAGES = {
    "zh": {
        "CRON001": (
            "无效的定时行：{error}",
            "检查 5 个字段（分 时 日 月 周）：分 0-59、时 0-23、日 1-31、月 1-12、周 0-7（0=周日）。",
        ),
        "CRON001_MACRO_USER": (
            "宏行 @{macro} 在系统 crontab 中缺少用户或命令：{line_report}",
            "系统级条目要在宏后写运行用户和命令，例如：@{macro} root /usr/local/bin/job.sh",
        ),
        "CRON001_MACRO_CMD": (
            "宏行 @{macro} 缺少命令：{line_report}",
            "写成 @{macro} /path/to/command 的形式。",
        ),
        "CRON001_SHORT": (
            "无法解析的定时任务行（字段数不足）：{line_report}",
            "系统 crontab 格式为「分 时 日 月 周 用户 命令」，用户 crontab 为「分 时 日 月 周 命令」。",
        ),
        "CRON002": (
            "命令没有重定向输出，也没把 MAILTO 设为空，cron 会把每次运行输出寄给 MAILTO 或本机用户",
            '在命令末尾加 >/var/log/xxx.log 2>&1，或在文件顶部写 MAILTO=""（确实不需要邮件时）。',
        ),
        "CRON003": (
            "{count} 个任务使用同一调度「{expr}」（第 {lines} 行），会在同一分钟集中启动",
            "错开分钟或小时，避免整点惊群、同时抢 IO/CPU。",
        ),
        "CRON004": (
            "命令「{token}」不是绝对路径，cron 的 PATH 通常只有 /usr/bin:/bin",
            "命令里写绝对路径，或在文件顶部设置 PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin。",
        ),
        "CRON005_MISSING": (
            "命令引用的路径「{path}」在本机不存在",
            "检查拼写、挂载点或是否部署到这台机器；路径不存在时 cron 会静默失败。",
        ),
        "CRON005_NOEXEC": (
            "命令引用的路径「{path}」没有执行权限",
            "执行 chmod +x {path}，或改用 /bin/bash {path} 的方式调用。",
        ),
        "CRON006": (
            "命令里有未转义的 %（第 {col} 个字符），cron 会把它当作换行/标准输入，其后的内容会被当成输入吃掉",
            r"把 % 写成 \% ，或者把整段逻辑放进脚本里执行。",
        ),
        "CRON007": (
            "命令行尾的「# …」不会被当作注释，而是会变成命令参数",
            "删掉行尾注释，或把逻辑写进脚本。",
        ),
        "CRON008": (
            "环境变量 {name} 的等号两侧有空格，cron 会把整行当成命令执行",
            "改成 {name}={value}（等号两侧不要留空格）。",
        ),
        "CRON009": (
            "文件最后一行没有换行符，部分 cron 实现会直接忽略这一行",
            "在文件末尾补一个换行符。",
        ),
        "CRON010": (
            "该调度永远不会触发（例如 2 月 31 日这样的日期组合）",
            "检查「日」和「月」的组合。",
        ),
        "CRON011": (
            "每分钟都会执行，确认是有意为之",
            "如果不是，改成具体分钟，例如 */5 * * * *。",
        ),
        "CRON012": (
            "与第 {first} 行重复（调度、用户、命令都相同）",
            "删除重复条目，避免同一分钟跑两遍。",
        ),
        "CRON016": (
            "「日」（{dom}）与「周」（{dow}）同时被限定：cron 按“或”匹配，满足其一就会触发，而不是同时满足",
            "如果需要“且”，在命令里用 date +%u 自行判断，或拆成两条任务。",
        ),
        "TIMER001": (
            "定时器没有任何触发条件（OnCalendar / OnBootSec / OnUnitActiveSec 等）",
            "在 [Timer] 段里加 OnCalendar= 或 OnBootSec=/OnUnitActiveSec=。",
        ),
        "TIMER002": (
            "OnCalendar 表达式无效：{value}",
            "参考 systemd.time(7)，例如 OnCalendar=*-*-* 03:30:00 或 OnCalendar=Mon..Fri 09:00。",
        ),
        "TIMER003": (
            "找不到对应的服务单元 {unit}",
            "创建 {unit}（与 .timer 同目录），或用 Unit= 指定正确的服务名。",
        ),
        "TIMER004": (
            "使用了 OnCalendar 但没有设置 Persistent=true，关机期间错过的任务不会补跑",
            "在 [Timer] 段加 Persistent=true。",
        ),
        "TIMER005": (
            "没有 [Install] WantedBy=，systemctl enable 不会生效",
            "在 [Install] 段加 WantedBy=timers.target。",
        ),
    },
    "en": {
        "CRON001": (
            "Invalid schedule: {error}",
            "Check the 5 fields (minute hour day month weekday): 0-59, 0-23, 1-31, 1-12, 0-7 (0=Sunday).",
        ),
        "CRON001_MACRO_USER": (
            "Macro line @{macro} needs a user and a command in a system crontab: {line_report}",
            "System entries take the form: @{macro} root /usr/local/bin/job.sh",
        ),
        "CRON001_MACRO_CMD": (
            "Macro line @{macro} has no command: {line_report}",
            "Use the form @{macro} /path/to/command.",
        ),
        "CRON001_SHORT": (
            "Unparseable cron line (not enough fields): {line_report}",
            "System crontabs need 'min hour dom month dow user command'; user crontabs need 'min hour dom month dow command'.",
        ),
        "CRON002": (
            "Output is not redirected and MAILTO is not empty — cron mails every run's output to MAILTO / the local user",
            'Append >/var/log/xxx.log 2>&1, or set MAILTO="" at the top of the file if mail is really unwanted.',
        ),
        "CRON003": (
            "{count} jobs share the same schedule \"{expr}\" (lines {lines}) and will start in the same minute",
            "Stagger minutes or hours to avoid a thundering herd on CPU/IO.",
        ),
        "CRON004": (
            "Command \"{token}\" is not an absolute path; cron's PATH is usually only /usr/bin:/bin",
            "Use absolute paths, or set PATH=... at the top of the crontab.",
        ),
        "CRON005_MISSING": (
            "Path referenced by the command does not exist on this host: {path}",
            "Check spelling, mounts, or whether the file is deployed here; cron fails silently when it is missing.",
        ),
        "CRON005_NOEXEC": (
            "Path referenced by the command is not executable: {path}",
            "Run chmod +x {path}, or invoke it as /bin/bash {path}.",
        ),
        "CRON006": (
            "Unescaped % in the command (character {col}); cron turns it into a newline/stdin and swallows the rest",
            r"Escape it as \% or move the logic into a script.",
        ),
        "CRON007": (
            "A trailing \"# ...\" is not a comment to cron — it becomes arguments of the command",
            "Remove the trailing comment or move the logic into a script.",
        ),
        "CRON008": (
            "Spaces around '=' in the environment assignment {name}; cron runs the whole line as a command instead",
            "Write {name}={value} with no spaces around '='.",
        ),
        "CRON009": (
            "The last line has no trailing newline; some cron implementations silently ignore it",
            "Add a newline at the end of the file.",
        ),
        "CRON010": (
            "This schedule never fires (e.g. Feb 31)",
            "Check the day-of-month and month combination.",
        ),
        "CRON011": (
            "Runs every minute — make sure that is intended",
            "If not, use an explicit minute such as */5 * * * *.",
        ),
        "CRON012": (
            "Duplicate of line {first} (same schedule, user and command)",
            "Remove the duplicate so the job does not run twice in the same minute.",
        ),
        "CRON016": (
            "Both day-of-month ({dom}) and day-of-week ({dow}) are restricted: cron ORs them, so either match triggers the job",
            "If you need AND, check `date +%u` inside the command or split it into two jobs.",
        ),
        "TIMER001": (
            "Timer has no trigger (OnCalendar / OnBootSec / OnUnitActiveSec, ...)",
            "Add OnCalendar= or OnBootSec=/OnUnitActiveSec= under [Timer].",
        ),
        "TIMER002": (
            "Invalid OnCalendar expression: {value}",
            "See systemd.time(7), e.g. OnCalendar=*-*-* 03:30:00 or OnCalendar=Mon..Fri 09:00.",
        ),
        "TIMER003": (
            "Service unit not found: {unit}",
            "Create {unit} next to the .timer, or point Unit= at the right service.",
        ),
        "TIMER004": (
            "OnCalendar is used without Persistent=true — runs missed during downtime are not backfilled",
            "Add Persistent=true under [Timer].",
        ),
        "TIMER005": (
            "No [Install] WantedBy=, so systemctl enable will not work",
            "Add WantedBy=timers.target under [Install].",
        ),
    },
}


@dataclass
class Finding:
    rule: str
    severity: str
    source: str
    line: int
    message: str
    hint: str = ""

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)

    def severity_rank(self) -> int:
        return SEVERITY_ORDER.get(self.severity, 0)


def severity_for(rule: str) -> str:
    return RULE_SEVERITY[rule]


RULE_SEVERITY = {
    "CRON001": "error",
    "CRON002": "warning",
    "CRON003": "warning",
    "CRON004": "warning",
    "CRON005": "warning",
    "CRON006": "error",
    "CRON007": "warning",
    "CRON008": "warning",
    "CRON009": "warning",
    "CRON010": "error",
    "CRON011": "info",
    "CRON012": "warning",
    "CRON016": "warning",
    "TIMER001": "error",
    "TIMER002": "error",
    "TIMER003": "warning",
    "TIMER004": "warning",
    "TIMER005": "info",
}


def _msg(key: str, lang: str, **kwargs: object) -> Dict[str, str]:
    table = MESSAGES.get(lang) or MESSAGES["en"]
    message, hint = table[key]
    if kwargs:
        message = message.format(**kwargs)
        hint = hint.format(**kwargs)
    return {"message": message, "hint": hint}


def make_finding(rule: str, source: str, line: int, lang: str, key: Optional[str] = None, **kwargs: object) -> Finding:
    text = _msg(key or rule, lang, **kwargs)
    return Finding(
        rule=rule,
        severity=severity_for(rule),
        source=source,
        line=line,
        message=text["message"],
        hint=text["hint"],
    )


@dataclass
class LintOptions:
    check_files: bool = True
    now: Optional[datetime] = None
    has_redirect: bool = True


def _strip_env_prefix(command: str) -> str:
    stripped = command
    while True:
        m = ENV_PREFIX_RE.match(stripped)
        if not m:
            return stripped
        stripped = stripped[m.end():]


def _first_token(command: str) -> str:
    body = _strip_env_prefix(command.strip())
    if not body:
        return ""
    return body.split(None, 1)[0]


def _has_redirect(command: str) -> bool:
    escaped = False
    for ch in command:
        if escaped:
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            continue
        if ch in (">", "|"):
            return True
    return False


def _command_paths(command: str) -> List[tuple]:
    """Return (path, needs_exec) pairs that look like absolute local paths."""
    body = _strip_env_prefix(command.strip())
    if not body:
        return []
    tokens = body.split()
    out: List[tuple] = []
    first = tokens[0]
    if first.startswith("/") and not any(ch in first for ch in "<>$`"):
        base = os.path.basename(first)
        if base in INTERPRETERS:
            for tok in tokens[1:]:
                if tok.startswith("-"):
                    continue
                if tok.startswith("/") and not any(ch in tok for ch in "<>$`"):
                    out.append((tok, False))
                break
        else:
            out.append((first, True))
    return out


def _check_path(path: str, needs_exec: bool) -> Optional[str]:
    if not os.path.exists(path):
        return "missing"
    if needs_exec and not os.access(path, os.X_OK):
        return "noexec"
    return None


def lint_cron_text(parsed: ParsedFile, lang: str = "zh", opts: Optional[LintOptions] = None) -> List[Finding]:
    opts = opts or LintOptions()
    now = opts.now or datetime.now().astimezone()
    findings: List[Finding] = []

    for issue in parsed.issues:
        rule = issue["rule"]
        data = dict(issue.get("data", {}))
        key = f"{rule}_{data.get('kind', '')}".rstrip("_")
        if key not in (MESSAGES.get(lang) or MESSAGES["en"]):
            key = rule
        findings.append(make_finding(rule, parsed.source, issue["lineno"], lang, key, **data))

    if len(parsed.jobs) > 0 and not parsed.ends_with_newline:
        findings.append(make_finding("CRON009", parsed.source, parsed.last_lineno, lang))

    mailto = parsed.env_value("MAILTO")

    dup_first: Dict[tuple, int] = {}
    groups: Dict[str, List[Job]] = {}

    for job in parsed.jobs:
        line = job.lineno
        if job.macro == "@reboot":
            expr_ok = True
        else:
            expr_ok = job.expr is not None
            if job.parse_error:
                findings.append(
                    make_finding("CRON001", parsed.source, line, lang, error=job.parse_error)
                )

        cmd = job.command
        if not cmd:
            continue

        if has_unescaped_percent(cmd):
            col = _percent_column(cmd)
            findings.append(make_finding("CRON006", parsed.source, line, lang, col=col))

        h = cmd.find(" #")
        if h != -1 and not _inside_quotes(cmd, h + 1):
            findings.append(make_finding("CRON007", parsed.source, line, lang))

        if not _has_redirect(cmd) and mailto != "":
            findings.append(make_finding("CRON002", parsed.source, line, lang))

        token = _first_token(cmd)
        if token and not token.startswith("/") and token not in SHELL_KEYWORDS and not token.startswith("("):
            findings.append(make_finding("CRON004", parsed.source, line, lang, token=token))

        if opts.check_files:
            for path, needs_exec in _command_paths(cmd):
                problem = _check_path(path, needs_exec)
                if problem == "missing":
                    findings.append(make_finding("CRON005", parsed.source, line, lang, "CRON005_MISSING", path=path))
                elif problem == "noexec":
                    findings.append(make_finding("CRON005", parsed.source, line, lang, "CRON005_NOEXEC", path=path))

        if expr_ok and job.expr is not None:
            if job.expr.minute.raw == "*" and job.expr.hour.raw == "*":
                findings.append(make_finding("CRON011", parsed.source, line, lang))

            if not job.expr.dom.star and not job.expr.dow.star:
                findings.append(
                    make_finding(
                        "CRON016", parsed.source, line, lang,
                        dom=job.expr.dom.raw, dow=job.expr.dow.raw,
                    )
                )

            if not next_runs(job.expr, now, 1):
                findings.append(make_finding("CRON010", parsed.source, line, lang))

        if expr_ok:
            key = (job.schedule_key, job.user or "", " ".join(cmd.split()))
            if key in dup_first:
                findings.append(
                    make_finding("CRON012", parsed.source, line, lang, first=dup_first[key])
                )
            else:
                dup_first[key] = line
            groups.setdefault(job.schedule_key, []).append(job)

    for schedule, jobs in groups.items():
        if len(jobs) >= 3:
            lines = ", ".join(str(j.lineno) for j in jobs)
            findings.append(
                make_finding(
                    "CRON003", parsed.source, jobs[0].lineno, lang,
                    count=len(jobs), expr=schedule, lines=lines,
                )
            )

    findings.sort(key=lambda f: (f.line, f.rule))
    return findings


def _percent_column(command: str) -> int:
    i = 0
    while i < len(command):
        if command[i] == "\\" and i + 1 < len(command):
            i += 2
            continue
        if command[i] == "%":
            return i + 1
        i += 1
    return 0


def _inside_quotes(command: str, index: int) -> bool:
    quote = None
    escaped = False
    for ch in command[:index]:
        if escaped:
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            continue
        if quote:
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
    return quote is not None


def filter_ignored(findings: Sequence[Finding], ignored_rules: Sequence[str]) -> List[Finding]:
    ignore = {r.upper() for r in ignored_rules}
    return [f for f in findings if f.rule not in ignore]
