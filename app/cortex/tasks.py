"""Adding, ticking off, moving and deleting your tasks (4.115.0, deleting since 4.117.0).

"Add a task to call the bank on Friday", "tick off call the bank", "I've booked the car in", "move the report to Monday",
"push everything overdue to tomorrow", "delete the bank task". The list is SirisOS's, which is Apple Reminders. These are all
SirisAI may do to it: it can't change a task's words, and SirisOS refuses it anything else. It deletes one at a time, and
only when you ask: `run_tool` (app/core/siris.py) holds a delete for an OK when the model or a routine thought of it.

A task is only ever ticked or moved when what was said fits exactly one on the list; two that fit are asked about, and
none is left to the model. Several at once are read back first and wait for a yes.
"""

from __future__ import annotations

import re
from dataclasses import replace as _replace
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.cortex import dated, that
from app.cortex.clarify import Option, Question
from app.cortex.mine import _asks
from app.cortex.instant import Instant, _clock, _count, _day, _join, _Miss, _now, _person, _rx, _some

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.later import Several
    from app.cortex.quick import QuickPlan

GROUPS = ("overdue", "today", "week", "later", "someday")
REPEATS = {"daily": "every day", "weekdays": "on weekdays", "weekly": "every week", "fortnightly": "every fortnight", "monthly": "every month"}
MOST = 25
NEEDS = "SirisOS needs its next update before I can do that."
_SMALL = {"the", "a", "an", "my", "to", "our", "that", "task", "and", "of", "for"}


# ---- the list ----

def rows(found: Any, *groups: str) -> list[dict[str, Any]]:
    if not isinstance(found, dict):
        return []
    return [{**r, "group": g} for g in groups or GROUPS for r in found.get(g) or [] if isinstance(r, dict) and r.get("title")]


def _look(siris: "SirisAI", q: str | None = None) -> dict[str, Any]:
    tool = siris.tools.get("sirisos_facts")
    if tool is None:
        raise ValueError("SirisOS isn't set up here, so I can't reach your tasks.")
    found = tool.run(topic="tasks", **({"q": q} if q else {}))
    if not isinstance(found, dict) or not isinstance(found.get("today"), list):
        raise ValueError("SirisOS didn't give me your task list.")
    return found


def words(text: str) -> set[str]:
    return set(re.findall(r"[\w']+", str(text).lower().replace("\u2019", "'"))) - _SMALL


def matching(open_: list[dict[str, Any]], said: str) -> list[dict[str, Any]]:
    """The ones `said` fits: the whole title if there is one, else every word of it in the title."""
    wanted = words(said)
    if not wanted:
        return []
    return [r for r in open_ if words(r["title"]) == wanted] or [r for r in open_ if wanted <= words(r["title"])]


def named(siris: "SirisAI", said: str) -> list[dict[str, Any]]:
    """Asked for by its longest word, so SirisOS looks past this week and at work tasks on a weekend too."""
    longest = max(words(said), key=len, default="")
    return matching(rows(_look(siris, longest)), said) if longest else []


def _the_one(siris: "SirisAI", said: str, id_: str) -> dict[str, Any]:
    found = named(siris, said)
    if id_:
        same = [r for r in found if words(r["title"]) == words(said)]   # deleted and put back since, it has a new id
        found = [r for r in found if r.get("id") == id_] or [r for r in rows(_look(siris)) if r.get("id") == id_] or (same if len(same) == 1 else [])
    if not found:
        raise ValueError(f"There's no open task like \"{said}\" on the list. It may be done already, or worded another way.")
    if len(found) > 1:
        raise ValueError(f"More than one task fits \"{said}\": {'; '.join(str(r['title']) for r in found[:6])}. Ask which one.")
    if not found[0].get("id"):
        raise ValueError(NEEDS)
    return found[0]


def _client(siris: "SirisAI") -> Any:
    client = getattr(siris, "_sirisos_client", None)
    if client is None:
        raise ValueError("SirisOS isn't set up here, so I can't change your tasks.")
    return client


def _real(due: str) -> date:
    try:
        return date.fromisoformat(due.strip())
    except ValueError:
        raise ValueError(f"\"{due}\" isn't a day. Use YYYY-MM-DD.") from None


def _real_time(at: str) -> str:
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", at := at.strip()[:5].rjust(5, "0")):
        raise ValueError(f"\"{at}\" isn't a time. Use HH:MM.")
    return at


def when_said(siris: "SirisAI", due: str | None, at: str | None) -> str:
    """" for Friday at 2 pm", with the date when it's a week or more away."""
    if not due:
        return " with no date"
    on = date.fromisoformat(due)
    clock = f" at {_clock(datetime.combine(on, datetime.strptime(at, '%H:%M').time()))}" if at else ""
    return f" for {_day(on, _now(siris).date()).removeprefix('on ')}{clock}"


# ---- the three things it may do ----

