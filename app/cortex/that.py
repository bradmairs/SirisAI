"""The things it has just told you about (4.101.0).

"What's on tomorrow?" "Where's the second one?" "Move it to Friday at 10." "Any new emails?" "Read the first one." "Reply
saying Thursday suits." "What's on the shopping list?" "Tick off the milk." What was read out is already in the
conversation, so nothing new is kept: the list is what the tool gave, and its order is the order the answer named them in.
"It" is the one thing the latest answer named, and nothing when it named several.

Reading an email is reading it to you: what it says is never taken as something to do. A reply is only ever saved as a
draft, and moving or cancelling an event still waits for your OK.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock
from app.cortex import voiced
from app.cortex.instant import Instant, _at, _clock, _count, _day, _join, _Miss, _now, _person, _rows, _rx, _sent_when, _some

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan

STILL = timedelta(minutes=10)
TURNS = 4   # how many things you've said since; after that "the second one" could be anything
_KINDS = {"calendar_upcoming_events": "event", "calendar_find_event": "event", "calendar_check_conflicts": "event", "calendar_create_event": "event", "calendar_move_event": "event",
          "email_list_unread": "email", "email_search": "email", "email_waiting": "email", "email_read": "email", "list_reminders": "reminder", "set_reminder": "reminder",
          "change_reminder": "reminder", "home_assistant_get_todo_items": "todo", "parcel_list": "parcel", "sirisos_facts": "task", "task_add": "task", "task_move": "task"}
_NAME = {"event": ("summary",), "email": ("subject", "who", "from"), "reminder": ("message",), "todo": ("name",), "parcel": ("label",), "task": ("title",)}
_PLACES = {"first": 0, "1st": 0, "top": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3, "4th": 3, "fifth": 4, "5th": 4, "sixth": 5, "6th": 5, "last": -1, "next": -2}
_NOUN = {"event": r"(?:event|meeting|appointment|booking)", "email": r"(?:email|mail|message)", "reminder": r"(?:reminder)", "todo": r"(?:item|thing)", "parcel": r"(?:parcel|package|delivery|order)", "task": r"(?:task|to-?do|job|item|thing)"}
_ANY = r"(?:one|event|meeting|appointment|booking|email|mail|message|reminder|item|thing|parcel|package|delivery|order|task|to-?do|job)"
_IT = r"(?:it|that|this|that one|this one)"
_NTH = rf"(?:the |that )?(?:{'|'.join(_PLACES)})(?: {_ANY})?"
WHICH = rf"(?:{_IT}|{_NTH}|(?:the |that )[\w':. &-]{{1,40}}? {_ANY}|the {_ANY} (?:from|about|with|at|on|to) [\w':. &-]{{1,40}}?|that {_ANY})"


@dataclass
class Told:
    kind: str
    items: list[dict[str, Any]]                                # in the order they were said
    focus: list[dict[str, Any]] = field(default_factory=list)   # the ones the latest answer named
    fresh: bool = True                                          # nothing else was done or looked up since
    whole: list[dict[str, Any]] = field(default_factory=list)   # 4.121.0: all there were, said or not


def _names(kind: str, item: dict[str, Any]) -> list[str]:
    out = [str(item.get(k) or "").strip() for k in _NAME[kind]]
    if kind == "email" and item.get("from"):
        out.append(_person(item))
    return [n for n in out if len(n) > 1]


def _items(kind: str, found: Any) -> list[dict[str, Any]]:
    if kind == "todo":
        lists = found if isinstance(found, list) else []
        return [{"name": str(i.get("summary") or i.get("item") or "") if isinstance(i, dict) else str(i), "list": row.get("list") or row.get("entity_id") or row.get("name")}
                for row in lists if isinstance(row, dict) for i in row.get("items") or []] if len(lists) == 1 else []
    if kind == "task":
        tasks = [r for g in ("overdue", "today", "week", "later", "someday") for r in found.get(g) or []] if isinstance(found, dict) and "overdue" in found else [found]
        return [r for r in tasks if isinstance(r, dict) and r.get("id") and r.get("title")]
    if isinstance(found, dict) and ("waiting_on" in found or "to_answer" in found):
        return [r for key in ("to_answer", "waiting_on") for r in found.get(key) or [] if r.get("uid")]
    rows = [found] if isinstance(found, dict) else found if isinstance(found, list) else []
    needs = {"event": "start", "email": "uid", "reminder": "id", "parcel": "id"}[kind]
    return [r for r in rows if isinstance(r, dict) and r.get(needs) and _names(kind, r)]


def _said(kind: str, items: list[dict[str, Any]], text: str) -> list[dict[str, Any]]:
    """The items `text` names, in the order it does. Two with one name are the first and the second time it's said."""
    low, taken, found = text.lower(), set(), []   # type: ignore[var-annotated]
    for item in items:
        name = _names(kind, item)[0].lower()
        at = -1
        while (at := low.find(name, at + 1)) >= 0:
            if at not in taken:
                taken.add(at)
                found.append((at, item))
                break
    return [item for _, item in sorted(found, key=lambda f: f[0])]


