"""One stretch of time against another, without the model (NEXT_VERSION).

"How did I sleep on Saturday compared to Sunday?", "did I train more this month than last month?", "compare this week with
last week", "what did I weigh in November?", "what was my best day for steps this month?", "do I sleep better on
weekends?", "when did I last sleep more than 8 hours?", "am I getting enough sleep?", "what time did I go to bed last night?".

app/cortex/trends.py answers the commonest ways of asking, by their exact shape. This reads the rest in parts: the times
that are named, then what it's about. Every word left over has to be understood, or the question is the model's.

A day or a week that isn't over is never held against a whole one: days still running are left out of daily figures, and
totals (workouts, what was lifted) are compared up to the same point.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from statistics import mean
from typing import TYPE_CHECKING, Any

from app.core import clock
from app.cortex.instant import Instant, _clock, _count, _join, _Miss, _now, _rx
from app.cortex.mine import _asks, _money
from app.cortex.trends import _MONTH, FEW, METRICS, Rows, rows, said

if TYPE_CHECKING:
    from app.core.siris import SirisAI

_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
_DAY = "|".join(_DAYS)


# ---- times ----

@dataclass
class Span:
    start: date
    end: date
    label: str          # "last week", "on Saturday", "in November"
    kind: str           # day, week, month, year, weekend, days

    @property
    def length(self) -> int:
        return (self.end - self.start).days + 1


_SPAN = re.compile(
    rf"\b(?:(?:over|in|on|for|during|from) )?(?:(?P<rel>(?:the )?(?:night|day|week|month|year|weekend) before(?: (?:last|that))?(?! (?:the|last|yesterday)))|(?P<now>last night|today|yesterday)|(?P<tl>this|last) (?P<unit>week(?:end)?|month|year)"
    rf"|the (?:last|past) (?:(?P<n>\d{{1,3}}) days|(?P<lu>week|fortnight|month|year))|(?:last )?(?P<day>{_DAY})(?: night)?|(?P<l2>last )?(?P<month>{_MONTH})(?: (?P<year>20\d\d))?)\b(?:'s)?", re.I)


def _month(year: int, month: int) -> tuple[date, date]:
    first = date(year, month, 1)
    return first, (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)


def _span(m: re.Match[str], today: date, other: Span | None, nights: bool) -> Span | None:
    """One time named. `nights`: a weekday's night is the one that began on it, kept under the morning after."""
    g = m.groupdict()
    monday, first = today - timedelta(days=today.weekday()), today.replace(day=1)
    if g["now"]:
        word = g["now"].lower()
        on = today - timedelta(days=word == "yesterday")
        return Span(on, on, word, "day")
    if g["tl"]:
        unit, this = g["unit"].lower(), g["tl"].lower() == "this"
        label = f"{g['tl'].lower()} {unit}"
        if unit == "week":
            return Span(monday, today, label, unit) if this else Span(monday - timedelta(days=7), monday - timedelta(days=1), label, unit)
        if unit == "month":
            return Span(first, today, label, unit) if this else Span(*_month(*((today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12))), label, unit)
        if unit == "year":
            return Span(date(today.year, 1, 1), today, label, unit) if this else Span(date(today.year - 1, 1, 1), date(today.year - 1, 12, 31), label, unit)
        saturday = monday + timedelta(days=5) if today.weekday() >= 5 else monday - timedelta(days=2)
        if not this and today.weekday() >= 5:
            saturday -= timedelta(days=7)
        if this and today.weekday() < 5:
            return None   # it hasn't come yet
        return Span(saturday, min(today, saturday + timedelta(days=1)), label, unit)
    if g["n"] or g["lu"]:
        n = int(g["n"]) if g["n"] else {"week": 7, "fortnight": 14, "month": 30, "year": 365}[g["lu"].lower()]
        return Span(today - timedelta(days=max(1, min(n, 365)) - 1), today, f"over the last {f'{n} days' if g['n'] else g['lu'].lower()}", "days")
    if g["day"]:
        on = today - timedelta(days=(today.weekday() - _DAYS.index(g["day"].lower())) % 7 or 7)
        name = g["day"].title()
        return Span(on + timedelta(days=1), on + timedelta(days=1), f"on {name} night", "day") if nights else Span(on, on, f"on {name}", "day")
    if g["month"]:
        month = _MONTHS.index(g["month"].lower()) + 1
        year = int(g["year"]) if g["year"] else today.year if month <= today.month and not (g["l2"] and month == today.month) else today.year - 1
        start, end = _month(year, month)
        if start > today:
            return None
        return Span(start, min(end, today), f"in {month and _MONTHS[month - 1].title()}{f' {year}' if year != today.year else ''}", "month")
    word = next(w for w in ("weekend", "week", "month", "year", "night", "day") if w in g["rel"].lower())
    if other is None:   # "the week before last"; by itself, "the night before last"
        if not g["rel"].lower().endswith("last"):
            return None
        other = {"week": Span(monday - timedelta(days=7), monday, "", "week"), "month": Span(first - timedelta(days=1), first, "", "month")}.get(word, Span(today, today, "", "day"))
    label = f"the {word} before"
    if word in ("night", "day"):
        return Span(other.start - timedelta(days=1), other.start - timedelta(days=1), label, "day") if other.kind == "day" else None
    if word in ("week", "weekend"):
        return Span(other.start - timedelta(days=7), other.start - timedelta(days=1 if word == "week" else 6), label, word) if other.kind == word else None
    if word == "month" and other.kind == "month":
        before = other.start.replace(day=1) - timedelta(days=1)
        return Span(before.replace(day=1), before, label, "month")
    return Span(date(other.start.year - 1, 1, 1), date(other.start.year - 1, 12, 31), label, "year") if word == other.kind == "year" else None