def add(siris: "SirisAI", title: str, due: str = "", at: str = "", repeat: str = "", back: bool = False) -> dict[str, Any]:
    title = " ".join(title.split()).strip(" .")
    if not title:
        raise ValueError("What's the task?")
    on = _now(siris).date() if not due.strip() else None if due.strip().lower() == "none" else _real(due)
    if on is not None and on < _now(siris).date() and not back:
        raise ValueError(f"{on.isoformat()} has gone. Use a day from today on.")
    at = _real_time(at) if at.strip() else ""
    body: dict[str, Any] = {"title": title[:1].upper() + title[1:300], "due": on.isoformat() if on else None}
    if at and on:
        body["time"] = at
    if repeat:
        if repeat not in REPEATS:
            raise ValueError(f"A task can repeat {_join(list(REPEATS), 'or')}.")
        body["repeat"] = repeat
    try:
        same = [r for r in named(siris, title) if words(r["title"]) == words(title) and r.get("due") == body["due"]]
    except Exception:  # noqa: BLE001 - adding it says what's wrong, if anything is
        same = []
    if same:
        return {"title": same[0]["title"], "already": True, "message": f"\"{same[0]['title']}\" is already on your list{when_said(siris, same[0].get('due'), same[0].get('time'))}."}
    made = _client(siris).task_add(body)
    out = {"id": f"sirisos:{made.get('id')}", "title": made.get("title") or body["title"], "due": made.get("due"), "time": made.get("time"), "added": True}
    again = f", {REPEATS[repeat]}" if repeat else ""
    return {**out, "message": f"\"{out['title']}\" is on your list{when_said(siris, out['due'], out['time'])}{again}."}


def done(siris: "SirisAI", task: str, id_: str = "") -> dict[str, Any]:
    r = _the_one(siris, task, id_)
    did = _client(siris).task_done(r["id"])
    following = did.get("next_due") if isinstance(did, dict) else None
    return {"id": r["id"], "title": r["title"], "done": True, "next_due": following,
            "message": f"Ticked off \"{r['title']}\"." + (f" It repeats, so it's back{when_said(siris, following, r.get('time'))}." if following else "")}


def delete(siris: "SirisAI", task: str, id_: str = "") -> dict[str, Any]:
    r = _the_one(siris, task, id_)
    _client(siris).task_delete(r["id"])
    repeats = str(r.get("repeat") or "none") != "none"
    back = "Say \"undo that\" to put it back." if r.get("plain") else "Undo on SirisOS's Changes page brings it back."
    return {"id": r["id"], "title": r["title"], "deleted": True, "was": {k: r.get(k) for k in ("due", "time", "repeat")}, "plain": bool(r.get("plain")),
            "message": f"Deleted \"{r['title']}\"{', and it won' + chr(39) + 't come round again' if repeats else ''}. {back}"}


def move(siris: "SirisAI", task: str, due: str, at: str = "", id_: str = "", back: bool = False) -> dict[str, Any]:
    r = _the_one(siris, task, id_)
    on, at = _real(due), _real_time(at) if at.strip() else ""
    if on < _now(siris).date() and on.isoformat() != r.get("due") and not back:
        raise ValueError(f"{on.isoformat()} has gone. Use a day from today on.")
    _client(siris).task_move(r["id"], on.isoformat(), at or None)
    out = {"id": r["id"], "title": r["title"], "due": on.isoformat(), "time": at or r.get("time"), "moved": True, "was": {"due": r.get("due"), "time": r.get("time")}}
    return {**out, "message": f"\"{r['title']}\" is now{when_said(siris, out['due'], out['time'])}."}


# ---- when ----

_SPAN = re.compile(r"^(?:in |by )?(?P<n>\d{1,2}|a|an|one|two|three|four|five|six)(?: more)? (?P<unit>day|week|fortnight|month)s?(?: time|'s time| later)?$", re.I)
_N = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
_NO_DATE = re.compile(r"(?:^|[, ]+)(?:with (?:no|out a) (?:due )?date|for some ?day|some ?day|no date)$", re.I)
_LOOSE = re.compile(r"(?:^|[, ]+)(?:(?:on|for|by|over|at|until|till) )?(?P<which>(?:early )?next week|(?:the |this |on the )?weekend|the end of the week|the end of the month|end of (?:the )?(?:week|month)|in (?:\d{1,2}|a|one|two|three|four) (?:day|week|month)s?(?:'? time)?)$", re.I)
_HANGING = re.compile(r"\b(?:about|for|before|until|till|by|from|of|the|after|since|at|to|and|or|every|last|next|this|than|with)$", re.I)   # not "in" or "off": "book the car in"
_EVERY = [(re.compile(p, re.I), r) for p, r in ((r"(?:every|each) (?:week)?days?$", None), (r"daily$", "daily"), (r"weekly$|(?:every|each) week$", "weekly"),
                                               (r"fortnightly$|every (?:fortnight|(?:two|2|second|other) weeks?)$", "fortnightly"), (r"monthly$|(?:every|each) month$", "monthly"))]


def _months(on: date, n: int) -> date:
    year, month = divmod(on.year * 12 + on.month - 1 + n, 12)
    for day in range(on.day, 27, -1):
        try:
            return date(year, month + 1, day)
        except ValueError:
            continue
    return date(year, month + 1, min(on.day, 28))


def _on(said: str, start: date) -> date | None:
    if (m := _SPAN.match(said)) is None:
        return None
    n = _N.get(m.group("n").lower()) or int(m.group("n"))
    unit = m.group("unit").lower()
    return _months(start, n) if unit == "month" else start + timedelta(days=n * {"day": 1, "week": 7, "fortnight": 14}[unit])


def _loose(said: str, today: date) -> date | None:
    said = said.lower()
    if "next week" in said:
        return today + timedelta(days=7 - today.weekday())
    if "weekend" in said:
        return today + timedelta(days=(5 - today.weekday()) if today.weekday() < 5 else 0)
    if "month" in said and not said.startswith("in "):
        return _months(today.replace(day=1), 1) - timedelta(days=1)
    if said.startswith("in "):
        return _on(said, today)
    return today + timedelta(days=max(0, 4 - today.weekday()))   # the end of the week


