"""Who or what did that, and why (4.113.0).

"Why did the kitchen light come on?", "who turned off the heater?", "why is the lounge light on?". Three things know:
SirisAI's own log (it was asked to, or did it by itself), Home Assistant's logbook (an automation and what set it off, a
person in its app) and, for a door, who got home or left at the time. A light worked at its own switch leaves no name, and
that is said, not guessed. `find` works it out; the home_why tool gives it to the model.

"Did the bedtime automation run?" and "why didn't it?" are here too: when it last ran, and whether it's even turned on.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import guest
from app.cortex.house_history import FURTHEST_DAYS, _states, _when, _which, _word, client
from app.cortex.instant import Instant, _Miss, _now, _rx
from app.cortex.mine import _asks

if TYPE_CHECKING:
    from app.core.siris import SirisAI

LOOK = timedelta(days=2)              # the logbook is read this far back; past it, only when
BEFORE, AFTER = timedelta(seconds=45), timedelta(seconds=20)   # a slow plug answers well after it was told, and the log is written once that was checked
NEAR = timedelta(minutes=4)           # someone got home, and the door opened
_ACTING = ("home_assistant_call_service", "home_assistant_media_control", "home_assistant_control", "run_scene", "run_protocol")


def _at(text: Any) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def _reason(trigger: str) -> str:
    """An audit entry's trigger in words, to go after "I did"."""
    text = " ".join(str(trigger or "").split())
    if m := re.match(r"later: you asked me to (.+)", text):
        return f"because I'd been asked to {m.group(1).rstrip('.')}"
    if text.startswith(("chat:", "direct API request", "the user's tap", "hub: the user")) or not text:
        return "because I was asked to"
    if m := re.match(r"undo", text):
        return "to undo something"
    said = text.split(": ", 1)[-1] if ": " in text else text
    said = re.sub(r"\s*\((?:id=\d+|SIRISAI_\w+=\w+)\)", "", said).replace("_", " ").strip()
    return f"by myself: {said[:120]}" if said else "by myself"


_OTHER_WAY = {"on": r"off|pause|stop|close", "off": r"turn_on|play$", "open": r"close", "closed": r"open", "locked": r"unlock", "unlocked": r"^lock"}


def _mine(siris: "SirisAI", entity: str, at: datetime, state: str = "") -> dict[str, Any] | None:
    """SirisAI's own part in it, from its log."""
    for row in siris.audit.between(at - BEFORE, at + AFTER, _ACTING, 40):
        if row.get("error") or row.get("confirmation_required"):
            continue
        args = row.get("arguments") or {}
        if state in _OTHER_WAY and re.search(_OTHER_WAY[state], str(args.get("service") or args.get("action") or "")):
            continue   # asked for the opposite, right after
        whole = json.dumps([row.get("arguments"), row.get("result")])
        if re.search(rf'"{re.escape(entity)}"', whole):
            return {"kind": "siris", "because": _reason(row.get("trigger") or "")}
    return None


def _person(states: list[dict[str, Any]], user_id: Any) -> str | None:
    from app.cortex import clarify

    return next((clarify.label(s) for s in states if user_id and s["entity_id"].startswith("person.") and (s.get("attributes") or {}).get("user_id") == user_id), None)


def _source(text: Any, states: list[dict[str, Any]]) -> str:
    """What set an automation off: "state of binary_sensor.hall_motion" is "Hall Motion changed"."""
    from app.cortex import clarify

    said = " ".join(str(text or "").split())
    if m := re.match(r"(?:numeric )?state of ([a-z_]+\.\w+)", said):
        thing = next((clarify.label(s) for s in states if s["entity_id"] == m.group(1)), m.group(1).split(".", 1)[1].replace("_", " "))
        return f"{thing} changed"
    if re.match(r"time(?: change)?\b", said):
        return "it was the set time"
    if m := re.match(r"(sunset|sunrise)", said):
        return f"it was {m.group(1)}"
    return ""


