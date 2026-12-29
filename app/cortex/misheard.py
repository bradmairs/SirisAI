"""What was probably said, when what was heard isn't anything (4.99.0).

"Turn of the launch lamp", "set a time for ten minuets", "what's the whether tomorrow". Speech-to-text and quick thumbs
both write a word that sounds the same, and each of those went to the model, which sometimes did something else. This is
only looked at when the message, as it came, is nothing SirisAI knows. The words are put right, and what comes out has
to be a whole command or question it does know, or the message goes to the model as it was said.

A name that only sounds a little like yours is asked about ("Did you mean the Lounge Lamp?"). Nothing is ever unlocked,
opened or disarmed on a guess, and a word that names a real room or thing is taken to mean it: with no bathroom light,
"the bathroom light" isn't the bedroom's.
"""

from __future__ import annotations

import difflib
import json
import re
from typing import TYPE_CHECKING, Any

from app.cortex.clarify import Question

if TYPE_CHECKING:
    from app.core.siris import SirisAI

_FIXES = [(re.compile(shape, re.I), right) for shape, right in (
    (r"^(?P<a>.{8,70}?)[,.;]? (?P=a)$", r"\g<a>"),   # said twice, or written twice
    (r"^i (?:said|told you to|asked you to) (?=(?:turn|switch|dim|set|play|pause|lock|close|open|add|remind|stop) )", ""),
    (r"^(?:tern|tun|ton|term|turned|torn|burn|trun|turn) ?(?:of|off|offer?|oft)(?= (?:the|my|all|every)\b)", "turn off"),
    (r"^(?:tern|tun|ton|term|turned|torn|trun) ?on(?= )|^turn (?:own|in|an)(?= (?:the|my)\b)", "turn on"),
    (r"^turnoff\b", "turn off"), (r"^turnon\b", "turn on"), (r"^(?:switch|which) of(?= )", "switch off"),
    (r"^((?:turn|switch) (?:the |my )?[\w' ]+?) of$", r"\1 off"),
    (r"^(?:tern|tun|torn|trun)(?= )", "turn"),
    (r"^(?:look|luck|lok)(?= the [\w' ]*door$)", "lock"),
    (r"\bminuets?\b|\bminuts?\b|\bminites?\b|\bmintues?\b", "minutes"),
    (r"^(set|start) (?:a |the )?(?:time|timing|tyre|tie|timer)(?: for| four| of)? (?=\d+ ?(?:sec|min|hour))", r"\1 a timer for "),
    (r"^(?:at|and|had|ad|ed|app)(?= .+ (?:to|two|too) (?:the |my )?[\w' ]*list$)", "add"),
    (r"\b(?:two|too)(?= (?:the |my )?[\w' ]*list$)|(?<=\w )(?:two|too)(?= \d{1,3} ?(?:%|percent|degrees))", "to"),
    (r"^(remind me|don't forget) (?:too|two)\b", r"\1 to"),
    (r"\b(?:whether|wether|weathers|wheather|wetter)\b", "weather"), (r"\b(?:for cast|four cast|forecasts|forcast)\b", "forecast"),
    (r"\b(?:lites?|lied|lice)\b(?= (?:on|off|to)\b|$)", "light"),
    (r"^(?:paws|pours|pores|pose|paused)(?= )", "pause"), (r"^play sum\b", "play some"),
    (r"^(?:who is|whose|whos)(?= (?:home|at home|here)$)", "who's"), (r"^(?:watts|what's|wot's|wats)(?= )", "what's"),
    (r"^(is|are) (.+?) lock$", r"\1 \2 locked"), (r"^(is|are) (.+?) close$", r"\1 \2 closed"),
    (r"^(is|are) (.+?) (?:of)$", r"\1 \2 off"),
)]
_ROOMS = (("lounge", "living room", "livingroom", "sitting room", "family room", "loungeroom", "lounge room"), ("study", "office"), ("bedroom", "bed room"),
          ("hallway", "hall", "corridor"), ("laundry", "utility room"), ("backyard", "back yard", "garden"), ("bathroom", "bath room"))
