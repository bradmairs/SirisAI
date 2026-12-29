"""Your health and training over time, without the model (4.108.0).

"How did I sleep this week?", "is my resting heart rate going up?", "what was my best sleep this month?", "how many days
did I walk 10,000 steps?", "how much have I lost since January?", "what's my bench max?", "how many workouts this week?".
The figures are Health's and SirisGym's own; the arithmetic is done here, because a small model asked to average a month
of numbers makes some of them up.

A change is only called one when it's more than the day to day wobble (`STEADY`), and a stretch with hardly any days in it
says how many it had.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from statistics import mean
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _count, _join, _Miss, _now, _rx, _some
from app.cortex.mine import _MONTH, _asks, _on

if TYPE_CHECKING:
    from app.core.siris import SirisAI

_DAYS = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
_P = rf"(?:(?:so far )?(?:this|last) (?:week|month|year)|(?:in |over )?the (?:last|past) (?:\d{{1,3}} days|week|fortnight|month|year)|(?:since|in) {_MONTH}|today|yesterday|last night|lately|recently|(?:on |last ){_DAYS})"
_M = (r"(?:sleep|steps?|step count|resting heart rate|heart rate|resting pulse|pulse|hrv|heart rate variability|weight|(?:active )?calories(?: burn(?:ed|t))?|(?:active )?energy|exercise(?: minutes)?|walking distance"
      r"|(?:blood )?oxygen|vo2 ?max|respiratory rate|breathing rate|deep sleep|rem(?: sleep)?|water|caffeine|mood|body fat)")
# word -> (metric, how it's said, unit, more is: 1 better, -1 worse, 0 neither, what counts as steady)
METRICS: dict[str, tuple[str, str, str, int, float]] = {
    "sleep": ("sleep_hours", "sleep", "h", 1, 0.25), "steps": ("steps", "steps", "", 1, 600), "heart": ("resting_heart_rate", "resting heart rate", "", -1, 1.5),
    "hrv": ("heart_rate_variability", "HRV", " ms", 1, 4), "weight": ("weight_kg", "weight", " kg", 0, 0.4), "energy": ("active_energy_kcal", "active calories", "", 1, 60),
    "exercise": ("exercise_minutes", "exercise", " min", 1, 5), "distance": ("walk_run_km", "walking distance", " km", 1, 0.5), "oxygen": ("blood_oxygen", "blood oxygen", "%", 1, 0.7),
    "vo2": ("vo2_max", "VO2 max", "", 1, 0.5), "breathing": ("respiratory_rate", "breathing rate", " a minute", 0, 0.5), "deep": ("sleep_deep_h", "deep sleep", "h", 1, 0.15),
    "rem": ("sleep_rem_h", "REM sleep", "h", 1, 0.15), "water": ("water_ml", "water", " ml", 1, 150), "caffeine": ("caffeine_mg", "caffeine", " mg", 0, 25),
    "mood": ("mood", "mood", "", 1, 0.3), "fat": ("body_fat_pct", "body fat", "%", 0, 0.4)}
_OTHER = {"heart_rate_variability": ("hrv_overnight",)}
FEW = 3
Rows = list[tuple[str, float]]


def which(said: str) -> tuple[str, str, str, int, float]:
    s = said.lower()
    for word, key in (("deep", "deep"), ("rem", "rem"), ("sleep", "sleep"), ("slept", "sleep"), ("step", "steps"), ("variab", "hrv"), ("hrv", "hrv"), ("heart", "heart"), ("pulse", "heart"), ("weigh", "weight"), ("calorie", "energy"),
                      ("energy", "energy"), ("exercise", "exercise"), ("distance", "distance"), ("oxygen", "oxygen"), ("vo2", "vo2"), ("breath", "breathing"), ("respir", "breathing"), ("water", "water"),
                      ("caffeine", "caffeine"), ("mood", "mood"), ("fat", "fat")):
        if word in s:
            return METRICS[key]
    raise _Miss


def span(siris: "SirisAI", said: str | None, usual: int = 7) -> tuple[date, date, str]:
    """(first day, last day, how to say it)."""
    today = _now(siris).date()
    s = re.sub(r"^(?:so far|over|on|in(?= the)) ", "", (said or "").lower().strip())
    s = re.sub(r"^the past ", "the last ", s)
    monday, first = today - timedelta(days=today.weekday()), today.replace(day=1)
    if s in ("", "lately", "recently"):
        return today - timedelta(days=usual - 1), today, f"over the last {usual} days"
    if s in ("today", "last night"):
        return today, today, s
    if s == "yesterday":
        return today - timedelta(days=1), today - timedelta(days=1), s
    if s == "this week":
        return monday, today, s
    if s == "last week":
        return monday - timedelta(days=7), monday - timedelta(days=1), s
    if s == "this month":
        return first, today, s
    if s == "last month":
        return (first - timedelta(days=1)).replace(day=1), first - timedelta(days=1), s
    if s == "this year":
        return date(today.year, 1, 1), today, s
    if s == "last year":
        return date(today.year - 1, 1, 1), date(today.year - 1, 12, 31), s
    if m := re.fullmatch(r"the last (?:(\d+) days|(week|fortnight|month|year))", s):
        n = int(m.group(1)) if m.group(1) else {"week": 7, "fortnight": 14, "month": 30, "year": 365}[m.group(2)]
        return today - timedelta(days=max(1, min(n, 365)) - 1), today, f"over {s}"
    if m := re.fullmatch(rf"(since|in) ({_MONTH})", s):
        month = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"].index(m.group(2)) + 1
        year = today.year if month <= today.month else today.year - 1
        start = date(year, month, 1)
        end = today if m.group(1) == "since" else min(today, date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1))
        return start, end, f"{m.group(1)} {m.group(2).title()}{'' if year == today.year else f' {year}'}"
    if m := re.fullmatch(rf"(?:last )?({_DAYS})", s):
        back = (today.weekday() - ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"].index(m.group(1))) % 7 or 7
        return today - timedelta(days=back), today - timedelta(days=back), f"on {m.group(1).title()}"
    raise _Miss


def _nights(start: date, end: date, label: str) -> tuple[date, date, str]:
    """A night is kept under the morning after, and named by the evening it began (4.137.0): "on Saturday" is Saturday night's
    sleep, not Friday's."""
    if start != end or label in ("today", "last night"):
        return start, end, label
    if label == "yesterday":
        return start, end, f"on {start - timedelta(days=1):%A} night"
    return start + timedelta(days=1), end + timedelta(days=1), f"{label} night"