class _When:
    def __init__(self, rest: str, due: list[date | None], at: list[str], repeat: str = "", same_day: bool = False) -> None:
        self.rest, self.due, self.at, self.repeat, self.same_day = rest, due, at, repeat, same_day   # same_day: only a time was said


def when(siris: "SirisAI", text: str) -> _When | None:
    """The day, time and repeat off the ends of `text`, and what's left. None when it can't be sure of them."""
    now = _now(siris)
    today, text, repeat = now.date(), " ".join(text.split()), ""
    if m := _NO_DATE.search(text):
        return _When(text[:m.start()].strip(" ,"), [None], [])
    text = re.sub(rf"\b(?:by|before|due(?: on| by)?) (?=(?:(?:the|next|this) )?(?:{dated.repeat.DAY}|tomorrow|today|tonight|\d))", "on ", text, flags=re.I)
    text = re.sub(rf"\bfor (?=(?:(?:next|this) )?{dated.repeat.DAY}\b)", "on ", text, flags=re.I)
    text = re.sub(r"\b(?:on|for) (?=(?:tomorrow|today|tonight)\b)", "", text, flags=re.I)
    if m := _LOOSE.search(text):
        on = _loose(m.group("which"), today)
        return _When(text[:m.start()].strip(" ,"), [on], []) if on else None
    said = dated.take(text)
    if said is None:
        return None
    if every := said.got.get("every"):
        weekday = next((w for w in re.findall(r"\w+", every) if dated.repeat.weekday(w) is not None), None)
        many = len([w for w in re.findall(r"\w+", every) if dated.repeat.weekday(w) is not None])
        if many > 1 or said.got.get("day"):
            return None
        if weekday:
            repeat = "weekly" if re.fullmatch(rf"(?:every|each|weekly(?: on)?) {weekday}", every) else "fortnightly" if re.fullmatch(rf"(?:every (?:second|other)|fortnightly(?: on)?) {weekday}", every) else ""
            said.got["day"] = weekday
        else:
            repeat = "weekdays" if re.fullmatch(r"(?:every|each) weekdays?", every) else "daily" if re.fullmatch(r"(?:every|each) days?", every) else next((r for p, r in _EVERY if r and p.fullmatch(every)), "")
        if not repeat:
            return None
    elif "everypart" in said.got:
        repeat = "daily"
        said.got["part"] = said.got["everypart"].split()[-1]
    days = dated._dates(said.got.get("day"), now)  # noqa: SLF001
    if days is None:
        return None
    if len(days) > 1 and "next" not in said.got["day"].split():
        days = days[:1]
    if not days and repeat == "weekdays" and today.weekday() > 4:
        days = [today + timedelta(days=7 - today.weekday())]
    at: list[str] = []
    if "time" in said.got or "part" in said.got or said.got.get("day") == "tonight":
        hours = dated._hours(said.got, False)  # noqa: SLF001
        if hours is None:
            return None
        at = [f"{h:02d}:{hours[1]:02d}" for h in hours[0]]
        if not days or days == [today]:   # "at 3" said at 4 is tomorrow's; "today at 3" has gone
            ahead = [a for a in at if a > f"{now:%H:%M}"]
            if not ahead and days:
                return None
            days, at = (days or [today], ahead) if ahead else ([today + timedelta(days=1)], at)
    if _HANGING.search(said.rest) or dated._LEFT_OVER.search(said.rest):  # noqa: SLF001
        return None
    return _When(said.rest, list(days), at, repeat, same_day=bool(at) and "day" not in said.got)


def _plans(siris: "SirisAI", w: _When, build: Any) -> "QuickPlan | Question | None":
    """One plan, or "this Friday or the one after?"."""
    today = _now(siris).date()
    every = [(d, a) for d in w.due or [today] for a in w.at or [""]]
    if len(every) == 1:
        return build(*every[0])
    if len(every) != 2:
        return None
    names = [f"{d:%A} {d.day} {d:%B}" if len(w.due) > 1 and d else _clock(datetime.combine(today, datetime.strptime(a, "%H:%M").time())) for d, a in every]
    half = ["" if len(w.due) > 1 else "morning" if n.endswith("am") else "evening night" for n in names]
    return Question([Option(f"{n} {n.replace(' ', '')} {h}".strip(), p.tool, p.arguments, p.reply) for n, h, p in zip(names, half, [build(*e) for e in every], strict=True)],
                    text=f"Do you mean {names[0]} or {names[1]}?")


# ---- what you say ----

_LIST = r"(?:(?:my|the|our) )?(?:to[- ]?do list|task list|reminders?(?: list| app)|apple reminders|tasks?|to-?dos?|reminders)"
_OURS = rf"(?:{_LIST}|(?:my|the) list)"
_KIND = r"(?:task|job|to-?do|to do(?= (?:to|for|called|:)))"
_THEN = r"(?=$| (?:for|by|on|due|tomorrow|today|next|this|in|at)\b)"
_ADD = re.compile(rf"^(?:(?:add|make|create|put|set|give me)(?: me)? (?:a |an |another )?(?:new )?{_KIND}|new {_KIND}|{_KIND}:)(?: ?:| (?:to|for|called|about|saying))? (?P<what>.+)$|"
                  rf"^(?:add|put|stick|chuck|pop) (?P<what2>.+?) (?:to|on|onto|in|into) {_LIST}(?P<when> .+)?$", re.I)
