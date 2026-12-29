"""Your day, and what's been going on, without the model (4.106.0).

"What do I need to do today?", "what's my plan for tomorrow?", "what time do I start tomorrow?", "what's coming up?", "when's
the next bill due?", "what did you remind me about today?", "what did I ask you yesterday?", "what's for dinner tomorrow?".
Found the same way as app/cortex/everyday.py's. All of it is personal, so none of it is answered in guest mode.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _at, _clock, _count, _day, _join, _Miss, _now, _rows, _rx, _some, _unread

if TYPE_CHECKING:
    from app.core.siris import SirisAI

_WHICH = r"(?P<{0}>today|tomorrow|tonight|this morning|this afternoon|this evening)"
_MINE = _rx(rf"what (?:else )?(?:(?:do i|have i|do i still) (?:still )?(?:need to|have to|got to|gotta)|am i (?:supposed to|meant to)|needs? to) (?:do|get done|get through|be done)(?: (?:for |on )?{_WHICH.format('a')})?"
            rf"|what(?:'s| is| are) (?:my|the) (?:plans?|day|agenda)(?: look(?:ing)? like)?(?: for)? {_WHICH.format('b')}|what(?:'s| does| is) my day(?: look(?:ing)?)?(?: like)?|how(?:'s| is| does) my day(?: look(?:ing)?)?"
            rf"|(?:summari[sz]e|run (?:me )?through|walk me through|tell me about|give me|go through|run down) my (?:day|plans?|agenda)(?: for)?(?: {_WHICH.format('c')})?|what(?:'s| is| have i got) (?:left )?on my plate(?: {_WHICH.format('d')})?"
            rf"|what(?:'s| is) left to do(?: {_WHICH.format('e')})?|what (?:tasks|to-?dos|jobs) (?:do i have|have i got|are due)(?: (?:for )?{_WHICH.format('f')})?")
_START = _rx(r"(?:what time|when) (?:do|will|am) i (?:start(?:ing)?|first on|need to (?:start|be up for))(?: work)? (?P<when>today|tomorrow)|what(?:'s| is) (?:my )?first (?:thing|meeting|event|up)(?: on)?(?: in my calendar)? (?P<when2>today|tomorrow)|what(?:'s| is) on first (?P<when3>today|tomorrow)")
_COMING = _rx(r"what(?:'s| is| have i got| do i have) coming up(?: (?:soon|next|this week|for me))?|what(?:'s| is) next in my calendar")
_NEXT_BILL = _rx(r"(?:when|what)(?:'s| is) (?:my |the |our )?next bill(?: due)?|when is my next bill|what bill is (?:due )?next")
_REMINDED = _rx(r"what (?:did you|have you) remind(?:ed)? me (?:about|of)(?: (?P<when>today|yesterday|this morning|last night))?|what reminders (?:did i (?:get|have)|went off|have gone off)(?: (?P<when2>today|yesterday|this morning|last night))?")
_ASKED = _rx(r"what (?:did|have) i (?:ask(?:ed)?|sa(?:y|id) to|t(?:ell|old)|talk(?:ed)? to|use) (?:you|siris)(?: about| for)?(?: (?P<when>today|yesterday|this morning|last night))?")
_DINNER = _rx(r"what(?:'s| is| are we having| are we eating| have we got)(?: planned)?(?: for (?:dinner|tea))? (?P<when>tonight|today|tomorrow|tomorrow night)|what(?:'s| is| are we having)(?: planned)? for (?:dinner|tea)|what are we (?:eating|having)")


def _word(m: re.Match[str]) -> str:
    said = next((v for v in m.groupdict().values() if v), "today").lower()
    return "yesterday" if said in ("yesterday", "last night") else "tomorrow" if said.startswith("tomorrow") else "today"


def _lower(title: str) -> str:
    """"Call the plumber" inside a sentence; "NBN" and "Jo's party" as they are."""
    first = title.split()[0] if title.split() else ""
    return title[0].lower() + title[1:] if first[:1].isupper() and first[1:].islower() and first.lower() in _VERBS else title


_VERBS = frozenset("add book buy call cancel change check chase clean collect email file finish fix get give go hang help install make mow order organise pack paint pay "
                   "phone pick plan post prepare print put read register renew replace reply return review ring schedule sell send set sign sort start submit take "
                   "text tidy update vacuum wash water work write".split())


def _tasks(rows: list[dict[str, Any]]) -> list[str]:
    return [_lower(str(t["title"])) + (f" at {_clock(datetime.strptime(t['time'][:5], '%H:%M'))}" if re.match(r"\d\d:\d\d", str(t.get("time") or "")) else "") for t in rows]


def spoken(siris: "SirisAI", found: dict[str, Any], asked: str = "") -> str:
    """The day in a few sentences, what matters first."""
    now = _now(siris)
    day = date.fromisoformat(found["date"])
    today = day == now.date()
    parts = []
    events = [f"{e['title']} at {_clock(_at(siris, e['at'])[1])}" if e.get("at") else f"{e['title']} (all day)" for e in found.get("events") or []]   # type: ignore[arg-type]
    if events:
        parts.append(f"{'Today' if today else _day(day, now.date()).removeprefix('on ').capitalize()}: {_some(events, 6)}.")
    if todo := _tasks(found.get("tasks") or []):
        parts.append(f"To do: {_some(todo, 6)}.")
    if late := found.get("overdue"):
        parts.append(f"Overdue: {_some([_lower(t) for t in late], 3)}.")
    if remind := [f"{str(r['message']).rstrip('. ')} at {_clock(_at(siris, r['at'])[1])}" for r in found.get("reminders") or []]:   # type: ignore[arg-type]
        parts.append(f"Reminder{'s' if len(remind) > 1 else ''}: {_some(remind, 4)}.")
    if bills := found.get("bills"):
        parts.append(f"{_some(bills, 3)}.")
    if not parts:
        known = [word for k, word in (("events", "your calendar"), ("tasks", "your tasks"), ("reminders", "your reminders")) if k in found]
        if not known or found.get("couldnt_check"):
            if not found.get("couldnt_check"):
                raise _Miss
        else:
            parts.append(f"Nothing {'else ' if today and now.hour >= 9 else ''}on {'today' if today else _day(day, now.date()).removeprefix('on ')}, by {_join(known)}.")
    if w := found.get("weather"):
        if w.get("high_c") is not None:
            wet = w.get("rain_chance_percent") or 0
            parts.append(f"{round(w['high_c'])}° and {str(w.get('conditions') or 'fine').lower()}" + (f", {wet}% chance of rain." if wet >= 20 else "."))
    if missed := found.get("couldnt_check"):
        parts.append(f"I couldn't check {_join(missed)}.")
    return " ".join(parts) + _unread(siris)


def _my_day(siris: "SirisAI", m: re.Match[str]) -> Instant:
    return Instant([("day_plan", {"day": _word(m)})], lambda found: spoken(siris, found))


def _first(siris: "SirisAI", m: re.Match[str]) -> Instant:
    when = _word(m)

    def say(found: Any) -> str:
        on = _now(siris).date() + timedelta(days=when == "tomorrow")
        timed = sorted((at, str(e.get("summary") or "something without a title").strip()) for e in _rows(found) if e.get("start") for d, at in [_at(siris, str(e["start"]))] if d == on and at is not None)
        if not timed:
            return f"Nothing with a time in your calendar {when}.{_unread(siris)}"
        return f"Your first thing {when} is {timed[0][1]} at {_clock(timed[0][0])}.{_unread(siris)}"

    return Instant([("calendar_upcoming_events", {"days_ahead": 2 if when == "tomorrow" else 1})], say)


def _coming(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        today, rows = _now(siris).date(), []
        for e in _rows(found):
            if e.get("start"):
                on, at = _at(siris, str(e["start"]))
                if at is not None and at.tzinfo is not None and at <= _now(siris):   # 4.137.0: it's started, so it isn't next
                    continue
                rows.append((max(on, today), at is not None, at, str(e.get("summary") or "something without a title").strip()))
        rows.sort(key=lambda r: (r[0], r[1], str(r[2])))
        if not rows:
            return f"Nothing in your calendar for the next two weeks.{_unread(siris)}"
        return f"Coming up: {_some([f'{title} {_day(on, today)}' + (f' at {_clock(at)}' if at else '') for on, _, at, title in rows[:4]], 4)}.{_unread(siris)}"

    return Instant([("calendar_upcoming_events", {"days_ahead": 14})], say)


_COSTS = _rx(r"how much(?:'s| is| was) (?:my |the |our )?(?P<name>[\w'& +-]{2,40}?)(?: (?:bill|renewal|subscription))?(?: (?:this month|this time))?")


def _costs(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"How much is city power?" (4.137.0), when there's a bill by that name; anything else goes on."""
    words = set(re.findall(r"[a-z0-9]+", m.group("name").lower()))

    def say(found: Any) -> str:
        today = _now(siris).date()
        for b in sorted(_rows(found), key=lambda b: str(b.get("due_date") or "9")):
            if words and b.get("amount") and words <= set(re.findall(r"[a-z0-9]+", f"{b.get('service')} {b.get('label')}".lower())):
                due = str(b.get("due_date") or "")[:10]
                return f"{b.get('service')} is {b.get('currency') or '$'}{b['amount']:,.2f}{f', due {_day(date.fromisoformat(due), today)}' if due else ''}."
        raise _Miss

    return Instant([("bills_upcoming", {})], say)


