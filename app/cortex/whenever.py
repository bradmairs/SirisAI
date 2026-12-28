"""When this happens, do that (4.94.0).

"When Sam gets home, turn on the hall light", "turn off the heater when the hallway gets to 21", "tell me when the
washing machine finishes", "if the garage door is open for 10 minutes, tell me". The words are turned into one plain
test on Home Assistant here, so a small model doesn't have to; what isn't understood in full goes to the model as before.

These happen once: the next time it's so, within a week. They're kept with the things for later (app/cortex/later.py), so
"what's planned?" lists them, "cancel" stops them, and what needs an OK can't be left to happen by itself. A thing that
should happen every time is a Home Assistant automation instead, which runs without SirisAI and is asked about first.

`check` runs every 15 seconds while anything is waiting. A test has to go from not so to so: "when Sam gets home" with
Sam at home is the next time. Home Assistant forgets when things changed as it restarts, so what counts is what was seen
here; something that came and went between two looks is found in its history.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock, passing, plain_errors

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan

logger = logging.getLogger(__name__)

KEY = "later:when"
MOST = 30
KEEP = timedelta(days=7)
LATE = timedelta(minutes=10)      # it happened this long ago, while SirisAI was off: say so, don't do it
BLIND_AFTER = timedelta(hours=1)
RUNNING_W = 5                     # a machine on a smart plug is using more than this
RUNNING_FOR = 2                   # and has finished once it's been under it for this many minutes
_UNKNOWN = (None, "", "unavailable", "unknown")


# ---- the test ----

def _value(state: dict[str, Any], attribute: str | None) -> Any:
    return (state.get("attributes") or {}).get(attribute) if attribute else state.get("state")


def _one(test: dict[str, Any], state: dict[str, Any] | None) -> bool | None:
    now = _value(state, test.get("attribute")) if state else None
    if now in _UNKNOWN or state is None or state.get("state") in _UNKNOWN:
        return None
    if test.get("is"):
        return str(now) in test["is"]
    if test.get("not"):
        return str(now) not in test["not"]
    try:
        n = float(now)
    except (TypeError, ValueError):
        return None
    return n >= test["above"] if test.get("above") is not None else n <= test["below"]


def so(test: dict[str, Any], states: dict[str, dict[str, Any] | None]) -> bool | None:
    """Whether it's so now; None when it can't be told."""
    each = [_one(test, states.get(e)) for e in test["entities"]]
    if test.get("any"):
        return True if True in each else None if None in each else False
    return False if False in each else None if None in each else True


def _since(test: dict[str, Any], states: dict[str, dict[str, Any] | None], now: datetime) -> datetime:
    """When it became so, by Home Assistant's own clock (for "open for 10 minutes")."""
    at = []
    for e in test["entities"]:
        try:
            at.append(datetime.fromisoformat(str((states.get(e) or {})["last_changed"]).replace("Z", "+00:00")))
        except (KeyError, ValueError):
            return now
    return min(max(at), now)


# ---- kept until it happens ----

def waiting(siris: "SirisAI") -> list[dict[str, Any]]:
    return list(siris.state.get(KEY) or [])


def _client(siris: "SirisAI") -> Any:
    client = getattr(siris.tools.get("home_assistant_get_state"), "_client", None)
    if client is None:
        raise RuntimeError("Home Assistant isn't set up.")
    return client


def _look(client: Any, tests: list[dict[str, Any]]) -> dict[str, dict[str, Any] | None]:
    wanted = {e for t in tests for e in t["entities"]}
    if len(wanted) > 4:   # one request instead of many
        every = {s["entity_id"]: s for s in client.list_states()}
        return {e: every.get(e) for e in wanted}
    return {e: client.get_state_or_none(e) for e in wanted}