_SOME = re.compile(rf"^(?:add|make|create|put)(?: me)? (?:these |some |the following |two |three |four |five )?(?:tasks|to-?dos)(?: to|:)? (?P<what>.+)$", re.I)
_FROM = re.compile(rf"^(?:(?:make|create|add)(?: me)? (?:a |an )?{_KIND} (?:from|out of|for|about|to (?P<do>reply to|answer|read|deal with|look at)) (?P<which>{that.WHICH}){_THEN}|"
                   rf"(?:add|put) (?P<which2>{that.WHICH}) (?:to|on) {_LIST}|turn (?P<which3>{that.WHICH}) into (?:a )?{_KIND})(?P<when> .+)?$", re.I)
_TICKED = r"(?:done|off|complete(?:d)?|finished)"
_TICK = re.compile(rf"^(?:(?:mark|tick|check|cross|set)(?: off)? (?P<what>.+?)(?: task)?(?: as)?(?: {_TICKED})(?: (?:(?:on|from|in|of) )?{_OURS})?|(?:tick|cross|check|mark) off (?P<what2>.+?)(?: task)?(?: (?:on|from|in|of) {_OURS})?|"
                   rf"(?:complete|finish|tick|close) (?:off )?(?:the |my )?(?P<what3>.+?) task|(?:the |my )?(?P<what4>.+?) task(?: is|'s) (?:now )?(?:done|finished|complete(?:d)?))$", re.I)
_HAVE = re.compile(r"^(?:i|we)(?:'ve| have)? (?:just |already |now |finally )*(?P<what>(?P<verb>[a-z]+)(?: [\w'&-]+){0,10}?)(?: (?:now|already|today|this (?:morning|afternoon|evening)))?$", re.I)
_MOVE = re.compile(r"^(?:move|push|shift|postpone|reschedule|bump|change|put off|snooze|delay)(?: back)? (?P<rest>.+)$", re.I)
_SPLIT = re.compile(r" (?:back to|over to|to|until|till|for|on) ", re.I)
_BY = re.compile(r"^(?P<what>.+?)(?: task)?(?: back| out| off)?(?: by| for)? (?P<span>(?:\d{1,2}|a|an|one|two|three|four|five|six)(?: more)? (?:day|week|fortnight|month)s?)$", re.I)
_IT = re.compile(rf"^(?:{that.WHICH})$", re.I)
_PLAIN_IT = re.compile(r"^(?:it|that|this|that one|this one|that task|this task)$", re.I)
_ALL = re.compile(r"^(?:(?:all|everything|every task|anything)\b.*|(?:my |the )?(?:overdue|late) (?:tasks?|to-?dos?|ones|stuff|things))$", re.I)
_TO_DOER = {"bought": "buy", "paid": "pay", "sent": "send", "rang": "ring", "rung": "ring", "drove": "drive", "bring": "bring", "fed": "feed", "left": "leave", "kept": "keep", "taught": "teach", "ran": "run", "run": "run", "begun": "begin", "lent": "lend", "won": "win", "dug": "dig", "drawn": "draw", "drew": "draw", "got": "get", "made": "make", "wrote": "write", "took": "take", "taken": "take", "did": "do", "done": "do", "went": "go",
            "put": "put", "found": "find", "sold": "sell", "gave": "give", "given": "give", "read": "read", "built": "build", "met": "meet", "chose": "choose", "hung": "hang", "swept": "sweep",
            "brought": "bring", "returned": "return", "written": "write", "spoke": "speak", "spoken": "speak", "cut": "cut", "set": "set", "told": "tell", "picked": "pick", "dropped": "drop"}


def _doer(verb: str) -> set[str]:
    """What the task would have started with: "booked" -> book, "emailed" -> email, "replied" -> reply."""
    verb = verb.lower()
    if verb in _TO_DOER:
        return {_TO_DOER[verb]}
    if verb.endswith("ied"):
        return {verb[:-3] + "y"}
    if verb.endswith("ed") and len(verb) > 4:
        stem = verb[:-2]
        return {stem, verb[:-1], *([stem[:-1]] if len(stem) > 2 and stem[-1] == stem[-2] else [])}
    return set()


def _title(text: str) -> str:
    text = re.sub(r"^(?:to|that i (?:need|have) to|i (?:need|have) to|called|:)\s+", "", text.strip(" ,.:\"'"), flags=re.I)
    return text[:1].upper() + text[1:]


def _ready(siris: "SirisAI", *names: str) -> bool:
    return siris.tools.get("sirisos_facts") is not None and all(siris.tools.get(n) is not None for n in names)


def _adding(siris: "SirisAI", title: str, w: _When) -> "QuickPlan | Question | None":
    from app.cortex.quick import QuickPlan

    if not title or len(title) > 200 or not words(title):
        return None

    def build(on: date | None, at: str) -> QuickPlan:
        due = "none" if on is None else on.isoformat()
        return QuickPlan("task_add", {"title": title, "due": due, **({"time": at} if at else {}), **({"repeat": w.repeat} if w.repeat else {})}, None)

    return _plans(siris, w, build)


