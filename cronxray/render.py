"""Render findings as text, JSON or SARIF."""

from __future__ import annotations

import json
from typing import Dict, List, Optional, Sequence

from . import __version__
from .rules import Finding, RULE_SEVERITY, SEVERITY_ORDER

ICONS = {"error": "✖", "warning": "⚠", "info": "ℹ"}
COLORS = {
    "error": "\033[31m",
    "warning": "\033[33m",
    "info": "\033[36m",
    "dim": "\033[2m",
    "bold": "\033[1m",
    "green": "\033[32m",
    "reset": "\033[0m",
}

RULE_TITLES = {
    "CRON001": ("Invalid cron line or schedule", "无效的定时行或表达式"),
    "CRON002": ("Command output is not redirected", "命令没有重定向输出"),
    "CRON003": ("Many jobs scheduled at the same minute", "多个任务在同一分钟集中启动"),
    "CRON004": ("Relative command depends on cron PATH", "命令不是绝对路径，依赖 cron 的 PATH"),
    "CRON005": ("Referenced script missing or not executable", "引用的脚本不存在或不可执行"),
    "CRON006": ("Unescaped % in command", "命令中有未转义的 %"),
    "CRON007": ("Trailing # comment becomes command arguments", "行尾 # 注释会变成命令参数"),
    "CRON008": ("Spaces around = in environment assignment", "环境变量等号两侧有空格"),
    "CRON009": ("File missing trailing newline", "文件末尾缺少换行符"),
    "CRON010": ("Schedule never fires", "调度永远不会触发"),
    "CRON011": ("Job runs every minute", "任务每分钟执行"),
    "CRON012": ("Duplicate job", "重复的任务"),
    "CRON016": ("Day-of-month and day-of-week are OR-ed", "日与星期同时限定时按“或”匹配"),
    "TIMER001": ("Timer has no trigger", "定时器没有触发条件"),
    "TIMER002": ("Invalid OnCalendar expression", "OnCalendar 表达式无效"),
    "TIMER003": ("Service unit not found", "找不到对应的服务单元"),
    "TIMER004": ("OnCalendar without Persistent=true", "使用 OnCalendar 但未设置 Persistent=true"),
    "TIMER005": ("No [Install] WantedBy=", "缺少 [Install] WantedBy="),
}

TEXT = {
    "zh": {
        "title": "cronxray {version} · 检查 {files} 个文件",
        "summary": "汇总：{errors} 个错误，{warnings} 个警告，{infos} 条提示",
        "clean": "✔ 未发现问题",
        "hint": "提示",
        "findings": "条发现",
    },
    "en": {
        "title": "cronxray {version} · checked {files} file(s)",
        "summary": "Summary: {errors} error(s), {warnings} warning(s), {infos} hint(s)",
        "clean": "✔ No issues found",
        "hint": "hint",
        "findings": "finding(s)",
    },
}


def summarize(findings: Sequence[Finding]) -> Dict[str, int]:
    summary = {"error": 0, "warning": 0, "info": 0}
    for f in findings:
        summary[f.severity] = summary.get(f.severity, 0) + 1
    return summary


def _c(text: str, severity: Optional[str], color: bool) -> str:
    if not color or not severity:
        return text
    return f"{COLORS.get(severity, '')}{text}{COLORS['reset']}"


def render_text(
    findings: Sequence[Finding],
    files: Sequence[str],
    lang: str = "zh",
    color: bool = True,
    show_ok: bool = True,
) -> str:
    t = TEXT.get(lang) or TEXT["en"]
    lines: List[str] = []
    lines.append(_c(t["title"].format(version=__version__, files=len(files)), "bold", color))
    lines.append("")

    by_file: Dict[str, List[Finding]] = {}
    order: List[str] = []
    for path in files:
        by_file.setdefault(path, [])
        if path not in order:
            order.append(path)
    for f in findings:
        if f.source not in by_file:
            by_file[f.source] = []
        if f.source not in order:
            order.append(f.source)
        by_file[f.source].append(f)

    for path in order:
        items = by_file.get(path, [])
        if not items and not show_ok:
            continue
        lines.append(_c(path, "bold", color) + (f"  {len(items)} {t['findings']}" if items else ""))
        if not items:
            lines.append(f"  {_c(t['clean'], 'green', color)}")
        for f in items:
            icon = ICONS.get(f.severity, "•")
            head = f"  {f.line:>4}  {icon} {f.rule:<8} "
            lines.append(_c(head, f.severity, color) + f.message)
            if f.hint:
                lines.append("        " + _c(f"{t['hint']}: {f.hint}", "dim", color))
        lines.append("")

    s = summarize(findings)
    summary = t["summary"].format(errors=s["error"], warnings=s["warning"], infos=s["info"])
    if not findings:
        lines.append(_c(t["clean"], "green", color))
    else:
        lines.append(_c(summary, "bold", color))
    return "\n".join(lines).rstrip() + "\n"


def render_json(findings: Sequence[Finding], files: Sequence[str]) -> str:
    payload = {
        "tool": "cronxray",
        "version": __version__,
        "files": list(files),
        "summary": summarize(findings),
        "findings": [f.to_dict() for f in findings],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _rule_title(rule: str, lang: str) -> str:
    title = RULE_TITLES.get(rule)
    if not title:
        return rule
    return title[1] if lang == "zh" else title[0]


def render_sarif(findings: Sequence[Finding], files: Sequence[str], lang: str = "en") -> str:
    rules = []
    seen = set()
    for f in findings:
        if f.rule in seen:
            continue
        seen.add(f.rule)
        rules.append(
            {
                "id": f.rule,
                "name": _rule_title(f.rule, "en"),
                "shortDescription": {"text": _rule_title(f.rule, "en")},
                "defaultConfiguration": {"level": "error" if f.severity == "error" else "warning" if f.severity == "warning" else "note"},
            }
        )
    results = []
    for f in findings:
        level = "error" if f.severity == "error" else "warning" if f.severity == "warning" else "note"
        results.append(
            {
                "ruleId": f.rule,
                "level": level,
                "message": {"text": f.message + (f" ({f.hint})" if f.hint else "")},
                "locations": [
                    {
                        "physicalLocation": {
                            "artifactLocation": {"uri": f.source},
                            "region": {"startLine": max(1, f.line)},
                        }
                    }
                ],
            }
        )
    payload = {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "cronxray",
                        "version": __version__,
                        "informationUri": "https://github.com/",
                        "rules": rules,
                    }
                },
                "results": results,
            }
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def render_rules(lang: str = "en") -> str:
    lines = []
    for rule in sorted(RULE_SEVERITY):
        lines.append(f"{rule:<8} {RULE_SEVERITY[rule]:<8} {_rule_title(rule, lang)}")
    return "\n".join(lines) + "\n"


def exit_code_for(findings: Sequence[Finding], fail_on: str) -> int:
    if fail_on == "never":
        return 0
    threshold = SEVERITY_ORDER.get(fail_on, SEVERITY_ORDER["error"])
    for f in findings:
        if f.severity_rank() >= threshold:
            return 1
    return 0