def told(siris: "SirisAI", conversation_id: str | None, now: datetime | None = None) -> Told | None:
    """The last list, or single thing, this conversation was told about."""
    return next(iter(all_told(siris, conversation_id, now)), None)


def all_told(siris: "SirisAI", conversation_id: str | None, now: datetime | None = None) -> list[Told]:
    """Everything it was told about lately, the newest first."""
    out: list[Told] = []
    if not conversation_id:
        return out
    now, turns, others, answers = now or datetime.now(UTC), 0, False, []   # type: ignore[var-annotated]
    for m in reversed(siris.conversation.get_messages(conversation_id)[-24:]):
        at = datetime.fromisoformat(m["created_at"])
        if now - (at if at.tzinfo else at.replace(tzinfo=UTC)) > STILL:
            break
        if m["role"] == "user":
            turns += 1
            if turns > TURNS + 2 * len(out):   # reading them one by one keeps the list
                break
        elif m["role"] == "assistant":
            answers.append(voiced.plain(str(m.get("content") or "")))
        elif m["role"] == "tool":
            kind = _KINDS.get(str(m.get("tool_name")))
            if kind is None or (kind == "task" and m.get("tool_name") == "sirisos_facts" and (m.get("tool_arguments") or {}).get("topic") != "tasks"):
                others = True
                continue
            try:
                items = _items(kind, json.loads(m.get("content") or ""))
            except ValueError:
                break
            if not items:
                if not out:
                    break
                continue
            if kind == "todo":
                for i in items:
                    i["list"] = (m.get("tool_arguments") or {}).get("list_name") or i["list"]
            order = _said(kind, items, answers[-1]) if answers else []
            focus = next((f for a in answers if (f := _said(kind, items, a))), [])
            out.append(Told(kind, order or items, focus or (items if len(items) == 1 else []), not others, items))
            others = True
    return out


def _key(item: dict[str, Any]) -> Any:
    return item.get("uid") or item.get("id") or (item.get("summary"), item.get("start"), item.get("name"))


def _kind_first(every: list[Told], kind: str, which: str) -> list[Told]:
    """"Where's the first one?" after your calendar and then your emails: only an event has a place. "It" is the latest thing."""
    return every if re.fullmatch(rf"{_IT}|that {_ANY}", which, re.I) else [t for t in every if t.kind == kind] or every


def _from(siris: "SirisAI", every: list[Told], which: str) -> list[dict[str, Any]]:
    """`which` of the latest things of the one kind; a number or a name goes back to the list they came from."""
    if not every:
        return []
    kind = every[0].kind
    if re.fullmatch(rf"{_IT}|that {_ANY}", which, re.I):
        return pick(siris, every[0], which)
    lists = [t for t in every if t.kind == kind]
    if m := re.fullmatch(rf"(?:the |that )?next(?: {_ANY})?", which, re.I):
        whole = next((t for t in lists if len(t.items) > 1), None)
        if whole is None:
            return []
        done = [_key(i) for t in lists[:lists.index(whole)] for i in t.items] or [_key(i) for i in whole.focus if len(whole.focus) == 1]
        keys = [_key(i) for i in whole.items]
        at = keys.index(done[0]) + 1 if done and done[0] in keys else 0
        return whole.items[at : at + 1]
    if re.fullmatch(_NTH, which, re.I) and any(len(t.items) > 1 for t in lists):
        lists = [t for t in lists if len(t.items) > 1][:1]
    return next((found for t in lists if (found := pick(siris, t, which))), [])


def _hours(siris: "SirisAI", item: dict[str, Any], kind: str) -> set[str]:
    at = item.get("start") if kind == "event" else item.get("due_at") if kind == "reminder" else None
    if not at or len(str(at)) == 10:
        return set()
    text = str(at)
    if kind == "reminder" and not re.search(r"(?:Z|[+-]\d\d:?\d\d)$", text):
        text += "+00:00"
    there = _at(siris, text)[1]
    return {f"{there:%-I}", f"{there:%-I:%M}"} if there and there.minute == 0 else {f"{there:%-I:%M}"} if there else set()