def spans(text: str, today: date, nights: bool = False) -> tuple[list[Span], str] | None:
    """The times `text` names, in the order said, and what's left of it. None when one of them can't be placed."""
    found = list(_SPAN.finditer(text))
    out: list[Span] = []
    for m in found:
        one = _span(m, today, out[-1] if out else None, nights)
        if one is None:
            return None
        out.append(one)
    return out, " ".join(_SPAN.sub(" ", text).split())


# ---- what about ----

@dataclass
class Thing:
    """What's being compared. `per`: a figure for each day; otherwise it's a total."""
    name: str
    unit: str = ""
    better: int = 0          # 1: more is better, -1: worse, 0: neither
    steady: float = 0
    metric: str = ""
    tool: str = "health_history"
    per: str = ""            # " a night", " a day"
    total: bool = False      # added up over the stretch
    running: bool = False    # today's isn't finished


_ABOUT: tuple[tuple[str, str], ...] = (
    (r"resting heart rate|heart rate|resting pulse|pulse", "heart"), (r"heart rate variability|hrv", "hrv"), (r"deep(?: sleep)?", "deep"), (r"rem(?: sleep)?", "rem"),
    (r"readiness(?: score)?|recovery(?: score)?|recovered|ready", "readiness"), (r"sleep(?:ing)?|slept|asleep", "sleep"),
    (r"steps?(?: count)?|walk(?:ed|ing)?", "steps"), (r"weigh(?:t|ed|ing)?|heavier|lighter", "weight"), (r"active calories|calories(?: burn(?:ed|t))?|burn(?:ed|t)? calories", "energy"),
    (r"(?:go to the |gym )?work ?outs?|(?:been )?to the gym|(?:go|went) to the gym|gym sessions?|train(?:ed|ing)?|work(?:ed)? ?out", "workouts"), (r"weight lifted|lift(?:ed|ing)?|volume", "lifted"),
    (r"exercis(?:e|ed|ing)(?: minutes)?", "exercise"), (r"(?:use |using |used )?(?:power|electricity)(?: (?:use|usage|used))?", "power"), (r"caffeine", "caffeine"), (r"mood", "mood"), (r"body fat", "fat"),
    (r"(?:water|drink|drank)(?: water)?", "water"), (r"breathing rate|respiratory rate", "breathing"), (r"(?:blood )?oxygen", "oxygen"))
_SAID = {"heart": "my resting heart rate", "hrv": "my hrv", "deep": "my deep sleep", "rem": "my rem sleep", "exercise": "my exercise minutes", "energy": "my active calories", "power": "our power use", "fat": "my body fat"}
_PER_DAY = {"steps", "active_energy_kcal", "exercise_minutes", "water_ml", "caffeine_mg"}
_FILLER = frozenset("how did do does was is are were am be being been compare compared comparing comparison to with than against versus vs and or my the i we our a an it's between much many have has had get got getting"
                    " average in on of over any difference what what's number amount hours hour per each every day night days nights for as well good at so far same go going went take took done this that which when tell me show".split())
_WAYS = {"more": 1, "longer": 1, "higher": 1, "heavier": 1, "up": 1, "less": -1, "fewer": -1, "shorter": -1, "lower": -1, "lighter": -1, "down": -1, "better": 2, "worse": -2}


def about(rest: str) -> tuple[Thing | None, str] | None:
    """(what `rest` is about, which way it asks: "more", "better" or ""). None when some of it isn't understood."""
    low = f" {rest.lower()} "
    way = next((w for w in _WAYS if f" {w} " in low), "")
    keys = []
    if re.search(r" (?:power|electricity) ", low):
        low = re.sub(r" (?:use|used|using|usage)(?= )", " ", low)
    for shape, key in _ABOUT:
        if re.search(rf"(?<= )(?:{shape})(?= )", low):
            keys.append(key)
            low = re.sub(rf"(?<= )(?:{shape})(?= )", " ", low)
    if len(set(keys)) > 1 or any(w not in _FILLER and w not in _WAYS for w in low.split()):
        return None
    return (_thing(keys[0]) if keys else None), way


def instead(whole: str, new: str) -> list[str]:
    """`whole` asked about something else: "and my steps?" after comparing sleep."""
    key = next((k for shape, k in _ABOUT if re.fullmatch(shape, new, re.I)), None)
    if key is None or not (named := [m.group(0) for m in _SPAN.finditer(whole)]) or about(" ".join(_SPAN.sub(" ", whole).split())) is None:
        return []
    said_ = _SAID.get(key, f"my {key}")
    return [f"compare {said_} {named[0]} with {named[1]}"] if len(named) == 2 else [f"what was {said_} {named[0]}"]


def _thing(key: str) -> Thing:
    if key == "readiness":
        return Thing("readiness", better=1, steady=4, metric="readiness", tool="health_overview")
    if key == "workouts":
        return Thing("workouts", better=1, steady=0.5, metric="workouts", tool="gym_sessions", total=True, running=True)
    if key == "lifted":
        return Thing("weight lifted", " kg", 1, 200, "lifted", "gym_sessions", total=True, running=True)
    if key == "power":
        return Thing("power", " kWh", -1, 0.4, "power", "energy_report", " a day", running=True)
    metric, name, unit, better, steady = METRICS[key]
    per = " a night" if unit == "h" else " a day" if metric in _PER_DAY else ""
    return Thing(name, unit, better, steady, metric, per=per, running=metric in _PER_DAY)


def _figure(t: Thing, value: float) -> str:
    if t.metric == "power":
        return f"{value:.1f} kWh"
    if t.metric == "lifted":
        return f"{value:,.0f} kg"
    if t.metric == "workouts":
        return _count(round(value), "workout")
    if t.metric == "readiness":
        return f"{value:.0f}"
    return said(value, t.metric, t.unit) + (" steps" if t.metric == "steps" else " active calories" if t.metric == "active_energy_kcal" else "")


