"""Command line interface for cronxray."""

from __future__ import annotations

import argparse
import glob
import json
import os
import subprocess
import sys
from datetime import datetime
from typing import List, Optional, Sequence, Tuple

from . import __version__
from .expr import CronError, describe, next_runs, parse_cron_expr
from .parser import detect_dialect, parse_crontab_file, parse_crontab_text
from .render import (
    exit_code_for,
    render_json,
    render_rules,
    render_sarif,
    render_text,
)
from .rules import Finding, LintOptions, filter_ignored, lint_cron_text
from .systemd import lint_timer, parse_timer_file, parse_timer_text

WEEKDAYS_ZH = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
WEEKDAYS_EN = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def default_lang() -> str:
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(var)
        if value:
            lowered = value.lower()
            if lowered.startswith("zh"):
                return "zh"
            return "en"
    return "zh"


def resolve_lang(value: str) -> str:
    if value == "auto":
        return default_lang()
    return "zh" if value.startswith("zh") else "en"


def parse_iso(value: str) -> datetime:
    text = value.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"无法解析时间 {value!r}，请用 ISO 格式，例如 2027-01-01T09:00")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return dt


def _collect_dir(directory: str) -> List[str]:
    out: List[str] = []
    cron_d = os.path.basename(os.path.abspath(directory)) == "cron.d"
    skip_exts = (".service", ".conf", ".md", ".txt", ".yml", ".yaml", ".json", ".py", ".sh", ".toml", ".timer.d")
    for entry in sorted(os.listdir(directory)):
        if entry.startswith(".") or entry.endswith(("~", ".bak", ".swp", ".rpmnew", ".rpmsave", ".dpkg-old", ".dpkg-dist")):
            continue
        path = os.path.join(directory, entry)
        if not os.path.isfile(path):
            continue
        if entry.endswith(".timer"):
            out.append(path)
        elif entry.endswith(skip_exts):
            continue
        elif cron_d and "." in entry:
            continue
        else:
            out.append(path)
    return out


def _system_files() -> List[str]:
    files: List[str] = []
    if os.path.isfile("/etc/crontab"):
        files.append("/etc/crontab")
    if os.path.isdir("/etc/cron.d"):
        for entry in sorted(os.listdir("/etc/cron.d")):
            if entry.startswith(".") or "." in entry:
                continue
            path = os.path.join("/etc/cron.d", entry)
            if os.path.isfile(path):
                files.append(path)
    for pattern in ("/etc/systemd/system/*.timer", "/etc/systemd/system/*.timer.d/*.conf"):
        files.extend(sorted(p for p in glob.glob(pattern) if os.path.isfile(p) and not p.endswith(".conf")))
    return files


def _read_user_crontab(lang: str) -> Tuple[str, str]:
    try:
        proc = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=10)
    except FileNotFoundError:
        raise RuntimeError("找不到 crontab 命令；请传入文件路径，或用 --system 检查系统级定时任务。")
    except subprocess.TimeoutExpired:
        raise RuntimeError("读取用户 crontab 超时（crontab -l）。")
    if proc.returncode != 0:
        msg = (proc.stderr or "").strip()
        if "no crontab for" in msg.lower():
            return "", "crontab -l"
        raise RuntimeError(f"读取用户 crontab 失败：{msg or 'crontab -l 返回非零'}")
    return proc.stdout, "crontab -l"


def run_check(args: argparse.Namespace) -> int:
    lang = resolve_lang(args.lang)
    color = (not args.no_color) and sys.stdout.isatty()
    opts = LintOptions(
        check_files=not args.no_file_check,
        now=args.now,
    )
    ignored = [r.strip() for item in (args.ignore or []) for r in item.split(",") if r.strip()]

    inputs: List[Tuple[str, str]] = []  # (kind, path-or-label)
    stdin_text: Optional[str] = None

    if args.paths:
        for raw in args.paths:
            if raw == "-":
                stdin_text = sys.stdin.read()
                inputs.append(("cron", "<stdin>"))
                continue
            if not any(ch in raw for ch in "*?[") and not os.path.exists(raw):
                print(f"cronxray: 路径不存在：{raw}", file=sys.stderr)
                return 2
            matches = sorted(glob.glob(raw)) if any(ch in raw for ch in "*?[") else [raw]
            if not matches:
                print(f"cronxray: 路径不存在：{raw}", file=sys.stderr)
                return 2
            for path in matches:
                if os.path.isdir(path):
                    children = _collect_dir(path)
                    for child in children:
                        inputs.append(("timer" if child.endswith(".timer") else "cron", child))
                elif os.path.isfile(path):
                    inputs.append(("timer" if path.endswith(".timer") else "cron", path))
                else:
                    print(f"cronxray: 不是文件或目录：{path}", file=sys.stderr)
                    return 2
    elif args.system:
        sys_files = _system_files()
        if not sys_files:
            print("cronxray: 没有找到 /etc/crontab、/etc/cron.d/* 或 /etc/systemd/system/*.timer", file=sys.stderr)
            return 2
        for path in sys_files:
            inputs.append(("timer" if path.endswith(".timer") else "cron", path))
    else:
        try:
            text, label = _read_user_crontab(lang)
        except RuntimeError as exc:
            print(f"cronxray: {exc}", file=sys.stderr)
            return 2
        stdin_text = text
        inputs.append(("cron", label))

    findings: List[Finding] = []
    files: List[str] = []
    for kind, source in inputs:
        files.append(source)
        try:
            if kind == "timer":
                timer = parse_timer_file(source)
                findings.extend(lint_timer(timer, lang=lang, opts=opts))
            else:
                if source == "<stdin>" and stdin_text is not None:
                    dialect = "user" if args.dialect == "auto" else args.dialect
                    parsed = parse_crontab_text(stdin_text, source=source, dialect=dialect)
                elif source == "crontab -l" and stdin_text is not None:
                    dialect = "user" if args.dialect == "auto" else args.dialect
                    parsed = parse_crontab_text(stdin_text, source=source, dialect=dialect)
                else:
                    parsed = parse_crontab_file(source, dialect=None if args.dialect == "auto" else args.dialect)
                findings.extend(lint_cron_text(parsed, lang=lang, opts=opts))
        except OSError as exc:
            print(f"cronxray: 无法读取 {source}: {exc}", file=sys.stderr)
            return 2

    findings = filter_ignored(findings, ignored)

    if args.format == "json":
        sys.stdout.write(render_json(findings, files) + "\n")
    elif args.format == "sarif":
        sys.stdout.write(render_sarif(findings, files, lang=lang) + "\n")
    else:
        sys.stdout.write(render_text(findings, files, lang=lang, color=color))

    return exit_code_for(findings, args.fail_on)


