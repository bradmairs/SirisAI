"""Changing a reminder, an alarm or a timer without the model (4.90.0).

"Make that 8 instead", "move the bins reminder to Wednesday", "push it back an hour", "add 5 minutes to the pasta
timer", "cancel that". "It" is only ever the reminder the conversation has just dealt with; anything else has to be named.
A bare hour is the one nearest to when it was ("7 pm" made 8 is 8 pm); if both are as near it asks. For one that repeats
it asks whether you mean this time or every time. The answer says the day and time it settled on.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock
from app.cortex import dated, later, spoken
from app.cortex.clarify import Option, Question
from app.reminders import apple, repeat

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan

_OURS = ("set_reminder", "change_reminder", "snooze_reminder")
_THEIRS = (*_OURS, "task_add", "task_move")   # "no, make it 3", after "add a task to call the bank at 2"
_SPAN = r"(?:(?:\d{1,3}|half an|an?|another|\d{1,3} more) ?-?(?:sec(?:ond)?|min(?:ute)?|hour|hr|day|week)s?(?: and a half)?(?: and (?:a half|\d{1,2} min(?:ute)?s?))?)"
_IT = r"(?:it|that|this|that one|the time)"
_NAMED = r"(?:the |my |that )(?:(?P<what>[\w' -]+?) )?(?P<kind>reminder|alarm|timer)(?: (?:to|about|for) (?P<what2>[\w' -]+?))?"
_SAID_NO = r"(?:(?:no|sorry|wait|oops)[, ]+)*"
_MOVE = rf"^{_SAID_NO}(?:make|change|move|set|shift|switch|reschedule|bring|push|put)"
_PLAIN = _NAMED.split("(?: (?:to|about|for)")[0]
_TO = re.compile(rf"{_MOVE} (?:{_IT}|{_PLAIN})(?: back| forward)?(?: to| for| until| till)? (?P<to>(?:at |on )?[\w:.' ]+?)(?: instead)?$", re.I)
_TO_ABOUT = re.compile(rf"{_MOVE} (?:the |my )(?P<kind>reminder) (?:to|about|for) (?P<what2>[\w' -]+) (?:to|until|till) (?P<to>[\w:.' ]+?)(?: instead)?$", re.I)
_BARE = re.compile(r"^(?:(?:no|sorry|wait|oops|i meant?|i said)[, ]+)+(?:make it |at |on )?(?P<to>[\w:.' ]+?)(?: instead)?$|^(?P<to2>[\w:.' ]+?) instead$", re.I)
_BY = re.compile(rf"^{_SAID_NO}(?:(?:make|move|push|put|bring|shift|delay) (?:{_IT}|{_NAMED}) )?(?:(?P<way>back|later|earlier|forward) )?(?:by |to )?(?P<span>{_SPAN})(?: (?P<way2>later|earlier))?$", re.I)
_ADD = re.compile(rf"^(?:add|give (?:it|me)) (?P<span>{_SPAN})(?: more)?(?: (?:to|on) (?:{_IT}|{_NAMED}))?$", re.I)
_DROP = re.compile(r"^(?:cancel|delete|forget|scrap|remove) (?:it|that|that one|this|that reminder|that timer|that alarm)$", re.I)
_NUMBER_WORD = re.compile(rf"^(at |for )?({'|'.join((*spoken._TEENS, *spoken._ONES))})\b", re.I)  # noqa: SLF001


_HOW_LONG = re.compile(r"\bhow (?:long|much (?:time|longer))\b|\btime left\b", re.I)


def last_result(siris: "SirisAI", conversation_id: str | None, names: tuple[str, ...], now: datetime) -> dict[str, Any] | None:
    """What the last thing done here gave back, when it was one of `names`: in this turn, the one before or the one before that."""
    if not conversation_id:
        return None
    turns, messages = 0, siris.conversation.get_messages(conversation_id)[-20:]
    for n, m in reversed(list(enumerate(messages))):
        at = datetime.fromisoformat(m["created_at"])
        if now - (at if at.tzinfo else at.replace(tzinfo=UTC)) > spoken.STILL_IT:
            return None
        if m["role"] == "user":
            turns += 1
            if turns > 2:
                return None
        if m["role"] != "tool":
            continue
        if m.get("tool_name") not in names:
            asked = next((str(x.get("content") or "") for x in reversed(messages[:n]) if x["role"] == "user"), "")
            if m.get("tool_name") == "list_reminders" and _HOW_LONG.search(asked):
                continue   # 4.119.0: "how long's left?", and then "add 5 minutes"
            return None   # something else was done since
        try:
            result = json.loads(m.get("content") or "")
        except ValueError:
            return None
        return result if isinstance(result, dict) else None
    return None


def _just_dealt_with(siris: "SirisAI", conversation_id: str | None, pending: list[dict[str, Any]], now: datetime) -> dict[str, Any] | None:
    result = last_result(siris, conversation_id, _OURS, now)
    if result and apple.is_one(result.get("id")):
        return _there(siris, result, now)
    return next((r for r in pending if result and r["id"] == result.get("id")), None)


def _there(siris: "SirisAI", result: dict[str, Any], now: datetime) -> dict[str, Any] | None:
    """The one in Apple Reminders that a tool's result is about, while it's still to come."""
    from app.cortex import jot

    r = apple.row(siris, {**result, "title": result.get("title") or result.get("message")}) if apple.on(siris) else None
    if r is not None and result.get("repeats"):
        r["repeats"] = result["repeats"]
    return r if r is not None and jot._due(r) > now else None  # noqa: SLF001


def cancelled(siris: "SirisAI", r: dict[str, Any]) -> "QuickPlan | Question":
    """One in Apple Reminders."""
    from app.cortex import tasks

    return tasks._deleting(siris, {**r, "title": r["message"]})  # noqa: SLF001


def _which(siris: "SirisAI", m: re.Match[str], pending: list[dict[str, Any]], it: dict[str, Any] | None) -> list[dict[str, Any]]:
    from app.cortex import jot

    said = m.groupdict()
    kind = (said.get("kind") or "").lower()
    if not kind:
        return [it] if it else []
    what = said.get("what") or said.get("what2") or ""
    if kind == "timer" and set(what.lower().split()) & {"rest", "sleep"}:   # the gym's own, and a TV's
        return []
    if kind == "alarm":
        if set(what.lower().split()) - {"wake", "up", "wake-up", "morning"}:
            return []
        return [r for r in pending if r["message"] in dated.ALARMS]
    rows = jot._named([r for r in pending if jot._is_timer(r) == (kind == "timer")], what)  # noqa: SLF001
    return [it] if it in rows else _next_one(rows)


def _next_one(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """4.90.2: a repeating reminder moved "just this time" is two with one name, the moved one and the rest. "The
    bins reminder" is then the one coming up. Two that don't repeat are still a question."""
    from app.cortex import jot

    if len(rows) < 2 or len({r["message"] for r in rows}) > 1 or sum(1 for r in rows if not r.get("repeat")) != 1:
        return rows
    soonest = min(rows, key=jot._due)  # noqa: SLF001
    return rows if soonest.get("repeat") else [soonest]


