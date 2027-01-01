"""Cron expression parsing, validation, description and next-run calculation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Dict, FrozenSet, List, Optional, Tuple

MONTH_NAMES = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
DOW_NAMES = {
    "sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6,
}

MACROS: Dict[str, str] = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}
REBOOT_MACRO = "@reboot"

FIELD_RANGES = (
    ("minute", 0, 59),
    ("hour", 0, 23),
    ("day of month", 1, 31),
    ("month", 1, 12),
    ("day of week", 0, 7),
)


class CronError(ValueError):
    """Raised when a cron expression is invalid."""


@dataclass(frozen=True)
class Field:
    raw: str
    values: FrozenSet[int]
    star: bool

    def sorted_values(self) -> List[int]:
        return sorted(self.values)


@dataclass(frozen=True)
class CronExpr:
    raw: str
    minute: Field
    hour: Field
    dom: Field
    month: Field
    dow: Field
    macro: Optional[str] = None

    @property
    def is_reboot(self) -> bool:
        return self.macro == REBOOT_MACRO

    @property
    def canonical(self) -> str:
        if self.macro in MACROS:
            return MACROS[self.macro]
        return " ".join(f.raw for f in (self.minute, self.hour, self.dom, self.month, self.dow))


def _replace_names(text: str, names: Dict[str, int]) -> str:
    def repl(m: "re.Match[str]") -> str:
        word = m.group(0).lower()
        if word in names:
            return str(names[word])
        raise CronError(f"未知名称 {m.group(0)!r}")

    return re.sub(r"[A-Za-z]+", repl, text)


def parse_field(
    raw: str,
    lo: int,
    hi: int,
    name: str,
    names: Optional[Dict[str, int]] = None,
    dow: bool = False,
) -> Field:
    if raw == "":
        raise CronError(f"{name} 字段为空")

    original = raw
    if names:
        raw = _replace_names(raw, names)

    values: set = set()
    for item in raw.split(","):
        if item == "":
            raise CronError(f"{name} 字段 {original!r} 含空项")
        step = 1
        base = item
        if "/" in item:
            base, step_s = item.split("/", 1)
            if not step_s.isdigit() or int(step_s) == 0:
                raise CronError(f"{name} 字段 {original!r} 的步长无效")
            step = int(step_s)
            if base == "":
                base = "*"
        if base == "*":
            start, end = lo, hi
        elif "-" in base:
            parts = base.split("-")
            if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
                raise CronError(f"{name} 字段 {original!r} 的范围无效")
            start, end = int(parts[0]), int(parts[1])
        else:
            if not base.isdigit():
                raise CronError(f"{name} 字段 {original!r} 含非法值 {base!r}")
            start = int(base)
            end = start if "/" not in item else hi
        if start < lo or end > hi or start > end:
            raise CronError(f"{name} 字段 {original!r} 超出范围（允许 {lo}-{hi}）")
        values.update(range(start, end + 1, step))

    if dow and 7 in values:
        values.discard(7)
        values.add(0)
    if not values:
        raise CronError(f"{name} 字段 {original!r} 不匹配任何时间")
    return Field(raw=original, values=frozenset(values), star=original.startswith("*"))


def parse_cron_expr(text: str) -> CronExpr:
    raw = text.strip()
    if not raw:
        raise CronError("表达式为空")

    macro = None
    if raw.startswith("@"):
        macro = raw.lower()
        if macro == REBOOT_MACRO:
            raise CronError("@reboot 没有固定调度时间，无法解析为时间表达式")
        if macro not in MACROS:
            raise CronError(f"未知宏 {raw!r}（支持 {', '.join(sorted(MACROS))}, @reboot）")
        raw = MACROS[macro]

    parts = raw.split()
    if len(parts) != 5:
        raise CronError(f"需要 5 个字段（分 时 日 月 周），实际 {len(parts)} 个：{raw!r}")

    fields = []
    for i, (name, lo, hi) in enumerate(FIELD_RANGES):
        names = MONTH_NAMES if i == 3 else DOW_NAMES if i == 4 else None
        fields.append(parse_field(parts[i], lo, hi, name, names=names, dow=(i == 4)))

    return CronExpr(
        raw=text.strip(),
        minute=fields[0],
        hour=fields[1],
        dom=fields[2],
        month=fields[3],
        dow=fields[4],
        macro=macro,
    )


def _day_matches(expr: CronExpr, d: date) -> bool:
    if d.month not in expr.month.values:
        return False
    dom_ok = d.day in expr.dom.values
    cron_dow = (d.weekday() + 1) % 7
    dow_ok = cron_dow in expr.dow.values
    if expr.dom.star and expr.dow.star:
        return True
    if expr.dom.star:
        return dow_ok
    if expr.dow.star:
        return dom_ok
    return dom_ok or dow_ok


def next_runs(
    expr: CronExpr,
    start: datetime,
    count: int = 5,
    horizon_years: int = 5,
) -> List[datetime]:
    """Return the next `count` fire times strictly after `start`."""
    if count <= 0 or expr.is_reboot:
        return []

    def first_minute(dt: datetime) -> datetime:
        floored = dt.replace(second=0, microsecond=0)
        return floored + timedelta(minutes=1)

    t = first_minute(start)
    minutes = expr.minute.sorted_values()
    hours = expr.hour.sorted_values()
    out: List[datetime] = []
    day = t.date()
    last_day = day + timedelta(days=366 * horizon_years + horizon_years // 4)

    while day <= last_day and len(out) < count:
        if _day_matches(expr, day):
            start_h = t.hour if day == t.date() else 0
            start_m = t.minute if day == t.date() else 0
            for h in hours:
                if h < start_h:
                    continue
                for m in minutes:
                    if h == start_h and m < start_m:
                        continue
                    candidate = datetime(day.year, day.month, day.day, h, m, tzinfo=t.tzinfo)
                    out.append(candidate)
                    if len(out) >= count:
                        return out
        day += timedelta(days=1)
    return out


def _collapse(values: List[int]) -> List[Tuple[int, int]]:
    ranges: List[Tuple[int, int]] = []
    for v in values:
        if ranges and v == ranges[-1][1] + 1:
            ranges[-1] = (ranges[-1][0], v)
        else:
            ranges.append((v, v))
    return ranges


def _fmt_nums(values: List[int]) -> str:
    ranges = _collapse(values)
    parts = []
    for a, b in ranges:
        parts.append(str(a) if a == b else f"{a}-{b}")
    return ", ".join(parts)



DOW_ZH = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"]
DOW_EN = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
MONTH_ZH = ["一月", "二月", "三月", "四月", "五月", "六月", "七月", "八月", "九月", "十月", "十一月", "十二月"]
MONTH_EN = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]


def _hour_zh(expr: CronExpr) -> str:
    hrs = expr.hour.sorted_values()
    ranges = _collapse(hrs)
    if len(hrs) == 1:
        return f"{hrs[0]} 点"
    if len(ranges) == 1:
        return f"{ranges[0][0]} 点至 {ranges[0][1]} 点"
    return "、".join(str(a) if a == b else f"{a} 点至 {b} 点" for a, b in ranges) + " 点"


def _time_zh(expr: CronExpr) -> str:
    m_raw, h_raw = expr.minute.raw, expr.hour.raw
    mins, hrs = expr.minute.sorted_values(), expr.hour.sorted_values()

    if m_raw == "*" and h_raw == "*":
        return "每分钟"
    if re.fullmatch(r"\*/\d+", m_raw):
        step = int(m_raw.split("/")[1])
        base = f"每 {step} 分钟"
        if h_raw != "*":
            return f"{_hour_zh(expr)}，{base}"
        return base
    if len(mins) == 1:
        m = mins[0]
        if h_raw == "*":
            return f"每小时第 {m} 分"
        if re.fullmatch(r"\*/\d+", h_raw):
            step = int(h_raw.split("/")[1])
            return f"每 {step} 小时的第 {m} 分"
        return f"{_hour_zh(expr)}第 {m} 分"
    if h_raw == "*":
        return f"每小时第 {_fmt_nums(mins)} 分"
    return f"{_hour_zh(expr)}第 {_fmt_nums(mins)} 分"


def _hour_en(expr: CronExpr) -> str:
    hrs = expr.hour.sorted_values()
    ranges = _collapse(hrs)
    if len(hrs) == 1:
        return f"hour {hrs[0]}"
    if len(ranges) == 1:
        return f"hours {ranges[0][0]}-{ranges[0][1]}"
    return "hours " + _fmt_nums(hrs)


def _time_en(expr: CronExpr) -> str:
    m_raw, h_raw = expr.minute.raw, expr.hour.raw
    mins, hrs = expr.minute.sorted_values(), expr.hour.sorted_values()

    if m_raw == "*" and h_raw == "*":
        return "every minute"
    if re.fullmatch(r"\*/\d+", m_raw):
        step = int(m_raw.split("/")[1])
        base = f"every {step} minutes"
        return base if h_raw == "*" else f"{base} during {_hour_en(expr)}"
    if len(mins) == 1:
        m = mins[0]
        if h_raw == "*":
            return f"at minute {m} of every hour"
        if re.fullmatch(r"\*/\d+", h_raw):
            step = int(h_raw.split("/")[1])
            return f"at minute {m} every {step} hours"
        return f"at minute {m} of {_hour_en(expr)}"
    base = f"at minutes {_fmt_nums(mins)}"
    return base + " of every hour" if h_raw == "*" else f"{base} of {_hour_en(expr)}"


def _dow_zh(values: List[int]) -> str:
    ranges = _collapse(values)
    parts = []
    for a, b in ranges:
        if a == b:
            parts.append(DOW_ZH[a])
        else:
            parts.append(f"{DOW_ZH[a]}至{DOW_ZH[b]}")
    return "、".join(parts)


def _dow_en(values: List[int]) -> str:
    if len(values) == 1:
        return DOW_EN[values[0]]
    ranges = _collapse(values)
    if len(ranges) == 1 and ranges[0][0] != ranges[0][1]:
        return f"{DOW_EN[ranges[0][0]]} to {DOW_EN[ranges[0][1]]}"
    return ", ".join(DOW_EN[d] for d in values)


def describe(expr: CronExpr, lang: str = "zh") -> str:
    """Return a human readable description of the schedule."""
    if expr.macro and expr.macro in MACROS:
        label = expr.macro
        zh = {
            "@yearly": "每年 1 月 1 日 00:00", "@annually": "每年 1 月 1 日 00:00",
            "@monthly": "每月 1 日 00:00", "@weekly": "每周日 00:00",
            "@daily": "每天 00:00", "@midnight": "每天 00:00", "@hourly": "每小时整点",
        }[label]
        en = {
            "@yearly": "yearly on Jan 1 at 00:00", "@annually": "yearly on Jan 1 at 00:00",
            "@monthly": "monthly on day 1 at 00:00", "@weekly": "weekly on Sunday at 00:00",
            "@daily": "daily at 00:00", "@midnight": "daily at 00:00", "@hourly": "hourly at minute 0",
        }[label]
        return zh if lang == "zh" else en

    if lang == "zh":
        parts: List[str] = []
        if expr.month.raw != "*":
            months = expr.month.sorted_values()
            m_ranges = _collapse(months)
            if len(m_ranges) == 1:
                parts.append(f"{m_ranges[0][0]} 月至 {m_ranges[0][1]} 月" if m_ranges[0][0] != m_ranges[0][1] else f"{months[0]} 月")
            else:
                parts.append("、".join(f"{a} 月至 {b} 月" if a != b else f"{a} 月" for a, b in m_ranges))
        if expr.dom.raw != "*":
            doms = expr.dom.sorted_values()
            dom_text = _fmt_nums(doms)
            parts.append(f"每月 {dom_text} 日")
        if expr.dow.raw != "*":
            parts.append(_dow_zh(expr.dow.sorted_values()))
        parts.append(_time_zh(expr))
        text = "，".join(p for p in parts if p)
        if not expr.dom.star and not expr.dow.star:
            text += "（日期与星期同时指定时按“或”匹配）"
        return text

    parts_en: List[str] = [_time_en(expr)]
    if expr.dom.raw != "*":
        parts_en.append(f"on day(s) {_fmt_nums(expr.dom.sorted_values())} of the month")
    if expr.month.raw != "*":
        months_en = ", ".join(MONTH_EN[m - 1] for m in expr.month.sorted_values())
        parts_en.append(f"in {months_en}")
    if expr.dow.raw != "*":
        parts_en.append(f"on {_dow_en(expr.dow.sorted_values())}")
    text = ", ".join(parts_en)
    if not expr.dom.star and not expr.dow.star:
        text += " (day-of-month and day-of-week are OR-ed)"
    return text