def _plain(t: Thing, v: float) -> str:
    """The figure where its name has just been said: "steps 8,243 a day"."""
    return f"{round(v)}" if t.metric == "workouts" else _figure(t, v).removesuffix(" steps")


def kept(siris: "SirisAI", t: Thing, start: date, end: date) -> Rows:
    """(day, figure) for each day in the stretch there's one for."""
    a, b, today = start.isoformat(), end.isoformat(), _now(siris).date().isoformat()
    if t.metric == "readiness":
        from app.health import overview

        found = [(d, float(r["score"])) for d, r in sorted(overview.kept_mornings(siris).items()) if a <= d <= b and r.get("score") is not None]
    elif t.metric in ("workouts", "lifted"):
        from app.health import gym_sessions

        by: dict[str, float] = {}
        for s in gym_sessions.find(siris, start, end)[0]:
            on = gym_sessions._day(s)  # noqa: SLF001
            by[on] = by.get(on, 0) + (1 if t.metric == "workouts" else float(s.get("volume") or 0))
        return sorted(by.items())
    elif t.metric == "power":
        from app.household import energy_days

        found = [(d, float(r["kwh"])) for d, r in sorted(energy_days._load(siris)["days"].items()) if a <= d <= b and r.get("kwh")]  # noqa: SLF001
    else:
        found = rows(siris, t.metric, start, end)
    return [r for r in found if r[0] != today] if t.running and start != end else found


def _by_then(a: Span, b: Span, today: date) -> Span:
    """`b` up to the point `a` has got to, for totals: this month so far is held against last month by the same day."""
    if a.end != today or a.kind not in ("week", "month", "year") or b.length <= a.length:
        return b
    return Span(b.start, b.start + timedelta(days=a.length - 1), f"by the same point {b.label}", b.kind)


def value(siris: "SirisAI", t: Thing, s: Span) -> tuple[float, int] | None:
    """(the figure for a stretch, how many days it's from)."""
    found = kept(siris, t, s.start, s.end)
    if t.total:
        return sum(v for _, v in found), len(found)
    return (mean(v for _, v in found), len(found)) if found else None


def _can(siris: "SirisAI", t: Thing) -> bool:
    return _asks(siris, t.tool)


def _call(t: Thing, start: date, end: date) -> tuple[str, dict[str, Any]]:
    if t.tool == "health_history":
        return t.tool, {"start": max(start, end - timedelta(days=399)).isoformat(), "end": end.isoformat(), "metrics": t.metric}
    if t.tool == "gym_sessions":
        return t.tool, {"since": start.isoformat(), "until": end.isoformat(), "limit": 1}
    return t.tool, {}


def _cap(text: str) -> str:
    return text[0].upper() + text[1:]


# ---- two times ----

def _by_night(t: Thing) -> bool:
    """Whether "last night" means anything for it: steps and power are kept by the day."""
    return not (t.running or t.total or t.metric == "weight_kg")


def _two(siris: "SirisAI", t: Thing, a: Span, b: Span, way: str) -> Instant | None:
    if not _can(siris, t) or "night" in a.label + b.label and not _by_night(t):
        return None
    today = _now(siris).date()
    if t.total:
        b = _by_then(a, b, today)

    def say(_found: Any) -> str:
        one, two = value(siris, t, a), value(siris, t, b)
        missing = [s.label for s, v in ((a, one), (b, two)) if v is None]
        if one is None or two is None:
            return f"I have no {t.name} {_join(missing)}, so I can't compare them." if len(missing) == 1 else f"I have no {t.name} for either."
        if t.total and not one[0] and not two[0]:
            return f"No {t.name} {a.label} or {b.label} that I can see."
        each = t.per if a.length > 1 or b.length > 1 else ""
        figures = f"{_figure(t, one[0])}{t.per if a.length > 1 else ''} {a.label}, against {_figure(t, two[0])}{t.per if a.length == 1 < b.length else ''} {b.label}"
        thin = [f"{_count(n, 'day')} {s.label}" for s, (_, n) in ((a, one), (b, two)) if not t.total and s.length >= 5 and n < FEW]
        note = f" I only have {_join(thin)}, so don't read much into it." if thin else ""
        gap = one[0] - two[0]
        small = t.steady if a.length > 1 and b.length > 1 else t.steady / 2
        if abs(gap) < small or not gap:
            return f"{'About the same' if gap else 'The same'}: {figures}.{note}"
        n = _WAYS.get(way, 0)
        if abs(n) == 2 and t.better:
            lead = "Yes" if (gap * t.better > 0) == (n > 0) else "No"
        elif abs(n) == 1:
            lead = "Yes" if (gap > 0) == (n > 0) else "No"
        else:
            size = f"{abs(gap):.0f} {'point' if round(abs(gap)) == 1 else 'points'}" if t.metric == "readiness" else _figure(t, abs(gap))
            lead = f"{size}{each if a.length > 1 else ''} {'more' if gap > 0 else 'less'}"
            if t.metric == "workouts":
                lead = f"{round(abs(gap))} {'more' if gap > 0 else 'fewer'}"
        return f"{_cap(lead)}: {figures}.{note}"

    return Instant([_call(t, min(a.start, b.start), max(a.end, b.end))], say)


_ALL = ("sleep", "readiness", "steps", "heart", "workouts", "weight", "power")


