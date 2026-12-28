"""What your sleep tags say, without the model (NEXT_VERSION): "what affects my sleep?", "does alcohol affect my sleep?",
"do I sleep better with my Sleepbuds?", "how often do I have a busy mind?", "why did I sleep badly?".

The figures and the words are app/health/sleep_factors.py's and tag_lessons.py's. Only a name that is one of your tags is
answered here; the rest goes on to whatever else knows it.
"""

from __future__ import annotations

import re
from datetime import date
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _Miss, _now, _rx
from app.cortex.mine import _asks

if TYPE_CHECKING:
    from app.core.siris import SirisAI

_SLEEP = r"(?:(?:my|the way i) )?sleep(?: quality)?"
_DOES = r"(?:affect(?:s|ing)?|hurt(?:s|ing)?|help(?:s|ing)?|ruin(?:s|ing)?|improv(?:es?|ing)|harm(?:s|ing)?|cost(?:s|ing)?(?: me)?|chang(?:es?|ing)|mess(?:es|ing)? (?:up|with)|disturb(?:s|ing)?|impact(?:s|ing)?|damag(?:es?|ing)|make a difference to)"
_ALL = _rx(rf"what(?:'s| is|'s been| has been)? (?:most |really )?{_DOES} (?:me )?{_SLEEP}(?: (?:better|more|most|the most|badly|worse))?|what (?:makes|helps) me sleep (?:better|worse|badly|well|longer)"
           rf"|what (?:have|did|do) (?:my|the)(?: sleep)? tags (?:show(?:n)?|say|taught you|teach you|told you|tell you)|what (?:have you learn(?:ed|t)|do you know) (?:about|from) (?:my sleep|my(?: sleep)? tags)"
           rf"|what(?:'s| is) (?:good|bad|best|worst) for {_SLEEP}")
_ONE = _rx(rf"(?:does|do|did|is|are|has|have|would) (?P<a>.+?) (?:really |actually |ever )?{_DOES} (?:me )?(?:to )?{_SLEEP}(?: (?:better|worse|well|badly))?"
           rf"|how (?:much |badly )?(?:does|do|is|are) (?P<b>.+?) {_DOES} (?:me )?{_SLEEP}|what (?:does|do) (?P<c>.+?) do to {_SLEEP}|(?:is|are) (?P<d>.+?) (?:good|bad|any good) for {_SLEEP}"
           r"|do i sleep (?:any )?(?:better|worse|well|badly|longer|less|more) (?:(?:with|after|when i(?:'ve|'m| have| am| wear| use| take| had)?|if i(?:'ve|'m| have| wear| use| take| had)?|on) )(?P<e>.+?)"
           r"|do i sleep (?:any )?(?:better|worse|well|badly|longer|less|more) (?P<f>without .+?)")
_OFTEN = _rx(r"how (?:often|many (?:nights|evenings|days|times)) (?:do|did|have|am|was|were) (?:i|there) (?:had |have |got |get |been |be |feel |felt |go |gone |went |a |wear |worn |use |used |take |taken )*(?P<name>.+?)"
             r"(?: (?:lately|recently|this month|in the (?:last|past) (?:month|30 days)))?")
_LAST = _rx(r"when (?:did i last|was the last (?:time|night|evening) i|was i last) (?:have |had |get |got |feel |felt |go |went |wear |wore |use |used |take |took )?(?P<name>.+?)")
_WHY = _rx(r"why (?:did i|didn't i|did not i) sleep (?:so |that |very |really )*(?:badly|poorly|terribly|awfully|well|little|short|much)(?: last night)?|why (?:am i|do i feel) (?:so |really |this )*(?:tired|exhausted|wrecked|knackered)(?: (?:today|this morning))?"
           r"|(?:what was wrong|what happened) with my sleep(?: last night)?|why was (?:my sleep|last night(?:'s sleep)?) (?:so |that )*(?:bad|poor|terrible|short)")


def _all(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "health_sleep_factors"):
        return None

    def say(found: Any) -> str:
        if not isinstance(found, dict) or "text" not in found:
            raise _Miss
        return str(found["text"])

    return Instant([("health_sleep_factors", {})], say)


def _named(siris: "SirisAI", said: str) -> str | None:
    """The tag that's meant. "Sleepbuds" is "No sleepbuds", which is what's compared."""
    from app.health import sleep_tags

    found = sleep_tags.meant(re.sub(r"^(?:being|having|feeling|going to bed|wearing|using|taking|drinking|eating|getting) (?=\w)", "", said.strip(), flags=re.I)) or sleep_tags.meant(said)
    return found[0] if found and _asks(siris, "health_sleep_factors") else None


def _one(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    key = _named(siris, next(v for v in m.groupdict().values() if v))

    def say(found: Any) -> str:
        if not isinstance(found, dict) or not found.get("text"):
            raise _Miss
        return str(found["text"])

    return Instant([("health_sleep_factors", {"tag": key})], say) if key else None


def _day(siris: "SirisAI", day: str) -> str:
    on, today = date.fromisoformat(day), _now(siris).date()
    ago = (today - on).days
    return "last night" if ago == 1 else f"on {on:%A}" if ago < 7 else f"on {on.day} {on:%B}" + ("" if on.year == today.year else f" {on.year}")


def _often(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    key = _named(siris, m.group("name"))

    def say(found: Any) -> str:
        if not isinstance(found, dict) or "evenings" not in found:
            raise _Miss
        n = len(found["evenings"])
        if not n:
            last = f" The last was {_day(siris, found['last'])}." if found.get("last") else ""
            return f"{found['label']}: not in the last {found['days']} days, that I have.{last}"
        return f"{found['label']}: {n} of the last {found['days']} nights, the last one {_day(siris, found['evenings'][0])}."

    return Instant([("health_sleep_factors", {"tag": key, "about": "how_often"})], say) if key else None


def _last(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    key = _named(siris, m.group("name"))

    def say(found: Any) -> str:
        if not isinstance(found, dict) or "evenings" not in found:
            raise _Miss
        return f"{found['label']}: {_day(siris, found['last'])}." if found.get("last") else f"{found['label']}: not in the last year, that I have."

    return Instant([("health_sleep_factors", {"tag": key, "about": "how_often"})], say) if key else None


def _why(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    def say(found: Any) -> str:
        if not isinstance(found, dict) or not found.get("text"):
            raise _Miss
        return str(found["text"])

    return Instant([("health_sleep_factors", {"about": "last_night"})], say) if _asks(siris, "health_sleep_factors") else None


SHAPES = [("what affects sleep", _ALL, _all), ("why slept badly", _WHY, _why), ("one tag", _ONE, _one), ("how often tagged", _OFTEN, _often), ("last tagged", _LAST, _last)]

__all__ = ["SHAPES"]