def pick(siris: "SirisAI", had: Told, which: str) -> list[dict[str, Any]]:
    """The things `which` could be: one when it's clear."""
    which = " ".join(which.lower().split())
    if re.fullmatch(_IT, which) or re.fullmatch(rf"that {_NOUN[had.kind]}", which):
        return had.focus if had.fresh else []
    if m := re.fullmatch(rf"(?:the |that )?(?P<n>{'|'.join(_PLACES)})(?: (?P<noun>{_ANY}))?", which):
        if m.group("noun") not in (None, "one") and not re.fullmatch(_NOUN[had.kind], m.group("noun")):
            return []
        n = _PLACES[m.group("n")]
        if n == -2:
            return []
        return [had.items[n]] if -1 <= n < len(had.items) and len(had.items) > 1 else had.items if n in (0, -1) else []
    m = re.fullmatch(rf"(?:the |that )(?P<a>.+?) (?P<noun>{_ANY})|the (?P<noun2>{_ANY}) (?:from|about|with|at|on|to) (?P<b>.+)", which)
    if m is None or (m.group("noun") or m.group("noun2")) != "one" and not re.fullmatch(_NOUN[had.kind], m.group("noun") or m.group("noun2")):
        return []
    said = re.sub(r"^(?:the|my) |'s$", "", m.group("a") or m.group("b"))
    if t := re.fullmatch(r"(?:at )?(\d{1,2}(?:[:.]\d\d)?)(?: ?(?:o'?clock|[ap]\.?m\.?))?", said):
        return [i for i in had.items if t.group(1).replace(".", ":") in _hours(siris, i, had.kind)]
    wanted = set(re.findall(r"\w+", said)) - {"the", "a", "my", "to", "with", "about", "from"}
    return [i for i in had.items if wanted and wanted <= set(re.findall(r"\w+", " ".join(_names(had.kind, i)).lower()))]


def one(siris: "SirisAI", conversation_id: str | None, which: str, *kinds: str, now: datetime | None = None) -> dict[str, Any] | None:
    every = all_told(siris, conversation_id, now)
    found = _from(siris, every, which) if every and every[0].kind in kinds else []
    return found[0] if len(found) == 1 else None


# ---- questions ----

_MINE = rf"(?P<which>{WHICH}|(?:my |the )?next (?:meeting|appointment|event)|(?:my |the )(?P<name>[\w' &-]{{3,40}}?))"
_ABOUT = [
    ("place", _rx(rf"where(?:'s| is) {_MINE}(?: (?:on|being held|at))?")),
    ("start", _rx(rf"(?:when|what time)(?:'s| is| does| do) (?P<which>{WHICH})(?: (?:start|on|begin|due|at))?")),
    ("end", _rx(rf"(?:when|what time) (?:does|do|will|is) {_MINE} (?:finish|end|over|be over|be done|done)(?: at)?")),
    ("long", _rx(rf"how long(?:'s| is| does| will) {_MINE}(?: (?:go(?:ing)?(?: to)?|last|be|take|run))*(?: for)?")),
    ("who", _rx(rf"who(?:'s| is| else is)(?: (?:in|at|on|going to|coming to|invited to)) {_MINE}|who(?:'s| is| else is) (?:going|coming|invited)(?: to (?:it|that))?")),
]
_TELL_ME = _rx(rf"(?:(?:and )?(?:what|how) about|tell me (?:more )?about|(?:what|when)(?:'s| is)|more about|details (?:on|of|for)) (?P<which>{WHICH})(?: about)?")
_NOT_EVENTS = re.compile(r"\b(?:phone|keys?|car|parcels?|package|remote|wallet|dog|cat|passport|manual|movie|film|song|album|show|episode|washing|dryer|timer|drive|walk|light|sun|moon|book)\b", re.I)


def _told_of(siris: "SirisAI", what: str, e: dict[str, Any]) -> str:
    title, today = str(e.get("summary") or "It").strip(), _now(siris).date()
    on, at = _at(siris, str(e["start"]))
    if what == "place":
        return f"{title} is at {e['location']}." if e.get("location") else f"There's no place on {title} in your calendar."
    if what == "start":
        return f"{title} is {_day(on, today)}" + (f" at {_clock(at)}." if at else ", all day.")
    if what == "all":
        end = _at(siris, str(e["end"]))[1] if at and e.get("end") else None
        people = _people(e)
        return (f"{title}: {_day(on, today)}" + (f", {_clock(at)}" + (f" to {_clock(end)}" if end else "") if at else ", all day") + (f", at {e['location']}" if e.get("location") else "")
                + (f", with {_some(people, 4)}" if people else "") + ".")
    if what == "who":
        people = [p.strip() for p in _people(e)]
        return f"{_some(people, 6)}." if people else f"Nobody else is listed on {title}."
    if at is None or not e.get("end"):
        return f"{title} is all day." if at is None else f"{title} has no end time."
    end = _at(siris, str(e["end"]))[1]
    if end is None:
        raise _Miss
    if what == "end":
        return f"{title} finishes at {_clock(end)}" + ("." if end.date() == on == today else f", {_day(end.date(), today)}.")
    minutes = round((end - at).total_seconds() / 60)
    hours = f"{_count(minutes // 60, 'hour')}" if minutes >= 60 else ""
    return f"{title} is {_join([hours, _count(minutes % 60, 'minute') if minutes % 60 else ''])}, from {_clock(at)} to {_clock(end)}."