def _span(text: str) -> tuple[int, timedelta] | None:
    """(whole days, the rest): a day later is the same time tomorrow, even when the clocks change."""
    from app.cortex import jot

    text = re.sub(r"^another ", "1 ", re.sub(r" more\b", "", text.lower()))
    if m := re.match(r"^(\d{1,3}|an?) (day|week)s?$", text):
        days = (int(m.group(1)) if m.group(1).isdigit() else 1) * (7 if m.group(2) == "week" else 1)
        return (days, timedelta()) if days else None
    found = jot.length(text)
    return (0, found) if found else None


def _when(text: str, old: datetime, now: datetime, zone: Any) -> list[datetime]:
    """What `text` makes of it: one moment, two when it could be either, or none. `old` and the answers are UTC."""
    text = _NUMBER_WORD.sub(lambda m: f"{m.group(1) or ''}{spoken.number(m.group(2))}", " ".join(text.split()))
    said = dated.take(text)
    if said is not None and said.rest:
        said = dated.take(f"at {text}") if text[:1].isdigit() else None
    if said is None or said.rest or not said.got or set(said.got) - {"day", "time", "part"}:
        return []
    was, got = old.astimezone(zone), said.got
    days = dated._dates(got.get("day"), now.astimezone(zone))  # noqa: SLF001
    if days is None:
        return []
    part = got.get("part") or ("tonight" if got.get("day") == "tonight" and was.hour < 17 else None)
    if "time" not in got and part is None:
        out = [at for d in days if (at := dated._moment(d, was.hour, was.minute, zone)) > now]  # noqa: SLF001
        return out if "next" in got["day"].split() else out[:1]
    hours = dated._hours(got, False)  # noqa: SLF001
    if hours is None or len(days) > 1 and "next" in got.get("day", "").split():
        return []
    clear = part is not None or "tonight" == got.get("day") or not re.fullmatch(r"(?:(?:at|for) )?(?:[1-9]|1[0-2])(?:[:.]\d\d)?(?: ?o'?clock)?", got.get("time", ""))
    if clear:
        out = [at for d in (days or [was.date(), now.astimezone(zone).date(), now.astimezone(zone).date() + timedelta(days=1)])
               for h in hours[0] if (at := dated._moment(d, h, hours[1], zone)) > now]  # noqa: SLF001
        return out[:1]
    hour = hours[0][0] % 12
    near = days[0] if days else was.date()
    anchor = dated._moment(near, was.hour, was.minute, zone)  # noqa: SLF001
    could = {dated._moment(d, h, hours[1], zone) for d in ([near] if days else [near, near + timedelta(days=1)]) for h in (hour, hour + 12)}  # noqa: SLF001
    small = was.hour < 5 or was.hour >= 21
    fits = sorted((at for at in could if at > now and (small or at.astimezone(zone).hour >= 5)), key=lambda at: abs(at - anchor))
    if len(fits) > 1 and abs(fits[1] - anchor) - abs(fits[0] - anchor) <= timedelta(hours=2):
        return sorted(fits[:2])
    return fits[:1]


