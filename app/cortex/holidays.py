"""Public holidays, without the model (NEXT_VERSION, app/planning/holidays.py): "when's the next public holiday?", "is Monday a
public holiday?", "any public holidays in March?", "when's Labour Day?"."""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from app.cortex import sums
from app.cortex.instant import Instant, _join, _now, _rx

if TYPE_CHECKING:
    from app.core.siris import SirisAI

_H = r"(?:public|bank|national|statutory) holidays?"
_NEXT = _rx(rf"(?:when(?:'s| is| are)|what(?:'s| is| are)) (?:the |our )?(?:next|upcoming|coming)(?: (?P<n>\d))? {_H}(?: coming up)?|how (?:many days|long|many sleeps)(?: is it)? (?:until|till|to) the next {_H}|(?:are there |do we have |have we got )?(?:any |what )?{_H} (?:are )?coming up(?: soon)?")
_IS = _rx(rf"is (?:it|today) (?:a |an )?{_H}(?P<now> today)?|(?:is|will) (?:it )?(?P<day>[\w' ]+?) (?:be )?(?:a |an )?{_H}|do (?:i|we) (?:have|get) (?P<day2>[\w' ]+?) off(?: for the public holiday)?")
_WITHIN = _rx(rf"(?:(?:is there|are there|do we have|have we got|what) )?(?:any |a )?{_H}(?: (?:is there|are there|do we have))? (?:(?:in|for|during) )?(?P<when>this week|next week|this month|next month|this year|next year|[a-z]+)|(?:what are |list )?(?:the |all the )?{_H} (?:in |for )?(?P<when2>this week|next week|this month|next month|this year|next year|[a-z]+)")
_NAMED = _rx(r"(?:when(?:'s| is)|what (?:day|date) is) (?:the )?(?P<name>labou?r day|(?:the )?(?:king|queen)'?s'? birthday(?: holiday)?|melbourne cup(?: day)?|cup day|canberra day|reconciliation day|(?:afl )?grand final (?:friday|holiday|day)|western australia day|wa day|adelaide cup(?: day)?|"
             r"picnic day|eight hours day|matariki|juneteenth|thanksgiving|memorial day|martin luther king(?: jr)?(?: day)?|presidents'? day|canada day|victoria day)(?: (?:public )?holiday)?(?: this year)?")
_MONTHS = "january february march april may june july august september october november december".split()


def _said(row: dict[str, str], today: date) -> str:
    d = date.fromisoformat(row["date"])
    return f"{row['name']}, {sums._said(d, today)}"  # noqa: SLF001


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def _next(siris: "SirisAI", m: re.Match[str]) -> Instant:
    count, long = min(int(m.group("n") or 1), 6), "how" in m.group(0).lower()

    def say(found: Any) -> str:
        today, rows = _now(siris).date(), found["holidays"]
        if not rows:
            return f"There are none in {found['where']} in the next year that I know of."
        if date.fromisoformat(rows[0]["date"]) == today:
            rest = f" The next is {_said(rows[1], today)}." if len(rows) > 1 else ""
            return f"Today is one: {rows[0]['name']}.{rest}"
        if count > 1 or "holidays" in m.group(0).lower():
            return f"{_capital('; '.join(_said(r, today) for r in rows[:max(count, 3)]))}."
        days = (date.fromisoformat(rows[0]["date"]) - today).days
        away = "tomorrow" if days == 1 else f"{days} days away"
        return f"{_capital(away)}: {_said(rows[0], today)}." if long else f"{_capital(_said(rows[0], today))}, {away}."

    return Instant([("public_holidays", {})], say)


def _is(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    said, today = (m.group("day") or m.group("day2") or "today").lower().removeprefix("next ").removeprefix("this ").strip(), _now(siris).date()
    if m.group("day2") and not re.search("holiday", m.group(0), re.I):
        return None   # leave from work is the calendar's to know
    day = today if said in ("today", "it") else sums._the_day(said, today)  # noqa: SLF001
    if day is None:
        return None

    def say(found: Any) -> str:
        names = [r["name"] for r in found["holidays"]]
        when = _capital(said) if said not in ("it",) else "Today"
        dated = "" if said in ("today", "tomorrow", "it") else f", {sums._said(day, today)}," if said not in f"{day:%A}".lower() else f" {day.day} {day:%B}"  # noqa: SLF001
        return f"Yes, it's {_join(names)}." if names else f"No, {when if when[:1].isupper() and said not in ('today', 'it', 'tomorrow') else when.lower()}{dated} isn't a public holiday in {found['where']}."

    return Instant([("public_holidays", {"start": day.isoformat(), "end": day.isoformat()})], say)


def _within(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    when, today = (m.group("when") or m.group("when2")).lower(), _now(siris).date()
    monday, year = today - timedelta(days=today.weekday()), today.year
    if when in ("this week", "next week"):
        first = monday + timedelta(days=7 * (when == "next week"))
        last = first + timedelta(days=6)
    elif when in ("this year", "next year"):
        first, last = date(year + (when == "next year"), 1, 1), date(year + (when == "next year"), 12, 31)
        first = max(first, today)
    else:
        if when in _MONTHS:
            n = _MONTHS.index(when) + 1
            first = date(year + (n < today.month), n, 1)
        elif when in ("this month", "next month"):
            first = today.replace(day=1) if when == "this month" else (today.replace(day=28) + timedelta(days=4)).replace(day=1)
        else:
            return None
        last = (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    spoken = f"in {when.capitalize()}" if when in _MONTHS else when

    def say(found: Any) -> str:
        rows = found["holidays"]
        if not rows:
            return f"No public holidays {spoken} in {found['where']}."
        return f"{len(rows)} {spoken}: {'; '.join(_said(r, today) for r in rows)}.".replace(f" {year + 1}", "" if when == "next year" else f" {year + 1}")

    return Instant([("public_holidays", {"start": first.isoformat(), "end": last.isoformat()})], say)


def _named(siris: "SirisAI", m: re.Match[str]) -> Instant:
    said = re.sub(r"^the | holiday$|(?<=cup) day$", "", m.group("name").lower().replace("labor", "labour").replace("queen", "king").replace("kings'", "king's").replace("kings ", "king's "))
    said = {"cup": "melbourne cup", "wa day": "western australia day"}.get(said, said)
    said = "grand final" if "grand final" in said else said.replace("labour", "labo")

    def say(found: Any) -> str:
        today = _now(siris).date()
        row = next((r for r in found["holidays"] if said in r["name"].lower().replace("labour", "labo").replace("labor", "labo") and "extra day" not in r["name"]), None)
        if row is None:
            return f"That isn't a public holiday in {found['where']}."
        usual = " It's set each year from the football fixture, so check closer to the time." if said == "grand final" else ""
        return f"{sums._said(date.fromisoformat(row['date']), today)}.{usual}"  # noqa: SLF001

    return Instant([("public_holidays", {})], say)


SHAPES = [("next holiday", _NEXT, _next), ("holidays within", _WITHIN, _within), ("is it a holiday", _IS, _is), ("named holiday", _NAMED, _named)]