def _people(e: dict[str, Any]) -> list[str]:
    return [str(p.get("name") or p.get("email") or "") if isinstance(p, dict) else str(p) for p in e.get("attendees") or []]


def _event(siris: "SirisAI", conversation_id: str | None, what: str, m: re.Match[str]) -> Instant | None:
    said = (m.groupdict().get("which") or "it").strip()
    every = all_told(siris, conversation_id)
    every = _kind_first(every, "event", said) if what in ("place", "end", "long", "who") else every
    had = every[0] if every else None
    if had and had.kind == "event" and len(found := _from(siris, every, said)) == 1:
        e = found[0]
        return Instant([], lambda: _told_of(siris, what, e))
    if had and had.kind == "reminder" and what == "start" and len(found := pick(siris, had, said)) == 1:
        r = found[0]
        on, at = _at(siris, str(r["due_at"]) if re.search(r"(?:Z|[+-]\d\d:\d\d)$", str(r["due_at"])) else f"{r['due_at']}+00:00")
        return Instant([], lambda: f"{r['message']}: {_day(on, _now(siris).date())} at {_clock(at)}." if at else None)
    now = _now(siris)
    if re.fullmatch(r"(?:my |the )?next (?:meeting|appointment|event)", said, re.I):
        def following(found: Any) -> str:
            ahead = [(at, i, e) for i, e in enumerate(_rows(found)) if e.get("start") and (at := _at(siris, str(e["start"]))[1]) is not None and at.tzinfo is not None and at > now]
            return _told_of(siris, what, min(ahead)[2]) if ahead else "Nothing with a time in your calendar for the next two weeks."
        return Instant([("calendar_upcoming_events", {"days_ahead": 14})], following)
    name = m.groupdict().get("name")
    if not name or _NOT_EVENTS.search(name) or siris.tools.get("calendar_find_event") is None:
        return None
    from app.plugins.builtin.calendar import named

    # Only when the calendar has it: "where's the drill" and "how long is the Nile" are other questions.
    if not named(siris.calendar.events_between(now.astimezone(UTC), now.astimezone(UTC) + timedelta(days=180)), name):   # type: ignore[union-attr]
        earlier = named(siris.calendar.events_between(now.replace(hour=0, minute=0, second=0).astimezone(UTC), now.astimezone(UTC)), name)   # type: ignore[union-attr]
        if len(earlier) == 1:   # 4.121.0: it's been and gone today
            gone = earlier[0]
            return Instant([], lambda: _told_of(siris, what, gone).replace(" is today at ", " was today at ", 1))
        return None

    def by_name(found: Any) -> str:
        rows = [e for e in _rows(found) if e.get("start")]
        if not rows:
            raise _Miss
        return _told_of(siris, what, rows[0])
    return Instant([("calendar_find_event", {"name": name})], by_name)


# ---- email ----

_READ = _rx(rf"(?:read|open|show)(?: me)?(?: out)? (?P<which>{WHICH})(?: (?:out|to me|out loud))*|what does (?P<which2>{WHICH}) say|what(?:'s| is) (?P<which3>{WHICH}) about|what(?: did|'s) (?:they|he|she) (?:say|saying|want)")
_READ_FROM = _rx(r"(?:read|open|show)(?: me)?(?: out)? (?:the |my )?(?:last |latest |newest |most recent )?(?:email|message|mail) from (?P<who>[\w .'-]+?)|(?:read|open|show)(?: me)? (?P<who2>[\w-]+)'s (?:last |latest )?email|what (?:did|does) (?P<who3>[\w-]+)(?:'s)?(?: (?:last|latest))? email say|what did (?P<who4>[\w-]+) say in (?:the|their|his|her) (?:last |latest )?email")
_LATEST = _rx(r"(?:read|open|show)(?: me)?(?: out)? (?:my |the )?(?:last|latest|newest|most recent|new|unread) (?:email|mail|message)")
_REST = _rx(r"(?:read (?:me )?(?:the rest|more|on)|(?:keep|carry on|go on) reading|what(?:'s| does) the rest(?: say| of it)?|is there more|go on|more)")
_OTHERS = _rx(r"who are the others from")   # 4.121.0: app/cortex/carry_on.py puts "anything else?" this way
_WHO_FROM = _rx(rf"who(?:'s| is| are| was) (?P<which>they|those|it|that|{WHICH}) from|what are (?:they|those)(?: about)?|(?:which|what) (?:ones|emails)(?: are they)?|(?:read|list|show me)(?: out)? (?:them|the list|all of them)")
READ_OUT = 700
_QUOTED = re.compile(r"^\s*(?:>.*|On .{5,120} wrote:|-{2,} ?(?:Original|Forwarded) message ?-{2,}.*|_{10,}|From: .+|--\s*|Sent from my \w+.*|Get Outlook for .*)$", re.I)