def rows(siris: "SirisAI", metric: str, start: date, end: date) -> Rows:
    for name in (metric, *_OTHER.get(metric, ())):
        found = [(d, float(v)) for d, v in siris.health.series(name, start.isoformat()) if d <= end.isoformat() and v is not None and (v > 0 or name == "mood")]
        if found:
            return found
    return []


def hours(value: float) -> str:
    total = round(value * 60)
    h, m = divmod(total, 60)
    return f"{h} h {m} min" if h and m else f"{h} h" if h else f"{m} min"


def said(value: float, metric: str, unit: str) -> str:
    if unit == "h":
        return hours(value)
    if metric in ("steps", "active_energy_kcal", "water_ml", "caffeine_mg", "exercise_minutes", "resting_heart_rate", "heart_rate_variability"):
        return f"{value:,.0f}{unit}"
    return f"{value:.1f}".removesuffix(".0") + unit


def _ready(siris: "SirisAI", metric: str, start: date, end: date, say: Any) -> Instant | None:
    if not _asks(siris, "health_history"):
        return None
    first = max(start, end - timedelta(days=399))
    return Instant([("health_history", {"start": first.isoformat(), "end": end.isoformat(), "metrics": metric})], say)


def _none(name: str, when: str) -> str:
    return f"I have no {name} from Health {when}."


# ---- how it's been ----

