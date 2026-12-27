"""Ask when it isn't clear which one you mean (4.67).

"Turn off the lounge lamp" with a Lounge Lamp and a Lounge Lamp Strip, or the model choosing one of two things your
words fit equally well: SirisAI used to pick, and be wrong half the time. Now it asks "Did you mean the Lounge Lamp or
the Lounge Strip?" and does what you answer: a name, "the first one", "both" or "neither".

It asks only when what you said names something and fits two to five things equally. An exact name always wins,
"lights" (the plural) means all of them, and a question isn't asked when the conversation already settled it. The same
answer to the same words three times and it stops asking (app/cortex/quick.py learn).

`settle` also puts right a model that chose something else than the one thing you named in full.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

KEY = "clarify:pending"
KEEP_FOR = timedelta(minutes=5)
MOST = 5
SWITCHED = ("light", "switch", "fan")
GUARDED = {"home_assistant_call_service", "home_assistant_media_control"}
# Words that say what kind of thing it is, not which one.
_GENERIC = frozenset("light lights lamp lamps switch switches fan fans plug plugs tv tvs speaker speakers player heater heating blind blinds door doors".split())
_VERBS = frozenset("turn switch put set dim bring make play pause stop start open close lock unlock please can could you to up down mute unmute volume".split())
_MANY = re.compile(r"\b(all|every|everything|both|each|and)\b", re.I)
_NEITHER = re.compile(r"^\W*(?:neither|none|no|nope|cancel|never ?mind|forget it|don't(?: worry)?|stop)(?: (?:of them|one|thanks|thank you|that|it))*\W*$", re.I)
_BOTH = re.compile(r"^\W*(?:both|all|everything|all of (?:them|those)|both of them|all (?:two|three|four|five))\W*$", re.I)
_YES = re.compile(r"^\W*(?:yes|yeah|yep|yup|sure|ok(?:ay)?|correct|right|that's (?:it|right|the one)|i did|please)(?:[, ]+(?:please|i did|thanks|that one|that's (?:it|right)))*\W*$", re.I)
_PLACE = {"first": 0, "1": 0, "1st": 0, "one": 0, "second": 1, "2": 1, "2nd": 1, "two": 1, "third": 2, "3": 2, "3rd": 2, "three": 2,
          "fourth": 3, "4": 3, "4th": 3, "four": 3, "fifth": 4, "5": 4, "5th": 4, "last": -1}
_ANSWER_FILLER = frozenset("the i mean meant want one please yes yeah just only it's its a my in at on".split())


@dataclass
class Option:
    label: str
    tool: str
    arguments: dict[str, Any]
    reply: str | None = None


@dataclass
class Question:
    options: list[Option]
    phrase: str = ""   # what was said, to stop asking once it's always answered the same way
    text: str = field(default="")

    def __post_init__(self) -> None:
        names = [f"the {o.label}" for o in self.options]
        if len(names) == 1:   # 4.99.0: a word that might have been misheard
            self.text = self.text or f"Did you mean {names[0]}?"
        self.text = self.text or f"Did you mean {', '.join(names[:-1])} or {names[-1]}?"


def _words(text: str) -> list[str]:
    """The words of a name that say which one it is. "Right" is one of them (Lounge Light Right), except in "right now"."""
    from app.plugins.builtin.home_assistant import _FILLER

    cleaned = "".join(ch if ch.isalnum() else " " for ch in re.sub(r"\bright now\b", " ", str(text).lower()))
    return [w for w in cleaned.split() if w == "right" or w not in _FILLER] or cleaned.split()


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def label(state: dict[str, Any]) -> str:
    return str((state.get("attributes") or {}).get("friendly_name") or state.get("name") or state["entity_id"].split(".", 1)[1].replace("_", " "))


def states(siris: "SirisAI") -> list[dict[str, Any]]:
    client = getattr(siris.tools.get("home_assistant_resolve_entity"), "_client", None)
    return client.list_states() if client is not None else []


_XMAS = re.compile(r"\bchristmas\b", re.I)
_PLURAL = re.compile(r"\b(?:lights|lamps|blinds|curtains|shutters|speakers|fans|heaters|doors|windows)$", re.I)
_SWITCHED_LIGHT = re.compile(r"\b(?:lights?|lamps?|(?:xmas|christmas) tree)$", re.I)   # not "Balcony Lights LED", the plug's own little light
_AIRCON = frozenset("ac a c aircon air con conditioner conditioning".split())


def is_are(name: str) -> str:
    """The Balcony Lights are on; the Bat Symbol is."""
    return "are" if _PLURAL.search(name) else "is"


def _members(state: dict[str, Any]) -> set[str]:
    """What a room or a group is made of, from Home Assistant's own state or a row of home_assistant_list_entities."""
    inside = state.get("members") or (state.get("attributes") or {}).get("entity_id")
    return {str(e) for e in inside} if isinstance(inside, (list, tuple)) else set()