def words_of(body: str) -> str:
    """What this email itself says: without the one it answers, the signature line, or long links."""
    kept: list[str] = []
    for line in body.replace("\r", "").split("\n"):
        if _QUOTED.match(line):
            if any(k.strip() for k in kept):
                break
            continue
        kept.append(line)
    text = re.sub(r"!?\[([^\[\]]*)\]\(\s*https?://[^\s)]*\s*\)", lambda m: m.group(1).strip(), "\n".join(kept))   # 4.105.2: "[Shop the sale](https://...)"
    lines = text.split("\n")
    text = "\n".join(line for i, line in enumerate(lines) if not line.strip() or line.strip() not in [x.strip() for x in lines[max(0, i - 2):i]])   # a button and its picture say the same
    text = re.sub(r"<?https?://\S+>?", "(link)", text)
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t\u200b\u00a0\u034f\u200c]+", " ", re.sub(r"(?:\(link\)\s*){2,}", "(link) ", text))).strip()


def _cut(text: str, start: int) -> tuple[str, bool]:
    """(the next stretch to read out, whether there's more), ending at the end of a sentence."""
    rest = text[start:].lstrip()
    if len(rest) <= READ_OUT + 150:
        return rest, False
    ends = [m.end() for m in re.finditer(r"[.!?](?=\s)|\n", rest[:READ_OUT])]
    at = ends[-1] if ends and ends[-1] > READ_OUT // 3 else rest.rfind(" ", 0, READ_OUT)
    return rest[: at if at > 0 else READ_OUT].rstrip(), True


def _dated(siris: "SirisAI", sent: str) -> str:
    when = _sent_when(siris, sent) if sent else ""
    return f",{when}" if when else ""


def _read_out(siris: "SirisAI", found: Any) -> str:
    if not isinstance(found, dict) or not found.get("uid"):
        raise _Miss
    text, more = _cut(words_of(str(found.get("body") or "")), 0)
    lead = f"{_person(found)}{_dated(siris, str(found.get('date') or ''))}, \"{found.get('subject') or 'no subject'}\""
    return f"{lead}:\n\n{text}" + ("\n\nThere's more. Say \"read the rest\"." if more else "") if text else f"{lead}. There are no words in it, only pictures or attachments."


def _email(siris: "SirisAI", conversation_id: str | None, text: str) -> Instant | None:
    if siris.tools.get("email_read") is None:
        return None
    if m := _READ_FROM.match(text):
        who = next(g for g in m.groups() if g).strip()
        if re.fullmatch(r"(?:it|that|them|him|her|he|she|they|you|i|the .+|my .+)", who, re.I):
            return None
        return Instant([("email_read", {"uid": who})], lambda found: _read_out(siris, found), as_is=True)
    if _LATEST.match(text):
        client = getattr(siris.tools.get("email_list_unread"), "_client", None)
        if client is None:
            return None
        rows = client.list_unread(since_days=14, limit=1)
        if not rows and re.search(r"\b(?:new|unread) ", text, re.I):
            return Instant([], lambda: "No unread emails.")
        uid = rows[0]["uid"] if rows and re.search(r"\b(?:new|unread) ", text, re.I) else client.newest() if hasattr(client, "newest") else rows[0]["uid"] if rows else None
        return Instant([("email_read", {"uid": uid})], lambda found: _read_out(siris, found), as_is=True) if uid else Instant([], lambda: "There's nothing in your inbox from the last two months.")
    every = all_told(siris, conversation_id)
    if m := _READ.match(text):
        every = _kind_first(every, "email", next((g for g in m.groups() if g), "it"))
    had = every[0] if every else None
    if had is None or had.kind != "email":
        return None
    if _REST.match(text) and had.fresh and len(had.items) == 1 and had.items[0].get("body"):
        return _more(siris, conversation_id, had.items[0])
    if (m := _READ.match(text)) and len(found := _from(siris, every, next((g for g in m.groups() if g), "it"))) == 1:
        return Instant([("email_read", {"uid": str(found[0]["uid"])})], lambda out: _read_out(siris, out), as_is=True)
    if _OTHERS.match(text) and had.fresh:
        named_ = [r.get("uid") for r in had.focus]
        others = [f"{r.get('who') or _person(r)}{_dated(siris, str(r.get('date') or ''))}, \"{r.get('subject') or 'no subject'}\"" for r in had.whole if r.get("uid") not in named_]
        return Instant([], lambda: f"{'; '.join(others[:8])}{f'; and {len(others) - 8} more' if len(others) > 8 else ''}." if others else "No, that was all of them.")
    if (m := _WHO_FROM.match(text)) and had.fresh:
        rows = had.items if (m.group("which") or "they").lower() in ("they", "those") else pick(siris, had, m.group("which"))
        # When it only said how many there are, all of them.
        parts = [f"{r.get('who') or _person(r)}{_dated(siris, str(r.get('date') or ''))}, \"{r.get('subject') or 'no subject'}\"" for r in rows]
        return Instant([], lambda: f"{'; '.join(parts[:8])}{f'; and {len(parts) - 8} more' if len(parts) > 8 else ''}.") if parts else None
    return None