def _home_assistants(row: dict[str, Any], states: list[dict[str, Any]], entity: str) -> dict[str, Any] | None:
    """What a logbook row says caused it."""
    from app.cortex import clarify

    kind, domain = row.get("context_event_type"), row.get("context_domain")
    by = row.get("context_entity_id")
    if kind == "automation_triggered" or domain == "automation":
        return {"kind": "automation", "name": row.get("context_name") or row.get("context_entity_id_name") or "one of them", "because": _source(row.get("context_source") or row.get("context_message", "").removeprefix("triggered by "), states)}
    if kind == "script_started" or domain in ("script", "scene"):
        return {"kind": "script" if domain != "scene" else "scene", "name": row.get("context_name") or row.get("context_entity_id_name") or "one of them", "because": ""}
    if row.get("context_user_id"):
        who = _person(states, row["context_user_id"])
        return {"kind": "person" if who else "someone", "name": who or "", "because": ""}
    if by and by != entity:
        return {"kind": "thing", "name": next((clarify.label(s) for s in states if s["entity_id"] == by), row.get("context_entity_id_name") or by), "because": ""}
    return None


def _around(siris: "SirisAI", states: list[dict[str, Any]], at: datetime) -> list[str]:
    """Who got home or left just then."""
    from app.cortex import clarify

    people = {s["entity_id"]: clarify.label(s) for s in states if s["entity_id"].startswith("person.")}
    out = []
    for entity, points in client(siris).get_history_many(list(people), at - NEAR * 2, min(at + NEAR, datetime.now(UTC))).items():
        points = sorted((p for p in points if p[1].lower() not in ("unavailable", "unknown", "")), key=lambda p: p[0])
        for (_, was), (when, s) in zip(points, points[1:], strict=False):
            if abs(when - at) <= NEAR and "home" in (was, s) and was != s:
                out.append(f"{people.get(entity, entity)} {'got home' if s == 'home' else 'left'}")
    return list(dict.fromkeys(out))


def find(siris: "SirisAI", entity: str, wanted: list[str] | None = None, start: datetime | None = None, end: datetime | None = None) -> dict[str, Any]:
    """The last time `entity` went to one of `wanted` (any change, without them) between the two, and what did it.
    `at` None: it didn't. `by` None: nobody knows."""
    from app.cortex import clarify

    now = datetime.now(UTC)
    end = end or now
    start = start or end - timedelta(days=FURTHEST_DAYS)
    ha, states = client(siris), clarify.states(siris)
    own = next((s for s in states if s["entity_id"] == entity), None)
    if own is None:
        raise ValueError(f"There's nothing called '{entity}' in Home Assistant.")
    out: dict[str, Any] = {"entity_id": entity, "name": clarify.label(own), "now": own.get("state"), "at": None, "state": None, "by": None}
    points = sorted((p for p in ha.get_history_many([entity], start, end).get(entity, []) if p[1].lower() not in ("unavailable", "unknown", "")), key=lambda p: p[0])
    moves = [(at, s) for (_, was), (at, s) in zip(points, points[1:], strict=False) if was != s and (not wanted or s in wanted and was not in wanted)]
    if not moves:
        return out
    at, state = moves[-1]
    out |= {"at": at.isoformat(), "state": state, "by": _mine(siris, entity, at, state)}
    if out["by"] is None and now - at <= LOOK:
        try:
            rows = ha.get_logbook(entity, at - timedelta(seconds=2), at + timedelta(seconds=2))
        except Exception:  # noqa: BLE001 - the logbook can be turned off: when is still known
            rows = []
        near = [r for r in rows if r.get("entity_id") == entity and (when := _at(r.get("when"))) is not None and abs(when - at) <= timedelta(seconds=3)]
        out["by"] = next((c for r in reversed(near) if (c := _home_assistants(r, states, entity))), None)
    if entity.split(".", 1)[0] in ("binary_sensor", "cover", "lock") and out["by"] is None:
        out["people_then"] = _around(siris, states, at)
    return out


