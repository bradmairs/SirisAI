"""Offering to add what Brad said about someone to their note (NEXT_VERSION).

Some people's notes say next to nothing ("Brad's dad."), while Brad mentions them in chat all the time. What the model
picks out of a chat is filed already (app/learning/from_chat.py); this catches what it left. When a chat goes quiet and
Brad had said something about a person whose note is short (vault engine 3.85, `people` → `little`), there's one card with
his own sentence: add it, or don't. Nothing is written without the tap, and the same sentence is never offered twice.

No model is involved: a sentence has to name them (their name, an alias, a first name nobody else in the notes has, or
"my brother"), state something, and not be about today.
"""
from __future__ import annotations

import hashlib
import re
from typing import TYPE_CHECKING, Any

from app.core import secrets_guard
from app.hub.attention import action, register_action
from app.second_brain.worth_keeping import pointless, statements

if TYPE_CHECKING:
    from app.core.siris import SirisAI

SOURCE = "brain_person"   # attention source
_RELATIONS = {"mother": "mum|mom|mother", "father": "dad|father", "brother": "brother", "sister": "sister", "wife": "wife"}
# First names that are ordinary words too: those people need their full name.
_WORDS = {"will", "mark", "may", "art", "grace", "hope", "joy", "april", "june", "bill", "rob", "sue", "pat", "jack", "dawn", "faith", "rose", "drew", "chase"}
_PASSING = re.compile(r"\b(?:to(?:day|night|morrow)|yesterday|this (?:morning|afternoon|evening|week(?:end)?)|right now|just now|in a (?:minute|bit)|on (?:the|his|her) way|"
                      r"(?:watch|play|listen)(?:ing|ed)|(?:call|text|ring|message|remind)(?:ed|ing)?)\b", re.I)


def _names(person: dict[str, Any], everyone: list[str]) -> re.Pattern[str]:
    first = person["title"].split()[0]
    names = [person["title"], *(a for a in person.get("aliases") or [] if len(a) > 2)]
    if sum(t.split()[0].lower() == first.lower() for t in everyone) == 1:
        names.append(first)
    exact = "|".join(re.escape(n) for n in names if n.lower() not in _WORDS)
    kin = _RELATIONS.get(str(person.get("relation") or "").lower())
    return re.compile("|".join(filter(None, [rf"(?<!\w)(?:{exact})(?!\w)" if exact else "", rf"(?i:\bmy (?:{kin})\b)" if kin else ""])) or r"(?!)")


def said_about(messages: list[dict[str, Any]], little: list[dict[str, Any]], everyone: list[str]) -> list[tuple[str, str]]:
    """(person, sentence) for what Brad stated about people whose notes say little."""
    from app.second_brain import jobs

    people = [(p["title"], _names(p, everyone)) for p in little]
    out = []
    for m in messages:
        if m["role"] != "user":
            continue
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", statements(str(m["content"] or "").replace("\u2019", "'"))):
            sentence = " ".join(sentence.split())
            if not 5 <= len(sentence.split()) <= 60 or _PASSING.search(sentence) or secrets_guard.holds_secret(sentence):
                continue
            who = [title for title, names in people if names.search(sentence)]
            item = {"title": who[0], "content": sentence} if len(who) == 1 else None
            if item and not (jobs.momentary(item) or jobs.workout_log(item) or pointless(item)):
                out.append((who[0], sentence))
    return out


def offer(siris: "SirisAI", messages: list[dict[str, Any]], filed: set[str]) -> str | None:
    """Raise a card for the first thing worth adding. `filed` are the notes this chat has already gone onto."""
    from app.learning.from_chat import _already_says

    brain = siris.second_brain
    if brain is None or not any(m["role"] == "user" and statements(str(m["content"] or "")) for m in messages):
        return None
    little = brain.people().get("little") or []
    if not little:
        return None
    everyone = [n["title"] for n in brain.list_notes() if n.get("type") == "person"]
    for person, sentence in said_about(messages, little, everyone):
        if person in filed or _already_says(brain, {"title": person, "content": sentence}):
            continue
        key = f"{SOURCE}:{hashlib.sha1(f'{person}|{sentence}'.lower().encode()).hexdigest()[:12]}"
        if siris.attention.raise_item(key, "suggestion", f"Add this to {person}'s note?", source=SOURCE, severity="info",
                                      body=f"You said: “{sentence}” Their note doesn't say much yet.",
                                      payload={"person": person, "said": sentence}, reopen=False,
                                      actions=[action("add", "Add it"), action("no", "No thanks")]):
            return person
    return None


def _add(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
    done = siris.second_brain.learn([{"title": payload["person"], "content": f"Brad said: “{payload['said']}”", "type": "person",
                                      "tags": ["siris-chat"], "source": "SirisAI conversation"}])
    return done, f"Added to {payload['person']}'s note"


register_action(SOURCE, "add", _add)
register_action(SOURCE, "no", lambda siris, item, payload, trigger: (None, "Not added"))