def _more(siris: "SirisAI", conversation_id: str | None, email: dict[str, Any]) -> Instant | None:
    """The next stretch, after what has been read out already."""
    text = words_of(str(email["body"]))
    at = 0
    for m in siris.conversation.get_messages(str(conversation_id))[-24:]:
        if m["role"] == "assistant":
            part, _ = _cut(text, at)
            if part and part in str(m.get("content") or ""):
                at = text.index(part, at) + len(part)
    if at == 0:
        return None
    part, more = _cut(text, at)
    return Instant([], lambda: part + ("\n\nThere's more. Say \"read the rest\"." if more else "") if part else "That's all of it.", as_is=bool(part))


def question(siris: "SirisAI", conversation_id: str | None, text: str) -> Instant | None:
    """A question about something just said, or about one thing in the calendar or the inbox by name."""
    hidden = siris.restricted_tool_names_to_exclude() | siris._guest_hidden_tools()  # noqa: SLF001
    if "email_read" not in hidden and (found := _email(siris, conversation_id, text)) is not None:
        return found
    if "calendar_upcoming_events" in hidden or siris.tools.get("calendar_upcoming_events") is None:
        at = _ABOUT[1][1].match(text) if "list_reminders" not in hidden else None   # 4.121.0: a reminder needs no calendar
        latest = all_told(siris, conversation_id) if at else []
        return _event(siris, conversation_id, "start", at) if at and latest and latest[0].kind == "reminder" else None
    for what, shape in _ABOUT:
        if (m := shape.match(text)) and (answer := _event(siris, conversation_id, what, m)) is not None:
            return answer
    if (m := _TELL_ME.match(text)) and (every := all_told(siris, conversation_id)) and every[0].kind == "event" and len(found_ := _from(siris, every, m.group("which"))) == 1:
        return Instant([], lambda: _told_of(siris, "all", found_[0]))
    return None


# ---- doing something with it ----

_REPLY = re.compile(rf"^(?:reply|respond|write back|answer)(?: to (?P<which>{WHICH}|[a-z][\w-]*(?: [a-z][\w-]*)?))?(?: and say| and tell (?:them|him|her)| saying| to say| with|:)(?: that)? (?P<body>.{{2,400}})$|^(?:tell|let) (?:them|him|her)(?: know)?(?: that)? (?P<body2>.{{3,400}})$", re.I)
_TICK = re.compile(rf"^(?:(?:tick|cross|check|mark|take)(?: off)? (?P<which>{WHICH}|(?:the )?[\w' -]{{2,40}}?)(?: (?:off|as done|done))?|(?:i(?:'ve| have)? |i )(?:got|done|did|bought|have) (?P<which2>{WHICH}|the [\w' -]{{2,40}}?)(?: already| now)?)$", re.I)
_ARRIVED = re.compile(rf"^(?P<which>{WHICH}) (?:has |just |has just )?(?:arrived|came|turned up|(?:is|'s) here|(?:was |been )?delivered)(?: today)?$", re.I)
_BEFORE = re.compile(r"^(?:remind me|give me a (?:nudge|heads up)|let me know)(?P<len> (?:\d{1,3}|half an|an?|the|one|two) ?(?:min(?:ute)?|hour|hr|day|week)s?)? before (?P<what>.+?)(?: starts)?$", re.I)
_REFERS = re.compile(rf"\b(?P<lead>remind me (?:about|of|to (?:reply to|answer|read|deal with|look at|go to|do|get))) (?P<which>{WHICH})(?= |$)", re.I)


_ONCE_MORE = re.compile(r"^remind me (?:(?:about|of) )?(?:it|that|this)(?: one)?(?: again)? (?P<when>.+)$", re.I)