_NAMED = re.compile(r"^(?P<a>(?:(?:turn|switch) (?:on|off)|dim|brighten|set|pause|mute|unmute) (?:the |my )?|(?:is|are) (?:the |my )?)(?P<name>.+?)(?P<b>(?: (?:on|off)| to \d{1,3} ?(?:%|percent))?)$", re.I)
# Words that mean themselves, whatever is in the house.
_REAL = frozenset("""bathroom bedroom kitchen lounge living study office garage hallway laundry garden backyard balcony patio porch deck shed attic basement cellar nursery
 dining pantry toilet ensuite stairs upstairs downstairs entry entrance front back side left right top bottom desk bed door window gate oven stove fridge freezer kettle toaster
 dishwasher washer washing dryer machine microwave computer laptop printer router modem server alarm camera vacuum heater heating cooler aircon fan fans light lights lamp lamps
 strip blind blinds curtain curtains tv television speaker speakers music radio volume power water gas pool spa sprinkler irrigation bell doorbell phone tablet
 one two three four five six the my and all everything every main guest kids master spare outside inside indoor outdoor other same that this it them red green blue white warm cool""".split())
_LITTLE = frozenset("the and for are was has had his her our its all any can did get got how let may not now off old one out own put say see set she too two use way who why yes you".split())
_NEVER = re.compile(r"unlock|open_|disarm|_open|\"toggle\"|restart|shutdown|delete|clear_", re.I)
_CODES = {c: n for n, letters in enumerate(("bfpv", "cgjkqsxz", "dt", "l", "mn", "r"), 1) for c in letters}


def sound(word: str) -> str:
    """How a word sounds, roughly (Soundex, with K and C the same to begin with)."""
    word = re.sub(r"^(?:kn)", "n", re.sub(r"^(?:ph)", "f", re.sub(r"[^a-z]", "", word.lower())))
    if not word:
        return ""
    out, last = "k" if word[0] in "ckq" else word[0], _CODES.get(word[0])
    for c in word[1:]:
        code = _CODES.get(c)
        if code and code != last:
            out += str(code)
        if c not in "hw":
            last = code
    return out[:4].ljust(4, "0")


def _near(word: str, known: set[str]) -> tuple[str, bool] | None:
    """(the word of a name it's likest, whether that's clear)."""
    ranked = sorted(((difflib.SequenceMatcher(None, word, k).ratio(), sound(word) == sound(k), k) for k in known), key=lambda r: (r[0] + 0.25 * r[1], r[2]), reverse=True)
    if not ranked:
        return None
    ratio, same, best = ranked[0]
    if len(ranked) > 1 and ranked[1][0] + 0.25 * ranked[1][1] > ratio + 0.25 * same - 0.05:
        return None   # as like one as another
    if same and ratio >= 0.5:
        return best, True
    return (best, False) if ratio >= 0.6 and word[0] == best[0] else None


def fix(text: str) -> str:
    """The words that sound like other words, put right."""
    for shape, right in _FIXES:
        text = shape.sub(right, text)
    return " ".join(text.split())


def _room(text: str, labels: list[str]) -> list[str]:
    """"The living room lamp" when it's called the Lounge Lamp."""
    here = " | ".join(labels).lower()
    out = []
    for names in _ROOMS:
        said = next((n for n in sorted(names, key=len, reverse=True) if re.search(rf"\b{n}\b", text, re.I)), None)
        if said is None:
            continue
        out += [re.sub(rf"\b{said}\b", n, text, flags=re.I) for n in names if n != said and re.search(rf"\b{n}\b", here)]
    return out


