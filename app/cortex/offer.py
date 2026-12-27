"""An offer you can answer with "yes" (4.88.0).

"Good night" says what's still on and asks "Shall I turn them off?". What a yes would do is worked out by code when the
question is asked and kept for five minutes, so a yes does exactly that: no model reads the "yes" and decides again.
Only things that need no OK of their own are offered.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan

KEY = "offer:pending"
KEEP_FOR = timedelta(minutes=5)
_YES = re.compile(r"^\W*(?:(?:yes|yeah|yep|yup|sure|ok(?:ay)?|please|do it|do that|go ahead|go on|go for it|please do|sounds good|(?:turn|switch) (?:them|it|those|everything|both)(?: all)? off|"
                  r"(?:all|both) of them|both|all|thanks|thank you|siris|mate)\W*)+$", re.I)
_ONLY_THANKS = re.compile(r"^\W*(?:thanks|thank you|siris|mate|all|both|\W)+$", re.I)
_NO = re.compile(r"^\W*(?:no|nope|nah|not now|leave (?:them|it)(?: on)?|don't|never ?mind|it's fine|they're fine|no need)(?:\W+(?:thanks|thank you|siris|mate|it's fine|leave (?:them|it)(?: on)?))*\W*$", re.I)


def make(siris: "SirisAI", conversation_id: str, steps: list["QuickPlan"], now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    kept = {c: o for c, o in (siris.state.get(KEY) or {}).items() if datetime.fromisoformat(o["at"]) > now - KEEP_FOR}
    kept[conversation_id] = {"at": now.isoformat(), "steps": [{"tool": s.tool, "arguments": s.arguments, "reply": s.reply} for s in steps]}
    siris.state.set(KEY, dict(list(kept.items())[-20:]))


def answered(siris: "SirisAI", conversation_id: str, text: str, now: datetime | None = None) -> list["QuickPlan"] | None:
    """What a yes does, [] for no, None when nothing was offered or this is about something else. Either way it's over."""
    from app.cortex.quick import QuickPlan

    pending = dict(siris.state.get(KEY) or {})
    offered = pending.pop(conversation_id, None)
    if offered is None:
        return None
    siris.state.set(KEY, pending)
    if datetime.fromisoformat(offered["at"]) < (now or datetime.now(UTC)) - KEEP_FOR:
        return None
    if _NO.match(text.replace("\u2019", "'")):
        return []
    if _YES.match(text) and not _ONLY_THANKS.match(text):
        return [QuickPlan(s["tool"], s["arguments"], s["reply"]) for s in offered["steps"]]
    return None


def teaching(siris: "SirisAI", conversation_id: str) -> bool:
    """What's on offer is learning a phrase (NEXT_VERSION, app/learning/stumbles.py)."""
    return any(s["tool"] == "teach_phrase" for s in ((siris.state.get(KEY) or {}).get(conversation_id) or {}).get("steps") or [])


# ---- what's still on ----

def turn_off(siris: "SirisAI", *, heaters: bool, leave: set[str] | None = None) -> tuple[list["QuickPlan"], list[str]]:
    """(the steps that turn off what's on, their names): the lights as one step, then what's playing, then heaters when
    you're leaving. Things that need an OK are left out."""
    from app.cortex import clarify
    from app.cortex.quick import QuickPlan, _allowed

    excluded = siris.restricted_tool_names_to_exclude() | siris._guest_hidden_tools()  # noqa: SLF001
    states = clarify.states(siris)
    if leave:   # 4.96.0: "everything except the heater"
        states = [s for s in states if s["entity_id"] not in leave and not clarify._members(s) & leave]  # noqa: SLF001

    def kind(domain: str, *are: str) -> list[dict[str, Any]]:
        return [s for s in states if s["entity_id"].startswith(f"{domain}.") and s.get("state") in are]

    steps: list[QuickPlan] = []
    names: list[str] = []
    lit = clarify.lit(states)
    lights = [s for s in lit if s["entity_id"].startswith("light.")]
    found: list[tuple[QuickPlan, list[str]]] = []
    if lights:
        said = [clarify.label(s) for s in lights]
        who = f"the {said[0]} is" if len(said) == 1 else f"{len(said)} lights are"
        ids = [s["entity_id"] for s in lights]
        found.append((QuickPlan("home_assistant_call_service", {"domain": "light", "service": "turn_off", "entity_id": ids[0] if len(ids) == 1 else ids}, f"Done, {who} off."), said))
    for s in lit[len(lights):]:   # on a switch
        found.append((QuickPlan("home_assistant_call_service", {"domain": "switch", "service": "turn_off", "entity_id": s["entity_id"]},
                                f"Done, the {clarify.label(s)} {clarify.is_are(clarify.label(s))} off."), [clarify.label(s)]))
    for s in kind("media_player", "playing"):
        found.append((QuickPlan("home_assistant_media_control", {"player": s["entity_id"], "action": "off"}, f"Done, the {clarify.label(s)} is off."), [clarify.label(s)]))
    if heaters:
        for s in [s for s in states if s["entity_id"].startswith("climate.") and s.get("state") not in ("off", "unavailable", "unknown", None)]:
            found.append((QuickPlan("home_assistant_call_service", {"domain": "climate", "service": "turn_off", "entity_id": s["entity_id"]}, f"Done, the {clarify.label(s)} is off."), [clarify.label(s)]))
    for step, said in found[:8]:
        if _allowed(siris, step, excluded):
            steps.append(step)
            names += said
    return steps, names


def others_home(siris: "SirisAI") -> bool:
    """Someone else is still here, so leaving isn't a reason to turn things off."""
    from app.cortex import clarify

    return sum(1 for s in clarify.states(siris) if s["entity_id"].startswith("person.") and s.get("state") == "home") > 1


__all__ = ["answered", "make", "others_home", "teaching", "turn_off"]
