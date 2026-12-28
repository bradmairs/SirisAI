""""Try again", "that's wrong", "are you sure?" (4.102.0).

By themselves those say nothing about what to look up, so the model answered them from the conversation: it said sorry
and gave the same answer, or changed a right one because it was doubted. Now the question before is worked out again:

- "try again", "check again", "are you sure?": the same question, read fresh. The answer says whether it's the same.
- "that's wrong", "that's not what I asked": the model gets the question again, with the answer that was wrong, and can't
  make the very same lookup a second time (`tried`). "No, I asked about the bathroom" puts that in the question.
- After two goes it stops guessing and says so.

After a command, "try again" sends it again only when once more does no harm (a light, not a reminder). "No, the lamp"
after a command is app/cortex/corrected.py, which is asked first.
"""

from __future__ import annotations

import difflib
import json
import re
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.cortex import voiced

if TYPE_CHECKING:
    from app.core.siris import SirisAI

STILL = timedelta(minutes=15)
MOST = 2   # goes after the first answer
_LEAD = r"^\W*(?:(?:no+|nope|nah|um+|hmm+|sorry|wait|hang on|hey|ok(?:ay)?|siris|please|but|well|actually|(?:can|could|would) you(?: please)?)\W+)*"
_END = r"(?:\W+(?:please|siris|then|for me|now|properly|though|mate|thanks))*\W*$"
_AGAIN = re.compile(
    _LEAD + r"(?:(?:try|check|look|ask|search)(?: (?:it|that|them))?(?: up)? (?:again|once more|one more time)|(?:have|take) another (?:go|look|try)|double[- ]?check(?: (?:that|it))?|"
    r"(?:are you|you) (?:really |quite |absolutely )?(?:sure|certain)(?: (?:about|of) (?:that|this|it))?|is that (?:really )?(?:right|correct|true))" + _END, re.I)
_WRONG = re.compile(
    _LEAD + r"(?:(?:that|this|it)(?:'s| is| was)(?: still| just| completely| totally| all)? (?:wrong|incorrect|not (?:right|correct|true|it|what i (?:asked|meant|wanted|said)(?: for| about)?))|"
    r"(?:that|this|it)(?: still)? (?:isn't|wasn't) (?:right|correct|true|it|what i (?:asked|meant|wanted|said)(?: for| about)?)|(?:that|this|it) can't be (?:right|correct|true)|"
    r"(?:not|that's not) what i (?:asked|meant|wanted|said)(?: for| about)?|(?:still )?(?:wrong|incorrect)(?: again| answer)?|you(?:'ve)? (?:got|have) (?:that|it) wrong|you(?:'re| are) (?:still )?wrong|"
    r"wrong answer|you misunderstood(?: me)?|you didn't answer (?:my|the) question)(?:[,.;: ]+(?P<more>.+?))?" + _END, re.I)
_ASKED_ABOUT = re.compile(_LEAD + r"i (?:asked|was asking|meant|wanted to know|said)(?: you)?(?: (?:about|for))? (?P<more>.+?)" + _END, re.I)
_MORE = re.compile(r"^(?:i (?:asked|was asking|meant|wanted(?: to know)?|said)(?: (?:about|for))?|it's|it is|it was|try|look (?:in|at)|check) ", re.I)

# What the last answer had already looked up, for this turn: the same lookup again can only give the same answer.
_tried: ContextVar[frozenset[str]] = ContextVar("siris_already_tried", default=frozenset())


@dataclass
class Asked:
    kind: str           # "again" | "wrong"
    more: str = ""      # what they added: "I asked about the bathroom" -> "the bathroom"
    short: bool = False   # only what it's about, so it may stand in the place of part of the question


@dataclass
class Before:
    request: str
    answer: str
    ran: list[tuple[str, dict[str, Any], Any]] = field(default_factory=list)
    goes: int = 0       # "try again" and "that's wrong" since the question


def asked(text: str) -> Asked | None:
    text = " ".join((text or "").replace("\u2019", "'").split())
    if not text or len(text) > 200:
        return None
    if _AGAIN.match(text):
        return Asked("again")
    if m := _WRONG.match(text):
        more = (m.group("more") or "").strip()
        bare = _MORE.sub("", more).strip()
        return Asked("wrong", bare, bool(bare) and len(bare.split()) <= 5)
    if m := _ASKED_ABOUT.match(text):
        return Asked("wrong", m.group("more").strip(), len(m.group("more").split()) <= 5)
    return None


def _content(raw: Any) -> Any:
    try:
        return json.loads(raw or "null")
    except (TypeError, ValueError):
        return raw


