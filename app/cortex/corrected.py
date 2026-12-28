"""\"No, I meant the lounge lamp" (4.99.0).

Straight after a command was done, that puts back what it did and does it to the right thing. It used to go to the model,
which mostly did the second half and left the first light off. "Sorry, I meant on", "no, oat milk" and "I said 20%"
work the same way. "Wrong one" puts it back and asks which; the name you say next is the one.

Only the command just before counts, and only one SirisAI understood without the model. What's put back is what "undo
that" would put back, so nothing is unlocked or opened by it.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.later import Several

STILL = timedelta(minutes=3)
KEY = "corrected:asked"
RIGHT = "corrected:right"   # what "no, the lamp" came to, so that can be corrected too
_NO = r"(?:no+|nope|nah|oops|sorry|wait|whoops|hang on|my bad|actually|not (?:that|this)(?: one)?|(?:the )?wrong (?:one|light|room|list|thing)|that's (?:wrong|not (?:it|right|the one|what i (?:said|meant)))|i didn't (?:say|mean) that)"
_MEANT = r"(?:i (?:meant|said|wanted)|it's|make (?:it|that)|try)"
_SAID = re.compile(rf"^(?:{_NO}[,. ]+)+(?:{_MEANT} )?(?P<new>.+?)(?: instead)?$|^(?:i (?:meant|said)) (?P<new2>.+?)(?: instead)?$|^(?P<new3>(?:the|my) .+?),? not (?:the|my) .+$|"
                   rf"^(?:{_NO}[,. ]+)*not (?:the|my) [\w' ]+?,? (?:but )?(?P<new4>(?:the|my) .+)$", re.I)
_DONT = re.compile(rf"^(?:{_NO}[,. ]+)*(?:don't(?: do (?:that|it))?|leave (?:it|them)(?: alone| be)?|put (?:it|them) back(?: how (?:it was|they were))?)$", re.I)
_MIDWAY = re.compile(r"^(?P<a>.{8,80}?)[,. ]+(?:no wait|wait,? no|no,? sorry|sorry,? no|sorry,? i mean|no,? i mean|i mean|scratch that|no)[,. ]+(?P<b>(?!i (?:said|meant)\b).{2,60})$", re.I)
_WRONG = re.compile(rf"^(?:{_NO}[,. ]*)*(?:not (?:that|this)(?: one)?|(?:the )?wrong (?:one|light|room|list|thing)|that's (?:wrong|not (?:it|right|the one|what i (?:said|meant)))|i didn't (?:say|mean) that|not what i (?:said|meant|asked for))$", re.I)
_TAKE_OFF = re.compile(rf"^(?:{_NO}[, ]+)*(?:take|scratch|scrap|remove|delete|cancel) (?:that|it)(?: (?:back )?off(?: (?:the|my) [\w' ]*list| again)?| from (?:the|my) [\w' ]*list)?$", re.I)
_DEVICE = re.compile(r"^(?P<verb>(?:turn|switch) (?:on|off)|dim|brighten|set|pause|play|mute|unmute|make) (?P<the>the |my )?(?P<name>.+?)(?P<to> to .+|(?: a (?:little |tiny )?(?:bit|little|lot|touch))? (?:brighter|dimmer|darker)| (?:warm white|cool white|white|red|orange|yellow|green|blue|purple|pink))?$", re.I)
_LIST = re.compile(r"^(?:add|put) (?P<item>.+?) (?P<to>to|on|onto) (?:the |my )?(?P<list>.+?)$", re.I)
_TOOLS = ("home_assistant_call_service", "home_assistant_media_control", "home_assistant_add_todo_item")


def _before(siris: "SirisAI", conversation_id: str, now: datetime) -> tuple[str, list[str], datetime] | None:
    """(what was said, the tools it ran, when), for the turn before this one."""
    ran: list[str] = []
    messages = siris.conversation.get_messages(conversation_id)[-14:]
    if messages and messages[-1]["role"] == "user":
        messages = messages[:-1]
    for m in reversed(messages):
        at = datetime.fromisoformat(m["created_at"])
        at = at if at.tzinfo else at.replace(tzinfo=UTC)
        if now - at > STILL:
            return None
        if m["role"] == "tool":
            ran.append(str(m.get("tool_name") or ""))
        elif m["role"] == "user":
            return " ".join(str(m["content"]).split()), ran, at
    return None


def says_so(text: str) -> bool:
    """"No, I meant the kitchen": a correction, whatever it was of."""
    return _SAID.match(" ".join(text.split()).strip(" .!?")) is not None


def did_something(siris: "SirisAI", conversation_id: str, now: datetime) -> bool:
    """Whether the turn before this one changed anything: not only looked, and not only tried and failed (4.105.2)."""
    from app.plugins.base import ToolPermission

    if _before(siris, conversation_id, now) is None:
        return False
    messages = siris.conversation.get_messages(conversation_id)[-14:]
    if messages and messages[-1]["role"] == "user":
        messages = messages[:-1]
    for m in reversed(messages):
        if m["role"] == "user":
            return False
        tool = siris.tools.get(str(m.get("tool_name") or "")) if m["role"] == "tool" else None
        if tool is not None and tool.permission is not ToolPermission.READ and not str(m.get("content") or "").startswith('{"error"'):
            return True
    return False


def _instead(was: str, new: str) -> list[str]:
    """The ways `new` can take the place of part of `was`, a command in plain order."""
    new = re.sub(r"^(?:the|my) ", "", new.strip(), flags=re.I)
    if m := _LIST.match(was):
        if on := re.match(r"^(?:to|on|onto)? ?(?:the |my )?(?P<list>[\w' ]*list)$", new, re.I):
            return [f"add {m.group('item')} to the {on.group('list')}"]
        return [f"add {new} to the {m.group('list')}"]
    m = _DEVICE.match(was)
    if m is None:
        return []
    verb, name, to = m.group("verb"), m.group("name"), m.group("to") or ""
    if state := re.fullmatch(r"(?:turn (?:it|them) |to turn (?:it|them) )?(on|off)", new, re.I):
        return [f"turn {state.group(1)} the {name}"] if re.search(r" (?:on|off)$", verb) else []
    if level := re.fullmatch(r"(?:to )?(\d{1,3}) ?(%|percent|degrees)?", new, re.I):
        if not to.startswith(" to"):
            return []
        return [f"{verb} the {name} to {level.group(1)}{'%' if '%' in to or 'percent' in to else ''}"]
    out = [f"{verb} the {new}{to}"]
    kind = re.search(r" (light|lamp|fan|heater|tv|speaker)s?$", name, re.I)
    if kind and not re.search(r"\b(?:light|lamp|fan|heater|tv|speaker)s?\b", new, re.I):   # "no, the lounge"
        out += [f"{verb} the {new} {kind.group(1)}{s}{to}" for s in ("", "s")]
    return out


def _put_back(siris: "SirisAI", since: datetime) -> list[Any] | None:
    """The step that undoes what was just done: [] when there's nothing to, None when it can't be."""
    from app.core import undo
    from app.cortex.quick import QuickPlan

    entry = undo.last(siris)
    if entry is None or datetime.fromisoformat(entry["at"]) < since - timedelta(seconds=2):
        return []
    if any("unsafe" in s for s in entry["steps"]) or undo.needs_confirming(siris, entry=entry) or siris.tools.get("undo_last") is None:
        return None
    return [QuickPlan("undo_last", {}, "putting the first one back")]   # read out only if it fails


def _whole(siris: "SirisAI", was: str, new: str) -> tuple[str, list[Any], str] | None:
    """(the command it makes, its steps, what to say), when `new` in the place of part of `was` is one SirisAI knows."""
    from app.cortex import later, quick, spoken

    whole = spoken.command(new)
    for words in ([whole] if spoken._VERBS.match(whole) and len(whole.split()) > 2 else _instead(was, new)):  # noqa: SLF001
        right = quick.plan(siris, words)
        steps = right.steps if isinstance(right, later.Several) else [right] if isinstance(right, quick.QuickPlan) else []
        if steps and all(s.tool in _TOOLS for s in steps) and right is not None and not isinstance(right, quick.Question) and right.reply:
            return words, steps, right.reply
    return None


def plan(siris: "SirisAI", text: str, conversation_id: str | None, now: datetime | None = None) -> "Several | None":
    """`text` as app/cortex/spoken.py's `tidy` leaves it, but with its "no" and "sorry"."""
    from app.cortex import carry_on, later, quick, spoken

    if (part := _MIDWAY.match(text)) and (words := _whole(siris, spoken.command(part.group("a")), part.group("b"))):   # "the kitchen light, no wait, the lamp"
        return later.Several(words[1], words[2])
    if not conversation_id:
        return None
    now = now or datetime.now(UTC)
    asked = dict(siris.state.get(KEY) or {})
    open_ = asked.pop(conversation_id, None)
    if open_ is not None:
        siris.state.set(KEY, asked or None)
        if datetime.fromisoformat(open_["at"]) < now - STILL:
            open_ = None
    m, wrong, off, dont = _SAID.match(text), bool(_WRONG.match(text)), bool(_TAKE_OFF.match(text)), bool(_DONT.match(text))
    if open_ is None and not (m or wrong or off or dont):
        return None
    if open_ is not None:
        was, back, new = open_["was"], [], text
        if m and not wrong:
            new = next(g for g in m.groups() if g)
        if quick.plan(siris, new) is not None:   # something else, whole by itself
            return None
    else:
        before = _before(siris, conversation_id, now)
        if before is None:
            return None
        ran = [t for t in before[1] if t != "undo_last"]
        if m and not wrong and ran and ran[0] in ("music_play", "music_move") and len(ran) == 1:   # "no, in the kitchen"
            to = re.sub(r"^(?:in|on|to) ", "", next(g for g in m.groups() if g), flags=re.I)
            moved = quick.plan(siris, f"move the music to {to}")
            return later.Several([moved]) if isinstance(moved, quick.QuickPlan) and moved.tool == "music_move" else None
        if not ran or not set(ran) <= set(_TOOLS):
            return None
        settled = (siris.state.get(RIGHT) or {}).get(conversation_id) or {}
        was = str(settled["whole"]) if settled.get("said") == spoken.tidy(before[0]) else spoken.command(carry_on.in_full(siris, conversation_id, before[0]))   # NEXT_VERSION: "too bright", "no, I meant the office"
        found = _put_back(siris, before[2])
        if found is None:
            return None
        back = found
        if dont:
            return later.Several(back, "Okay, I've put that back.") if back else None
        if off:
            return later.Several(back, "Okay, it's off the list.") if back and ran == ["home_assistant_add_todo_item"] else None
        if wrong:
            if not _DEVICE.match(was) and not _LIST.match(was):
                return None
            siris.state.set(KEY, dict([*asked.items(), (conversation_id, {"at": now.isoformat(), "was": was})][-20:]))
            return later.Several(back, "Sorry, I've put that back. Which one did you mean?") if back else None
        assert m is not None
        new = next(g for g in m.groups() if g)
    if (found_ := _whole(siris, was, new)) is None:
        return None
    words_, steps, reply = found_
    reply = reply.removeprefix("Done, ")
    siris.state.set(RIGHT, dict([*(siris.state.get(RIGHT) or {}).items(), (conversation_id, {"said": text, "whole": words_})][-20:]))
    return later.Several([*back, *steps], f"Sorry. {reply[0].upper()}{reply[1:]}")


__all__ = ["plan"]