def _once_more(siris: "SirisAI", conversation_id: str | None, when: str, now: datetime) -> "QuickPlan | None":
    """"Remind me about that tomorrow as well", straight after a reminder (NEXT_VERSION): the same words, another time."""
    from app.cortex import dated, jot
    from app.cortex.quick import QuickPlan

    had = told(siris, conversation_id, now)
    if had is None or had.kind != "reminder" or not had.fresh:
        return None
    found = pick(siris, had, "that")
    if len(found) != 1:
        return None
    message, when = str(found[0]["message"]), re.sub(r" (?:as well|too|again)$", "", when, flags=re.I)
    plan = jot._remind(siris, f"remind me about qqq {when}", now) or dated._reminder(siris, f"remind me about qqq {when}", now)  # noqa: SLF001
    if not isinstance(plan, QuickPlan) or plan.arguments.get("message", "").lower() != "qqq":
        return None
    return QuickPlan(plan.tool, {**plan.arguments, "message": message}, f"{(plan.reply or '').replace('remind you about qqq', 'remind you again').rstrip('.')}: {message}.")


def label(siris: "SirisAI", kind: str, item: dict[str, Any]) -> str:
    if kind == "email":
        return f"{str(item.get('who') or _person(item)).split(' <')[0]}'s email, {item.get('subject') or 'no subject'}"
    return _names(kind, item)[0]


def filled(siris: "SirisAI", conversation_id: str | None, text: str) -> str:
    """"Remind me about the second one tomorrow at 9", with what the second one is."""
    m = _REFERS.search(text)
    every = all_told(siris, conversation_id) if m else []
    if m is None or not every or (had := every[0]).kind == "reminder" or len(found := _from(siris, every, m.group("which"))) != 1:
        return text
    return f"{text[:m.start()]}{m.group('lead')} {label(siris, had.kind, found[0])}{text[m.end():]}"


def _before(siris: "SirisAI", conversation_id: str | None, m: re.Match[str], now: datetime) -> "QuickPlan | None":
    """"Remind me half an hour before the second one", "...before my next meeting", "...before the dentist"."""
    from app.cortex import change, dated, diary
    from app.cortex.quick import QuickPlan

    if siris.tools.get("set_reminder") is None or getattr(siris, "calendar", None) is None:
        return None
    zone, what = clock.get_zone(siris.settings.timezone), m.group("what").strip()
    e = one(siris, conversation_id, what, "event", now=now)
    if e is None:
        ahead = [x for x in siris.calendar.events_between(now, now + diary.SOON) if x.get("start") and len(str(x["start"])) > 10 and diary._start(x, zone) > now]  # type: ignore[union-attr]  # noqa: SLF001
        if re.fullmatch(r"(?:my |the )?next (?:meeting|appointment|event)", what, re.I):
            e = min(ahead, key=lambda x: diary._start(x, zone), default=None)  # noqa: SLF001
        elif not re.fullmatch(_IT, what, re.I):
            rows = diary._which([x for x in diary._events(siris, what, now, conversation_id) if len(str(x["start"])) > 10])  # noqa: SLF001
            e = rows[0] if len(rows) == 1 else None
    if e is None:
        return _before_day(siris, m, now)
    if len(str(e["start"])) == 10:
        return None
    said = re.sub(r"^one ", "1 ", re.sub(r"^two ", "2 ", (m.group("len") or "15 minutes").strip().lower()))
    span = change._span(said)  # noqa: SLF001
    if span is None:
        return None
    begins = diary._start(e, zone)  # noqa: SLF001
    at = ((begins.astimezone(zone) - timedelta(days=span[0])).astimezone(UTC) - span[1])
    if at <= now:
        return None
    title, there = str(e["summary"]).strip(), at.astimezone(zone)
    starts = _clock(begins.astimezone(zone))
    when = dated._said_at(at, now, zone)  # noqa: SLF001
    return QuickPlan("set_reminder", {"message": f"{title} at {starts}" + (f", {e['location']}" if e.get("location") else ""), "at": there.strftime("%Y-%m-%dT%H:%M")},
                     f"Okay, I'll remind you {when}: {title} is at {starts}.")


