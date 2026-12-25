"""Replying to a card (4.70): a chat turn about one thing in SirisOS's "Needs you".

The box on a card sends what Brad typed with which card it was on. The card is what makes "Hostplus, high growth" or
"do that on Sunday" mean something, so the turn knows its title and text, keeps its tools, and skips the shortcuts that
read a message by itself.

The day's question (app/second_brain/asking.py) goes further: an answer to it is saved as he said it, on the note it was
about, without waiting on a model to choose to. Then the card closes and it isn't asked again. A question back, or "not
sure", is an ordinary turn, and the card stays.
"""

from __future__ import annotations

import re
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any

from app.core.taint import sanitize_untrusted
from app.cortex.guards import is_question

if TYPE_CHECKING:
    from app.core.siris import SirisAI

REPLYING = "The user is replying to a card SirisOS showed them."
SAVERS = {"brain_learn", "remember", "brain_record_decision", "remember_entity_fact"}
# Not an answer to the question: he doesn't know, or is telling SirisAI what to do about it.
_NO_ANSWER = re.compile(
    r"^\W*(?:(?:i )?(?:don'?t|do not) (?:know|remember|have (?:one|any)|want)|(?:i'?m )?not sure|no idea|unsure|dunno|not now|later|skip|pass|never ?mind|ignore|dismiss|stop|cancel|"
    r"ask me|remind me|(?:i'?ll|let me) (?:check|look|find|get back|tell you)|(?:can|could|would|will) you|please|look|check|search|find|show|open|read|why|what do you mean)\b", re.I)

_card: ContextVar[dict[str, Any] | None] = ContextVar("siris_turn_card", default=None)


def current() -> dict[str, Any] | None:
    return _card.get()


def begin(siris: "SirisAI", card: dict[str, Any] | None) -> dict[str, Any] | None:
    """The card this turn is about. SirisAI's own come from its feed, so what one says is never taken from the request."""
    found = None
    if card:
        item = siris.attention.get(int(card["id"])) if card.get("id") else None
        if item is not None:
            found = {"id": item["id"], "source": item["source"], "app": "SirisAI", "title": item["title"], "body": item["body"], "open": item["status"] == "open"}
        elif card.get("title"):
            found = {"id": None, "source": "", "app": card.get("app") or "SirisOS", "title": card["title"], "body": card.get("body") or "", "open": False}
    _card.set(found)
    return found


def context_line() -> str | None:
    """What the card says, as data: a card can quote an email or a device's name."""
    card = _card.get()
    if card is None:
        return None
    return (f"The card the user is replying to (from {sanitize_untrusted(card['app'], 60)}): “{sanitize_untrusted(card['title'], 300)}”"
            + (f" {sanitize_untrusted(card['body'], 1200)}" if card["body"] else ""))


def instruction() -> str | None:
    return None if _card.get() is None else (
        f"{REPLYING} Read their message as an answer to it or a question about it, even when it's only a few words. "
        "The card is in the background records below. Do what they ask with your tools; if they give you a fact to keep, save it.")


def _question(siris: "SirisAI") -> dict[str, Any] | None:
    from app.second_brain import asking

    card = _card.get()
    return card if card and card["open"] and card["source"] == asking.QUESTION else None


def answers(siris: "SirisAI", prompt: str) -> dict[str, Any] | None:
    """What to save, when this is an answer to the day's question."""
    card = _question(siris)
    said = " ".join(prompt.replace("\u2019", "'").split())
    if card is None or not said or is_question(said) or _NO_ANSWER.match(said):
        return None
    from app.second_brain import asking

    gap = asking.gap_of(siris.attention._payload(card["id"]))  # noqa: SLF001
    if gap is None:
        return None
    title = gap["title"].strip().rstrip("?").strip()
    asked = f"“{gap['title']}”" if gap["kind"] in ("unknown", "unwritten") else f"“{gap['detail']}”"
    return {"title": title[:1].upper() + title[1:120], "content": f"Asked {asked}, Brad said: {prompt.strip()}", "source": "Brad's answer to Siris's question"}


_YES = re.compile(r"^\W*(?:(?:yes|yep|yeah|yup|correct|right|true|it is|that'?s right|still (?:is|right|true|correct|the same)|no change|same)\W*)+$", re.I)


def still_right(siris: "SirisAI", prompt: str) -> bool:
    """"Yes" to "Is this still right?" (NEXT_VERSION): the note stays as it is, and isn't asked about for six months."""
    card = _question(siris)
    if card is None or not _YES.match(" ".join(prompt.replace("\u2019", "'").split())):
        return False
    from app.second_brain import asking

    gap = asking.gap_of(siris.attention._payload(card["id"]))  # noqa: SLF001
    if gap is None or gap["kind"] != "stale":
        return False
    asking.still_true(siris, gap)
    saved(siris)
    return True


def saved(siris: "SirisAI") -> None:
    """The question's been answered: put its card away and don't ask it again."""
    card = _question(siris)
    if card is not None:
        from app.second_brain import asking

        asking.answered(siris, card)