def before(siris: "SirisAI", conversation_id: str, now: datetime | None = None) -> Before | None:
    """The question this is about, and what was answered last. The newest message is this one."""
    now = now or datetime.now(UTC)
    messages = siris.conversation.get_messages(conversation_id)[-60:]
    if messages and messages[-1]["role"] == "user":
        messages = messages[:-1]
    out = Before("", "")
    latest = True   # still in the turn just before this one
    for m in reversed(messages):
        at = datetime.fromisoformat(m["created_at"])
        if now - (at if at.tzinfo else at.replace(tzinfo=UTC)) > STILL:
            break
        text = " ".join(str(m.get("content") or "").split())
        if m["role"] == "assistant" and latest and not out.answer:
            out.answer = " ".join(voiced.plain(str(m.get("content") or "")).split())
        elif m["role"] == "tool":   # from every go so far, so a third doesn't repeat the first
            out.ran.append((str(m.get("tool_name") or ""), dict(m.get("tool_arguments") or {}), _content(m.get("content"))))
        elif m["role"] == "user":
            if (again := asked(text)) is None or (again.kind == "wrong" and _ASKED_ABOUT.match(text) and out.goes >= MOST):
                out.request = text.split("[[image:")[0].strip()
                break
            out.goes += 1
            latest = False
    out.ran.reverse()
    return out if out.request else None


def failed(was: Before) -> bool:
    """There was no answer, or it was one that gave up."""
    from app.cortex import talk

    broke = any(isinstance(output, dict) and output.get("error") for _, _, output in was.ran[-1:])
    return not was.answer or broke or talk.NOT_DONE in was.answer or talk.gave_up(was.answer)


def _key(name: str, arguments: dict[str, Any] | None) -> str:
    kept = {k: str(v).strip().lower() for k, v in (arguments or {}).items() if v not in (None, "", [], {})}
    return f"{name} {json.dumps(kept, sort_keys=True)}"


def begin() -> None:
    _tried.set(frozenset())


def block(was: Before) -> None:
    _tried.set(frozenset(_key(name, arguments) for name, arguments, _ in was.ran))


def tried(name: str, arguments: dict[str, Any] | None) -> bool:
    return bool(_tried.get()) and _key(name, arguments) in _tried.get()


SAME = ("That's the lookup the wrong answer came from, so it wasn't run again. Use a different tool, or different details (another name, room, "
        "day or search words). If there's nothing else to try, say plainly what you checked and that you couldn't find better.")


def question(was: Before, said: Asked) -> str:
    """What the model is asked this time, in the place of "that's wrong"."""
    return f"{was.request.rstrip()} ({said.more})" if said.more else was.request


def instead(siris: "SirisAI", was: Before, said: Asked) -> list[str]:
    """The questions it may have been: the one before with what they said in it, or what they said by itself."""
    from app.cortex import followed, instant, spoken

    whole = followed._with(spoken.tidy(was.request), f"what about {said.more}", lambda t: instant._find(siris, t), instant._all_shapes()) if said.short else None  # noqa: SLF001
    return [*([whole] if whole else []), said.more]


def nudge(was: Before, said: Asked) -> str:
    looked = list(dict.fromkeys(f"{name}({json.dumps(arguments, default=str)[:120]})" for name, arguments, _ in was.ran))
    how = f" It came from {', '.join(looked[-4:])}." if looked else " Nothing was looked up for it."
    if not was.answer:
        return "You were asked this a moment ago and something went wrong before you could answer. Answer it now."
    if said.kind == "again":
        return (f"You already answered this once: \"{was.answer[:500]}\".{how} The user wants it checked. Look it up again now rather than repeating it, then "
                "say whether it's the same. If it was right, stand by it: don't change a right answer because it was doubted.")
    return (f"You already answered this once: \"{was.answer[:500]}\".{how} The user says that's wrong or isn't what they asked. Read the question again and look "
            "it up another way: a different tool, or different details. Don't give the same answer again and don't apologise at length. If you can't tell what "
            "was wrong with it, ask one short question.")


def enough(was: Before) -> str:
    return (f"I've had {['', 'one more go', 'two more goes'][min(was.goes, MOST)]} at that and I'm still getting it wrong, so I'll stop guessing. I've put it on the list of things I get "
            "wrong. If there's another way to say it, try that, and I can remember what you meant.")


def compared(was: Before, text: str) -> str:
    """How a fresh reading is given to someone who doubted the first."""
    if failed(was):
        return text
    plain = lambda t: re.sub(r"\W+", " ", t.lower()).strip()  # noqa: E731
    old = plain(re.sub(r"^I checked again(?:, and it's the same|\. It's different now)?[.:] ", "", was.answer))
    if old == plain(text):
        return f"I checked again, and it's the same: {text}"
    # In the same words with something else in them it's changed; in other words it may only be said differently.
    changed = difflib.SequenceMatcher(None, old, plain(text)).ratio() > 0.6
    return f"I checked again. It's different now: {text}" if changed else f"I checked again: {text}"


__all__ = ["Asked", "Before", "MOST", "SAME", "asked", "before", "begin", "block", "compared", "enough", "failed", "instead", "nudge", "question", "tried"]