def _add(siris: "SirisAI", text: str, conversation_id: str | None) -> "QuickPlan | Several | Question | None":
    from app.cortex import jot, later
    from app.cortex.quick import QuickPlan

    if m := _FROM.match(text):
        thing = that.one(siris, conversation_id, m.group("which") or m.group("which2") or m.group("which3"), "email", "event", "reminder")
        w = when(siris, (m.group("when") or "").strip()) if thing else None
        if thing is None or w is None or w.rest:
            return None
        # The words are the sender's, so they're only ever the name of the task, never something to do.
        title = f"{(m.group('do') or 'reply to').capitalize()} {_person(thing)}: {thing.get('subject') or 'their email'}" if thing.get("uid") else str(thing.get("summary") or thing.get("message"))
        return _adding(siris, " ".join(title.split())[:200], w)
    if m := _SOME.match(text):
        each = [when(siris, p) for p in re.split(r", (?:and )?| and (?=\w+ )", m.group("what")) if p.strip()]
        if not 2 <= len(each) <= 12 or any(w is None or not w.rest or len(w.due) > 1 or len(w.at) > 1 for w in each):
            return None
        plans = [_adding(siris, _title(w.rest), w) for w in each if w is not None]
        steps = [p for p in plans if isinstance(p, QuickPlan)]
        return later.Several(steps) if len(steps) == len(each) else None
    m = _ADD.match(text)
    if m is None:
        return None
    said = m.group("what") or f"{m.group('what2')}{m.group('when') or ''}"
    if _PLAIN_IT.match(said):
        return None
    if m.group("what2") and "," in said and len(names := jot.items(m.group("what2"))) > 1 and (w := when(siris, (m.group("when") or "").strip())) is not None and not w.rest:
        steps = [p for n in names if isinstance(p := _adding(siris, _title(n), w), QuickPlan)]
        return later.Several(steps) if len(steps) == len(names) <= 12 else None
    w = when(siris, said)
    return _adding(siris, _title(w.rest), w) if w is not None else None


def _told(siris: "SirisAI", said: str, conversation_id: str | None) -> dict[str, Any] | None:
    """The task "it" is: one just listed, or a reminder just set, when that's in Apple Reminders."""
    known = that.one(siris, conversation_id, said, "task", "reminder")
    return known if known is None or known.get("title") else {**known, "title": known.get("message")} if str(known.get("id")).startswith("sirisos:") else None


def _found(siris: "SirisAI", said: str, conversation_id: str | None) -> list[dict[str, Any]]:
    """The open tasks `said` could be: one it has just told you about, or by name."""
    if _IT.match(said) and (known := _told(siris, said, conversation_id)) is not None:
        return [known]
    if _PLAIN_IT.match(said) or re.fullmatch(that._NTH, said, re.I):  # noqa: SLF001
        return []
    return named(siris, re.sub(r"^(?:the|my) | (?:task|one|reminder)$", "", said.strip(), flags=re.I))


def _choose(found: list[dict[str, Any]], build: Any) -> "QuickPlan | Question | None":
    if len(found) == 1:
        return build(found[0])
    if any(isinstance(build(r), Question) for r in found):   # one question at a time
        return None
    if 2 <= len(found) <= 5 and len({r["title"] for r in found}) == len(found):
        return Question([Option(str(r["title"]), p.tool, p.arguments, p.reply) for r in found for p in [build(r)]], text=f"Which one: {_join([str(r['title']) for r in found], 'or')}?")
    return None


def _ticking(r: dict[str, Any]) -> "QuickPlan":
    from app.cortex.quick import QuickPlan

    return QuickPlan("task_done", {"task": r["title"], **({"id": r["id"]} if r.get("id") else {})}, None)


def _tick(siris: "SirisAI", text: str, conversation_id: str | None) -> "QuickPlan | Several | Question | None":
    from app.cortex import jot, later, mine
    from app.cortex.quick import QuickPlan

    m = _TICK.match(text)
    if m is not None:
        said = next(g for g in (m.group("what"), m.group("what2"), m.group("what3"), m.group("what4")) if g).strip()
        if re.search(r"\b(?:is|are|shopping|groceries|grocery)\b", text, re.I) and not m.group("what4") or _ALL.match(said):
            return None
        if any(words(said) and words(said) <= words(str(r["message"])) for r in siris.reminders.list_pending()):
            same = [r for r in named(siris, said) if words(r["title"]) == words(said)]
            return _choose(same, _ticking) if same else None   # one of SirisAI's own reminders, unless a task is called exactly that
        if re.search(r"\b(?:the|my) list$", text, re.I) and (shopping := jot._tick(siris, text)) is not None:   # noqa: SLF001 - "tick milk off my list"
            return shopping
        found = _found(siris, said, conversation_id)
        if not found and " and " in said:
            each = [_found(siris, p, conversation_id) for p in re.split(r", (?:and )?| and ", said) if p.strip()]
            return later.Several([_ticking(f[0]) for f in each]) if 2 <= len(each) <= 10 and all(len(f) == 1 for f in each) else None
        return _choose(found, _ticking)
    m = _HAVE.match(text)
    if m is None:
        return None
    said, verb = m.group("what"), m.group("verb").lower()
    rest = said[len(verb):].strip()
    if verb in ("done", "did", "finished", "completed") and rest:
        if _IT.match(rest):
            known = _told(siris, rest, conversation_id)
            return _ticking(known) if known else None
        found = [r for r in named(siris, rest) if words(rest) in (words(r["title"]), words(r["title"]) - {"do", "finish"})]
        return _ticking(found[0]) if len(found) == 1 else None
    starts = _doer(verb)
    if not starts or not words(rest):
        return None
    # Said in passing, so only the whole task by name: "I've called the bank" is "Call the bank", not "Call the bank about the loan".
    found = [r for r in rows(_look(siris, max(words(rest), key=len))) if words(r["title"]) in [words(rest) | {s} for s in starts]]
    if len(found) != 1:
        return None
    noted = mine.command(siris, text)   # "I changed the water filter" is kept for "when did I last" as well
    return later.Several([_replace(noted, reply="Noted."), _ticking(found[0])]) if isinstance(noted, QuickPlan) and noted.tool == "did_it" else _ticking(found[0])