def _step(siris: "SirisAI", r: dict[str, Any], at: datetime, now: datetime, once: bool = False) -> "QuickPlan | None":
    from app.cortex import jot
    from app.cortex.quick import QuickPlan

    zone = clock.get_zone(siris.settings.timezone)
    arguments: dict[str, Any] = {"reminder_id": r["id"], "at": at.astimezone(zone).isoformat(timespec="seconds")}
    name = re.sub(r"\s+finished$", "", str(r["message"]))
    when = dated._said_at(at, now, zone)  # noqa: SLF001
    if jot._is_timer(r):  # noqa: SLF001
        return QuickPlan("change_reminder", arguments, f"Okay, {jot.spoken(at - now)} left{'' if name == 'Timer' else f' on the {name.lower()}'}, until {when.removeprefix('at ')}.")
    if not r.get("repeat"):
        return QuickPlan("change_reminder", arguments, f"Okay, moved to {when.removeprefix('at ').removeprefix('on ')}: {name}.")
    if once or str(r["repeat"]).startswith("mins"):
        return QuickPlan("change_reminder", {**arguments, "only_this_time": True}, f"Okay, just this time, {when}: {name}. It's {r['repeats']} after that.")
    try:
        rule = repeat.moved(str(r["repeat"]), at.astimezone(zone))
    except ValueError:
        return None
    return QuickPlan("change_reminder", arguments, f"Okay, it's now {repeat.words(rule)} {later.said_when(at, at, zone)}, next {'today' if when.startswith('at ') else when.rsplit(' at ', 1)[0]}: {name}.")