def run_explain(args: argparse.Namespace) -> int:
    lang = resolve_lang(args.lang)
    try:
        expr = parse_cron_expr(args.expr)
    except CronError as exc:
        print(f"cronxray: 无效的 cron 表达式：{exc}", file=sys.stderr)
        return 2

    start = args.from_time or datetime.now().astimezone()
    runs = next_runs(expr, start, args.count)
    description = describe(expr, lang)

    if args.json:
        payload = {
            "expr": expr.raw,
            "canonical": expr.canonical,
            "description": description,
            "next_runs": [r.isoformat() for r in runs],
        }
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return 0

    tz_label = start.tzname() or "local"
    if lang == "zh":
        lines = [
            f"表达式:  {expr.raw}",
            f"含义:    {description}",
            f"接下来 {len(runs)} 次运行（{tz_label}）:",
        ]
        weekday_names = WEEKDAYS_ZH
    else:
        lines = [
            f"Expression: {expr.raw}",
            f"Meaning:    {description}",
            f"Next {len(runs)} run(s) ({tz_label}):",
        ]
        weekday_names = WEEKDAYS_EN

    if not runs:
        lines.append("  <never>" if lang == "en" else "  （永远不会触发）")
    for r in runs:
        lines.append(f"  {r.strftime('%Y-%m-%d %H:%M')} ({weekday_names[r.weekday()]})")
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cronxray",
        description="cronxray — X-ray your cron jobs: lint crontabs and systemd timers, explain schedules.",
    )
    parser.add_argument("--version", action="version", version=f"cronxray {__version__}")
    sub = parser.add_subparsers(dest="command")

    p_check = sub.add_parser("check", help="检查 crontab / /etc/cron.d / systemd timer 文件")
    p_check.add_argument("paths", nargs="*", help="要检查的文件或目录；传 - 读取标准输入；省略则读取当前用户 crontab")
    p_check.add_argument("--system", action="store_true", help="检查 /etc/crontab、/etc/cron.d/* 与 /etc/systemd/system/*.timer")
    p_check.add_argument("--dialect", choices=["auto", "user", "system"], default="auto", help="crontab 格式：user=5 字段+命令，system=5 字段+用户+命令")
    p_check.add_argument("--format", choices=["text", "json", "sarif"], default="text")
    p_check.add_argument("--fail-on", choices=["error", "warning", "info", "never"], default="error", help="达到该严重级别时返回退出码 1（默认 error）")
    p_check.add_argument("--ignore", action="append", metavar="RULE", help="忽略指定规则，可重复或逗号分隔，例如 --ignore CRON011,CRON004")
    p_check.add_argument("--no-file-check", action="store_true", help="不去本机检查命令引用的路径是否存在、是否可执行")
    p_check.add_argument("--no-color", action="store_true", help="关闭彩色输出")
    p_check.add_argument("--lang", choices=["auto", "zh", "en"], default="auto")
    p_check.add_argument("--now", type=parse_iso, default=None, help=argparse.SUPPRESS)
    p_check.set_defaults(func=run_check)

    p_explain = sub.add_parser("explain", help="用人类语言解释 cron 表达式并预览下次运行时间")
    p_explain.add_argument("expr", help="5 字段 cron 表达式或 @daily 等宏，例如 '*/15 9-17 * * 1-5'")
    p_explain.add_argument("-n", "--count", type=int, default=5, help="预览接下来几次运行（默认 5）")
    p_explain.add_argument("--from", dest="from_time", type=parse_iso, default=None, help="从指定时间开始计算（ISO 格式）")
    p_explain.add_argument("--json", action="store_true")
    p_explain.add_argument("--lang", choices=["auto", "zh", "en"], default="auto")
    p_explain.set_defaults(func=run_explain)

    p_rules = sub.add_parser("rules", help="列出所有检查规则")
    p_rules.add_argument("--lang", choices=["auto", "zh", "en"], default="auto")
    p_rules.set_defaults(func=lambda a: (sys.stdout.write(render_rules(resolve_lang(a.lang))), 0)[1])

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