_DELETE = re.compile(rf"^(?:please )?(?:delete|remove|cancel|scrap|bin|get rid of|erase) (?:(?:the |my |that )?(?P<what>.+?) (?P<kind>task|to-?do|reminder)|(?:the |my )?(?P<kind2>task|to-?do|reminder) (?:to|about|for|called) (?P<what2>.+)|(?P<what3>.+?) (?:from|off|on) (?P<from>{_OURS}))$|"
                     rf"^take (?P<what4>.+?) off (?P<from2>{_OURS})$|^(?:delete|remove|scrap|bin|get rid of|erase|cancel) (?P<it>{that.WHICH})$", re.I)
_SEVERAL = re.compile(r"\b(?:all|every|everything|both|tasks|reminders|to-?dos|anything|ones)\b", re.I)


def _deleting(siris: "SirisAI", r: dict[str, Any]) -> "QuickPlan | Question":
    """Straight away for one that's once only. One that repeats is asked about: this one, or for good?"""
    from app.cortex.quick import QuickPlan

    one = QuickPlan("task_delete", {"task": r["title"], **({"id": r["id"]} if r.get("id") else {})}, None)
    if str(r.get("repeat") or "none") == "none" and not r.get("repeats"):
        return one
    tick = _ticking(r)
    return Question([Option("just this time once one next tick", tick.tool, tick.arguments, None), Option("for good all every time always delete", one.tool, one.arguments, None)],
                    text=f"\"{r['title']}\" repeats. Just this time, or delete it for good?")


def _delete(siris: "SirisAI", text: str, conversation_id: str | None) -> "QuickPlan | Question | None":
    from app.cortex import jot

    m = _DELETE.match(text)
    if m is None or siris.tools.get("task_delete") is None:
        return None
    if m.group("it"):
        known = _told(siris, m.group("it"), conversation_id)
        return _deleting(siris, known) if known else None
    said = next(g for g in (m.group("what"), m.group("what2"), m.group("what3"), m.group("what4")) if g).strip()
    if _SEVERAL.search(said):
        return None
    listed = m.group("from") or m.group("from2")
    if listed and re.fullmatch(r"(?:my|the) list", listed, re.I) and (shopping := jot._tick(siris, text)) is not None:   # noqa: SLF001 - "remove milk from my list"
        return shopping
    if (m.group("kind") or m.group("kind2") or "").lower() == "reminder" and jot._named([r for r in siris.reminders.list_pending() if not jot._is_timer(r)], said):   # noqa: SLF001
        return None   # one of SirisAI's own: jot.py cancels it
    return _choose(_found(siris, said, conversation_id), lambda r: _deleting(siris, r))


def _move(siris: "SirisAI", text: str, conversation_id: str | None) -> "QuickPlan | Question | None":
    from app.cortex.quick import QuickPlan

    m = _MOVE.match(text)
    if m is None:
        return None
    verb, rest = text.split()[0].lower(), m.group("rest").strip()
    today = _now(siris).date()

    def building(w: _When) -> Any:
        def build(r: dict[str, Any]) -> Any:
            def plan(on: date | None, at: str) -> QuickPlan:
                there = (on or today).isoformat()
                if w.same_day and (r.get("due") or "") > today.isoformat():   # "move it to 3 pm": the day it's on now
                    there = r["due"]
                return QuickPlan("task_move", {"task": r["title"], "due": max(there, today.isoformat()), **({"time": at} if at else {}), **({"id": r["id"]} if r.get("id") else {})}, None)
            made = _plans(siris, w, plan)
            return made if isinstance(made, QuickPlan) else None
        return build

    if (by := _BY.match(rest)) and verb != "change":
        if _ALL.match(by.group("what")):
            return None
        found = _found(siris, by.group("what"), conversation_id)
        if len(found) != 1:
            return None
        due = date.fromisoformat(found[0]["due"]) if found[0].get("due") else today
        on = _on(by.group("span").replace(" more", ""), max(due, today))
        return building(_When("", [on], []))(found[0]) if on else None
    for cut in reversed(list(_SPLIT.finditer(rest))):
        what, tail = re.sub(r"(?: task| back| off)$", "", rest[:cut.start()].strip(), flags=re.I), rest[cut.end():].strip()
        w = when(siris, tail) or when(siris, f"at {tail}")
        if w is None or w.rest or w.repeat or w.due == [None] or not (w.due or w.at):
            continue
        if _ALL.match(what) or cut.group(0).strip().lower() in ("on", "for") and verb in ("move", "change") and not re.search(r"\btask\b", text, re.I):
            return None
        if len(w.due) > 1 or len(w.at) > 1:   # which Friday? Asked once it's clear which task
            found = _found(siris, what, conversation_id)
            return _plans(siris, w, lambda on, at, r=found[0]: building(_When("", [on], [at] if at else [], same_day=w.same_day))(r)) if len(found) == 1 else None
        return _choose(_found(siris, what, conversation_id), building(w))
    return None