def _to(siris: "SirisAI", rows: list[dict[str, Any]], work: Any, now: datetime) -> "QuickPlan | Question | None":
    """`work`: the moments a reminder would move to."""
    from app.cortex import jot

    zone = clock.get_zone(siris.settings.timezone)
    if not 1 <= len(rows) <= 5:
        return None
    if len(rows) > 1:   # which one?
        options = []
        for r in rows:
            at = work(r)
            step = _step(siris, r, at[0], now) if len(at) == 1 and not r.get("repeat") else None
            if step is None:
                return None
            options.append(Option(f"{re.sub(r' finished$', '', str(r['message']))} {dated._said_at(jot._due(r), now, zone)}", step.tool, step.arguments, step.reply))  # noqa: SLF001
        return Question(options)
    r, at = rows[0], work(rows[0])
    if len(at) == 2 and not r.get("repeat"):
        steps = [_step(siris, r, a, now) for a in at]
        there = [a.astimezone(zone) for a in at]
        same = there[0].date() == there[1].date()
        names = [f"{t:%-I:%M %p}" if same else f"{t:%A} {t.day} {t:%B} {t:%-I:%M %p}" for t in there]
        names = [n.replace(":00", "").replace("AM", "am").replace("PM", "pm") for n in names]
        return Question([Option(f"{n} {n.replace(' ', '')} {'morning' if t.hour < 12 else 'evening night'} {t:%p} {t.day}", s.tool, s.arguments, s.reply) for n, t, s in zip(names, there, steps, strict=True) if s],
                        text=f"Do you mean {names[0]} or {names[1]}?")
    if len(at) != 1:
        return None
    if not r.get("repeat"):
        return _step(siris, r, at[0], now)
    once, always = _step(siris, r, at[0], now, once=True), _step(siris, r, at[0], now)
    if once is None or always is None or at[0] <= now:
        return once
    return Question([Option("just this time once one next", once.tool, once.arguments, once.reply), Option("every time always all from now on", always.tool, always.arguments, always.reply)],
                    text=f"Just this time, or every time? It's {r['repeats']}.")


def _which_of_them(siris: "SirisAI", conversation_id: str | None, now: datetime) -> "Question | None":
    """"Delete it", after several reminders were read out (NEXT_VERSION): which one?"""
    from app.cortex import jot, that

    every = that.all_told(siris, conversation_id, now)
    if not every or every[0].kind != "reminder" or not every[0].fresh or not 2 <= len(every[0].items) <= 6:
        return None
    zone, ids = clock.get_zone(siris.settings.timezone), {i.get("id") for i in every[0].items}
    options, names = [], []
    for r in [*siris.reminders.list_pending(), *(apple.rows(siris, now) if any(apple.is_one(i) for i in ids) else [])]:
        if r["id"] not in ids or jot._due(r) <= now:  # noqa: SLF001
            continue
        step = cancelled(siris, r) if apple.is_one(r["id"]) else None
        name, when = re.sub(r"\s+finished$", "", str(r["message"])), dated._said_at(jot._due(r), now, zone)  # noqa: SLF001
        if isinstance(step, Question):
            return None
        options.append(Option(f"{name} {when}", step.tool, step.arguments, step.reply) if step else
                       Option(f"{name} {when}", "cancel_reminder", {"reminder_id": r["id"]}, f"Okay, cancelled: {name}."))
        names.append(f"{name} {when}")
    if len(options) != len(ids):
        return None
    return Question(options, text=f"Which one: {', '.join(names[:-1])} or {names[-1]}?")


def _timer_of(siris: "SirisAI", r: dict[str, Any], n: int, now: datetime) -> "QuickPlan | None":
    """The timer `n` long instead, in whichever unit it was set, from when it was set."""
    began = datetime.fromisoformat(str(r["created_at"]))
    began = began if began.tzinfo else began.replace(tzinfo=UTC)
    from app.cortex import jot

    was = jot._due(r) - began  # noqa: SLF001
    unit = timedelta(seconds=1) if was < timedelta(seconds=58) else timedelta(hours=1) if was >= timedelta(hours=1) and n <= 12 else timedelta(minutes=1)
    return _step(siris, r, began + n * unit, now) if n and began + n * unit > now else None