def _all(siris: "SirisAI", a: Span, b: Span, way: str) -> Instant | None:
    """"Compare this week with last week": whatever there's enough of on both sides."""
    if a.length < 2 and a.kind == "day" or not _asks(siris, "health_history"):
        return None
    today = _now(siris).date()

    calls = [("health_history", {"start": max(b.start, a.end - timedelta(days=399)).isoformat(), "end": a.end.isoformat(), "metrics": "sleep_hours,steps,resting_heart_rate,weight_kg"})]
    if (a.label, b.label) == ("this month", "last month") and _asks(siris, "sirisos_facts"):
        same_day = _by_then(a, b, today)
        calls += [("sirisos_facts", {"topic": "spending", "period": "this-month"}), ("sirisos_facts", {"topic": "spending", "start": same_day.start.isoformat(), "end": min(same_day.end, b.end).isoformat()})]

    def say(_found: Any, *spent: Any) -> str:
        changed, same, good, bad = [], [], 0, 0
        for key in _ALL:
            t = _thing(key)
            if not _can(siris, t):
                continue
            other = _by_then(a, b, today) if t.total else b
            try:
                one, two = value(siris, t, a), value(siris, t, other)
            except Exception:  # noqa: BLE001 - SirisGym not answering doesn't stop the rest
                continue
            if one is None or two is None or t.total and not one[0] and not two[0] or not t.total and min(one[1], two[1]) < (FEW if a.kind != "weekend" else 1):
                continue
            gap = one[0] - two[0]
            if abs(gap) < t.steady:
                same.append(t.name)
                continue
            good, bad = good + (gap * t.better > 0), bad + (gap * t.better < 0)
            changed.append(f"{t.name} {_plain(t, one[0])}{t.per}, {'up' if gap > 0 else 'down'} from {_plain(t, two[0])}")
        if len(spent) == 2 and all(isinstance(f, dict) and f.get("spent") is not None for f in spent) and spent[1].get("count"):
            changed.append(f"spending {_money(spent[0]['spent'])} so far, against {_money(spent[1]['spent'])} by then")
        if not changed and not same:
            return f"I don't have enough from {a.label.removeprefix('in ')} and {b.label.removeprefix('in ')} to compare yet."
        lead = {2: "Yes, mostly. " if good > bad else "No, not really. " if bad > good else "Much the same. ", -2: "Yes, a bit. " if bad > good else "No. "}.get(_WAYS.get(way, 0), "")
        text = f"{_cap(a.label.removeprefix('in '))} against {b.label.removeprefix('in ')}: " + "; ".join(changed) + "." if changed else f"Nothing much changed {a.label}."
        return lead + text + (f" About the same: {_join(same)}." if same else "")

    return Instant(calls, say, optional=len(calls) > 1)


# ---- one time ----

_TOP = re.compile(r"\b(best|worst|most|least|longest|shortest|highest|lowest|biggest|fewest)\b", re.I)


def _best(siris: "SirisAI", t: Thing, s: Span, how: str) -> Instant | None:
    if not _can(siris, t) or s.length < 2:
        return None
    today = _now(siris).date()
    top = how in ("most", "longest", "highest", "biggest") or how == "best" and t.better >= 0 or how == "worst" and t.better < 0

    def say(_found: Any) -> str:
        found = kept(siris, t, s.start, s.end)
        if not found:
            return f"I have no {t.name} {s.label}."
        day, v = (max if top else min)(found, key=lambda r: r[1])
        return f"{_figure(t, v)}, {that_day(day, today, t.unit == 'h')}. That's the {how if how in ('best', 'worst') else 'most' if top else 'least'} {s.label}."

    return Instant([_call(t, s.start, s.end)], say)


def that_day(iso: str, today: date, night: bool) -> str:
    on = date.fromisoformat(iso)
    if night:   # kept under the morning after
        on -= timedelta(days=1)
        if (today - on).days == 1:
            return "last night"
        return f"{on:%A} night" if (today - on).days < 7 else f"the night of {on:%A} {on.day} {on:%B}"
    ago = (today - on).days
    return "today" if ago == 0 else "yesterday" if ago == 1 else f"on {on:%A}" if ago < 7 else f"on {on:%A} {on.day} {on:%B}"


def _one(siris: "SirisAI", t: Thing, s: Span) -> Instant | None:
    if not _can(siris, t) or "night" in s.label and not _by_night(t):
        return None
    today = _now(siris).date()

    def say(_found: Any) -> str:
        found = kept(siris, t, s.start, s.end)
        if t.total:
            total = sum(v for _, v in found)
            return f"{_figure(t, total)} {s.label}." if total else f"No {t.name} {s.label} that I can see."
        if not found:
            return f"I have no {t.name} {s.label}."
        avg = mean(v for _, v in found)
        if s.length == 1:
            return f"{_figure(t, avg)} {s.label}."
        if t.metric == "weight_kg" and len(found) > 1:
            gap = found[-1][1] - found[0][1]
            moved = f", {'up' if gap > 0 else 'down'} {abs(gap):.1f} kg from start to end" if abs(gap) >= 0.2 else ", and steady"
            return f"{_figure(t, avg)} on average {s.label}{moved}."
        low, high = min(found, key=lambda r: r[1]), max(found, key=lambda r: r[1])
        spread = f", from {_figure(t, low[1])} ({that_day(low[0], today, t.unit == 'h')}) to {_figure(t, high[1])} ({that_day(high[0], today, t.unit == 'h')})" if low[1] != high[1] else ""
        return f"{_figure(t, avg)}{t.per}{' on average' if not t.per else ''} {s.label}{spread}." + (f" That's from {_count(len(found), 'day')}." if len(found) < min(FEW + 1, s.length) else "")

    return Instant([_call(t, s.start, s.end)], say)


# ---- to bed and up ----