def _before_day(siris: "SirisAI", m: re.Match[str], now: datetime) -> "QuickPlan | None":
    """"Remind me the day before Jo's birthday", "...a week before the power bill's due" (4.119.0): at 9 in the morning."""
    from app.cortex import change, dated, facts, owing
    from app.cortex.quick import QuickPlan

    what, said = m.group("what").strip(), re.sub(r"^the (?=day|week)", "a ", (m.group("len") or "a day").strip(), flags=re.I)
    said = re.sub(r"^one ", "1 ", re.sub(r"^two ", "2 ", said.lower()))
    zone, days = clock.get_zone(siris.settings.timezone), change._span(said)  # noqa: SLF001
    if days is None or not days[0] or days[1]:
        return None
    on, title = None, ""
    if who := re.fullmatch(r"(?:my )?([\w -]+?)(?:'s|s') (?:birthday|bday)", what, re.I):
        person = facts._known(siris, who.group(1)) if siris.tools.get("people_upcoming") is not None else None  # noqa: SLF001
        if person and person.get("days_to_birthday") is not None:
            on, title = now.astimezone(zone).date() + timedelta(days=int(person["days_to_birthday"])), f"{person['name']}'s birthday"
    elif bill := re.fullmatch(r"(?:the |my )?([\w'& -]+?) (?:bill|renewal)(?:(?:'s| is) due)?", what, re.I):
        due = [b for b in owing.named(siris, bill.group(1)) if b.get("due_date")]
        if len(due) == 1:
            on, title = date.fromisoformat(str(due[0]["due_date"])[:10]), f"{due[0]['service']} bill due"
    if on is None:
        return None
    at = datetime(on.year, on.month, on.day, 9, tzinfo=zone) - timedelta(days=days[0])
    if at.astimezone(UTC) <= now:
        return None
    return QuickPlan("set_reminder", {"message": f"{title} on {on:%A %-d %B}", "at": at.strftime("%Y-%m-%dT%H:%M")},
                     f"Okay, I'll remind you {dated._said_at(at.astimezone(UTC), now, zone)}: {title} on {on:%A %-d %B}.")  # noqa: SLF001


def _reply(siris: "SirisAI", conversation_id: str | None, m: re.Match[str], now: datetime) -> "QuickPlan | None":
    from app.cortex.quick import QuickPlan

    if siris.tools.get("email_draft_reply") is None:
        return None
    which, body = m.group("which"), (m.group("body") or m.group("body2")).strip()
    e = one(siris, conversation_id, which or "it", "email", now=now)
    if e is None and (m.group("body2") or not which or re.fullmatch(WHICH, which, re.I) or re.match(r"(?:the|my|a|an|this|everyone|all|them|him|her)\b", which, re.I)):
        return None
    if len(body.split()) < 1 or re.match(r"(?:something|a (?:nice|polite|short)|an? \w+ reply|thanks? (?:them|him|her))\b", body, re.I):   # that's asking for one to be written
        return None
    body = body[0].upper() + body[1:]
    body += "" if body[-1] in ".!?" else "."
    who = (str(e.get("who") or _person(e)) if e else str(which)).strip()
    who = who.title() if who.islower() else who
    return QuickPlan("email_draft_reply", {"uid": str(e["uid"]) if e else str(which), "body": body}, f"I've put a reply to {who} in your drafts: \"{body}\" It hasn't been sent.")


def command(siris: "SirisAI", conversation_id: str | None, text: str, as_said: str = "", now: datetime | None = None) -> "QuickPlan | None":
    """`text` as app/cortex/spoken.py's `tidy` leaves it; `as_said`, before that: a reply keeps its "thanks"."""
    from app.cortex.quick import QuickPlan

    now = now or datetime.now(UTC)
    if (m := _ONCE_MORE.match(text)) and (said := _once_more(siris, conversation_id, m.group("when"), now)) is not None:
        return said
    if m := _BEFORE.match(text):
        return _before(siris, conversation_id, m, now)
    if m := _REPLY.match(as_said.strip()) or _REPLY.match(text):
        return _reply(siris, conversation_id, m, now)
    if (m := _ARRIVED.match(text)) and siris.tools.get("parcel_done") is not None and (p := one(siris, conversation_id, m.group("which"), "parcel", now=now)):
        return QuickPlan("parcel_done", {"parcel_id": p["id"]}, f"Good, I've stopped tracking {p['label']}.")
    if (m := _TICK.match(text)) and siris.tools.get("home_assistant_complete_todo_item") is not None:
        had, which = told(siris, conversation_id, now), m.group("which") or m.group("which2")
        if had is None or had.kind != "todo":
            return None
        found = pick(siris, had, which)
        if not found:
            wanted = set(re.findall(r"\w+", which.lower())) - {"the", "my", "some"}
            found = [i for i in had.items if i["name"].lower() == which.lower()] or [i for i in had.items if wanted and wanted <= set(re.findall(r"\w+", i["name"].lower()))]
        if len(found) == 1:
            return QuickPlan("home_assistant_complete_todo_item", {"item": found[0]["name"], "list_name": found[0]["list"]}, f"Ticked off {found[0]['name']}.")
    return None


__all__ = ["Told", "WHICH", "command", "filled", "label", "one", "pick", "question", "told", "words_of"]