def _bill(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        today = _now(siris).date().isoformat()
        coming = sorted((b for b in _rows(found) if str(b.get("due_date") or "") >= today), key=lambda b: b["due_date"])
        return f"{coming[0].get('label') or coming[0]['service']}." if coming else "No bills coming up that I know of."

    return Instant([("bills_upcoming", {})], say)


def _reminded(siris: "SirisAI", m: re.Match[str]) -> Instant:
    when = _word(m)

    def say(found: Any) -> str:
        rows = [f"{str(r['message']).rstrip('. ')} at {_clock(_at(siris, r['at'])[1])}" for r in _rows(found)]   # type: ignore[arg-type]
        return f"{when.capitalize()}: {_some(rows, 8)}." if rows else f"No reminders went off {when}."

    return Instant([("reminders_sent", {"day": when})], say)


def _asked(siris: "SirisAI", m: re.Match[str]) -> Instant:
    when = _word(m)

    def say(found: Any) -> str:
        texts = [r["text"].strip().rstrip("?.! ") for r in found["asked"]]
        if when == "today":
            texts = texts[:-1]   # this very question
        texts = list(dict.fromkeys(t for t in texts if len(t) > 2))
        if not texts:
            return f"Nothing {'before this ' if when == 'today' else ''}{when}."
        some = texts[-6:]
        lead = f"{when.capitalize()} you asked" + (f" {_count(len(texts), 'thing')}, lastly" if len(texts) > len(some) else "")
        return f"{lead}: {'; '.join(some)}."

    return Instant([("asked_lately", {"day": when})], say)


def _dinner(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """SirisAI's own meal plan, then SirisOS's dinners."""
    if not re.search(r"\b(?:dinner|tea|having|eating)\b", m.group(0), re.I):   # "what's planned tomorrow" is the calendar
        return None
    ahead = 1 if (m.group("when") or "").lower().startswith("tomorrow") else 0

    def say(mine: Any, theirs: Any) -> str:
        now = _now(siris)
        on, when = now.date() + timedelta(days=ahead), "tomorrow" if ahead else "tonight"
        if isinstance(mine, dict) and mine.get("saved") and (now.date() - date.fromisoformat(mine["saved"])).days <= 7:
            for p in mine.get("plan") or []:
                if str(p.get("day") or "").lower().startswith(f"{on:%a}".lower()) and p.get("meal"):
                    return f"{p['meal'][0].upper()}{p['meal'][1:]}, by your meal plan."
        if isinstance(theirs, dict):
            for p in [*(theirs.get("recent") or []), *(theirs.get("coming") or [])]:
                if p.get("date") == on.isoformat() and p.get("title"):
                    return f"{p['title']}, by your meal plan."
        if mine is None and theirs is None:
            raise _Miss
        return f"Nothing's planned for dinner {when}. Ask \"what can I cook?\" for an idea."

    return Instant([("meal_plan", {}), ("sirisos_facts", {"topic": "meals"})], say, optional=True)


_WORKOUT = _rx(r"when (?:did i last (?:work ?out|train|exercise|lift|hit the gym|do weights)|was (?:my last (?:(?:gym )?workout|work out|gym session|training session)|the last time i (?:worked out|trained|exercised|lifted)))|what(?:'s| was| is) my (?:last|latest|most recent) (?:(?:gym )?workout|gym session)|how long (?:is it |has it been )?since (?:my last (?:(?:gym )?workout|gym session)|i(?: last)? (?:worked out|trained))")


def _workout(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        rows = [s for s in found.get("sessions") or [] if s.get("date")]
        if not rows:
            return "No gym workouts in the last 30 days that I can see."
        s = max(rows, key=lambda s: str(s["date"]))
        when = _day(date.fromisoformat(str(s["date"])[:10]), _now(siris).date())
        names = [str(e["name"]).lower() for e in s.get("exercises") or []]
        return f"{when[0].upper()}{when[1:]}: {s.get('title') or 'a workout'}{f', {s["minutes"]} minutes' if s.get('minutes') else ''}{f', with {_some(names, 4)}' if names else ''}."

    return Instant([("gym_sessions", {"limit": 1})], say)


LAST = [("bill by name", _COSTS, _costs)]   # after everything else that can be "how much is ..."
SHAPES = [("workout", _WORKOUT, _workout), ("first thing", _START, _first), ("next bill", _NEXT_BILL, _bill), ("coming up", _COMING, _coming), ("reminded", _REMINDED, _reminded), ("asked", _ASKED, _asked),
          ("dinner", _DINNER, _dinner), ("my day", _MINE, _my_day)]

__all__ = ["SHAPES", "spoken"]