_BED = _rx(r"(?:how (?P<how>late|early)|what time|when) (?:did|do) i (?:usually |normally )?(?:go to|get to|hit(?: the)?) (?:bed|sleep|the sack)(?: at)?(?P<when> .+)?|(?:how (?P<how2>late|early)|what time|when) (?:did|do) i (?:usually |normally )?fall asleep(?P<when2> .+)?")
_UP = _rx(r"(?:how (?:late|early)|what time|when) (?:did|do) i (?:usually |normally )?(?:wake(?: up)?|get up)(?: at)?(?P<when> .+)?|how (?:late|long) did i sleep in(?P<when2> .+)?")


def _at(siris: "SirisAI", iso: str) -> datetime:
    at = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return at.astimezone(clock.get_zone(siris.settings.timezone)) if at.tzinfo else at


def _times(siris: "SirisAI", m: re.Match[str], bed: bool) -> Instant | None:
    if not _asks(siris, "health_history"):
        return None
    today = _now(siris).date()
    said_ = (m.group("when") or m.group("when2") or "").strip().lower()
    off: set[int] | None = None
    if part := re.fullmatch(r"(?:on |at |over |during )?(?:the )?(weekend|weekday|weeknight|week)s?", said_):
        off = {5, 6} if part.group(1).lower() == "weekend" else {0, 1, 2, 3, 4}   # by the morning it's kept under, so Friday and Saturday nights
        said_ = "over the last 70 days"
    usual = bool(re.search(r"\b(?:usually|normally|do i)\b", m.group(0), re.I))
    if said_ in ("today", "this morning") or not said_:
        said_ = "over the last fortnight" if usual else "today"
        if usual:
            said_ = "over the last 14 days"
            s: Span | None = Span(today - timedelta(days=13), today, "over the last fortnight", "days")
        else:
            s = Span(today, today, "last night" if bed else "today", "day")
    else:
        got = spans(said_, today, nights=bed)
        if got is None or len(got[0]) != 1 or got[1]:
            return None
        s = got[0][0]
        if off is not None:
            s.label = "at weekends" if 5 in off else "on weeknights" if bed else "on weekdays"
        if s.label == "last night" and not bed:
            return None

    def say(_found: Any) -> str:
        assert s is not None
        every = {d: v for d, v in siris.health.sleep_times(s.start.isoformat()).items() if d <= s.end.isoformat() and v.get("start") and v.get("end") and (off is None or date.fromisoformat(d).weekday() in off)}
        verb = "asleep" if bed else "awake"
        if not every:
            return f"I have no sleep times {s.label}."
        ats = [_at(siris, v["start" if bed else "end"]) for v in every.values()]
        if s.length == 1:
            return f"You were {verb} at {_clock(ats[0])} {s.label}."
        # Minutes after noon, so 11:50 pm and 12:10 am are twenty minutes apart.
        mins = [((a.hour * 60 + a.minute) - (720 if bed else 0)) % 1440 for a in ats]
        avg = round(mean(mins) / 5) * 5 + (720 if bed else 0)

        def shown(n: int) -> str:
            return _clock(datetime(2000, 1, 1) + timedelta(minutes=n))

        noon = 720 if bed else 0
        return f"{_cap(verb)} at about {shown(avg)} on average {s.label}, from {shown(min(mins) + noon)} to {shown(max(mins) + noon)}."

    return Instant([("health_history", {"start": s.start.isoformat(), "end": s.end.isoformat(), "metrics": "sleep_hours"})], say)


# ---- tonight ----

_TONIGHT = _rx(r"(?:what time|when) should i (?:go to|get to|be in) (?:bed|sleep)(?: tonight)?|what(?:'s| is) my bed ?time(?: tonight)?|(?:what time|when) (?:should|do) i (?:turn the lights out|start winding down)(?: tonight)?")
_COFFEE = _rx(r"(?:is it )?too late for (?:a |another )?(?:coffee|caffeine)|(?:can|should) i (?:still )?(?:have|drink) (?:a|another|one more) coffee(?: now)?|(?:what time|when) should i (?:have my last|stop drinking) (?:coffee|caffeine)")


def _bedtime(siris: "SirisAI", m: re.Match[str], coffee: bool = False) -> Instant | None:
    if not _asks(siris, "health_insights"):
        return None

    def say(found: Any) -> str:
        plan = (found or {}).get("bedtime")
        if not plan:
            return "I don't have enough nights to work that out yet."
        now, bed = _now(siris), _at(siris, plan["bedtime_at"])
        if not coffee:
            why = plan["because"] if plan["because"] != "your 8-hour plan" else f"your {plan['sleep_target_h']:g}-hour plan"
            wake = datetime.combine(bed.date(), datetime.strptime(plan["wake"], "%H:%M").time())
            hours = said(plan["sleep_target_h"], "sleep_hours", "h")
            late = " That's already gone, so the sooner the better." if bed < now else ""
            return f"Lights out by {_clock(bed)}: {hours} asleep, and up at {_clock(wake)} ({_at_plain(why)}).{late}"
        from app.health.sleep_plan import CAFFEINE_HOURS as h

        last = bed - timedelta(hours=h)
        before = f"{h} hours before lights out at {_clock(bed)}"
        if re.match(r"what|when", m.group(0), re.I):
            return f"By about {_clock(last)}, {before}."
        if last <= now:
            return f"It's a bit late for one: your last coffee is best by {_clock(last)}, {before}. Decaf's fine."
        return f"{'No, you have' if 'too late' in m.group(0).lower() else 'Yes,'} until about {_clock(last)}: that's {before}."

    return Instant([("health_insights", {})], say)


def _at_plain(why: str) -> str:
    """"Site visit at 07:30" as it's said: "Site visit at 7:30 am"."""
    return re.sub(r"\b(\d\d):(\d\d)$", lambda t: _clock(datetime(2000, 1, 1, int(t[1]), int(t[2]))), why)


