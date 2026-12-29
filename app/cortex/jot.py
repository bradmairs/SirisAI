"""Timers, reminders and lists without the model (4.87.0).

"Set a ten minute timer for the pasta", "how long left?", "remind me to call mum at 5pm", "add milk and eggs to the
shopping list". They're the same tools the model uses (`set_reminder`, `home_assistant_add_todo_item`), with the time and
the item read from the words. Another day, a repeat, an alarm and a snooze are app/cortex/dated.py's; a condition goes to
the model.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock
from app.cortex import dated, later
from app.cortex.clarify import Option, Question

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan

_PIECE = r"(?:\d{1,3}|an?|half an) ?-?(?:seconds?|secs?|minutes?|mins?|hours?|hrs?)"
LENGTH = rf"{_PIECE}(?: and a half)?(?:(?: and|,)? {_PIECE})?"
_TIMER = [re.compile(p, re.I) for p in (
    rf"^(?:(?:set|start|put on|give me|make)(?: me)? )?(?:an? |the |another )?(?P<len>{LENGTH})(?: long)? timer(?: for (?:the |my )?(?P<what>.+))?$",
    rf"^(?:(?:set|start|put on|give me|make)(?: me)? )?(?:an? |the |another )?(?:(?P<what>[\w']+(?: [\w']+)?) )?timer(?: for| of|:)? (?P<len>{LENGTH})(?: for (?:the |my )?(?P<what2>.+))?$",
    rf"^(?:(?:set|start|put on|give me|make)(?: me)? )?(?:an? |the |another )?(?P<len>{LENGTH}) (?P<what>[\w']+(?: [\w']+)?) timer$",   # "a 10 minute pasta timer"
    rf"^(?:set|start|put on) (?:me )?(?:an? |another )?timer for (?:the |my )?(?P<what>[\w' ]+?)(?: for| of|,)? (?P<len>{LENGTH})$",   # 4.103.0
    rf"^(?:(?:set|start|put on|give me|make)(?: me)? )?(?:an? |the |another )?(?P<len>{LENGTH})(?: long)? timer (?:called|named|labelled) (?:the |my )?(?P<what>[\w' ]+)$",   # 4.137.0
    rf"^(?:set|start|put on) (?:me )?(?:an? |another )?timer (?:called|named|labelled) (?P<what>[\w' ]+?)(?: for| of|,)? (?P<len>{LENGTH})$",
    rf"^(?:time|(?:set|start) (?:a )?time(?:r)? (?:for|of)) (?P<len>{LENGTH})$")]   # "set a time for 10 minutes", as it's often heard
_LEFT = re.compile(r"^(?:how (?:long|much time)(?:'s| is| has| have)?(?: i)?(?: got)?(?: left| to go)(?: (?:on|for) (?:the |my )?(?P<what>.+?)(?: timers?)?)?|(?:check|how's) (?:the |my )?(?P<what2>.*?) ?timers?)$", re.I)
_CANCEL = re.compile(r"^(?:cancel|stop|clear|delete|remove|get rid of|turn off) (?:the |my |that )?(?:(?P<what>.+?) )?(?P<kind>timer|reminder)(?: (?:to|about|for) (?P<what2>.+))?$", re.I)
_REMIND = re.compile(r"^remind me (?P<rest>.+)$", re.I)
_ANOTHER_DAY = re.compile(r"\b(?:mon|tues|wednes|thurs|fri|satur|sun)days?\b|\b(?:tomorrow|tonight|next|this (?:week|month|morning|afternoon|evening)|the \d|\d(?:st|nd|rd|th))\b|"
                          r"\b(?:january|february|march|april|june|july|august|september|october|november|december)\b", re.I)
_ADD = re.compile(r"^(?:add|put|stick|chuck|pop) (?P<items>.+?) (?:to|on|onto|in) (?:the |my |our )?(?:(?P<name>[\w' \-]+?) )?list$", re.I)
_OFF_LIST = re.compile(r"^(?:take|tick|cross|mark|remove|check) (?:off )?(?P<item>.+?)(?: (?:off|from|as done on)(?: of)?) (?:the |my |our )?(?:(?P<name>[\w' \-]+?) )?list$", re.I)
_TOGETHER = ({"salt", "pepper"}, {"mac", "cheese"}, {"macaroni", "cheese"}, {"fish", "chips"}, {"ham", "cheese"}, {"half", "half"}, {"bread", "butter"},
             {"oil", "vinegar"}, {"shampoo", "conditioner"}, {"cookies", "cream"}, {"peanut", "jelly"})
_APART = ({"ham", "cheese"}, {"bread", "butter"}, {"oil", "vinegar"}, {"shampoo", "conditioner"})   # 4.137.0: two things to buy, unless it's a bread and butter pudding
TIMER_DONE = "Timer finished"


def length(text: str) -> timedelta | None:
    total = timedelta()
    for n, unit in re.findall(r"(\d{1,3}|half an|an?) ?-?(second|sec|minute|min|hour|hr)", text.lower()):
        size = {"s": timedelta(seconds=1), "m": timedelta(minutes=1), "h": timedelta(hours=1)}[unit[0]]
        total += size / 2 if n == "half an" else size * (int(n) if n.isdigit() else 1)
        if " and a half" in text.lower():
            total += size / 2
    return total or None


def spoken(span: timedelta) -> str:
    seconds = max(0, round(span.total_seconds()))
    if seconds >= 600:
        seconds = round(seconds / 60) * 60
    hours, minutes, seconds = seconds // 3600, seconds % 3600 // 60, seconds % 60
    said = [f"{n} {word}{'' if n == 1 else 's'}" for n, word in ((hours, "hour"), (minutes, "minute"), (seconds, "second")) if n]
    return " and ".join(said[:2]) or "a moment"


def _clock(at: datetime, zone: Any) -> str:
    return at.astimezone(zone).strftime("%-I:%M %p").replace("AM", "am").replace("PM", "pm")


def _timer(siris: "SirisAI", text: str, now: datetime) -> "QuickPlan | None":
    from app.cortex.quick import QuickPlan

    m = next((m for shape in _TIMER if (m := shape.match(text))), None)
    span = length(m.group("len")) if m else None
    if m is None or span is None or not timedelta(seconds=10) <= span <= timedelta(hours=24):
        return None
    what = next((v for k, v in m.groupdict().items() if k.startswith("what") and v), "").strip()
    if set(what.lower().split()) & {"rest", "sleep"}:   # the gym's own, and a TV's
        return None
    message = f"{what[0].upper()}{what[1:]} timer finished" if what else TIMER_DONE
    the = "the " if re.search(rf"\bfor the {re.escape(what)}\b", text, re.I) else ""
    until = _clock(now + span, clock.get_zone(siris.settings.timezone))
    return QuickPlan("set_reminder", {"message": message, "in_minutes": round(span.total_seconds() / 60, 3)},
                     f"Okay, {spoken(span)}{f' for {the}{what}' if what else ''}, until {until}.")


def _remind(siris: "SirisAI", text: str, now: datetime) -> "QuickPlan | None":
    from app.cortex.quick import QuickPlan

    m = _REMIND.match(text)
    if m is None or later._CONDITION.search(re.sub(r"\bin the (?:morning|evening)\b", "", m.group("rest"))):  # noqa: SLF001
        return None
    rest, zone = m.group("rest"), clock.get_zone(siris.settings.timezone)
    how = re.match(r"^(to|about|that) (.+)$", rest, re.I)
    if how:
        when, word, time_said = later.split_time(how.group(2), now, zone), how.group(1), how.group(2)
    else:
        parted = re.match(r"^(.+?),? (to|about|that) (.+)$", rest, re.I)
        if parted is None:
            return None
        when, word, time_said = later.split_time(f"{parted.group(3)} {parted.group(1)}", now, zone), parted.group(2), parted.group(1)
    if when is None or when.kind == "for" or not when.rest or _ANOTHER_DAY.search(when.rest) or re.search(r"\b(?:at|in) \d", when.rest):
        return None
    local = when.at.astimezone(zone)
    if when.kind == "at" and local.hour < 6 and not re.search(r"\d ?[ap]\.?m|midnight|0\d:|tonight|morning", time_said, re.I):
        return None   # "at 3", said in the evening: which one?
    if dated.nothing_said(when.rest):
        return None
    what = when.rest[0].upper() + when.rest[1:]
    yours = re.sub(r"\bmy\b", "your", re.sub(r"\bi'm\b", "you're", when.rest, flags=re.I), flags=re.I)
    arguments: dict[str, Any] = {"message": what}
    if when.kind == "in":
        arguments["in_minutes"] = round((when.at - now).total_seconds() / 60, 3)
    else:
        arguments["at"] = local.strftime("%Y-%m-%dT%H:%M")
    return QuickPlan("set_reminder", arguments, f"Okay, I'll remind you {word} {yours} {later.said_when(when.at, now, zone)}.")


def _due(r: dict[str, Any]) -> datetime:
    at = datetime.fromisoformat(str(r["due_at"]).replace("Z", "+00:00"))
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def _is_timer(r: dict[str, Any]) -> bool:
    return bool(re.search(r"\btimer\b", str(r.get("message") or ""), re.I))


def _named(rows: list[dict[str, Any]], what: str) -> list[dict[str, Any]]:
    words = set(re.findall(r"\w+", what.lower())) - {"the", "my", "a"}
    return [r for r in rows if words <= set(re.findall(r"\w+", str(r["message"]).lower()))]


def timers_left(rows: list[dict[str, Any]], what: str = "", now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    running = [r for r in rows if _is_timer(r) and _due(r) > now]
    if not running:
        return "There's no timer running."
    chosen = _named(running, what) or running
    # 4.121.0: "how long on the oven?" with only a pasta timer going isn't the pasta's answer.
    said, none = [], f"There's no {what.lower()} timer. " if what and not _named(running, what) and len(what.split()) <= 3 else ""
    for r in chosen[:5]:
        name = re.sub(r"\s*timer(?: finished| done| is up)?\W*$", "", str(r["message"]), flags=re.I).strip()
        said.append(f"{spoken(_due(r) - now)} left{f' on the {name.lower()} timer' if name else ''}")
    text = "; ".join(said)
    return f"{none}{text[0].upper()}{text[1:]}."


def _cancel(siris: "SirisAI", text: str) -> "QuickPlan | Question | None":
    from app.cortex import change
    from app.cortex.quick import QuickPlan
    from app.reminders import apple

    m = _CANCEL.match(text)
    if m is None or siris.tools.get("cancel_reminder") is None:
        return None
    timer, what = m.group("kind").lower() == "timer", (m.group("what") or m.group("what2") or "")
    rows = _named([r for r in siris.reminders.list_pending() if _is_timer(r) == timer], what)
    if not rows and not timer and what:   # it's in Apple Reminders, where tasks.py deletes it
        there = _named(apple.rows(siris), what)
        return change.cancelled(siris, there[0]) if len(there) == 1 else None
    if not 1 <= len(rows) <= 5:
        return None

    def one(r: dict[str, Any]) -> "QuickPlan":
        name = re.sub(r"\s+finished$", "", str(r["message"]))
        return QuickPlan("cancel_reminder", {"reminder_id": r["id"]}, "Okay, the timer's cancelled." if timer and name == "Timer" else f"Okay, cancelled: {name}.")

    if len(rows) == 1:
        return one(rows[0])
    zone = clock.get_zone(siris.settings.timezone)
    if len({r["message"] for r in rows}) < len(rows) and not timer:   # 4.90.2: one name, so the day tells them apart
        from app.cortex import dated

        now = datetime.now(UTC)
        names = [f"{r['message']} {dated._said_at(_due(r), now, zone)}{', ' + str(r['repeats']) if r.get('repeats') else ''}" for r in rows]  # noqa: SLF001
        return Question([Option(n, (p := one(r)).tool, p.arguments, p.reply) for n, r in zip(names, rows, strict=True)],
                        text=f"Which one: {'; '.join(names[:-1])}; or {names[-1]}?")
    return Question([Option(f"{re.sub(r' finished$', '', str(r['message']))} at {_clock(_due(r), zone)}", (p := one(r)).tool, p.arguments, p.reply) for r in rows])


_ALONE = frozenset("""milk eggs bread butter cheese bananas apples onions potatoes carrots tomatoes yoghurt yogurt coffee tea sugar flour rice pasta cereal juice chicken mince
    sausages bacon ham lettuce cucumber cucumbers avocados garlic ginger lemons limes oranges mushrooms broccoli spinach salt pepper chips biscuits chocolate nappies tissues
    toothpaste shampoo soap detergent cream honey oats fish salmon beans corn peas beer wine water""".split())
_PAIRS = frozenset("""milk chocolate|bread flour|chicken sausages|garlic bread|garlic butter|coffee beans|chicken mince|rice milk|butter chicken|chocolate milk|chocolate biscuits|chocolate chips|tea biscuits
    |cheese biscuits|chicken salt|garlic salt|ginger beer|ginger tea|chocolate cereal|rice flour|corn chips|oats milk|butter beans|sugar water|fish sausages|chicken bacon|corn flour|butter biscuits
    |ginger biscuits|cream cheese|salt water|chicken chips|fish chips""".replace("\n", "").replace("    ", "").split("|"))


def _run_together(piece: str) -> list[str]:
    """"milk eggs" -> milk, eggs (4.106.0): speech has no commas. Only words that are each a thing by themselves."""
    words = piece.split()
    low = [w.lower() for w in words]
    if len(words) < 2 or not set(low) <= _ALONE or len(words) == 2 and (" ".join(low) in _PAIRS or not (low[0].endswith("s") or low[0] in ("milk", "bread"))):
        return [piece]
    out, i = [], 0
    while i < len(words):
        n = 2 if " ".join(low[i:i + 2]) in _PAIRS else 1
        out.append(" ".join(words[i:i + n]))
        i += n
    return out


def items(text: str) -> list[str]:
    """"milk, eggs and salt and pepper" -> milk, eggs, salt and pepper."""
    pieces = [p.strip() for p in re.split(r", (?:and )?", text) if p.strip()]
    out: list[str] = []
    for p in pieces:
        halves = p.split(" and ")
        i = 0
        while i < len(halves):
            if i + 1 < len(halves) and {halves[i].lower().split(" of ")[-1], halves[i + 1].lower()} in _APART:
                out += [halves[i], halves[i + 1]]
                i += 2
            elif i + 1 < len(halves) and any({halves[i].split()[-1].lower(), halves[i + 1].split()[0].lower()} == pair or
                                           (len(pair) == 1 and halves[i].lower() == halves[i + 1].lower()) for pair in _TOGETHER):
                out.append(f"{halves[i]} and {halves[i + 1]}")
                i += 2
            else:
                out.append(halves[i])
                i += 1
    return [re.sub(r"^(?:some|a|an|the|more) (?=\w)(?!(?:dozen|couple|few|kilo|bit)\b)", "", i.strip(), flags=re.I) for piece in out for i in _run_together(piece) if i.strip()]


def the_list(siris: "SirisAI", name: str | None) -> tuple[str, str] | None:
    """(entity_id, name) of the one list meant."""
    from app.cortex import clarify

    lists = [s for s in clarify.states(siris) if s["entity_id"].startswith("todo.") and s.get("state") != "unavailable"]
    if name:
        lists = clarify.matching(lists, re.sub(r"^(?:grocery|groceries)$", "shopping", name.strip(), flags=re.I), ("todo",)) or clarify.matching(lists, name, ("todo",))
    if len(lists) > 1 and name and re.fullmatch(r"(?:the |my |our )?(?:shopping|grocery|groceries)(?: list)?", name.strip(), re.I):
        from app.household import usuals

        lists = [s for s in lists if s["entity_id"] == usuals._the_list(siris)]   # 4.136.0: two shopping lists: the one it's set to use  # noqa: SLF001
    return (lists[0]["entity_id"], clarify.label(lists[0])) if len(lists) == 1 else None


def _on_list(label: str) -> str:
    return f"the {label}" if label.lower().endswith("list") else f"the {label} list"


def _add(siris: "SirisAI", text: str) -> "later.Several | QuickPlan | None":
    from app.cortex.quick import QuickPlan

    m = _ADD.match(text)
    if m is None or siris.tools.get("home_assistant_add_todo_item") is None:
        return None
    where, wanted = the_list(siris, m.group("name")), items(m.group("items"))
    if where is None or not 1 <= len(wanted) <= 12 or {w.lower() for w in wanted} & {"it", "that", "this", "them", "those", "these"}:
        return None
    said = _will_add(siris, where, wanted)
    steps = [QuickPlan("home_assistant_add_todo_item", {"item": w[0].upper() + w[1:], "list_name": where[0]}, said) for w in wanted]
    if len(steps) == 1:
        return steps[0]
    return later.Several(steps, said)


def _will_add(siris: "SirisAI", where: tuple[str, str], wanted: list[str]) -> str:
    """What adding them will come to: some may be on it already, and "2 litres of milk" changes "milk" (4.136.0)."""
    from app.household import shop, usuals

    client = getattr(siris.tools.get("home_assistant_add_todo_item"), "_client", None)
    new, there, more = [], [], []
    for w in wanted:
        found = shop.already(client, where[0], w) if client is not None else None
        if found is None:
            new.append(w)
        elif usuals.many(w) in (usuals.many(str(found["summary"])), (1.0, "")):
            there.append(str(found["summary"]))
        else:
            more.append(f"{shop._small(str(found['summary']).strip())} {'are' if shop.many(str(found['summary'])) else 'is'} now {w}")  # noqa: SLF001
    the = _on_list(where[1])
    said = [f"Added {shop.join(new)} to {the}"] if new else []
    if there:
        are = "is" if len(there) == 1 and not shop.many(there[0]) else "are"
        said.append(f"{shop.join(there)} {are} on it already" if new else f"{shop.join(there)} {are} on {the} already")
    said += more
    return ". ".join(s[0].upper() + s[1:] for s in said) + "."


def _tick(siris: "SirisAI", text: str) -> "QuickPlan | None":
    from app.cortex.quick import QuickPlan

    m = _OFF_LIST.match(text)
    client = getattr(siris.tools.get("home_assistant_complete_todo_item"), "_client", None)
    where = the_list(siris, m.group("name")) if m else None
    if m is None or client is None or where is None:
        return None
    wanted = re.sub(r"^(?:the|my|our) ", "", m.group("item").lower().strip())
    there = [str(i.get("summary") or i.get("item") or "") if isinstance(i, dict) else str(i) for i in client.get_todo_items(where[0], status="needs_action")]
    hits = [t for t in there if t.lower() == wanted] or [t for t in there if set(wanted.split()) <= set(t.lower().split())]
    if len(hits) != 1:
        return None
    return QuickPlan("home_assistant_complete_todo_item", {"item": hits[0], "list_name": where[0]}, f"Ticked {hits[0]} off {_on_list(where[1])}.")


_TAG = re.compile(r"^(?:tag|mark) (?:last night|(?P<today>today|tonight)|yesterday|my sleep) (?:as|with|for) (?P<tag>.+)$|"
                  r"^(?:add|log|tag|mark) (?P<tag2>.+?)(?: tag)? (?:to|for|as a tag for|on) (?:last night|(?P<today2>today|tonight)|yesterday|my sleep)(?:'s)?(?: sleep| tags)?$|"
                  r"^(?:i (?:had|was|took|felt|got|wore|used|slept with)|my) (?P<tag3>.+?)(?: before bed| to bed)? (?:last night|yesterday)$|"
                  r"^i(?:'ve)? (?P<tag4>w[ao]ken?(?: up)? with (?:a |an )?(?:\w+ )?(?:headache|migraine))(?: (?:this morning|today|again))?$", re.I)   # 4.105.1
_BUDS = re.compile(r"^(?:(?P<no>i (?:didn't|did not|haven't|forgot to|won't|will not|am not)(?: be)? (?:wear(?:ing)?|us(?:e|ing)|put(?:ting)?(?: in)?|have|sleep(?:ing)? with|go(?:ing)? to bed with)|"
                   r"i'm not (?:wearing|using|putting in|sleeping with|going to bed with)|i (?:slept|went to bed) without|i'm (?:sleeping|going to bed) without|i forgot|no)|"
                   r"i (?:wore|used|had|slept with|put in)|i'm wearing)(?: (?:my|the|any))? (?:(?:bose|ozlo) )?sleep ?buds(?: in)?(?: (?:last night|yesterday|(?P<today>tonight)))?$", re.I)   # 4.121.1


def _tagging(found: list[tuple[str, bool]], night: str, where: dict[str, Any]) -> "Several | QuickPlan":
    """One step for each tag, and what's said when they've all worked."""
    from app.cortex.later import Several
    from app.cortex.quick import QuickPlan
    from app.health import sleep_tags

    steps = [QuickPlan("health_sleep_tag", {"tag": k, **({} if yes else {"on": False}), **where}, f"Okay, {sleep_tags.label(k).lower()} is {'tagged' if yes else 'off'}.") for k, yes in found]
    if any(yes for _, yes in found):
        reply = f"Okay, {night} is tagged: {', '.join(('' if yes else 'not ') + sleep_tags.label(k).lower() for k, yes in found)}."
    else:
        reply = f"Okay, {night} counts as one without: {', '.join(sleep_tags.label(k).lower() for k, _ in found)}."
    if len(steps) == 1:
        steps[0].reply = reply
        return steps[0]
    return Several(steps, reply)


def _tag_earlier(siris: "SirisAI", text: str) -> "Several | QuickPlan | None":
    """"Tag Saturday night as alcohol", "take stressed off Tuesday" (4.135.0), and more than one at once (NEXT_VERSION)."""
    from app.cortex import tagged
    from app.health import overview, sleep_tags

    m = re.match(rf"^(?:tag|mark) (?P<w>{tagged.WHEN})(?:'s)?(?: night| evening)? (?:as|with) (?P<t>.+)$|^(?:add|put|(?P<off>take|remove)) (?P<t2>.+?)(?: tags?)? (?:to|on|off|from) (?P<w2>{tagged.WHEN})(?:'s)?(?: (?:night|evening|sleep|tags)(?:'s)?(?: tags| sleep)?)$", text, re.I)
    if m is None or siris.tools.get("health_sleep_tag") is None:
        return None
    found, on = sleep_tags.several(m.group("t") or m.group("t2"), not m.group("off")), tagged.evening(m.group("w") or m.group("w2"), overview.today(siris))
    if found is None or on is None:
        return None
    return _tagging(found, f"the night of {on:%A} {on.day} {on:%B}", {"date": on.isoformat()})


_TAGS = re.compile(r"^(?:tag|mark) (?P<w>last night|yesterday|today|tonight|my sleep) (?:as|with|for) (?P<a>.+)$|^(?:add|put|log|set) (?:the |a |my )?(?:sleep )?tags? (?:for |of )?(?P<b>.+?)(?: (?:to|for|on) (?P<w2>last night|yesterday|today|tonight|my sleep))?$|"
                   r"^(?:add|put|log) (?P<c>.+?) as (?:a )?(?:sleep )?tags?(?: (?:to|for|on) (?P<w3>last night|yesterday|today|tonight|my sleep))?$|^(?:sleep )?tags? (?P<d>.+?) (?:to|for|on) (?P<w4>last night|yesterday|today|tonight|my sleep)$", re.I)


_TAG_OFF = re.compile(r"^(?:take|remove|delete|clear) (?P<t>.+?)(?: tags?)? (?:off|from) (?P<w>last night|yesterday|today|tonight|my sleep)(?:'s)?(?: sleep| tags?| sleep tags?)?$|"
                      r"^(?:untag|unmark) (?P<w2>last night|yesterday|today|tonight|my sleep) (?:as|with) (?P<t2>.+)$", re.I)


def _tags(siris: "SirisAI", text: str) -> "Several | QuickPlan | None":
    """"Tag last night with no Sleepbuds and woke with a headache", "add the sleep tag stressed" (4.137.3): these went to the
    model, which wrote the calls out as its answer. "Take alcohol off last night" (NEXT_VERSION) went to it too, and it took it off Sunday."""
    from app.health import sleep_tags

    m, off = _TAGS.match(text), _TAG_OFF.match(text)
    if (m or off) is None or siris.tools.get("health_sleep_tag") is None:
        return None
    if m:
        said, when = next(m.group(k) for k in "abcd" if m.group(k)), next((m.group(k) for k in ("w", "w2", "w3", "w4") if m.group(k)), "last night")
    else:
        said, when = off.group("t") or off.group("t2"), off.group("w") or off.group("w2")
    today = when.lower() in ("today", "tonight")
    found = sleep_tags.several(said, bool(m))
    return _tagging(found, "today" if today else "last night", {"today": True} if today else {}) if found else None


def _tag(siris: "SirisAI", text: str) -> "QuickPlan | None":
    """"Tag last night as busy mind", "I had a blocked nose last night" (4.93.0, app/health/sleep_tags.py)."""
    from app.cortex.quick import QuickPlan
    from app.health import sleep_tags

    if (b := _BUDS.match(text)) and siris.tools.get("health_sleep_tag") is not None:
        when = "tonight" if b.group("today") else "last night"
        return QuickPlan("health_sleep_tag", {"tag": "no_sleepbuds", **({} if b.group("no") else {"on": False}), **({"today": True} if b.group("today") else {})},
                         f"Okay, {when} is tagged: no Sleepbuds." if b.group("no") else f"Okay, {when} counts as one with your Sleepbuds in.")
    m = _TAG.match(text)
    said = next((v for k in ("tag", "tag2", "tag3", "tag4") if m and (v := m.group(k))), "")
    found = sleep_tags.meant(said) if said else None
    if found and not found[1]:   # "tag last night with sleepbuds"
        return _tag(siris, f"I wore my sleepbuds {'tonight' if m and (m.group('today') or m.group('today2')) else 'last night'}")
    key = found[0] if found else None
    if key is None or siris.tools.get("health_sleep_tag") is None:
        return None
    today = bool(m and (m.group("today") or m.group("today2")))
    return QuickPlan("health_sleep_tag", {"tag": key, **({"today": True} if today else {})}, f"Okay, {'today' if today else 'last night'} is tagged: {sleep_tags.label(key).lower()}.")


_CLEAR = re.compile(r"^(?:clear(?: out)?|empty|wipe|tick (?:off )?everything (?:off|on)|clear everything (?:off|from)) (?:the |my |our )?(?:(?P<name>[\w' \-]+?) )?list$", re.I)


def _clear(siris: "SirisAI", text: str) -> "QuickPlan | None":
    """"Clear the shopping list" (4.93.0): asked about first, since it can't be put back in one go."""
    from app.cortex.quick import QuickPlan

    m = _CLEAR.match(text)
    where = the_list(siris, m.group("name")) if m else None
    if where is None or siris.tools.get("home_assistant_clear_todo_list") is None:
        return None
    return QuickPlan("home_assistant_clear_todo_list", {"list_name": where[0]}, f"Done, {_on_list(where[1])} is clear.")


def plan(siris: "SirisAI", text: str, now: datetime | None = None) -> "QuickPlan | later.Several | Question | None":
    """`text` as app/cortex/spoken.py's `tidy` leaves it."""
    now = now or datetime.now(UTC)
    if siris.tools.get("set_reminder") is not None and (found := _timer(siris, text, now) or _remind(siris, text, now)):
        return found
    if found := dated.plan(siris, text, now):   # 4.89.0: another day, every week, an alarm, a snooze
        return found
    return _cancel(siris, text) or _add(siris, text) or _tick(siris, text) or _clear(siris, text) or _tag(siris, text) or _tag_earlier(siris, text) or _tags(siris, text)


__all__ = ["items", "length", "plan", "the_list", "timers_left"]