def command(siris: "SirisAI", text: str, conversation_id: str | None = None) -> "QuickPlan | Several | Question | None":
    """`text` as app/cortex/spoken.py's `tidy` leaves it."""
    if not _ready(siris, "task_add", "task_done", "task_move"):
        return None
    try:
        return _add(siris, text, conversation_id) or _delete(siris, text, conversation_id) or _tick(siris, text, conversation_id) or _move(siris, text, conversation_id)
    except Exception:  # noqa: BLE001 - SirisOS isn't answering: everything else is still understood
        return None


# ---- questions ----

_EVERYTHING = _rx(r"(?:move|push|shift|bump|reschedule|postpone|put off)(?: back)? (?P<which>(?:all |everything )?(?:of )?(?:my |the |that's |that is )?(?:overdue|late)(?: (?:tasks?|to-?dos?|ones|stuff|things))?|(?:all (?:of )?)?(?:my |the )?(?:tasks|to-?dos)(?: for today)?|"
                  r"(?:all (?:of )?)?today's (?:tasks|to-?dos)|everything (?:for |due )?today|everything on my (?:list|to-?do list)|the rest of (?:my |today's )(?:tasks|list)) (?:to|until|till) (?P<when>.+)")
_WHEN_DUE = _rx(rf"(?:when|what day) (?:is|'s|do i have to|do i need to|am i (?:meant|supposed) to) (?P<what>.+?)(?: (?P<due>due|on {_OURS}))?|(?:is|have i got|do i have) (?P<what2>.+?) (?:on|in) {_LIST}|do i have a task (?:to|for|about) (?P<what3>.+)|(?:find|look for) (?:the |my )?(?P<what4>.+?) task")
_DID = _rx(r"what (?:tasks )?(?:have i|did i|i've) (?:tick(?:ed)?(?: off)?|finish(?:ed)?|complete(?:d)?|cross(?:ed)? off)(?: (?:today|so far)){0,2}|(?:how many|which|what) tasks (?:have i|did i) (?:do|done|finish(?:ed)?|complete(?:d)?|tick(?:ed)? off)(?: (?:today|so far)){0,2}")
_UNDATED = _rx(r"what(?:'s| is| do i have)?(?: on my (?:list|to-?do list|tasks))?(?: with)? no (?:due )?date|(?:which|what) tasks (?:have|are) (?:no|without a) (?:due )?date|what(?:'s| is) on my some ?day list")