_BEEN = _rx(rf"(?:what(?:'s| is| was|'s been| has been)|how(?:'s| is| was|'s been| has been)) (?:my |the )?(?:(?P<avg>average|usual|typical|normal) )?(?P<what>{_M})(?: (?:been|going|looking|doing|average))?(?: (?:each|per|a) (?:day|night))?(?: (?P<when>{_P}))?"
            rf"|how (?:did|have|well did|well have) i (?:sleep|slept|been sleeping)(?: (?P<when2>{_P}))"
            rf"|how (?:much|long) (?:sleep (?:did i get|have i (?:got|had|been getting))|did i sleep|have i (?:slept|been sleeping))(?: (?:on average|each night|a night))?(?: (?P<when3>{_P}))"
            rf"|how many (?P<what4>steps|calories) (?:did i (?:do|take|walk|get|burn)|have i (?:done|taken|walked|burn(?:ed|t))|do i (?:do|walk|average|burn))(?: (?:on average|each day|a day))?(?: (?P<when4>{_P}))")


def _been(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    word = m.group("what") or m.group("what4") or "sleep"
    when = m.group("when") or m.group("when2") or m.group("when3") or m.group("when4")
    if when and when.lower() in ("today", "last night") or not when and not m.group("avg") and word.lower() not in ("hrv", "heart rate variability", "deep sleep", "rem", "rem sleep", "vo2 max", "vo2max", "body fat", "sleep", "steps", "step count"):
        return None   # today's are said elsewhere, with what's usual
    metric, name, unit, _, _ = which(word)
    start, end, label = span(siris, when)
    if unit == "h":
        start, end, label = _nights(start, end, label)
    today = _now(siris).date()

    def say(_found: Any) -> str:
        found = rows(siris, metric, start, end)
        if metric in ("steps", "active_energy_kcal", "exercise_minutes", "water_ml") and len(found) > 1:
            found = [r for r in found if r[0] != today.isoformat()]   # today isn't over
        if not found:
            return _none(name, label)
        if start == end:
            return f"{said(found[0][1], metric, unit)}{f' of {name}' if unit in ('h', ' min', ' ml', ' mg') else ' steps' if metric == 'steps' else ' active calories' if metric == 'active_energy_kcal' else ''} {label}."
        avg = mean(v for _, v in found)
        each = " a night" if unit == "h" else " a day" if metric in ("steps", "active_energy_kcal", "exercise_minutes", "water_ml", "caffeine_mg") else ""
        text = f"{label[0].upper()}{label[1:]} your {name} averaged {said(avg, metric, unit)}{each}" if unit != "h" or name != "sleep" else f"{label[0].upper()}{label[1:]} you averaged {said(avg, metric, unit)} a night"
        if len(found) >= 2:
            low, high = min(found, key=lambda r: r[1]), max(found, key=lambda r: r[1])
            if low[1] != high[1]:
                text += f", from {said(low[1], metric, unit)} ({_short(low[0], today, unit == 'h')}) to {said(high[1], metric, unit)} ({_short(high[0], today, unit == 'h')})"
        text += f". That's over {_count(len(found), 'night' if unit == 'h' else 'day')}." if len(found) < min(FEW + 1, (end - start).days + 1) else "."
        length = (end - start).days + 1
        before = rows(siris, metric, start - timedelta(days=max(28, length)), start - timedelta(days=1))
        return text + _against(avg, before, metric, name, unit)

    return _ready(siris, metric, start, end, say)


def _short(iso: str, today: date, night: bool = False) -> str:
    on = date.fromisoformat(iso) - timedelta(days=night)
    if night:
        return "last night" if on == today - timedelta(days=1) else f"{on:%A} night" if (today - on).days < 7 else f"{on:%-d %b}"
    return "today" if on == today else "yesterday" if on == today - timedelta(days=1) else f"{on:%A}" if 0 <= (today - on).days < 7 else f"{on:%-d %b}"


def _against(avg: float, before: Rows, metric: str, name: str, unit: str) -> str:
    if len(before) < 7:
        return ""
    usual = mean(v for _, v in before)
    steady = next(x[4] for x in METRICS.values() if x[0] == metric)
    if abs(avg - usual) < steady:
        return f" About your usual {said(usual, metric, unit)}."
    return f" Your usual is {said(usual, metric, unit)}."


# ---- better or worse ----

_TREND = _rx(rf"(?:is|has|are|have) my (?P<what>{_M}) (?:been )?(?:going |gone |getting |got |trending )?(?:(?P<way>up|down|better|worse|higher|lower|improving|improved|dropping|dropped|rising|risen|falling|fallen|increasing|decreasing|changed?|changing))(?: (?:lately|recently|at all))?(?: (?:than|since|from|compared (?:to|with)) (?:{_P}))?"
             rf"|(?:am i|have i been) (?P<do>sleeping|walking)(?: any)? (?P<way2>better|worse|more|less|longer)(?: (?:lately|recently))?(?: than (?:usual|before|{_P}))?|how(?:'s| is| are) my (?P<what3>{_M}) (?:trending|tracking|changing)"
             rf"|(?:did|have) i (?P<do2>walk|walked|sleep|slept) (?P<way3>more|less|better|worse|longer)(?: (?:this|so far this) (?:week|month|year))? than last (?:week|month|year)"
             rf"|(?:compare|how (?:do|does|did)) (?:my )?(?:this (?:week|month|year)(?:'s)? )?(?P<what4>{_M})(?: this (?:week|month|year))? (?:compare )?(?:to|with|and|against) last (?:week|month|year)(?:'s)?")


def _trend(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    metric, name, unit, better, steady = which(m.group("what") or m.group("what3") or m.group("what4") or ("sleep" if (m.group("do") or m.group("do2")).lower().startswith("sl") else "steps"))
    way = (m.group("way") or m.group("way2") or m.group("way3") or "").lower()
    today = _now(siris).date()
    against = re.search(r"\b(?:than|since|from|to|with|and|against) (last (?:week|month|year))(?:'s)?$", m.group(0), re.I)
    if against:   # this month against last, unless this one has hardly begun
        start, end, label = span(siris, against.group(1))
        now_start = {"week": today - timedelta(days=today.weekday()), "month": today.replace(day=1), "year": date(today.year, 1, 1)}[against.group(1).split()[1].lower()]
        if (today - now_start).days < 3:
            now_start = today - timedelta(days=6)
            end = min(end, now_start - timedelta(days=1))
            if against.group(1).lower() == "last week":   # 4.137.0: on a Tuesday, what was left of last week was two days
                start, label = end - timedelta(days=6), "the 7 days before"
        then = label
    else:
        now_start, then = today - timedelta(days=13), "the month before"
        start, end = today - timedelta(days=44), today - timedelta(days=14)

    def say(_found: Any) -> str:
        now = [r for r in rows(siris, metric, now_start, today) if metric not in ("steps", "active_energy_kcal", "exercise_minutes") or r[0] != today.isoformat()]
        old = rows(siris, metric, start, end)
        if len(now) < FEW or len(old) < FEW:
            return f"I don't have enough {name} yet to say: {_count(len(now), 'day')} lately and {_count(len(old), 'day')} before that."
        a, b = mean(v for _, v in now), mean(v for _, v in old)
        lately = "lately" if not against else "this " + against.group(1).split()[1].lower() if (today - now_start).days != 6 else "over the last 7 days"
        figures = f"{said(a, metric, unit)}{' a night' if unit == 'h' else ''} {lately}, against {said(b, metric, unit)} {then}"
        if abs(a - b) < steady:
            lead = "It's steady" if way in ("", "changed", "changing", "change") else "No, about the same"
            return f"{lead}: {figures}."
        up = a > b
        if way in ("up", "higher", "rising", "risen", "increasing", "more", "longer"):
            yes = up
        elif way in ("down", "lower", "dropping", "dropped", "falling", "fallen", "decreasing", "less"):
            yes = not up
        elif way in ("better", "improving", "improved", "worse"):
            if not better:
                return f"It's {'up' if up else 'down'}: {figures}."
            yes = ((up == (better > 0)) != (way == "worse"))
        else:
            return f"It's {'up' if up else 'down'}: {figures}."
        return f"{'Yes' if yes else 'No, the other way' if way not in ('better', 'worse', 'improving', 'improved') else 'No'}: {figures}."

    return _ready(siris, metric, min(start, now_start), today, say)


# ---- best and worst, and how many days ----

_BEST = _rx(rf"what(?:'s| is| was)(?: my)? (?P<how>best|worst|longest|shortest|highest|lowest) (?:night(?:'s)?(?: of)? )?(?P<what>{_M})(?: night)?(?: (?P<when>{_P}|ever))?|(?:what|which) (?:day|night) did i (?P<do>walk|sleep|burn) (?:the )?(?P<how2>most|least|best|worst)(?: (?P<when2>{_P}))?"
            rf"|what(?:'s| is| was) the (?P<how3>most|fewest) (?P<what3>steps|calories) i(?:'ve| have)? (?:did|done|walked|burned|burnt|took|taken)(?: in a day)?(?: (?P<when3>{_P}|ever))?")


def _best(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    how = (m.group("how") or m.group("how2") or m.group("how3")).lower()
    metric, name, unit, better, _ = which(m.group("what") or m.group("what3") or {"walk": "steps", "sleep": "sleep", "burn": "calories"}[m.group("do").lower()])
    when = m.group("when") or m.group("when2") or m.group("when3")
    today = _now(siris).date()
    start, end, label = (today - timedelta(days=364), today, "in the last year") if (when or "ever").lower() == "ever" else span(siris, when)
    top = how in ("longest", "highest", "most") or how == "best" and better >= 0 or how == "worst" and better < 0

    def say(_found: Any) -> str:
        found = [r for r in rows(siris, metric, start, end) if top or r[0] != today.isoformat() or metric not in ("steps", "active_energy_kcal", "exercise_minutes")]
        if not found:
            return _none(name, label)
        day, v = (max if top else min)(found, key=lambda r: r[1])
        from app.cortex.compare import that_day

        on = that_day(day, today, True) if unit == "h" else _on(day, today)
        what = " steps" if metric == "steps" else " active calories" if metric == "active_energy_kcal" else ""
        return f"{said(v, metric, unit)}{what}, {on}. That's the {how if how not in ('most', 'least', 'fewest') else 'highest' if top else 'lowest'} {label}."

    return _ready(siris, metric, start, end, say)


_N = r"(?P<n>\d[\d,.]*)(?P<k>k)?"
_TIMES = _rx(rf"how (?:many (?:days|nights|times)|often) (?:did i|have i|did i get|have i (?:got|had)) (?:(?P<do>walk(?:ed)?|do|done|sleep|slept|burn(?:ed|t)?|get|got|hit) )?(?P<cmp>(?:more|less|fewer) than |over |under |at least |above |below )?{_N}(?: or (?P<or>more|less))?(?: ?(?P<unit>steps|hours?(?: (?:of )?sleep)?|hrs?|calories))(?: in a (?:day|night))?(?: (?P<when>{_P}))?")


def _times(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    n = float(m.group("n").replace(",", "").rstrip(".")) * (1000 if m.group("k") else 1)
    unit_ = m.group("unit").lower()
    metric, name, unit, _, _ = which("sleep" if unit_.startswith("h") else unit_)
    less = bool(re.match(r"less|fewer|under|below", (m.group("cmp") or "").lower())) or (m.group("or") or "").lower() == "less"
    start, end, label = span(siris, m.group("when") or "this month")
    today = _now(siris).date()

    def say(_found: Any) -> str:
        found = [r for r in rows(siris, metric, start, end) if not less or r[0] != today.isoformat() or metric == "sleep_hours"]
        if not found:
            return _none(name, label)
        hit = [r for r in found if (r[1] < n if less else r[1] >= n)]
        what = f"{'under' if less else 'at least' if metric == 'sleep_hours' else ''} {n:g} hours' sleep" if metric == "sleep_hours" else f"{'under ' if less else ''}{n:,.0f}{'' if less else ' or more'} {name}"
        kind = "night" if metric == "sleep_hours" else "day"
        return f"{_count(len(hit), kind)} {label} with {what.strip()}, out of the {len(found)} I have."

    return _ready(siris, metric, start, end, say)


# ---- weight since then ----

_LOST = _rx(rf"how much (?:weight )?(?:have i|did i) (?P<way>lost|lose|gained|gain|put on)(?: (?:in )?weight)?(?: (?P<when>{_P}))?|have i (?P<way2>lost|gained|put on)(?: any)? weight (?P<when2>{_P})")


def _lost(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not (re.search(r"weigh", m.group(0), re.I) or re.search(r"\b(?:lost|lose)\b", m.group(0), re.I)):
        return None
    when = (m.group("when") or m.group("when2") or "the last month").lower()
    start, end, label = span(siris, when)
    today = _now(siris).date()

    def say(_found: Any) -> str:
        found = rows(siris, "weight_kg", start - timedelta(days=10), end)
        inside = [r for r in found if r[0] >= start.isoformat()]
        if not inside or len(found) < 2:
            return f"I need two weights to compare, and I have {len(found)} {label}."
        before = [r for r in found if r[0] <= start.isoformat()]
        a, b = (before[-1] if before else inside[0]), inside[-1]
        gap = b[1] - a[1]
        figures = f"{a[1]:.1f} kg on {date.fromisoformat(a[0]):%-d %B}, {b[1]:.1f} kg {_on(b[0], today)}"
        if abs(gap) < 0.1:
            return f"No change {label}: {figures}."
        want_loss = (m.group("way") or m.group("way2")).lower() in ("lost", "lose")
        return f"{'' if (gap < 0) == want_loss else 'The other way: '}{abs(gap):.1f} kg {'lost' if gap < 0 else 'gained'} {label}: {figures}."

    return _ready(siris, "weight_kg", start, end, say)


# ---- goals ----

_GOAL = _rx(r"(?:did|have) i (?:hit|reach|reached|meet|met|make|made|get to|got to|do|done) my (?P<what>step|steps|sleep|exercise|calorie|calories|energy|weight|water)(?: goal| target)?(?: (?P<when>today|yesterday|last night|yet|this week))*|how (?:close|far) am i (?:to|from|off) my (?P<what2>step|steps|sleep|exercise|calorie|calories|weight|water) (?:goal|target)")


def _goal(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.health.insights import goals_progress

    metric, name, unit, _, _ = which(m.group("what") or m.group("what2"))
    if not _asks(siris, "health_goals"):
        return None
    if not any(g.get("metric") == metric for g in goals_progress(siris)):
        today = _now(siris).date()
        day = today - timedelta(days=1) if "yesterday" in m.group(0).lower() else today

        def none(_found: Any) -> str:
            got = rows(siris, metric, day, day)
            so_far = f" You've done {said(got[-1][1], metric, unit)}{' steps' if metric == 'steps' else ''} {'yesterday' if day != today else 'today'}." if got and metric in ("steps", "active_energy_kcal", "exercise_minutes") else ""
            return f"You haven't given me a {name.removesuffix('s') if name == 'steps' else name} goal.{so_far}"

        return Instant([("health_goals", {})], none)

    def say(found: Any) -> str:
        g = next(g for g in found if g.get("metric") == metric)
        pace = "on pace" if g.get("on_pace") else "behind"
        return f"{g['title']}: {float(g['done']):,.0f} so far, {g['percent']}% of the way and {pace}."

    return Instant([("health_goals", {})], say)


# ---- the gym ----

_SESSIONS = _rx(rf"how (?:many|often) (?:(?:gym |training )?(?:workouts?|sessions?|times)(?: (?:have i done|did i do|have i (?:trained|worked out|been to the gym)|did i (?:train|work ?out|go to the gym)))?|have i (?:trained|worked out|been to the gym)|did i (?:train|work ?out|go to the gym))(?: (?P<when>{_P}))?"
                rf"|how much (?:weight )?(?:did i lift|have i lifted)(?: (?P<when2>{_P}))?")


def _kept(found: Any) -> list[dict[str, Any]]:
    out = found.get("sessions") if isinstance(found, dict) else None
    if not isinstance(out, list):
        raise _Miss
    return [s for s in out if isinstance(s, dict) and s.get("date")]


def _sessions(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "gym_sessions") or re.search(r"\b(?:times|sessions?)$", m.group(0), re.I):
        return None
    start, end, label = span(siris, m.group("when") or m.group("when2") or "this week")
    lifted = "lift" in m.group(0).lower()

    def say(_found: Any) -> str:
        from app.health import gym_sessions

        every, _source = gym_sessions.find(siris, start, end)
        if not every:
            return f"No gym workouts {label} that I can see."
        volume = sum(float(s.get("volume") or 0) for s in every)
        titles = list(dict.fromkeys(str(s.get("title") or "a workout") for s in every))
        if lifted:
            if not volume:
                raise _Miss
            return f"{volume:,.0f} kg {label}, over {_count(len(every), 'workout')}."
        return f"{_count(len(every), 'workout')} {label}: {_some(titles, 5)}." + (f" {volume:,.0f} kg lifted." if volume else "")

    return Instant([("gym_sessions", {"since": start.isoformat(), "until": end.isoformat(), "limit": 1})], say)


_AT_GYM = _rx(rf"what did i (?:do|train|lift)(?: (?P<when>{_P}))? (?:at|in) the gym(?: (?P<when2>{_P}))?|what (?:was|did i do in) (?:my )?(?P<when3>yesterday|{_DAYS})(?:'s)? (?:workout|session|training)|what did i (?:train|lift) (?P<when4>{_P})")


def _at_gym(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "gym_sessions"):
        return None
    when = next((m.group(g) for g in ("when", "when2", "when3", "when4") if m.group(g)), None)
    start, end, label = span(siris, f"on {when}" if when and re.fullmatch(_DAYS, when, re.I) else when)
    today = _now(siris).date()

    def say(found: Any) -> str:
        kept = _kept(found)
        if not kept:
            return f"No gym workout {label} that I can see."
        s = max(kept, key=lambda s: str(s["date"]))
        did = []
        for e in (s.get("exercises") or [])[:6]:
            sets = [x for x in e.get("sets") or [] if "warm-up" not in x]
            did.append(f"{e['name']} {_count(len(sets), 'set')}" + (f", best {_heaviest(sets)}" if _heaviest(sets) else ""))
        when_ = _on(str(s["date"]), today)
        more = len(s.get("exercises") or []) - len(did)
        text = f"{when_[0].upper()}{when_[1:]}: {s.get('title') or 'a workout'}{f', {s["minutes"]} minutes' if s.get('minutes') else ''}. {'; '.join(did)}{f'; and {more} more' if more > 0 else ''}."
        return text + (f" Records: {_join([str(r) for r in s['records'][:3]])}." if s.get("records") else "") + (f" {_count(len(kept) - 1, 'other workout')} {label}." if len(kept) > 1 and start != end else "")

    return Instant([("gym_sessions", {"since": start.isoformat(), "until": end.isoformat(), "limit": 5})], say)


def _heaviest(sets: list[str]) -> str:
    weighed = [(float(g.group(1)), g.group(0)) for x in sets if (g := re.match(r"([\d.]+) kg × \d+", x))]
    return max(weighed)[1] if weighed else ""


_MAX = _rx(r"what(?:'s| is| was) my (?:(?P<best>best|biggest|heaviest|max|maximum|record|pb|one rep max|1 ?rm) )?(?P<lift>[\w \-]{3,30}?)(?: (?P<best2>max|pb|pr|record|best|one rep max|1 ?rm|one-rep max))?|how much (?:can|do) i (?P<lift2>bench|squat|deadlift|press|overhead press|row)")
_LIFTS = re.compile(r"\b(?:bench|squat|deadlift|press|row|curl|pull ?-?ups?|chin ?-?ups?|dips?|lat|pulldown|lunges?|leg|thrust|rdl|ohp|raise)", re.I)


def _max(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.health import gym

    lift = (m.group("lift") or m.group("lift2") or "").strip()
    if not _LIFTS.search(lift) or not (m.group("best") or m.group("best2") or m.group("lift2")) or not _asks(siris, "gym_progress"):
        return None
    kept = gym.latest(siris)
    if not kept:
        return None
    lifts = kept.get("lifts") or {}
    want = {w.rstrip("s") for w in re.findall(r"\w+", lift.lower())}
    fits = [n for n in lifts if want <= {w.rstrip("s") for w in re.findall(r"\w+", n.lower())}]
    if len(fits) != 1:
        return None
    pts = [p for p in lifts[fits[0]].get("last") or [] if p.get("e1rm")]
    if not pts:
        return None
    today = _now(siris).date()

    def say(_found: Any) -> str:
        last, best = pts[-1], lifts[fits[0]].get("best")
        text = f"{fits[0]}: about {last['e1rm']:g} kg for one rep, worked out from {last.get('top') or 'your top set'}{' kg' if isinstance(last.get('top'), (int, float)) else ''} {_on(str(last['date']), today)}."
        return text + (f" Your best is {best:g} kg." if isinstance(best, (int, float)) and best > last["e1rm"] else " That's your best." if isinstance(best, (int, float)) else "")

    return Instant([("gym_progress", {"exercise": fits[0]})], say)


_TRAIN = _rx(r"(?:should|can) i (?:train|work ?out|go to the gym|lift|exercise)(?: today| tonight)?|(?:is it|is today) a (?:good|rest) day(?: to (?:train|work ?out|lift))?|what(?:'s| is) my next (?:workout|session|gym (?:day|session))|what should i (?:train|do at the gym|lift)(?: today| tonight| next)?|is (?:it|today) (?:a )?leg day")


def _train(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.health import gym

    if not _asks(siris, "health_overview", "gym_progress"):
        return None
    kept = gym.latest(siris) or {}
    nxt = kept.get("next") or {}
    asks_what = bool(re.search(r"\bnext\b|^what|leg day", m.group(0), re.I))
    if asks_what and not nxt:
        return None

    def workout() -> str:
        lifts = [f"{e['name']} {e['sets']}×{e['reps']}" + (f" at {e['weight']:g} kg" if e.get("weight") else "") for e in nxt.get("exercises") or []]
        return f"{nxt.get('day') or nxt.get('routine') or 'your next day'}{f': {_some(lifts, 5)}' if lifts else ''}"

    if asks_what:
        rest = "Today's a rest day. " if nxt.get("rest_day") else ""
        on = f" on {date.fromisoformat(str(nxt['on'])[:10]):%A}" if nxt.get("rest_day") and re.match(r"\d{4}-\d\d-\d\d", str(nxt.get("on") or "")) else ""
        return Instant([("gym_progress", {})], lambda _f: f"{rest}Next{on} is {workout()}.")

    def say(found: Any) -> str:
        from app.health.overview import spoken_label

        ready = (found.get("readiness") if isinstance(found, dict) else None) or {}
        score = ready.get("score")
        if score is None and not nxt:
            raise _Miss
        parts = []
        if score is not None:
            parts.append(f"Your readiness is {score:.0f}{f', {str(ready["band"]).lower()}' if ready.get('band') else ''}.{spoken_label(ready)}{f' {ready["advice"]}' if ready.get('advice') else ''}")
        if (kept.get("deload") or {}).get("active"):
            parts.append("You're in a deload week, so keep it light.")
        if nxt.get("rest_day"):
            parts.append("Your plan has today as a rest day.")
        elif nxt:
            parts.append(f"Next is {workout()}.")
        return " ".join(parts)

    return Instant([("health_overview", {})], say)


SHAPES = [("times", _TIMES, _times), ("trend", _TREND, _trend), ("max", _MAX, _max), ("best", _BEST, _best), ("been", _BEEN, _been), ("lost", _LOST, _lost), ("goal", _GOAL, _goal),
          ("workouts", _SESSIONS, _sessions), ("at the gym", _AT_GYM, _at_gym), ("train", _TRAIN, _train)]

__all__ = ["SHAPES", "rows", "span", "which"]
