"""Your own words for things (4.98.0).

- "When I say movie time, dim the lounge lights to 20% and turn off the kitchen." From then on "movie time" is that
  sentence, exactly as if you'd said it: the same shortcuts, the same questions, the same OK for anything that needs one.
- "When I say the big light I mean the lounge lamp." A name, put in place wherever it comes up: "dim the big light".

They're kept as words, not steps, so they keep working when the house changes. A phrase isn't looked for inside what
another one means, so they can't go round in circles.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _Miss, _rx

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan

KEY = "taught:phrases"
MOST = 60
LONGEST = 400
_ASKED = r"^(?:(?:hey |ok )?siris,? )?(?:please |can you |from now on,? |remember(?: that)?,? )*"
_NAME = re.compile(_ASKED + r"(?:when(?:ever)?|if) i say [\"“']?(?P<phrase>.+?)[\"”']?,? (?:then )?i(?: actually|'m)? mean(?:ing)? (?P<means>.+)$", re.I)
_SAY = re.compile(_ASKED + r"(?:when(?:ever)?|if) i say [\"“'](?P<phrase>[^\"”]+?)[\"”'],? (?:then |i want you to |you should |please |it means |that means )*(?P<means>.+)$|" +
                  _ASKED + r"(?:when(?:ever)?|if) i say (?P<phrase2>[^,:]+?)[,:] ?(?:then |i want you to |you should |please |it means |that means )*(?P<means2>.+)$", re.I)
_SAY_ON = re.compile(_ASKED + r"(?:when(?:ever)?|if) i say (?P<rest>.+)$", re.I)   # no comma: "when I say movie time turn off the lights"
_MEANS = re.compile(r"^(?:from now on,? )?[\"“']?(?P<phrase>[\w' ]{2,40}?)[\"”']? means (?P<means>.+)$", re.I)
_LIST = _rx(r"(?:what|which) (?:phrases|words|names|commands|shortcuts) (?:have i taught you|did i teach you|do you know|have you learn(?:ed|t))|what have i taught you(?: to say| to do)?|(?:list|show)(?: me)? (?:my|the) (?:phrases|own words|shortcuts)")
_WHAT = _rx(r"what (?:does|do) [\"“']?(?P<phrase>.+?)[\"”']? mean|what happens (?:when|if) i say [\"“']?(?P<phrase2>.+?)[\"”']?")
_FORGET = re.compile(r"^(?:forget|delete|remove|unlearn) (?:the |my )?(?P<kind>phrase|shortcut|name|command)?(?: for)? ?[\"“']?(?P<phrase>.+?)[\"”']?$|^stop (?:doing (?:that|it|this|anything) )?when i say [\"“']?(?P<phrase2>.+?)[\"”']?$", re.I)
# Words an answer or an everyday sentence is made of: taking one over would break talking to it.
_TAKEN = frozenset("yes no yeah yep nope ok okay sure stop cancel please thanks thank you never mind siris hey hello hi it that this them what who when where why how on off the a an and or not i me my "
                   "so do too light lights lamp tv door doors heater music timer alarm today tomorrow tonight now later undo help again go continue more".split())


def every(siris: "SirisAI") -> list[dict[str, Any]]:
    return list(siris.state.get(KEY) or [])


def _plain(text: str) -> str:
    return re.sub(r"^(?:the|my|our) ", "", " ".join(re.sub(r"[^\w' ]+", " ", (text or "").replace("\u2019", "'").lower()).split()))


def find(siris: "SirisAI", phrase: str) -> dict[str, Any] | None:
    return next((p for p in every(siris) if _plain(p["phrase"]) == _plain(phrase)), None)


def wrong(phrase: str, means: str) -> str | None:
    words = _plain(phrase).split()
    if not words or not _plain(means):
        return "Tell me what you'll say and what it means."
    if len(words) > 12 or len(phrase) > 90:   # NEXT_VERSION: a whole request it got wrong, too
        return "That's a lot to say each time. Give me something shorter."
    if set(words) <= _TAKEN:
        return f"I can't use \"{phrase}\": it's part of ordinary sentences. Try something with another word in it."
    if len(means) > LONGEST:
        return "That's too long for one phrase."
    if _plain(phrase) == _plain(means):
        return "That means the same thing already."
    return None


def teach(siris: "SirisAI", phrase: str, means: str, name: bool = False) -> dict[str, Any]:
    phrase, means = " ".join(phrase.split()).strip(" \"“”.,!?"), " ".join(means.split()).strip(" \"“”.")
    if problem := wrong(phrase, means):
        raise ValueError(problem)
    was = find(siris, phrase)
    kept = [p for p in every(siris) if was is None or p != was]
    if len(kept) >= MOST:
        raise ValueError(f"I already know {MOST} of your phrases. Ask me what they are and tell me one to forget.")
    siris.state.set(KEY, [*kept, {"phrase": phrase, "means": means, "name": name, "at": datetime.now(UTC).date().isoformat()}])
    said = f"Okay. When you say \"{phrase}\" I'll know you mean {means}." if name else f"Okay. \"{phrase[0].upper()}{phrase[1:]}\" now means \"{means}\"."
    return {"phrase": phrase, "means": means, "was": was, "message": said + (f" It used to mean \"{was['means']}\"." if was and was["means"] != means else "")}


def forget(siris: "SirisAI", phrase: str) -> dict[str, Any]:
    was = find(siris, phrase)
    if was is None:
        raise ValueError(f"You haven't taught me \"{phrase}\".")
    siris.state.set(KEY, [p for p in every(siris) if p != was])
    return {"forgotten": True, "was": was, "message": f"Okay, \"{was['phrase']}\" doesn't mean anything special now."}


_POLITE = re.compile(r"^(?:(?:hey|ok|okay) siris|siris|please)[, ]+|[, ]+(?:please|siris)$", re.I)


def meaning(siris: "SirisAI", text: str) -> str | None:
    """What `text` stands for, or None when nothing in it was taught."""
    known = every(siris)
    if not known or not text or len(text) > 300 or teaching(text) or _FORGET.match(text.strip(" .!")) or _WHAT.match(text.strip(" .!?")):
        return None
    said = _POLITE.sub("", _POLITE.sub("", " ".join(text.split()).strip(" .!")))
    whole = find(siris, said)
    first = text.replace("\u2019", "'")
    out = str(whole["means"]) if whole is not None and not whole["name"] else first
    names = sorted((p for p in known if p["name"]), key=lambda p: -len(p["phrase"]))
    if names:
        by = {_plain(p["phrase"]): re.sub(r"^(?:the|my|our) ", "", p["means"], flags=re.I) for p in names}
        out = re.sub(rf"\b(?:{'|'.join(re.escape(n) for n in by)})\b(?!['’-]\w)", lambda m: by[" ".join(m.group(0).lower().split())], out, flags=re.I)   # once, all together
    return out if out != first else None


def teaching(text: str) -> tuple[str, str, bool] | None:
    """(phrase, what it means, whether it's a name), from "when I say ..."; None when it isn't that, or isn't clear."""
    text = " ".join((text or "").replace("\u2019", "'").split()).rstrip(" .!")
    if m := _NAME.match(text):
        return m.group("phrase"), m.group("means"), True
    if m := _SAY.match(text):
        return m.group("phrase") or m.group("phrase2"), m.group("means") or m.group("means2"), False
    return None


def command(siris: "SirisAI", text: str, understood: Any) -> "QuickPlan | None":
    """`understood(words)`: whether a sentence is one that's known without the model."""
    from app.cortex.quick import QuickPlan

    text = " ".join((text or "").replace("\u2019", "'").split()).rstrip(" .!")
    found = teaching(text)
    if found is None and (m := _SAY_ON.match(text)):   # where does the phrase end? Where what's left is something it can do
        words = m.group("rest").split()
        for n in range(1, min(len(words) - 1, 7)):
            if understood(" ".join(words[n:])):
                found = " ".join(words[:n]), " ".join(words[n:]), False
                break
    if found is None and (m := _MEANS.match(text)) and understood(m.group("means")):
        found = m.group("phrase"), m.group("means"), False
    if found is not None and found[2] and understood(found[1]):   # "when I say movie time I mean turn off the lights"
        found = found[0], found[1], False
    if found is not None:
        return QuickPlan("teach_phrase", {"phrase": found[0], "means": found[1], **({"is_name": True} if found[2] else {})}, None)
    m = _FORGET.match(text)
    if m and (known := find(siris, m.group("phrase") or m.group("phrase2"))) is not None:
        return QuickPlan("forget_phrase", {"phrase": known["phrase"]}, None)
    return None


def _every(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        rows = found["phrases"]
        if not rows:
            return "None yet. Teach me one: \"when I say movie time, dim the lounge lights\"."
        return "You've taught me:\n" + "\n".join(f"- \"{p['phrase']}\": {p['means']}" for p in rows)

    return Instant([("taught_phrases", {})], say)


def _what(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    phrase = m.group("phrase") or m.group("phrase2")
    if find(siris, phrase) is None:
        return None   # an ordinary word

    def say(found: Any) -> str:
        p = next((p for p in found["phrases"] if _plain(p["phrase"]) == _plain(phrase)), None)
        if p is None:
            raise _Miss
        return f"You taught me that \"{p['phrase']}\" means \"{p['means']}\"."

    return Instant([("taught_phrases", {})], say)


SHAPES = [("phrases", _LIST, _every), ("what a phrase means", _WHAT, _what)]

__all__ = ["KEY", "SHAPES", "command", "every", "find", "forget", "meaning", "teach", "teaching"]
