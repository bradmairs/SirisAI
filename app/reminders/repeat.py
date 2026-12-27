"""Reminders that come round again (NEXT_VERSION): "every Tuesday at 7 pm", "every second Friday", "on the 1st of every month".

A rule is one short line kept on the reminder: `daily`, `weekly:0,3` (Monday is 0), `weekly:1/2` (every second Tuesday)
or `monthly:31`, then `@19:00`, the time where you live, so 7 pm stays 7 pm when the clocks change. When one is sent, or
marked done, the next is made (app/reminders/service.py), so there's always exactly one waiting and cancelling it ends them all.
"""

from __future__ import annotations

import calendar
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_SHORT = {"mon": 0, "tue": 1, "tues": 1, "wed": 2, "weds": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4, "sat": 5, "sun": 6}
DAY = r"(?:mon|tues?|wed(?:nes|s)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?s?"
_COUNT = {"second": 2, "other": 2, "third": 3, "fourth": 4, "two": 2, "three": 3, "four": 4}
HELP = "Say 'daily', 'weekdays', 'weekends', days such as 'tuesday' or 'monday and thursday', 'every 2 weeks' or 'monthly'."


def weekday(word: str) -> int | None:
    word = word.lower().strip()
    for candidate in (word, word.removesuffix("s")):
        if candidate in DAYS:
            return DAYS.index(candidate)
        if candidate in _SHORT:
            return _SHORT[candidate]
    return None


def rule(text: str, first: datetime) -> str:
    """The rule for words like "every second Tuesday". `first` (local) gives the time, and the day when none is said."""
    said = re.sub(r"^(?:on )?(?:the )?(?:(?:every|each)\s+)?", "", " ".join(text.lower().replace("-", " ").split()))
    at = f"@{first:%H:%M}"
    if said in ("day", "daily", "days", "1 day", "everyday"):
        return f"daily{at}"
    if said in ("weekday", "weekdays", "work day", "workday", "workdays"):
        return f"weekly:0,1,2,3,4{at}"
    if said in ("weekend", "weekends"):
        return f"weekly:5,6{at}"
    if m := re.fullmatch(r"(?:month|monthly|1 month)(?: on the (\d{1,2})(?:st|nd|rd|th)?)?|(\d{1,2})(?:st|nd|rd|th)? of (?:every|each|the) month", said):
        day = int(m.group(1) or m.group(2) or first.day)
        if 1 <= day <= 31:
            return f"monthly:{day}{at}"
        raise ValueError("A month has 31 days at most.")
    every = 1
    if m := re.match(r"(?:(\d)|(second|other|third|fourth|two|three|four)) (?=\w)", said):
        every, said = int(m.group(1) or _COUNT[m.group(2)]), said[m.end():]
    if m := re.match(r"(?:fortnightly|fortnight|weekly|weeks?)\b(?: on)? ?", said):
        every, said = (2 if m.group(0).startswith("fortnight") else every), said[m.end():]
        said = said or DAYS[first.weekday()]
    words = [w for w in re.split(r"[\s,]+|\band\b|&", said) if w and w not in ("and", "every", "each")]
    days = [weekday(w) for w in words]
    if not days or None in days or not 1 <= every <= 8:
        raise ValueError(f"I can't repeat '{text}'. {HELP}")
    listed = ",".join(str(d) for d in sorted({d for d in days if d is not None}))
    return f"weekly:{listed}{f'/{every}' if every > 1 else ''}{at}"


def _read(kept: str) -> tuple[str, list[int], int, int, int]:
    m = re.fullmatch(r"(daily|weekly|monthly)(?::([\d,]+))?(?:/(\d))?@(\d\d):(\d\d)", kept)
    if m is None:
        raise ValueError(f"Not a repeat rule: {kept}")
    return m.group(1), [int(d) for d in (m.group(2) or "").split(",") if d], int(m.group(3) or 1), int(m.group(4)), int(m.group(5))


def _fits(kind: str, days: list[int], every: int, day: date, start: date) -> bool:
    if kind == "daily":
        return True
    if kind == "monthly":   # the 31st is the last day of a shorter month
        return day.day == min(days[0], calendar.monthrange(day.year, day.month)[1])
    monday = lambda d: d - timedelta(days=d.weekday())  # noqa: E731
    return day.weekday() in days and (monday(day) - monday(start)).days // 7 % every == 0


def following(kept: str, after: datetime, zone: Any, start: datetime | None = None) -> datetime:
    """The first time (UTC) the rule fits that's later than `after`. `start`: one it fell on, which says which weeks count."""
    kind, days, every, hour, minute = _read(kept)
    day = after.astimezone(zone).date()
    began = start.astimezone(zone).date() if start else None
    for extra in range(0, 7 * every + 63):
        d = day + timedelta(days=extra)
        if _fits(kind, days, every if began else 1, d, began or d):
            at = datetime(d.year, d.month, d.day, hour, minute, tzinfo=zone).astimezone(UTC)
            if at > after:
                return at
    raise ValueError(f"No next time for {kept}")


def nth(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def words(kept: str) -> str:
    """"every second Tuesday"."""
    kind, days, every, _, _ = _read(kept)
    if kind == "daily":
        return "every day"
    if kind == "monthly":
        return f"on the {nth(days[0])} of every month"
    if every == 1 and days == [0, 1, 2, 3, 4]:
        return "every weekday"
    names = [DAYS[d].capitalize() for d in days]
    listed = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
    return f"every {'' if every == 1 else {2: 'second ', 3: 'third ', 4: 'fourth '}.get(every, f'{nth(every)} ')}{listed}"


__all__ = ["DAY", "DAYS", "following", "nth", "rule", "weekday", "words"]