def one_each(found: list[dict[str, Any]], whole: bool = False) -> list[dict[str, Any]]:
    """Without the rooms and groups whose lights are in the list themselves: a Hue room is a light too, so the desk
    light was "the Office Desk Light and the Office". `whole`: only when every one of its lights is there."""
    ids = {s["entity_id"] for s in found}
    return [s for s in found if not ((inside := _members(s) - {s["entity_id"]}) and (inside <= ids if whole else inside & ids))]


def lit(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every light that's on, each once, with the ones on a smart plug or a relay (a switch called "Balcony Lights")."""
    on = [s for s in found if s.get("state") == "on"]
    out = one_each([s for s in on if s["entity_id"].startswith("light.")])
    names = {label(s).lower() for s in on if s["entity_id"].startswith("light.")}
    return out + [s for s in on if s["entity_id"].startswith("switch.") and _SWITCHED_LIGHT.search(label(s)) and label(s).lower() not in names]


def aircon(found: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    """"The AC" is the air conditioner, not the switches for its timer; [] when that isn't what was named, or which is unclear."""
    words = "".join(ch if ch.isalnum() else " " for ch in name.lower()).split()
    if not words or words[-1] not in _AIRCON - {"a", "c", "air"} and words[-2:] != ["a", "c"]:
        return []
    rest = [w for w in words if w not in _AIRCON and w != "the"]
    units = [s for s in found if s["entity_id"].startswith("climate.")]
    units = matching(units, " ".join(rest), ("climate",)) if rest else units
    return units if len(units) == 1 else []


_LAMP = {"lamp": "light", "light": "lamp", "lamps": "lights", "lights": "lamps"}


def matching(found: list[dict[str, Any]], name: str, domains: tuple[str, ...], exact: bool = False) -> list[dict[str, Any]]:
    """The entities in `domains` a loose name fits: only the exact ones when a name is exact (`exact`: no others). A light
    and a switch of the same name are one thing (a switch shown as a light), and the light is the one kept."""
    from app.plugins.builtin.home_assistant import _entity_name_matches

    words = _words(_XMAS.sub("xmas", name))
    if not words:
        return []
    inside = [s for s in found if s["entity_id"].split(".", 1)[0] in domains]
    hits = [s for s in inside if [_stem(w) for w in _words(_XMAS.sub("xmas", label(s)))] == [_stem(w) for w in words]]
    if exact:
        return hits
    hits = hits or one_each([s for s in inside if _entity_name_matches(words, _XMAS.sub("xmas", f"{s['entity_id']} {label(s)}".lower()))], whole=True)
    if not hits and len(words) > 1 and words[-1] in _LAMP and "light" in domains:   # 4.105.2: "the desk lamp" is the Office Desk Light
        other = [*words[:-1], _LAMP[words[-1]]]
        hits = one_each([s for s in inside if s["entity_id"].startswith("light.") and _entity_name_matches(other, f"{s['entity_id']} {label(s)}".lower())], whole=True)
    once: dict[str, dict[str, Any]] = {}
    for s in sorted(hits, key=lambda s: (domains.index(s["entity_id"].split(".", 1)[0]), s["entity_id"])):
        once.setdefault(label(s).lower(), s)
    return list(once.values())


def plural_lights(name: str, hits: list[dict[str, Any]]) -> bool:
    """"The lounge lights" are all of them."""
    words = _words(name)
    return bool(words) and words[-1] in ("lights", "lamps") and all(s["entity_id"].startswith("light.") for s in hits)


# ---- the question, kept until the next message ----

def ask(siris: "SirisAI", conversation_id: str, question: Question, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    kept = {c: q for c, q in (siris.state.get(KEY) or {}).items() if datetime.fromisoformat(q["at"]) > now - KEEP_FOR}
    kept[conversation_id] = {"at": now.isoformat(), "phrase": question.phrase,
                             "options": [{"label": o.label, "tool": o.tool, "arguments": o.arguments, "reply": o.reply} for o in question.options]}
    siris.state.set(KEY, dict(list(kept.items())[-20:]))
    return question.text


def answered(siris: "SirisAI", conversation_id: str, text: str, now: datetime | None = None) -> tuple[list[Option], str] | None:
    """What the reply to a question chose, and the words first said: [] for "neither". None when nothing was asked, it
    was too long ago, or this is about something else. Either way the question is over."""
    pending = dict(siris.state.get(KEY) or {})
    asked = pending.pop(conversation_id, None)
    if asked is None:
        return None
    siris.state.set(KEY, pending)
    if datetime.fromisoformat(asked["at"]) < (now or datetime.now(UTC)) - KEEP_FOR:
        return None
    options = [Option(**o) for o in asked["options"]]
    phrase = asked.get("phrase") or ""
    if _NEITHER.match(text):
        return [], phrase
    if _BOTH.match(text) or len(options) == 1 and _YES.match(text):
        return options, phrase
    chosen = choose(options, text)
    return ([chosen], phrase) if chosen is not None else None


def choose(options: list[Option], text: str) -> Option | None:
    said = [w for w in re.findall(r"[a-z0-9]+", text.lower().replace("\u2019", "'").replace("'", "")) if w not in _ANSWER_FILLER]
    names = [[_stem(w) for w in _words(o.label)] for o in options]
    if not said:   # "the one": nothing chosen, except "the first one" below
        return None
    if len(said) > 6:
        return None
    stems = [_stem(w) for w in said]
    exact = [o for o, n in zip(options, names, strict=True) if n == stems]
    if len(exact) == 1:
        return exact[0]
    fits = [(o, n) for o, n in zip(options, names, strict=True) if all(w in n for w in stems)]
    if len(fits) == 1:
        return fits[0][0]
    if len(said) == 1 and said[0] in _PLACE:
        at = _PLACE[said[0]]
        return options[at] if -1 <= at < len(options) else None
    return None


# ---- what the model chose ----

@dataclass
class Settled:
    arguments: dict[str, Any]
    question: Question | None = None


def settle(siris: "SirisAI", said: str, name: str, arguments: dict[str, Any], earlier: str = "") -> Settled:
    """Before a device call the model chose runs: the device your words name, or a question when they fit several
    equally. `earlier`: the last few messages, since "turn it off" is about what was just said."""
    same = Settled(arguments)
    slot = "player" if name == "home_assistant_media_control" else "entity_id"
    chosen = arguments.get(slot)
    if name not in GUARDED or not isinstance(chosen, str) or "." not in chosen or _MANY.search(said or ""):
        return same
    domain = chosen.split(".", 1)[0]
    kinds = SWITCHED if domain in SWITCHED else (domain,)
    if domain not in (*SWITCHED, "media_player", "climate", "cover", "lock"):
        return same
    spoken = [w for w in _words(said) if w not in _VERBS]
    stems = {_stem(w) for w in spoken}
    if not stems or any(w in ("lights", "lamps", "blinds", "switches", "fans") for w in spoken):
        return same
    found = [s for s in states(siris) if s["entity_id"].split(".", 1)[0] in kinds]
    names = {s["entity_id"]: {_stem(w) for w in _words(label(s))} for s in found}
    if chosen not in names:
        return same   # a misspelt id: the tool looks for the closest itself
    named = [s for s in found if names[s["entity_id"]] and names[s["entity_id"]] <= stems]
    longest = max((len(names[s["entity_id"]]) for s in named), default=0)
    named = [s for s in named if len(names[s["entity_id"]]) == longest]
    if named:
        if len(named) == 1 and longest > 1 and chosen != named[0]["entity_id"] and not (names[chosen] <= stems):
            meant = named[0]["entity_id"]
            changed = {**arguments, slot: meant}
            if "domain" in changed and changed["domain"] == domain:
                changed["domain"] = meant.split(".", 1)[0]
            return Settled(changed)
        return same
    telling = {w: stems & w_names for w, w_names in names.items()}
    best = max((len(v) for v in telling.values()), default=0)
    fits = [s for s in found if best and len(telling[s["entity_id"]]) == best and telling[s["entity_id"]] - {_stem(g) for g in _GENERIC}]
    if len({label(s).lower() for s in fits}) < 2 or len(fits) > MOST or chosen not in {s["entity_id"] for s in fits}:
        return same
    before = {_stem(w) for w in _words(earlier)}
    if names[chosen] <= before:
        return same   # it was just being talked about
    options = []
    for s in fits:
        changed = {**arguments, slot: s["entity_id"]}
        if changed.get("domain") == domain:
            changed["domain"] = s["entity_id"].split(".", 1)[0]
        options.append(Option(label(s), name, changed, "Done."))
    return Settled(arguments, Question(options, phrase=said))


__all__ = ["Option", "Question", "Settled", "answered", "ask", "choose", "label", "matching", "plural_lights", "settle", "states"]