def cause_said(found: dict[str, Any]) -> str:
    """`find`'s `by` as a sentence; "" when nothing knows."""
    by = found.get("by")
    if not by:
        return ""
    why, name = f", because {by['because']}" if by.get("because") else "", by.get("name")
    if by["kind"] == "siris":
        return f"I did it, {by['because']}."
    return {"automation": f"An automation did it: {name}{why}.", "script": f"A script did it: {name}.", "scene": f"A scene did it: {name}.", "person": f"{name} did it, in Home Assistant.",
            "someone": "Someone did it in Home Assistant or an app linked to it. It doesn't say who.", "thing": f"{name} set it off."}[by["kind"]]


# ---- from the words ----

_X = r"(?:the |my |our )?(?P<{0}>[\w' \-]+?)"
_VERB = r"(?:come on|turn on|go on|switch on|turn off|go off|switch off|open|close|shut|unlock|lock|start|stop)"
_AGAIN = r"(?: (?:just then|just now|last|again|today|by itself|on its own|earlier|last night))?"
_WHY = _rx(rf"why (?:did|has|have) {_X.format('n')} (?:just )?(?P<v>{_VERB}|come on|turned on|turned off|gone off|gone on|opened|closed|unlocked|locked){_AGAIN}"
           rf"|why(?:'s| is| are|'re) {_X.format('n2')} (?:still )?(?P<v2>on|off|open|closed|unlocked|locked|running){_AGAIN}"
           rf"|(?:who|what)(?: just)? (?P<v3>turned on|turned off|switched on|switched off|put on|opened|closed|shut|unlocked|locked|started|stopped) {_X.format('n3')}{_AGAIN}"
           rf"|(?:who|what)(?: just)? (?:turned|switched|left|put) {_X.format('n4')} (?P<v4>on|off|open){_AGAIN}"
           rf"|why did you (?P<v5>turn on|turn off|switch on|switch off|open|close|lock|unlock) {_X.format('n5')}{_AGAIN}|why did you (?:turn|switch) {_X.format('n6')} (?P<v6>on|off){_AGAIN}"
           rf"|(?:did|was it) you (?:who |that )?(?P<v7>turn on|turn off|turned on|turned off|opened?|closed?|unlock(?:ed)?|lock(?:ed)?) {_X.format('n7')}{_AGAIN}|(?:did|was it) you (?:who |that )?(?:turn(?:ed)?|switch(?:ed)?) {_X.format('n8')} (?P<v8>on|off){_AGAIN}")
_NOT_A_THING = re.compile(r"^(?:it|that|this|you|i|they|he|she|we|everything|anything|internet|wi-?fi|power|electricity|network|computer|server|plex|sirisai|sirisos)$", re.I)
_DID = {"on": "came on", "off": "went off", "open": "opened", "closed": "closed", "locked": "was locked", "unlocked": "was unlocked"}


def _heard(verb: str) -> str:
    verb = verb.lower()
    return "on" if verb.startswith("start") or verb == "running" else "off" if verb.startswith("stop") else _word(verb)