def _name(text: str, labels: list[str]) -> tuple[str, bool] | None:
    """`text` with the words of its name swapped for the ones they sound like, and whether that's clear."""
    from app.cortex import spoken

    m = _NAMED.match(spoken.command(text))
    if m is None:
        return None
    known = {w for label in labels for w in re.findall(r"[a-z]{3,}", label.lower())}
    clear, changed, kept, words = True, 0, 0, []
    for w in m.group("name").lower().split():
        # "The bad symbol" is the Bat Symbol (NEXT_VERSION): so short a word has to sound the same as one in a name with the rest of it.
        short = len(w) == 3 and w not in _LITTLE and w not in known and [k for k in known if len(k) == 3 and k not in _REAL and sound(k) == sound(w)]
        if short and len(short) == 1 and len(m.group("name").split()) > 1:
            changed += 1
            words.append(short[0])
            continue
        if w in known or w in _REAL or len(w) < 4 or not w.isalpha():
            kept += w in known
            words.append(w)
            continue
        near = _near(w, known)
        if near is None:
            return None
        clear, changed = clear and near[1], changed + 1
        words.append(near[0])
    if not changed or changed > 2:
        return None
    return f"{m.group('a')}{' '.join(words)}{m.group('b')}", clear and kept > 0


_ALIKE = str.maketrans("dtbpgkmnfvszcj", "ddbbggmmffsscc")


def _person(siris: "SirisAI", text: str) -> str | None:
    """"Is Tom home?" when the house has a Dom and nobody called Tom (NEXT_VERSION). Only a first letter that sounds like the other."""
    from app.cortex import clarify

    here = {clarify.label(s).split()[0] for s in clarify.states(siris) if s["entity_id"].startswith("person.") and clarify.label(s)}
    words, low = text.split(), {h.lower() for h in here}
    for i, w in enumerate(words):
        bare = re.sub(r"(?:'s|\W)+$", "", w.lower())
        hits = [h for h in here if len(h) > 2 and h.lower() != bare and h.lower()[1:] == bare[1:] and h[0].lower().translate(_ALIKE) == bare[:1].translate(_ALIKE)]
        if len(bare) > 2 and bare not in low and len(hits) == 1:
            return " ".join([*words[:i], hits[0] + w[len(bare):], *words[i + 1:]])
    return None


def _risky(found: Any) -> bool:
    steps = getattr(found, "steps", None) or [found]
    return any(_NEVER.search(json.dumps([getattr(s, "tool", ""), getattr(s, "arguments", {})], default=str)) for s in steps)


def mend(siris: "SirisAI", text: str, conversation_id: str | None = None) -> str | Question | None:
    """The message it probably was, one SirisAI knows; a question when that's less than clear; None to leave it."""
    from app.cortex import clarify, instant, quick, spoken

    said = spoken.tidy(text)
    if not siris.settings.quick_commands or not said or len(said) > 160:
        return None

    def known(words: str) -> bool:
        found = quick.plan(siris, words, conversation_id)
        if found is not None:
            return not _risky(found) and not any(_risky(o) for o in getattr(found, "options", []))
        return instant.match(siris, words, conversation_id) is not None

    fixed = spoken.tidy(fix(said))
    if fixed.lower() != said.lower() and known(fixed):
        return fixed
    if (other := _person(siris, fixed)) and quick.plan(siris, other, conversation_id) is None and instant.match(siris, other, conversation_id) is not None:
        return other   # only to answer a question: nothing is done or sent on it
    if not _NAMED.match(spoken.command(fixed)):
        return None
    labels = [clarify.label(s) for s in clarify.states(siris) if s["entity_id"].split(".", 1)[0] in ("light", "switch", "fan", "media_player", "climate")]
    for other in _room(fixed, labels):
        if known(other):
            return other
    guess = _name(fixed, labels)
    if guess is None or not known(guess[0]):
        return None
    if guess[1]:
        return guess[0]
    found = quick.plan(siris, guess[0], conversation_id)   # only a command is worth asking about
    if not isinstance(found, quick.QuickPlan) or not found.reply:
        return None
    what = re.search(r"the (.+?) (?:is|are) ", found.reply)
    return Question([clarify.Option(what.group(1), found.tool, found.arguments, found.reply)], phrase=said) if what else None


__all__ = ["fix", "mend", "sound"]