def add(siris: "SirisAI", test: dict[str, Any], when: str, steps: list[dict[str, Any]], tell: str = "", what: str = "", now: datetime | None = None, until: str = "") -> dict[str, Any]:
    """`test`: entities with one of is, not, above or below; `for` minutes; `edge` when it mustn't count as so already.
    `steps`: [{"tool", "arguments"}] to do; `tell`: what to say instead, or as well."""
    from app.core.user_context import get_current_user_id
    from app.cortex import later

    now = now or datetime.now(UTC)
    test = {k: v for k, v in test.items() if v not in (None, "", [])}
    if not test.get("entities") or sum(test.get(k) is not None for k in ("is", "not", "above", "below")) != 1:
        raise ValueError("Say what to wait for: the entity, and one of to_state, above or below.")
    if not steps and not tell:
        raise ValueError("Say what to do then: a tool to run, or something to tell you.")
    for s in steps:
        later._checked(siris, s["tool"], s["arguments"])  # noqa: SLF001
    states = _look(_client(siris), [test])
    if missing := [e for e in test["entities"] if states.get(e) is None]:
        raise ValueError(f"There's nothing called {', '.join(missing)} in Home Assistant.")
    already = so(test, states)
    if already and (test.get("above") is not None or test.get("below") is not None) and not test.get("for") and not test.get("edge"):
        seen = _value(states[test["entities"][0]] or {}, test.get("attribute"))
        return {"set": False, "now": seen, "message": f"It's already so: it's {float(seen):g} now. I haven't set anything up."}
    ends = now + KEEP
    if until:   # NEXT_VERSION: "tonight"
        try:
            ends = datetime.fromisoformat(until.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("until is a time, such as 2026-12-31T23:00.") from exc
        ends = min(ends if ends.tzinfo else ends.replace(tzinfo=clock.get_zone(siris.settings.timezone)), now + KEEP)
        if ends <= now:
            raise ValueError("That time has gone.")
    doing = what or tell or steps[0]["tool"].replace("_", " ")
    with later._lock:  # noqa: SLF001
        items = waiting(siris)
        if len(items) >= MOST:
            raise ValueError(f"There are already {MOST} things waiting for something to happen; cancel one first.")
        entry = {"id": (siris.state.get(f"{later.KEY}:last") or 0) + 1, "test": test, "when": when, "steps": steps, "tell": tell, "what": f"{doing} when {when}"[:200], "do": doing[:160],
                 "last": already, "since": _since(test, states, now).isoformat() if already and not test.get("edge") else None,
                 "looked": now.isoformat(), "until": ends.astimezone(UTC).isoformat(), "short": bool(until), "user": get_current_user_id(), "created": now.isoformat()}
        if test.get("any") and test.get("edge"):
            entry["each"] = {x: _one(test, states[x]) for x in test["entities"]}
        siris.state.set(f"{later.KEY}:last", entry["id"])
        siris.state.set(KEY, [*items, entry])
    promise = f"remind you {'' if tell[10:].startswith('about ') else 'to '}{tell[10:]}" if tell.startswith("Reminder: ") else "tell you" if tell else doing
    return {"set": True, "id": entry["id"], "what": entry["what"], "until": entry["until"], "message": f"Okay, I'll {promise} when {when}{f', up to {later.said_when(ends, now, clock.get_zone(siris.settings.timezone)).removeprefix("at ")}' if until else ''}."}


def _came_and_went(client: Any, test: dict[str, Any], states: dict[str, dict[str, Any] | None], looked: datetime, now: datetime) -> bool:
    """A door opened and shut again between two looks."""
    if len(test["entities"]) != 1 or test.get("attribute") or not (test.get("is") or test.get("not")) or test.get("for"):
        return False
    state = states.get(test["entities"][0]) or {}
    try:
        if datetime.fromisoformat(str(state["last_changed"]).replace("Z", "+00:00")) <= looked:
            return False
        points = client.get_history_many([test["entities"][0]], looked, now).get(test["entities"][0], [])
    except Exception:  # noqa: BLE001 - then it's seen next time, or not: nothing is made up
        return False
    return any(at > looked and _one({**test}, {"state": s}) for at, s in points)


def _say(siris: "SirisAI", key: str, title: str, body: str = "", severity: str = "attention") -> None:
    siris.attention.raise_item(key, "alert", title[:200], source="later", severity=severity, body=body)
    if siris.tools.get("notify") is not None:
        try:
            siris.run_tool("notify", {"title": "SirisAI", "message": f"{title}. {body}" if body else title}, trigger="later: you asked to be told")
        except Exception:  # noqa: BLE001 - it's in the feed either way
            logger.info("Couldn't push something that happened", exc_info=True)


def _ago(at: datetime, now: datetime, zone: Any) -> str:
    there, days = at.astimezone(zone), (now.astimezone(zone).date() - at.astimezone(zone).date()).days
    said = f"at {there:%-I:%M %p}".replace("AM", "am").replace("PM", "pm")
    return said if days == 0 else f"yesterday {said}" if days == 1 else f"on {there:%A} {said}"


def _happened(siris: "SirisAI", e: dict[str, Any], at: datetime, now: datetime) -> dict[str, Any]:
    from app.cortex import later

    zone = clock.get_zone(siris.settings.timezone)
    late = now - at > LATE
    key, why = f"later:{e['id']}", None
    if e["steps"] and late:
        why = f"It happened {_ago(at, now, zone)}, when I couldn't look, so I left it."
    for s in [] if why else e["steps"]:
        try:
            later._checked(siris, s["tool"], s["arguments"])  # noqa: SLF001
            siris.run_tool(s["tool"], s["arguments"], trigger=f"later: you asked me to {e['what']}")
        except Exception as exc:  # noqa: BLE001
            said_why = plain_errors.say(exc, s["tool"])[:300] or type(exc).__name__
            if passing.passes(siris, exc, s["tool"], s["arguments"]):   # 4.107.0: it goes on being tried, like something left for a time
                later.try_again(siris, {"id": e["id"], "at": now.isoformat(), "tool": s["tool"], "arguments": s["arguments"], "what": e["what"], "user": e.get("user"),
                                        "created": e.get("created")}, now, said_why)
                continue
            logger.warning("Something to do when something else happened failed", exc_info=True)
            why = said_why
            break
    if why:
        _say(siris, key, f"I didn't {e['do']}", why)
    elif e["tell"]:
        _say(siris, key, e["tell"], f"That was {_ago(at, now, zone)}." if late else "")
    return {"id": e["id"], "what": e["what"], "ok": why is None}


def check(siris: "SirisAI", now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or datetime.now(UTC)
    items = waiting(siris)
    if not items:
        return []
    from app.cortex import later

    client: Any
    states: dict[str, dict[str, Any] | None]
    try:
        client = _client(siris)
        states = _look(client, [e["test"] for e in items])
    except Exception:  # noqa: BLE001 - Home Assistant is away: nothing is known, so nothing has happened
        logger.debug("Couldn't look at what's being waited for", exc_info=True)
        client, states = None, {}
    done: list[tuple[dict[str, Any], datetime]] = []
    over: list[dict[str, Any]] = []
    changed: dict[int, dict[str, Any]] = {}
    for e in items:
        test, looked = e["test"], datetime.fromisoformat(e["looked"])
        is_so = so(test, states) if client is not None else None
        if is_so is None and e.get("each") is not None and any(_one(test, states.get(x)) is not None for x in test["entities"]):
            is_so = False   # one person's phone being off mustn't hide the others
        if datetime.fromisoformat(e["until"]) < now:
            over.append(e)
            continue
        if is_so is None:
            if not e.get("said_blind") and now - looked >= BLIND_AFTER and client is not None:
                changed[e["id"]] = {"said_blind": True}
                siris.attention.raise_item(f"later:{e['id']}:blind", "alert", f"I can't tell when {e['when']}"[:200], source="later", severity="attention",
                                           body=f"Home Assistant hasn't had a reading for over an hour. I'll still {e['do']} once it's back and it happens.")
            continue
        if e.get("each") is not None:   # "someone gets home", with others home already: whoever wasn't and now is
            each = {x: _one(test, states.get(x)) for x in test["entities"]}
            came = [x for x, is_ in each.items() if is_ and e["each"].get(x) is False]
            if came:
                done.append((e, _since({"entities": came[:1]}, states, now) if now - looked > LATE else now))
            else:
                changed[e["id"]] = {"each": {x: e["each"].get(x) if is_ is None else is_ for x, is_ in each.items()}, "looked": now.isoformat(), "said_blind": False}
            continue
        since = datetime.fromisoformat(e["since"]) if e.get("since") else None
        if not is_so:
            since = None
        elif e["last"] is False or (e["last"] is None and not test.get("edge")):
            since = _since(test, states, now) if now - looked > LATE else now
        if is_so and since is not None and now - since >= timedelta(minutes=test.get("for") or 0):
            done.append((e, since + timedelta(minutes=test.get("for") or 0) if now - looked > LATE else now))
            continue
        if not is_so and e["last"] is False and _came_and_went(client, test, states, looked, now):
            done.append((e, now))
            continue
        if e.get("said_blind"):
            siris.attention.resolve_key(f"later:{e['id']}:blind", "Home Assistant can tell again")
        changed[e["id"]] = {"last": is_so, "since": since.isoformat() if since else None, "looked": now.isoformat(), "said_blind": False}
    gone = {e["id"] for e, _ in done} | {e["id"] for e in over}
    with later._lock:  # noqa: SLF001 - taken off the list before anything's done, so nothing happens twice
        still = {e["id"] for e in waiting(siris)}
        siris.state.set(KEY, [{**e, **changed.get(e["id"], {})} for e in waiting(siris) if e["id"] not in gone])
    for e in over:
        if e["id"] in still:
            siris.attention.raise_item(f"later:{e['id']}", "alert", f"I've stopped waiting to {e['what']}"[:200], source="later", severity="info", body="It didn't happen by then." if e.get("short") else "It didn't happen within a week.")
    return [_happened(siris, e, at, now) for e, at in done if e["id"] in still]


def cancel(siris: "SirisAI", which: Any) -> list[dict[str, Any]]:
    from app.cortex import later

    with later._lock:  # noqa: SLF001
        gone = [e for e in waiting(siris) if later._meant(e, which)]  # noqa: SLF001
        if gone:
            ids = {e["id"] for e in gone}
            siris.state.set(KEY, [e for e in waiting(siris) if e["id"] not in ids])
    return gone


# ---- from the words ----

_WHEN = r"(?:when|once|as soon as|the next time|next time|if)"
_TELL = r"(?:tell me|let me know|notify me|alert me|message me|ping me|warn me)"
_FIRST = re.compile(rf"^{_WHEN} (?P<when>.+?)(?:, then |, | then )(?P<do>.+)$", re.I)
_FIRST_BARE = re.compile(rf"^{_WHEN} (?P<when>.+?) (?P<do>(?:{_TELL}|remind me|turn|switch|put|dim|set|play|pause|stop|start|close|run|activate|mute)\b.*)$", re.I)
_LAST = re.compile(rf"^(?P<do>.+?),? {_WHEN} (?P<when>.+)$", re.I)
_EVERY = re.compile(r"^(?:(?:every time|whenever|each time|any time|anytime) (?P<when>.+?)(?:, then |, | then | (?=(?:turn|switch|dim|set|play|pause|stop|close|run|activate)\b))(?P<do>.+)"
                    r"|(?P<do2>.+?),? (?:every time|whenever|each time|any time|anytime) (?P<when2>.+))$", re.I)
_FOR = re.compile(r" (?:for (?:more than |over |longer than |at least )?)(?P<n>\d{1,3}|a|an|half an) (?P<unit>minutes?|mins?|hours?|hrs?)$", re.I)
_PERSON = re.compile(r"^(?P<who>[\w' \-]+?)(?:'s| is| are| has| have)? (?P<how>(?:gets?|got|comes?|arrives?|arrived|back|gets? back|is|are) ?(?:back )?(?:at )?home|home|leaves?(?: (?:home|the house))?|left(?: (?:home|the house))?|goes out|go out|gone out|out)$", re.I)
_NOBODY = re.compile(r"^(?:nobody|no ?one)(?:'s| is) (?:at )?home$|^the house is empty$|^everyone(?:'s| is)? (?:out|gone|has left|leaves?|goes out)(?: (?:home|the house))?$|^everybody(?:'s| is)? (?:out|gone|has left|leaves?|goes out)(?: (?:home|the house))?$|^we(?:'ve)? (?:all )?(?:leave|left|go out)$", re.I)
_SOMEBODY = re.compile(r"^(?:someone|somebody|anyone|anybody)(?:'s| is)? (?:gets|comes|arrives|is|back)? ?(?:back )?home$", re.I)
_STATE = re.compile(r"^(?:the |my )?(?P<name>[\w'&\- ]+?)(?:'s| is| are| has been| gets| get| has| comes| come| goes| go| turns| turn| switches| switch)?(?: left| been)?(?: turned| switched)? "
                    r"(?P<state>on|off|opens?|opened|closes?|closed|shuts?|locks?|locked|unlocks?|unlocked|(?:starts?|stops?) playing)$", re.I)
_DONE = re.compile(r"^(?:the |my )?(?P<name>[\w'&\- ]+?)(?:'s| is| are| has| have)? (?:finish(?:es|ed)?|done|stops?|stopped|ends?|ended)(?: running| washing| drying)?$", re.I)
_NUMBER = re.compile(r"^(?:the |my |it(?:'s| is)? )?(?:(?P<name>[\w'&\- ]+?)(?:'s| is)? )?(?P<how>gets? (?:up )?to|gets? down to|reaches|reach|hits|hit|drops? to|falls? to|rises? to|warms? up to|cools? down to|"
                     r"(?:goes|gets?|drops?|falls?|rises?|climbs?|is)?(?: up| down)? ?(?:above|over|below|under|past)|(?:hotter|warmer|higher|more|colder|cooler|lower|less) than) "
                     r"(?P<n>-?\d{1,5}(?:\.\d+)?) ?(?:degrees|°c?|c|%|percent|watts?|w)?(?: in (?:the |my )?(?P<room>[\w' ]+))?$", re.I)
_MACHINE = re.compile(r"\b(?:wash\w*|dryer|drier|dishwasher|laundry|oven|kettle|printer|charger|machine|pump|microwave|toaster|coffee)\b", re.I)
_FINISHED = ("finished", "complete", "completed", "end", "off", "idle", "stop", "stopped", "standby", "none")
_KIND = {"on": ("light", "switch", "fan", "media_player", "climate", "input_boolean", "binary_sensor"), "open": ("binary_sensor", "cover"), "lock": ("lock",)}


def _people_test(siris: "SirisAI", text: str, states: list[dict[str, Any]]) -> tuple[dict[str, Any], str] | None:
    from app.cortex import clarify
    from app.hub import homewatch

    people = [s for s in states if s["entity_id"].startswith("person.")]
    ids = [p["entity_id"] for p in people]
    if not people:
        return None
    if _NOBODY.match(text):
        return {"entities": ids, "not": ["home"], "edge": True}, "nobody's home"
    if _SOMEBODY.match(text):
        return {"entities": ids, "is": ["home"], "any": True, "edge": True}, "someone gets home"
    m = _PERSON.match(text)
    if m is None:
        return None
    who, home = m.group("who").lower().strip(), "home" in m.group("how").lower() and not re.match(r"lea|left", m.group("how"), re.I)
    mine = homewatch.me(siris, people) if who in ("i", "i'm", "i am") else None
    found = ([mine] if mine else []) if who in ("i", "i'm", "i am") else [p for p in people if who in (clarify.label(p).lower(), clarify.label(p).lower().split()[0])]
    if len(found) != 1:
        return None
    name = "you" if mine else clarify.label(found[0])
    verb = ("get home" if home else "leave") if name == "you" else ("gets home" if home else "leaves")
    return {"entities": [found[0]["entity_id"]], ("is" if home else "not"): ["home"], "edge": True}, f"{name} {verb}"


def _state_test(text: str, states: list[dict[str, Any]], minutes: int) -> tuple[dict[str, Any], str] | None:
    from app.cortex import clarify, instant

    m = _STATE.match(text)
    if m is None:
        return None
    said, name = m.group("state").lower(), m.group("name")
    word = ("on" if said.startswith("start") else "off") if "playing" in said else said if said in ("on", "off") else \
        "open" if said.startswith("open") else "closed" if said.startswith(("clos", "shut")) else "unlocked" if said.startswith("unlock") else "locked"
    kind = "on" if word in ("on", "off") else "lock" if "lock" in word else "open"
    found = clarify.matching(states, name, _KIND[kind])
    if kind == "open":
        found = [s for s in found if s["entity_id"].startswith("cover.") or (s.get("attributes") or {}).get("device_class") in instant._OPENINGS]  # noqa: SLF001
    if len(found) != 1:
        return None
    entity, label = found[0]["entity_id"], clarify.label(found[0])
    domain = entity.split(".", 1)[0]
    test: dict[str, Any] = {"entities": [entity]}
    if domain == "media_player":
        test["is" if word == "on" else "not"] = ["playing"]
    elif domain == "climate":
        test["not" if word == "on" else "is"] = ["off"]
    elif domain == "binary_sensor":
        test["is"] = ["on" if word in ("on", "open") else "off"]
    else:
        test["is"] = [word]
    are = clarify.is_are(label) == "are"
    said_so = {"on": "turn on" if are else "turns on", "off": "turn off" if are else "turns off", "open": "open" if are else "opens", "closed": "close" if are else "closes",
               "locked": "is locked", "unlocked": "is unlocked"}[word]
    if minutes:
        return test | {"for": minutes}, f"the {label} has been {word} for {_length(minutes)}"
    return test | {"edge": True}, f"the {label} {said_so}"


def _length(minutes: int) -> str:
    n, unit = (minutes // 60, "hour") if minutes % 60 == 0 else (minutes, "minute")
    return f"{n} {unit}{'s' if n != 1 else ''}"


def _done_test(text: str, states: list[dict[str, Any]]) -> tuple[dict[str, Any], str] | None:
    """A machine that finishes: by its own status, or by a smart plug that stops drawing power."""
    from app.cortex import clarify
    from app.hub import homewatch

    m = _DONE.match(text)
    if m is None or not _MACHINE.search(m.group("name")):
        return None
    name = m.group("name").lower()
    sensors = [s for s in states if s["entity_id"].startswith("sensor.")]
    of_it = [s for s in clarify.matching(sensors, name, ("sensor",)) or []]
    if own := [s for s in of_it if homewatch.kind_of(s) == "appliance"]:
        if len(own) == 1:
            return {"entities": [own[0]["entity_id"]], "is": [*_FINISHED, *(f.title() for f in _FINISHED)], "edge": True}, f"the {name} finishes"
        return None
    plugs = [s for s in of_it if homewatch.kind_of(s) == "power"]
    if len(plugs) != 1:
        goes = [s for s in clarify.matching([s for s in states if s["entity_id"].startswith("binary_sensor.")], name, ("binary_sensor",))   # 4.106.0
                if (s.get("attributes") or {}).get("device_class") == "running" or re.search(r"running|active|in_use", s["entity_id"])]
        return ({"entities": [goes[0]["entity_id"]], "is": ["off"], "edge": True}, f"the {name} finishes") if len(goes) == 1 and not plugs else None
    small = str((plugs[0].get("attributes") or {}).get("unit_of_measurement")) == "kW"
    return {"entities": [plugs[0]["entity_id"]], "below": RUNNING_W / 1000 if small else RUNNING_W, "for": RUNNING_FOR, "edge": True}, f"the {name} finishes"


def _number_test(text: str, states: list[dict[str, Any]]) -> tuple[dict[str, Any], str] | None:
    from app.cortex import clarify

    m = _NUMBER.match(text)
    name = ((m.group("name") or m.group("room") or "") if m else "").lower().strip()
    if m is None or not name or name in ("it", "that"):
        return None
    how, to = m.group("how").lower(), float(m.group("n"))
    live = [s for s in states if s.get("state") not in _UNKNOWN]
    bare = re.sub(r" (?:temperature|temp)$", "", name)
    sensors = [s for s in live if s["entity_id"].startswith("sensor.")]
    warm = [s for s in sensors if (s.get("attributes") or {}).get("device_class") == "temperature"]
    attribute = None
    found = clarify.matching(warm, f"{bare} temperature", ("sensor",)) or clarify.matching(warm, bare, ("sensor",))
    if re.search(r"\b(?:humidity|battery|power|level|usage)\b", name):
        found = clarify.matching(sensors, name, ("sensor",))
    elif not found:
        found = [s for s in clarify.matching(live, bare, ("climate",)) if (s.get("attributes") or {}).get("current_temperature") is not None]
        attribute = "current_temperature"
    if not found and bare in ("outside", "outdoors", "outdoor"):   # NEXT_VERSION: no sensor out there: Home Assistant's weather
        found, attribute = [s for s in live if s["entity_id"].startswith("weather.") and (s.get("attributes") or {}).get("temperature") is not None][:1], "temperature"
    if len(found) != 1:
        return None
    current = float(_value(found[0], attribute))
    if re.search(r"above|over|past|hotter|warmer|higher|more|rise|climb|up", how):
        way = "above"
    elif re.search(r"below|under|colder|cooler|lower|less|drop|fall|down", how):
        way = "below"
    else:   # "gets to 21": whichever way that is from here
        way = "above" if current < to else "below"
    unit = str((found[0].get("attributes") or {}).get("unit_of_measurement") or "°").replace("°C", "°")
    where = clarify.label(found[0]) if attribute is None and re.search(r"humidity|battery|power|level|usage", name) else bare
    return ({"entities": [found[0]["entity_id"]], way: to, **({"attribute": attribute} if attribute else {})},
            f"it gets {'up' if way == 'above' else 'down'} to {to:g}{unit} outside" if attribute == "temperature" else f"the {where} {'gets up' if way == 'above' else 'gets down'} to {to:g}{unit}")


def understood(siris: "SirisAI", text: str) -> tuple[dict[str, Any], str] | None:
    """What to wait for, and how to say it back."""
    from app.cortex import clarify, spoken

    text = spoken.tidy(text)
    minutes = 0
    if m := _FOR.search(text):
        n = {"a": 1, "an": 1, "half an": 0.5}.get(m.group("n").lower()) or float(m.group("n") if m.group("n").isdigit() else 0)
        minutes, text = round(n * (60 if m.group("unit").lower().startswith("h") else 1)), text[:m.start()]
    states = clarify.states(siris)
    if minutes:
        return _state_test(text, states, minutes)
    return _rain_test(text, states) or _people_test(siris, text, states) or _place_test(siris, text, states) or _done_test(text, states) or _number_test(text, states) or _state_test(text, states, 0)


# ---- NEXT_VERSION: the rain, a place, and "it" ----

_RAIN = re.compile(r"^it(?:'s| is)? (?P<how>rains?|raining|starts? (?:to rain|raining)|begins? (?:to rain|raining)|stops? raining)$", re.I)
_WET = ("rainy", "pouring", "lightning-rainy", "snowy-rainy")
_PLACE = re.compile(r"^(?P<who>[\w' \-]+?) (?P<how>gets? (?:to|in to|into)|arrives? (?:at|to)|leaves?) (?:the |my )?(?P<to>(?!home\b|house\b)[\w' \-]+)$", re.I)
_IT = re.compile(r"^it(?:'s| is)? (?P<rest>(?:gets?|goes|drops?|falls?|rises?|reaches|hits|is|(?:above|below|over|under|colder|hotter|warmer|cooler)).*?\d.*?)(?P<out> outside)?$", re.I)
_ONLY = re.compile(r" (?:(?:at any time )?(?P<when>tonight|today|this (?:morning|afternoon|evening)|overnight|tomorrow night))$", re.I)


def _rain_test(text: str, states: list[dict[str, Any]]) -> tuple[dict[str, Any], str] | None:
    """By Home Assistant's own weather."""
    m = _RAIN.match(text)
    sky = next((s for s in states if s["entity_id"].startswith("weather.") and s.get("state") not in _UNKNOWN), None)
    if m is None or sky is None:
        return None
    if m.group("how").lower().startswith("stop"):
        return {"entities": [sky["entity_id"]], "not": list(_WET), "edge": True}, "it stops raining"
    return {"entities": [sky["entity_id"]], "is": list(_WET), "edge": True}, "it starts raining"


def _place_test(siris: "SirisAI", text: str, states: list[dict[str, Any]]) -> tuple[dict[str, Any], str] | None:
    """"I leave work", "Sam gets to the gym": a place saved in Home Assistant."""
    from app.cortex import clarify
    from app.household import getting_there
    from app.hub import homewatch

    m = _PLACE.match(text)
    where = getting_there.place(states, m.group("to")) if m else None
    if m is None or where is None or where["entity_id"] == "zone.home":
        return None
    who = m.group("who").lower().strip()
    people = [s for s in states if s["entity_id"].startswith("person.")]
    found = [p for p in [homewatch.me(siris, people)] if p] if who == "i" else [p for p in people if who in (clarify.label(p).lower(), clarify.label(p).lower().split()[0])]
    if len(found) != 1:
        return None
    there, leaving = getting_there.label(where), m.group("how").lower().startswith("leave")
    name = "you" if who == "i" else clarify.label(found[0])
    verb = ("leave" if name == "you" else "leaves") if leaving else ("get to" if name == "you" else "gets to")
    return {"entities": [found[0]["entity_id"]], ("not" if leaving else "is"): [there], "edge": True}, f"{name} {verb} {there}"


def _about_it(siris: "SirisAI", words: str, step: "QuickPlan | None") -> str:
    """"If it gets below 15": outside when that's said, or the room of what's to be turned on."""
    from app.cortex import clarify, house_history

    m = _IT.match(words)
    if m is None:
        return words
    if m.group("out"):
        return f"outside {m.group('rest')}"
    entity = step.arguments.get("entity_id") if step is not None else None
    if not isinstance(entity, str):
        return words
    room = next((r for r, ids in house_history.rooms(siris).items() if entity in ids), None)
    own = next((s for s in clarify.states(siris) if s["entity_id"] == entity), None)
    if own is not None and entity.startswith("climate.") and (own.get("attributes") or {}).get("current_temperature") is not None:
        return f"{clarify.label(own)} {m.group('rest')}"
    return f"{room} {m.group('rest')}" if room else words


def _until(siris: "SirisAI", said: str) -> str:
    """When "tonight" or "this afternoon" is over, as local time."""
    now = clock.now_local(siris.settings.timezone)
    hour = {"this morning": 12, "this afternoon": 18, "this evening": 23, "today": 23}.get(said.lower())
    at = now.replace(hour=hour, minute=59 if hour == 23 else 0, second=0, microsecond=0) if hour else (now + timedelta(days=(2 if said.lower().startswith("tomorrow") else 1) if now.hour >= 6 else 0)).replace(hour=6, minute=0, second=0, microsecond=0)
    return at.isoformat() if at > now else ""


def _args(test: dict[str, Any]) -> dict[str, Any]:
    """The test as the tool's arguments."""
    names: dict[str, str] = {"is": "to_state", "not": "not_state", "any": "any_of", "for": "minutes", "edge": "next_time"}
    return {names.get(k, k): v for k, v in test.items()}


def _you(text: str) -> str:
    return text[0].upper() + text[1:]


_HAPPENED = [(r" gets home$", " is home"), (r"^you get home$", "you're home"), (r"^you leave$", "you've left"), (r" leaves$", " has left"), (r"^nobody's home$", "nobody's home now"), (r" finishes$", " has finished"),
             (r" opens$", " has opened"), (r" open$", " have opened"), (r" closes$", " has closed"), (r" close$", " have closed"), (r" turns (on|off)$", r" has turned \1"),
             (r" turn (on|off)$", r" have turned \1"), (r" gets (up|down) to ", r" is \1 to ")]


def happened(when: str) -> str:
    for shape, said in _HAPPENED:
        if re.search(shape, when):
            return _you(re.sub(shape, said, when))
    return _you(when)


def plan(siris: "SirisAI", text: str, doing: Any) -> "QuickPlan | None":
    """`text` as app/cortex/spoken.py's `tidy` leaves it; `doing(text)` plans a command (app/cortex/quick.py)."""
    from app.cortex import later
    from app.cortex.quick import QuickPlan

    if m := _EVERY.match(text):
        return _always(siris, m.group("when") or m.group("when2"), m.group("do") or m.group("do2"), doing)
    if siris.tools.get("when_happens") is None:
        return _every_day(siris, text, doing)
    if m := re.match(rf"^remind me (?P<when>{_WHEN} .+?) (?P<do>(?:to|about) .+)$", text, re.I):   # NEXT_VERSION: "remind me when I get home to feed the cat"
        text = f"remind me {m.group('do')} {m.group('when')}"
    if sun := _at_sun(siris, text, doing):
        return sun
    for shape in (_FIRST, _FIRST_BARE, _LAST):
        m = shape.match(text)
        if m is None:
            continue
        do, words = m.group("do").strip(" ,"), m.group("when")
        tell = re.fullmatch(_TELL, do, re.I)
        remind = re.match(r"^remind me (?:(?P<to>to )|about )(?P<what>.+)$", do, re.I)
        until = ""
        if only := _ONLY.search(words):   # NEXT_VERSION: "if it gets below 15 tonight"
            words, until = words[:only.start()], _until(siris, only.group("when"))
        if remind and re.match(r"^it(?:'s| is| has)? (?:finish|done|stop)", words, re.I) and (wash := re.search(r"\b(washing|laundry|dishes|dryer|dishwasher)\b", remind.group("what"), re.I)):
            words = f"the {({'washing': 'washing machine', 'laundry': 'washing machine', 'dishes': 'dishwasher'}).get(wash.group(1).lower(), wash.group(1))} finishes"
        if _IT.match(words):
            first = doing(do) if not tell and not remind else None
            words = _about_it(siris, words, first if isinstance(first, QuickPlan) else None)
        found = understood(siris, words)
        if found is None:
            continue
        test, when = found
        if test.get("edge") and re.search(r"(?:^|, |tell me |let me know )if ", text, re.I) and re.search(r"(?:'s|\bis|\bare) ", words, re.I):
            return None   # "tell me if the garage is open": they want to know now
        args: dict[str, Any] = {**_args(test), "when": when} | ({"until": until} if until else {})
        if tell or remind:
            say = happened(when) if tell else f"Reminder: {'' if remind.group('to') else 'about '}{remind.group('what')}" if remind else ""
            return QuickPlan("when_happens", {**args, "tell": say}, None)
        planned = doing(do)
        steps = planned.steps if isinstance(planned, later.Several) else [planned] if isinstance(planned, QuickPlan) else []
        if not steps or any(s.tool not in later.SWITCHING for s in steps):
            continue
        whats = [later.label(siris, s, do) for s in steps]
        what = whats[0] if len(whats) == 1 else f"{', '.join(whats[:-1])} and {whats[-1]}"
        return QuickPlan("when_happens", {**args, "do": [{"tool": s.tool, "arguments": s.arguments} for s in steps], "what": what}, None)
    return _every_day(siris, text, doing)


_SUN = re.compile(r"^(?P<do>.+?),? (?:at (?P<at>sunset|sunrise)|when (?:the sun (?P<way>sets|rises|goes down|comes up)|it(?:'s| is| gets) (?P<dark>dark)))(?: (?:tonight|today))?$|"
                  r"^(?:at (?P<at2>sunset|sunrise)|when (?:the sun (?P<way2>sets|rises|goes down|comes up)|it(?:'s| is| gets) (?P<dark2>dark))),? (?P<do2>.+)$", re.I)


def _at_sun(siris: "SirisAI", text: str, doing: Any) -> "QuickPlan | None":
    """"Turn on the lounge lights at sunset": the next one, by Home Assistant's own sun."""
    from app.cortex import clarify, later
    from app.cortex.quick import QuickPlan

    m = _SUN.match(text)
    if m is None or siris.tools.get("do_later") is None or re.search(r"\bevery\b", text, re.I):
        return None
    word = (m.group("at") or m.group("at2") or m.group("way") or m.group("way2") or "sunset").lower()
    rising = word.startswith(("sunrise", "ris", "come"))
    sun = next((s for s in clarify.states(siris) if s["entity_id"] == "sun.sun"), None)
    step = doing(m.group("do") or m.group("do2"))
    if sun is None or not isinstance(step, QuickPlan) or step.tool not in later.SWITCHING:
        return None
    at = datetime.fromisoformat(str(sun["attributes"]["next_rising" if rising else "next_setting"]).replace("Z", "+00:00"))
    found = later._wait(siris, step, at, m.group("do") or m.group("do2"), datetime.now(UTC))  # noqa: SLF001
    found.reply = f"{(found.reply or '').rstrip('.')}, at {'sunrise' if rising else 'sunset'}."
    return found


# ---- every time: Home Assistant's own ----

_DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_WHICH = r"(?P<days{0}>day|night|evening|morning|weekday|weekend|(?:mon|tues|wednes|thurs|fri|satur|sun)day)s?"
_AT = r"(?:at (?P<at{0}>sunset|sunrise|midnight|noon|midday|\d{{1,2}}(?:[:.][0-5]\d)? ?(?:am|pm|a\.m\.|p\.m\.)?(?: ?o'?clock)?))"
_DAILY = [re.compile(rf"^every {_WHICH.format('')},? {_AT.format('')},? (?P<do>.+)$", re.I), re.compile(rf"^(?P<do>.+?),? every {_WHICH.format('')},? {_AT.format('')}$", re.I),
          re.compile(rf"^(?P<do>.+?),? {_AT.format('')},? (?:on )?every {_WHICH.format('')}$", re.I), re.compile(rf"^{_AT.format('')} every {_WHICH.format('')},? (?P<do>.+)$", re.I)]


_MEDIA = {"off": "turn_off", "on": "turn_on", "pause": "media_pause", "stop": "media_stop"}


def _actions(steps: list["QuickPlan"]) -> list[dict[str, Any]] | None:
    out = []
    for s in steps:
        a = s.arguments
        if s.tool == "home_assistant_media_control" and str(a.get("player", "")).startswith("media_player.") and a.get("action") in _MEDIA:   # 4.103.0
            out.append({"service": f"media_player.{_MEDIA[a['action']]}", "target": {"entity_id": a["player"]}})
            continue
        if s.tool != "home_assistant_call_service" or a.get("entity_id") in (None, "all") or not a.get("service"):
            return None
        out.append({"service": f"{a['domain']}.{a['service']}", "target": {"entity_id": a["entity_id"]}, **({"data": a["service_data"]} if a.get("service_data") else {})})
    return out


def _automation(siris: "SirisAI", trigger: dict[str, Any], condition: list[dict[str, Any]], when: str, do: str, doing: Any) -> "QuickPlan | None":
    from app.automations import guard
    from app.cortex import later
    from app.cortex.quick import QuickPlan

    if siris.tools.get("home_assistant_create_automation") is None:
        return None
    planned = doing(do)
    steps = planned.steps if isinstance(planned, later.Several) else [planned] if isinstance(planned, QuickPlan) else []
    actions = _actions(steps) if steps else None
    if not actions or guard.problems(actions):
        return None
    whats = [later.label(siris, s, do) for s in steps]
    what = whats[0] if len(whats) == 1 else f"{', '.join(whats[:-1])} and {whats[-1]}"
    alias = f"{what[0].upper()}{what[1:]} {when}"[:100]
    return QuickPlan("home_assistant_create_automation", {"alias": alias, "trigger": [trigger], "action": actions, **({"condition": condition} if condition else {}),
                                                          "description": "Made by SirisAI because you asked."}, f"Done, Home Assistant will {what} {when}.")


def _always(siris: "SirisAI", words: str, do: str, doing: Any) -> "QuickPlan | None":
    found = understood(siris, words)
    if found is None:
        return None
    test, when = found
    if len(test["entities"]) != 1 or test.get("any"):
        return None   # several people: the model can write the condition
    entity = test["entities"][0]
    trigger: dict[str, Any]
    if "is" in test:
        trigger = {"platform": "state", "entity_id": entity, "to": test["is"][0] if len(test["is"]) == 1 else test["is"],
                   "not_from": ["unavailable", "unknown"]}   # Home Assistant starting up isn't Sam getting home
    elif "not" in test:
        trigger = {"platform": "state", "entity_id": entity, "from": test["not"][0], "not_to": ["unavailable", "unknown"]}
    else:
        trigger = {"platform": "numeric_state", "entity_id": entity, **{k: test[k] for k in ("above", "below", "attribute") if test.get(k) is not None}}
    if test.get("for"):
        trigger["for"] = {"minutes": test["for"]}
    return _automation(siris, trigger, [], f"every time {when}", do, doing)


def _every_day(siris: "SirisAI", text: str, doing: Any) -> "QuickPlan | None":
    """"Turn off the lounge lights every night at 11"."""
    m = next((m for shape in _DAILY if (m := shape.match(text))), None)
    if m is None:
        from app.cortex import schedules

        return schedules.daily(siris, text, doing)   # 4.103.0: the other ways of saying it
    days, at = m.group("days").lower(), re.sub(r"\.(?=m)|(?<=m)\.| ?o'?clock", "", m.group("at").lower()).replace(".", ":").strip()
    trigger: dict[str, Any]
    if at in ("sunset", "sunrise"):
        trigger, said = {"platform": "sun", "event": at}, at
    else:
        clock_ = re.fullmatch(r"(\d{1,2})(?::(\d\d))? ?(am|pm)?", {"midnight": "0", "noon": "12 pm", "midday": "12 pm"}.get(at, at))
        if clock_ is None:
            return None
        hour, minute, half = int(clock_[1]), int(clock_[2] or 0), clock_[3]
        if hour > 23 or (half and not 1 <= hour <= 12):
            return None
        if half:
            hour = hour % 12 + (12 if half == "pm" else 0)
        elif 1 <= hour <= 12 and at not in ("noon", "midday"):   # 7: which one?
            if days in ("night", "evening"):
                hour = hour % 12 + (12 if hour >= 4 and hour != 12 else 0)
            elif days == "morning":
                hour %= 12
            else:
                return None
        trigger, said = {"platform": "time", "at": f"{hour:02d}:{minute:02d}:00"}, f"{hour % 12 or 12}:{minute:02d} {'am' if hour < 12 else 'pm'}"
    which = _DAYS[:5] if days == "weekday" else _DAYS[5:] if days == "weekend" else [days[:3]] if days.endswith("day") and days != "day" else []
    condition = [{"condition": "time", "weekday": which}] if which else []
    named = {"weekday": "every weekday", "weekend": "every weekend"}.get(days, f"every {days.title() if which else 'day'}")
    return _automation(siris, trigger, condition, f"{named} at {said}", m.group("do"), doing)


__all__ = ["add", "cancel", "check", "happened", "plan", "so", "understood", "waiting"]