# ---- by the day of the week ----

_WEEKENDS = re.compile(r"\b(?:on |at |over )?(?:the )?(?:weekends?|weekdays?|weeknights?|work ?days)\b", re.I)
_EACH = re.compile(rf"\bon (?:a )?(?P<day>{_DAY})s? ?(?:nights)?\b", re.I)
_WHICH_ONE = _rx(r"(?:what|which)(?:'s| is| was| were)? (?:my |the )?(?P<how2>best|worst) (?P<by2>week|month) (?:for |of )(?:my )?(?P<what2>.+?)(?: this year)?|(?:what|which) (?P<by3>week|month) (?:was|is) (?:my |the )?(?P<how3>best|worst) (?:for |of )(?:my )?(?P<what3>.+?)|(?:what|which) (?P<by>week|month) (?:did|have) i (?P<what>.+?) (?:the )?(?P<how>most|least|best|worst)(?: this year)?")
_WEEKDAY = _rx(r"(?:what|which) (?:day|night)(?: of the week)? (?:do|am) i (?:usually |normally |generally )?(?P<what>.+?) (?:the )?(?P<how>most|least|best|worst)(?: on)?")
WEEKS = 10


def _weekends(siris: "SirisAI", text: str, shape: re.Pattern[str] = _WEEKENDS) -> Instant | None:
    """At weekends against weekdays; or, with `shape` as `_EACH`, on Sundays against the other days."""
    named = [w.group(0).lower() for w in shape.finditer(text)]
    got = about(" ".join(shape.sub(" ", text).split()))
    only = _DAYS.index(m.group("day").lower()) if shape is _EACH and (m := _EACH.search(text)) else None
    if only is not None:
        text = shape.sub(" ", text)
    if not named or got is None or got[0] is None or spans(text, _now(siris).date()) != ([], " ".join(text.split())):
        return None
    t, way = got
    if t.metric in ("weight_kg",) or not _can(siris, t) or not re.match(r"^(?:do|am|is|are|how|compare|what)\b", text, re.I):
        return None
    today, weekend_first = _now(siris).date(), "weekend" in named[0] or only is not None
    start = today - timedelta(days=7 * WEEKS)

    def say(_found: Any) -> str:
        found = kept(siris, t, start, today)
        # A night belongs to the evening it began: Friday and Saturday nights are the weekend's, as nobody is up for work after.
        off = {only} if only is not None else {4, 5} if t.unit == "h" else {5, 6}

        def day(iso: str) -> int:
            return (date.fromisoformat(iso) - timedelta(days=t.unit == "h")).weekday()

        ends, week = ([v for d, v in found if (day(d) in off) == want] for want in (True, False))
        if len(ends) < 4 or len(week) < 8:
            return f"I don't have enough {t.name} yet to tell {'the days apart' if only is not None else 'weekends from weekdays'}."
        a, b = mean(ends), mean(week)
        if t.total:
            a, b = sum(ends) / WEEKS / 2, sum(week) / WEEKS / 5
        night = t.unit == "h"
        figures = (f"{_figure(t, a)}{t.per} at weekends, against {_figure(t, b)} on {'weeknights' if night else 'weekdays'}" if only is None
                   else f"{_figure(t, a)} on {_DAYS[only].title()}{' nights' if night else 's'}, against {_figure(t, b)} on the other {'nights' if night else 'days'}")
        if t.total:
            raise _Miss
        if abs(a - b) < t.steady:
            return f"About the same: {figures}, over the last {WEEKS} weeks."
        n, gap = _WAYS.get(way, 0), (a - b) * (1 if weekend_first else -1)
        good = gap * (t.better or 1) if abs(n) == 2 else gap
        lead = "" if not n else "Yes: " if (good > 0) == (n > 0) else "No: "
        return f"{lead}{figures if lead else _cap(figures)}, over the last {WEEKS} weeks."

    return Instant([_call(t, start, today)], say)