def _why(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    k = next(k for k in ("", "2", "3", "4", "5", "6", "7", "8") if m.group(f"n{k}"))
    name, word = m.group(f"n{k}").strip(), _heard(m.group(f"v{k}"))
    if guest.is_on(siris) or _NOT_A_THING.match(name) or not _asks(siris, "home_why"):
        return None
    thing = _which(siris, name, word)
    if thing is None:
        return None
    entity, label = thing["entity_id"], clarify.label(thing)
    are = clarify.is_are(label)
    did = _DID[word].replace("was ", "were ") if are == "are" else _DID[word]
    you = k in ("5", "6", "7", "8")

    def say(found: Any) -> str:
        if str(found.get("now")).lower() in ("unavailable", "unknown", "none", ""):
            raise _Miss
        so = str(found["now"]) in _states(entity, word)
        if k == "2" and not so:
            return f"The {label} {are}n't {word}."
        if not found.get("at"):
            return f"The {label} {'have' if are == 'are' else 'has'}n't { {'on': 'come on', 'off': 'gone off', 'open': 'opened', 'closed': 'closed'}.get(word, f'been {word}')} in the last {FURTHEST_DAYS} days, which is as far back as I can see." if not so else f"The {label} {'have' if are == 'are' else 'has'} been {word} for longer than I can see back, so I don't know."
        when = f"The {label} {did} {_when(siris, found['at'])}."
        by = found.get("by") or {}
        if you and by and by.get("kind") != "siris":
            return f"It wasn't me. {when} {cause_said(found)}"
        if by:
            return f"{when} {cause_said(found)}"
        lead = "Not going by my log. " if you else ""
        people = found.get("people_then") or []
        if word in ("open", "closed"):
            return f"{lead}{when} " + (f"{' and '.join(people)} at about that time." if people else "Nobody got home or left around then, and the sensor can't tell who it was." if entity.startswith("binary_sensor.") else "Home Assistant doesn't say what did it.")
        if (datetime.now(UTC) - datetime.fromisoformat(found["at"])) > LOOK:
            return f"{lead}{when} That's too long ago for me to see what did it."
        return f"{lead}{when} Nothing in Home Assistant did it{' either' if you else ' and nor did I'}, so it was most likely at its own switch, remote or app."

    return Instant([("home_why", {"entity_id": entity, "states": _states(entity, word)})], say)


# ---- one automation ----

_AUTO = _rx(r"(?:did|has|have) (?:the |my )?(?P<n>[\w' \-]+?) automation (?P<how>run|fire|trigger|work|go off|ran|fired|triggered)(?: (?:today|last night|yesterday|overnight|this morning|yet|properly))?|when did (?:the |my )?(?P<n2>[\w' \-]+?) automation (?:last )?(?:run|fire|trigger|go off)(?: last)?"
            r"|why (?:didn't|did not|hasn't|won't|doesn't|isn't) (?:the |my )?(?P<n3>[\w' \-]+?) automation (?:run|running|fire|trigger|triggered|work|working|go off)(?: (?:today|last night|yesterday|overnight|this morning))?")


def _automation(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    name = m.group("n") or m.group("n2") or m.group("n3")
    if guest.is_on(siris) or not _asks(siris, "home_assistant_get_state"):
        return None
    every = [s for s in clarify.states(siris) if s["entity_id"].startswith("automation.")]
    words = {clarify._stem(w) for w in clarify._words(name)}  # noqa: SLF001
    fits = clarify.matching(every, name, ("automation",)) or [s for s in every if words and words <= {clarify._stem(w) for w in clarify._words(clarify.label(s))}]  # noqa: SLF001
    if len(fits) != 1:
        return None
    s = fits[0]
    label, at = clarify.label(s), _at((s.get("attributes") or {}).get("last_triggered"))
    ran = f"{label} last ran {_when(siris, at.isoformat())}" if at else f"{label} has never run"
    if s.get("state") == "unavailable":
        return Instant([], lambda: f"{ran}. It can't run at the moment: something in it is wrong or missing. Open it in Home Assistant to see what.")
    if s.get("state") == "off":
        return Instant([], lambda: f"{ran}. It's turned off in Home Assistant, so it won't run until that's turned back on.")
    if m.group("n3"):
        return Instant([], lambda: f"{ran}. It's turned on, so what sets it off didn't happen, or one of its conditions wasn't met. In Home Assistant, open it and press Traces to see which.")
    now = _now(siris)
    today = at is not None and at.astimezone(now.tzinfo).date() == now.date()
    lead = "" if m.group("n2") else "Yes. " if today and "yesterday" not in m.group(0).lower() else ""
    return Instant([], lambda: f"{lead}{ran}.")


SHAPES = [("why it did", _WHY, _why), ("one automation", _AUTO, _automation)]

__all__ = ["SHAPES", "cause_said", "find"]