def _everything(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex.quick import QuickPlan

    if not _asks(siris, "sirisos_facts") or not _ready(siris, "task_move"):
        return None
    w = when(siris, m.group("when"))
    if w is None or w.rest or w.at or w.repeat or len(w.due) != 1 or w.due[0] is None:
        return None
    on, late, picked = w.due[0], bool(re.search(r"overdue|late", m.group("which"), re.I)), []   # type: ignore[var-annotated]
    today = _now(siris).date()

    def say(found: Any) -> str:
        if not rows(found) and not isinstance((found or {}).get("today"), list):
            raise _Miss
        picked[:] = [r for r in rows(found, "overdue", *([] if late else ["today"])) if r.get("due") != on.isoformat()]
        if not picked:
            return "Nothing's overdue." if late else "There's nothing on your list for today."
        if not picked[0].get("id"):
            return NEEDS
        more = f" I'll do the first {MOST}." if len(picked) > MOST else ""
        return f"{_count(len(picked), 'task')}: {_some([str(r['title']) for r in picked], 8)}.{more}"

    def offer() -> tuple[list[Any], str]:
        steps = [QuickPlan("task_move", {"task": r["title"], "id": r["id"], "due": on.isoformat()}, None) for r in picked[:MOST] if r.get("id")]
        return steps, f"Shall I move {'it' if len(steps) == 1 else 'them all'} to {_day(on, today).removeprefix('on ')}?" if steps else ""

    return Instant([("sirisos_facts", {"topic": "tasks"})], say, offer=offer)


def _when_due(siris: "SirisAI", m: re.Match[str], last: bool = False) -> Instant | None:
    if not _asks(siris, "sirisos_facts"):
        return None
    said = next(g for g in (m.group("what"), m.group("what2"), m.group("what3"), m.group("what4")) if g).strip()
    sure = bool(m.group("what2") or m.group("what3") or m.group("what4") or (m.group("due") or "").lower().startswith("on ") or re.search(r"\btask\b", said, re.I))
    said = re.sub(r"^(?:the|my|a) | task$|^(?:the|my) task to ", "", said, flags=re.I)
    if not words(said) or _PLAIN_IT.match(said) or not sure and (not last or m.group("due") is None):
        return None

    def say(found: Any) -> str:
        fits = matching(rows(found), said)
        if not fits:
            if sure and isinstance((found or {}).get("today"), list):
                return f"There's nothing like \"{said}\" on your list."
            raise _Miss   # a bill, a library book: something else that's due
        today = _now(siris).date()
        told = []
        for r in fits[:4]:
            late = (today - date.fromisoformat(r["due"])).days if r.get("due") else 0
            told.append(f"\"{r['title']}\" is {_count(late, 'day')} overdue." if late > 0 else f"\"{r['title']}\" is on your list{when_said(siris, r.get('due'), r.get('time'))}.")
        return " ".join(told)

    return Instant([("sirisos_facts", {"topic": "tasks", "q": max(words(said), key=len)})], say)


def _maybe_due(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """Last of all: "when is the power bill due" is a bill, and the car's service is the car's."""
    return _when_due(siris, m, last=True)


def _did(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "sirisos_facts"):
        return None

    def say(found: Any) -> str:
        if not isinstance(found, dict) or not isinstance(found.get("done_today"), list):
            raise _Miss
        ticked = [str(t) for t in found["done_today"]]
        left = len(rows(found, "overdue", "today"))
        return (f"{_count(len(ticked), 'task')} today: {_some(ticked, 8)}." if ticked else "Nothing ticked off yet today.") + (f" {left} still to go." if left else " Nothing left for today." if ticked else "")

    return Instant([("sirisos_facts", {"topic": "tasks"})], say)


def _undated(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "sirisos_facts"):
        return None

    def say(found: Any) -> str:
        if not isinstance(found, dict) or not isinstance(found.get("someday"), list):
            raise _Miss
        none = rows(found, "someday")
        return f"{_count(len(none), 'task')} with no date: {_some([str(r['title']) for r in none], 8)}." if none else "Every task on your list has a date."

    return Instant([("sirisos_facts", {"topic": "tasks"})], say)


_BRING = _rx(r"(?:move|put|send|copy|bring|transfer)(?: over)? (?:all (?:of )?)?(?:my|the|your|those|these)(?: old| other| existing| sirisai)* reminders (?:over )?(?:to|into|in|onto) (?:my )?(?:apple )?reminders(?: app)?|(?:move|put) (?:all (?:of )?)?(?:my|the|your)(?: old| other| existing)* reminders (?:into|in|to) apple")


def _bring(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """The reminders set before they went to Apple Reminders. Read out first; each is only ended here once it's there."""
    from app.cortex.quick import QuickPlan
    from app.reminders import apple

    if not apple.on(siris) or not _ready(siris, "reminder_to_apple"):
        return None
    picked: list[dict[str, Any]] = []

    def say(found: Any) -> str:
        mine = [r for r in (found if isinstance(found, list) else []) if not apple.stays(str(r["message"]))]
        picked[:] = [r for r in mine if apple.movable(r)][:MOST]
        rest = [r for r in mine if r not in picked]
        left = f" {_count(len(rest), 'other')} would stay with me: {_some([str(r['message']) for r in rest], 4)}. They're due very soon, or repeat in a way that doesn't fit there." if rest else ""
        return (f"{_count(len(picked), 'reminder')} can move: {_some([str(r['message']) for r in picked], 8)}." if picked else "I'm not holding any reminders that could move." if rest else "I'm not holding any reminders.") + left

    def offer() -> tuple[list[Any], str]:
        steps = [QuickPlan("reminder_to_apple", {"reminder_id": r["id"]}, None) for r in picked]
        return steps, f"Shall I move {'it' if len(steps) == 1 else 'them'} to Apple Reminders?" if steps else ""

    return Instant([("list_reminders", {"only_here": True})], say, offer=offer)


_REMIND = re.compile(r"^remind me (?:(?P<first>.+?) )?to (?P<what>.+)$", re.I)
_WAITS = re.compile(r"\b(?:when|whenever|if|unless|once|until|till|before|after|as soon as|while|every|each|daily|weekly|monthly)\b", re.I)


def remind(siris: "SirisAI", text: str) -> "QuickPlan | Question | None":
    """"Remind me to buy milk", "remind me next week to paint the fence": no time, so it's a task for the day. Anything
    with a time is set_reminder's (app/cortex/jot.py and dated.py), and comes first."""
    from app.reminders import apple

    m = _REMIND.match(text)
    if m is None or _WAITS.search(text) or re.search(r"\b(?:at|in) \d", text) or not apple.on(siris) or not _ready(siris, "task_add"):
        return None
    try:
        w = when(siris, f"{m.group('what')} {m.group('first') or ''}".strip())
        return _adding(siris, _title(w.rest), w) if w is not None and not w.at and not w.repeat and w.due != [None] else None
    except Exception:  # noqa: BLE001 - as `command`
        return None


_DELETE_ALL = _rx(r"(?:delete|remove|clear|cancel|get rid of|wipe|erase)(?: all(?: of)?| every(?:thing)?(?: on)?)?(?: my| the| of)*(?: old| overdue| late)? (?:tasks|to-?dos|reminders|to-?do list|task list|everything on my (?:list|to-?do list)|every (?:task|reminder))")


def _not_all(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if siris.tools.get("task_delete") is None:
        return None
    return Instant([], lambda: "I only delete one at a time, so nothing's lost by a slip. Tell me which one, or select several on SirisOS's Tasks page.")


SHAPES = [("delete everything", _DELETE_ALL, _not_all), ("reminders to Apple", _BRING, _bring), ("move everything", _EVERYTHING, _everything), ("task due", _WHEN_DUE, _when_due), ("ticked off", _DID, _did), ("no date", _UNDATED, _undated)]
LAST = [("maybe a task due", _WHEN_DUE, _maybe_due)]

__all__ = ["LAST", "SHAPES", "add", "command", "delete", "done", "matching", "move", "named", "remind", "rows", "when"]