def plan(siris: "SirisAI", text: str, conversation_id: str | None = None, now: datetime | None = None) -> "QuickPlan | Question | None":
    """`text` as app/cortex/spoken.py's `tidy` leaves it."""
    from app.cortex import jot
    from app.cortex.quick import QuickPlan

    if siris.tools.get("change_reminder") is None:
        return None
    from app.cortex import that

    chosen = None   # 4.101.0: "cancel the second one", straight after your reminders were read out
    # 4.105.2: "cancel that reminder" names it already: with "it" in place of "that", nothing understood it.
    if (r := re.search(that.WHICH, text, re.I)) is not None and not re.search(r"\bthat (?:reminder|timer|alarm)$", text, re.I):
        chosen = that.one(siris, conversation_id, r.group(0), "reminder", now=now)
        if chosen and apple.is_one(chosen["id"]):   # as it is on the list now: it may have been moved or deleted since
            chosen = next((a for a in apple.rows(siris, now) if a["id"] == chosen["id"]), None)  # noqa: B023
        text = f"{text[:r.start()]}it{text[r.end():]}" if chosen else text
    shapes = [(kind, m) for kind, shape in (("drop", _DROP), ("add", _ADD), ("by", _BY), ("to", _TO), ("to", _TO_ABOUT), ("to", _BARE)) if (m := shape.match(text))]
    if not shapes:
        return None
    now = now or datetime.now(UTC)
    zone = clock.get_zone(siris.settings.timezone)
    pending = [r for r in siris.reminders.list_pending() if jot._due(r) > now]  # noqa: SLF001
    it = next((r for r in pending if chosen and r["id"] == chosen["id"]), None) or (chosen if chosen and apple.is_one(chosen["id"]) else None) or _just_dealt_with(siris, conversation_id, pending, now)
    if it is None and re.match(rf"^{_SAID_NO}make\b|^(?:no|sorry|wait|oops)\b", text, re.I) and (last := last_result(siris, conversation_id, _THEIRS, now)) and apple.is_one(last.get("id")):
        it = _there(siris, last, now)
    if any((m.groupdict().get("kind") or "").lower() == "reminder" for _, m in shapes):   # named: it may be in either place
        pending = [*pending, *(r for r in apple.rows(siris, now) if it is None or r["id"] != it["id"]), *([it] if it and apple.is_one(it["id"]) else [])]

    def shifted(days: int, span: timedelta) -> Any:
        def work(r: dict[str, Any]) -> list[datetime]:
            there = jot._due(r).astimezone(zone)  # noqa: SLF001
            at = (there + timedelta(days=days)).astimezone(UTC) + span
            return [at] if at > now else []
        return work

    for kind, m in shapes:
        said = m.groupdict()
        if kind == "drop":
            if it is None:
                return _which_of_them(siris, conversation_id, now)
            if apple.is_one(it["id"]):
                return cancelled(siris, it)
            name = re.sub(r"\s+finished$", "", str(it["message"]))
            return QuickPlan("cancel_reminder", {"reminder_id": it["id"]}, f"Okay, cancelled: {name}.")
        rows = _which(siris, m, pending, it)
        if kind in ("add", "by"):
            span = _span(said["span"])
            if kind == "add" and not said.get("kind") and it is None:   # "add 5 minutes", with one timer running
                rows = [r for r in pending if jot._is_timer(r)]  # noqa: SLF001
                rows = rows if len(rows) == 1 else []
            if span is None or not rows:
                continue
            ways = {w.lower() for w in (said.get("way"), said.get("way2")) if w} | ({"back"} if re.match(r"^delay\b", text, re.I) else set())
            if kind == "by" and not ways:
                if len(rows) == 1 and not span[0] and re.match(r"^(?:make|change|set)\b", re.sub(rf"^{_SAID_NO}", "", text, flags=re.I), re.I) and not rows[0].get("repeat"):
                    # "make it 15 minutes": from when it was set
                    began = datetime.fromisoformat(str(rows[0]["created_at"]))
                    at = (began if began.tzinfo else began.replace(tzinfo=UTC)) + span[1]
                    return _step(siris, rows[0], at, now) if at > now else None
                continue
            if "forward" in ways and not re.match(r"^bring\b", text, re.I) or len(ways) > 1 and "back" not in ways:
                continue   # forward: sooner or later?
            sign = -1 if ways & {"earlier", "forward"} else 1
            return _to(siris, rows, shifted(sign * span[0], sign * span[1]), now)
        if (n := re.fullmatch(r"\d{1,3}", said.get("to") or said.get("to2") or "")) and len(rows) == 1 and jot._is_timer(rows[0]):  # noqa: SLF001
            return _timer_of(siris, rows[0], int(n.group(0)), now)   # "no, 15" is minutes, not three o'clock
        found = _to(siris, rows, lambda r: _when(said.get("to") or said.get("to2") or "", jot._due(r), now, zone), now) if rows else None  # noqa: B023, SLF001
        if found is not None:
            return found
    return None


__all__ = ["last_result", "plan"]