def _weekday(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    got = about(m.group("what"))
    if got is None or got[0] is None or got[1] or not _can(siris, got[0]):
        return None
    t, how, today = got[0], m.group("how").lower(), _now(siris).date()
    start = today - timedelta(days=7 * WEEKS)
    top = how == "most" or how == "best" and t.better >= 0 or how == "worst" and t.better < 0

    def say(_found: Any) -> str:
        by: dict[int, list[float]] = {}
        for d, v in kept(siris, t, start, today):
            by.setdefault((date.fromisoformat(d) - timedelta(days=t.unit == "h")).weekday(), []).append(v)
        if t.total:
            if sum(map(len, by.values())) < 6:
                raise _Miss
            means = {d: float(len(v)) for d, v in by.items()}
        else:
            means = {d: mean(v) for d, v in by.items() if len(v) >= FEW}
            if len(means) < 7:
                return f"I don't have enough {t.name} yet to tell the days apart."
        first, *_, last = sorted(means, key=lambda d: means[d], reverse=top) if len(means) > 1 else [*means, *means]

        def one(d: int) -> str:
            return f"{_DAYS[d].title()}{' nights' if t.unit == 'h' else 's'}"

        if t.total:
            return f"{one(first)}: {_count(round(means[first]), 'time')} in the last {WEEKS} weeks."
        gap = abs(means[first] - means[last])
        close = " There's not much in it, though." if gap < t.steady else ""
        return f"{one(first)}: {_figure(t, means[first])} on average, against {_figure(t, means[last])} on {one(last)}, over the last {WEEKS} weeks.{close}"

    return Instant([_call(t, start, today)], say)


def _which_one(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"Which month did I sleep best?": only months (weeks) with most of their days in them."""
    got, by_ = about(m.group("what") or m.group("what2") or m.group("what3")), (m.group("by") or m.group("by2") or m.group("by3")).lower()
    if got is None or got[0] is None or got[1] or not _can(siris, got[0]):
        return None
    t, how, today = got[0], (m.group("how") or m.group("how2") or m.group("how3")).lower(), _now(siris).date()
    start, months = today - timedelta(days=364), by_ == "month"
    top = how == "most" or how == "best" and t.better >= 0 or how == "worst" and t.better < 0

    def say(_found: Any) -> str:
        by: dict[date, list[float]] = {}
        for d, v in kept(siris, t, start, today):
            on = date.fromisoformat(d)
            by.setdefault(on.replace(day=1) if months else on - timedelta(days=on.weekday()), []).append(v)
        sums = {k: sum(v) if t.total else mean(v) for k, v in by.items() if t.total or len(v) >= (15 if months else 4)}
        if len(sums) < 2:
            return f"I don't have enough {t.name} yet to tell one {by_} from another."
        best = (max if top else min)(sums, key=lambda k: sums[k])
        name = f"{best:%B}{f' {best.year}' if best.year != today.year else ''}" if months else f"The week of {best:%A} {best.day} {best:%B}"
        return f"{name}: {_figure(t, sums[best])}{t.per}{' on average' if not t.total and not t.per else ''}, out of the {len(sums)} {by_}s I have."

    return Instant([_call(t, start, today)], say)


# ---- the last time it was that much ----

_LAST = _rx(r"when did i last (?:do|get|have|hit|walk|sleep|take|reach|burn)(?: for)? (?P<cmp>more than |over |at least |less than |under |fewer than )?(?P<n>\d[\d,.]*)(?P<k>k)?(?: ?(?P<unit>steps|hours?(?: (?:of )?sleep)?|hrs?|calories))(?: (?:in a (?:day|night)|or more|sleep))?"
            r"|when was the last time i (?:did|got|had|hit|walked|slept|took|reached|burn(?:ed|t))(?: for)? (?P<cmp2>more than |over |at least |less than |under |fewer than )?(?P<n2>\d[\d,.]*)(?P<k2>k)?(?: ?(?P<unit2>steps|hours?(?: (?:of )?sleep)?|hrs?|calories))(?: (?:in a (?:day|night)|or more|sleep))?")


def _last(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    n = float((m.group("n") or m.group("n2")).replace(",", "").rstrip(".")) * (1000 if m.group("k") or m.group("k2") else 1)
    unit, less = (m.group("unit") or m.group("unit2")).lower(), bool(re.match(r"less|under|fewer", (m.group("cmp") or m.group("cmp2") or "").lower()))
    t = _thing("sleep" if unit.startswith("h") else "steps" if unit == "steps" else "energy")
    if not _can(siris, t):
        return None
    today = _now(siris).date()
    start = today - timedelta(days=365)

    def say(_found: Any) -> str:
        found = kept(siris, t, start, today)
        if not less and t.running:   # today counts once it's there
            found += [r for r in rows(siris, t.metric, today, today)]
        want = f"{'under' if less else 'at least'} {n:g} hours" if t.unit == "h" else f"{'under ' if less else ''}{n:,.0f}{'' if less else ' or more'} {t.name}"
        hit = [r for r in found if (r[1] < n if less else r[1] >= n)]
        if not found:
            return f"I have no {t.name} to look through."
        if not hit:
            return f"Not in the {_count(len(found), 'day')} I have: {want}. The {'lowest' if less else 'most'} was {_figure(t, (min if less else max)(v for _, v in found))}."
        day, v = hit[-1]
        return f"{_cap(that_day(day, today, t.unit == 'h'))}: {_figure(t, v)}."

    return Instant([_call(t, start, today)], say)


# ---- sleep debt ----

_DEBT = _rx(r"(?:what(?:'s| is)|how(?:'s| is|'s) ) ?my sleep debt(?: (?:now|today|at the moment|like|looking))*|how much sleep debt (?:do i have|have i got|am i in)|do i have (?:any |much )?(?:a )?sleep debt|am i (?:in )?(?:sleep debt|sleep deprived|behind on (?:my )?sleep)"
            r"|(?:am i|have i been) (?:getting|sleeping|having) enough(?: sleep)?(?: (?:lately|recently|at the moment|this week))?|do i (?:get|sleep) enough(?: sleep)?")


def _debt(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "health_history"):
        return None
    today = _now(siris).date()
    start = today - timedelta(days=13)

    def say(_found: Any) -> str:
        from app.health import scores, sleep_debt

        rule = sleep_debt.rule(siris)
        found = scores.sleep_debt(siris.health.days(start.isoformat(), today.isoformat()), today, rule)
        nights = [v for _, v in rows(siris, "sleep_hours", start, today)]
        if found is None:
            return f"I need at least 7 nights from the last fortnight to say, and I have {len(nights)}."
        owed, n = found
        avg = f"{said(mean(nights), 'sleep_hours', 'h')} a night over the last {n} nights, against your target of {said(rule.target_h, 'sleep_hours', 'h')}"
        asks_enough = "enough" in m.group(0).lower()
        if owed < 1:
            return f"{'Yes' if asks_enough else 'Next to none'}: {avg}."
        lead = "No, not quite: " if asks_enough and owed < 5 else "No: " if asks_enough else ""
        debt = f"{said(owed, 'sleep_hours', 'h')} of sleep debt"
        return f"{lead}{avg}. That's {debt}." if asks_enough else f"{debt[0].upper()}{debt[1:]}: {avg}."

    return Instant([("health_history", {"start": start.isoformat(), "end": today.isoformat(), "metrics": "sleep_hours"})], say)


# ---- reading it in parts ----

_ASKS = re.compile(r"^(?:compare|average|how|did|do|does|was|were|is|are|am|have|has|what|what's|which|when)\b", re.I)
_BOTH = _rx(r"(?P<all>.+)")


def _usual(siris: "SirisAI", t: Thing, when: str | None) -> Instant | None:
    """"How's my sleep compared to usual?": against the 28 days before."""
    today = _now(siris).date()
    got = spans((when or " over the last 7 days").strip(), today)
    if got is None or len(got[0]) != 1:
        return None
    a = got[0][0]
    return _two(siris, t, a, Span(a.start - timedelta(days=28), a.start - timedelta(days=1), "over the 4 weeks before", "days"), "")


def _early(a: Span, b: Span, today: date, t: Thing | None) -> tuple[Span, Span]:
    """Two days into a week there's no week to speak of: the last 7 days against the 7 before."""
    if (a.label, b.label) == ("this week", "last week") and a.length < 4 and not (t and t.total):
        return (Span(today - timedelta(days=6), today, "over the last 7 days", "days"), Span(today - timedelta(days=13), today - timedelta(days=7), "the 7 days before", "days"))
    if a.label == "over the last 7 days" and b.end > a.start:
        return a, Span(b.start, max(b.start, a.start - timedelta(days=1)), b.label, b.kind)
    return a, b


def _parts(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    text = re.sub(r"^(?:so |and |hey |can you |could you |please )+", "", m.group("all").strip(), flags=re.I)
    if usual := re.fullmatch(r"(?:how (?:is|was|'s)|compare|is|was) (?:my )?(?P<what>[\w ]+?)(?P<when> this week| this month| last night| last week)? (?:compared )?(?:to|with|against|than|up on) (?:my |the )?(?:usual|normal|average)", text, re.I):
        found = about(usual.group("what"))
        return _usual(siris, found[0], usual.group("when")) if found and found[0] and not found[0].total else None
    if not _ASKS.match(text) or re.search(r"\b(?:will|tomorrow|next|should|if|why|if|weather|rain|than usual|than normal)\b", text, re.I):
        return None
    if _WEEKENDS.search(re.sub(r"\b(?:this|last) weekend\b|weekend before", "", text, flags=re.I)):
        return _weekends(siris, text)
    if _EACH.search(text) and re.search(rf"\b(?:{_DAY})s\b|\bnights\b", text, re.I):
        return _weekends(siris, text, _EACH)
    today = _now(siris).date()
    nights = bool(re.search(r"\b(?:sleep|slept|sleeping|night|rem|deep)\b", text, re.I)) and "last night" != text
    got = spans(text, today, nights)
    if got is None or not got[0] or len(got[0]) > 2:
        return None
    named, rest = got
    if len(named) == 2:
        if not re.search(r"\b(?:compare|compared|than|versus|vs|against|between|difference|or)\b", rest, re.I):
            return None
        found = about(rest)
        if found is None:
            return None
        t, way = found
        a, b = named
        if a.start == b.start and a.end == b.end:
            return None
        if re.match(r"^what(?:'s| is| was) the difference|^compare|^difference", text, re.I) and a.start < b.start:
            a, b = b, a   # "compare November and December": the later against the earlier
        if t is None and a.kind == b.kind == "day" and re.search(r"\bnight\b", text, re.I):   # "compare last night with the night before"
            t = _thing("sleep")
        a, b = _early(a, b, today, t)
        if t is None:
            return _all(siris, a, b, way) if not re.search(r"\b(?:much|many|more|less|have|get|got)\b", rest, re.I) else None
        return _two(siris, t, a, b, way)
    s = named[0]
    if how := _TOP.search(rest):
        found = about(" ".join(_TOP.sub(" ", rest).split()))
        if found is None or found[1]:
            return None
        t = found[0] or (_thing("sleep") if re.search(r"\bnight\b", rest, re.I) else None)
        return _best(siris, t, s, how.group(1).lower()) if t is not None and re.search(r"\b(?:what|which|when)\b|what's", text, re.I) else None
    found = about(rest)
    if found is None:
        return None
    t, way = found
    if way and t is not None and re.search(r"\bthan\b", rest, re.I) and re.match(r"^(?:am|are|is|have|has|did|do)\b", text, re.I) and s.end < today:   # "am I lighter than last month?"
        return _two(siris, t, *_early(Span(today - timedelta(days=6), today, "over the last 7 days", "days"), s, today, t), way) if not t.total else None
    if way or t is None and not re.match(r"^how (?:did|have|was|were)\b", text, re.I) or not re.match(r"^(?:what|how|average)\b", text, re.I):
        return None
    if t is None:   # "how did I go this month?": against the one before
        if s.kind != "month" or not re.fullmatch(r"how (?:did|have|was|were)(?: (?:i|we|my|the|go|gone|going|been|do|done|doing|month))*", rest, re.I):
            return None
        before = _span(_SPAN.search("the month before") or m, today, s, False)
        return _all(siris, s, before, "") if before else None
    return _one(siris, t, s) if s.label != "today" else None


SHAPES: list[tuple[str, re.Pattern[str], Callable[["SirisAI", re.Match[str]], Instant | None]]] = [
    ("sleep debt", _DEBT, _debt), ("to bed", _BED, lambda s, m: _times(s, m, True)), ("up", _UP, lambda s, m: _times(s, m, False)),
    ("bedtime", _TONIGHT, _bedtime), ("last coffee", _COFFEE, lambda s, m: _bedtime(s, m, True)), ("which weekday", _WEEKDAY, _weekday), ("which month", _WHICH_ONE, _which_one), ("last that much", _LAST, _last)]
LAST = [("compared", _BOTH, _parts)]   # it reads anything, so it goes after the shapes that know their question

__all__ = ["LAST", "SHAPES", "Span", "about", "spans", "that_day"]
