"""Keeping count, without the model (NEXT_VERSION, app/household/tally.py): "I did 30 push ups", "make that 20", "how many push
ups this week?", "I practised guitar for half an hour", "I want to read 100 pages a week", "what are you counting?".
"""

from __future__ import annotations

import re
from datetime import date
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _join, _last_said, _Miss, _now, _rx

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan

_SMALL = {"a": 1, "an": 1, "one": 1, "another": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "a dozen": 12, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "a hundred": 100}
_N = r"(?P<n>\d[\d,]*(?:\.\d+)?|two|three|four|five|six|seven|eight|nine|ten|a dozen|twelve|fifteen|twenty|thirty|forty|fifty|a hundred|another|one)"
_TIME = r"(?P<t>\d+(?:\.\d+)? ?(?:minutes?|mins?|hours?|hrs?)|an hour and a half|half an hour|an hour|(?:one|two|three) hours?|(?:ten|fifteen|twenty|thirty|forty|forty[- ]five) minutes)"
_WHEN = r"(?P<when>today|yesterday|this morning|tonight|last night|this afternoon)"
_WHAT = r"(?P<what>[a-z][a-z'\-]*(?: [a-z][a-z'\-]*){0,3}?)"
_I = r"(?:i|we)(?:'ve| have)? (?:just )?"
_DID = re.compile(rf"^{_I}(?P<verb>did|done|knocked out|smashed out|read|wrote|swam|completed|planted|baked|picked|caught|collected|finished|made|played|cycled|ran) (?:(?:another|an extra) (?=\d|\w+ \w))?{_N} (?:more )?{_WHAT}(?: {_WHEN})?$", re.I)
_LOGGED = re.compile(rf"^(?:log|count|record|(?P<add>add|plus)) (?:another (?=\d))?{_N} (?:more )?{_WHAT}(?: (?:for )?{_WHEN})?$", re.I)
_FOR_TIME = re.compile(rf"^{_I}(?P<verb>practi[sc]ed|played|studied|meditated|stretched|did|done|read|gardened|drew|painted|sketched|sewed|knitted|coded)(?: (?:the |my |some )?(?P<what>[a-z][a-z'\-]*(?: [a-z][a-z'\-]*)?))? for (?:about )?{_TIME}(?: {_WHEN})?$", re.I)
_TIME_OF = re.compile(rf"^(?:{_I}(?:did|done|spent)|log|record) {_TIME}(?: of| on| doing) (?:the |my |some )?(?P<what>[a-z][a-z'\-]*(?: [a-z][a-z'\-]*)?)(?: {_WHEN})?$", re.I)
_FIX = re.compile(rf"^(?:(?:no|sorry|actually|wait|oops),? )*(?:(?:make|change) (?:that|it)(?: to)?|(?:it|that) was(?: only| actually| really)?|i meant|i only did|only) {_N}$", re.I)
_AIM = re.compile(rf"^(?:i(?:'d| would)? (?:want|like) to (?P<v>do|read|write|swim|practi[sc]e)|(?:my (?:target|goal|aim) is|i'm aiming for|aim for|set (?:me )?a (?:target|goal) of|(?:target|goal) of)(?: to do| to read)?) (?:{_N}|{_TIME}(?: of)?) {_WHAT} (?:a|per|each|every) (?P<per>day|week|month)$", re.I)
_NO_AIM = re.compile(rf"^(?:remove|delete|cancel|forget|drop) (?:my |the )?{_WHAT} (?:target|aim)$", re.I)
_STOP = re.compile(rf"^(?:(?:stop|quit) (?:counting|tracking|keeping (?:count|track|a tally) of)|(?:delete|remove|clear|reset|forget)) (?:all )?(?:my |the )?{_WHAT}(?: (?:count|tally|counter))?$", re.I)
_PERIOD = r"(?P<when>today|yesterday|this week|last week|this month|last month|this year|so far|ever|in total|altogether|all up)"
_DOING = r"(?:done|do|read|knocked out|written|write|swum|swim|completed|complete|planted|plant|baked|bake|picked|made|make|played|play|finished|finish|caught|collected|spent|spend|practi[sc]ed?|studied|study|managed)"
_MANY = _rx(rf"how many (?P<what>[a-z][a-z'\- ]*?)(?: (?:have|did) (?:i|we)(?: {_DOING})?)?(?: {_PERIOD})?")
_MUCH = _rx(rf"how (?:much|long|many (?:minutes|hours) of) (?:time )?(?P<what>(?!have\b|did\b)[a-z][a-z'\- ]*?)?(?: ?(?:have|did) i (?:{_DOING}|been)(?: (?:on |doing |playing |practi[sc]ing |studying )?(?P<what2>[a-z][a-z'\- ]*?))?)?(?: {_PERIOD})?")
_BEST = _rx(r"what(?:'s| is| was) (?:my |the )?(?:best day (?:for|of)|record for|most) (?P<what>[a-z][a-z'\- ]*?)(?: (?:in|on) (?:a|one) day| i've (?:done|read)(?: in (?:a|one) day)?)?")
_ALL = _rx(r"what (?:are you|am i|do you) (?:counting|keep(?:ing)? count of|keep(?:ing)? a? ?tally of)(?: for me)?|what(?:'s| is| are) (?:my |the )?(?:counts|tall(?:y|ies))|how are my (?:counts|tallies|targets)(?: going)?")
_START = _rx(rf"(?:start|can you|please)? ?(?:counting|count|keep(?:ing)? (?:a )?(?:count|tally|track) of|track(?:ing)?) (?:how many |my |the )(?P<what>[a-z][a-z'\- ]*?)(?: (?:that )?i {_DOING})?")
# Kept somewhere else, or nothing to add up.
_ELSEWHERE = re.compile(r"\b(?:steps?|kg|kgs|kilos?|kms?|kilomet\w+|miles?|met(?:re|er)s|sets?|reps?|water|coffees?|teas?|beers?|wines?|drinks?|calories|dollars?|bucks|cents|percent|weight|sleep|spending|money|parcels?|package|order|deliver\w+|"
                        r"things?|times?|jobs?|tasks?|chores?|meetings?|emails?|minutes?|hours?|days?|weeks?|months?|years?|people|seconds?|wrong|right|it|that|this|them|you|me|who|what|which|because|but|so|and|or|to|with|about|than|"
                        r"lights?|devices?|movies?|films?|episodes?|shows?|workouts?|walks?|hikes?|runs?|reminders?|timers?|cups?|gb|mb|updates?|photos?)\b", re.I)
_READ = re.compile(r"^(?:pages|books|chapters|articles|papers|comics)$", re.I)
_NOUN = {"meditated": "meditation", "stretched": "stretching", "studied": "study", "read": "reading", "gardened": "gardening", "drew": "drawing", "painted": "painting", "sketched": "sketching", "sewed": "sewing", "knitted": "knitting", "coded": "coding", "practised": "practice", "practiced": "practice"}


def _number(said: str) -> float:
    return float(_SMALL[said.lower()]) if said.lower() in _SMALL else float(said.replace(",", ""))


def _minutes(said: str) -> float:
    said = said.lower().replace("-", " ")
    if said in ("half an hour", "an hour", "an hour and a half"):
        return {"half an hour": 30, "an hour": 60}.get(said, 90)
    m = re.match(r"([\d.]+|[a-z]+(?: five)?) ?(m|h)", said)
    if m is None:
        raise ValueError(said)
    n = 45.0 if m.group(1) == "forty five" else _number(m.group(1))
    return n * (60 if m.group(2) == "h" else 1)


def _day(siris: "SirisAI", when: str | None) -> dict[str, str]:
    from datetime import timedelta

    return {"on": (_now(siris).date() - timedelta(days=1)).isoformat()} if (when or "").lower() in ("yesterday", "last night") else {}


def _counted(siris: "SirisAI", what: str) -> bool:
    from app.household import tally

    return bool(tally.report(siris, what, "ever").get("known"))


def command(siris: "SirisAI", text: str, conversation_id: str | None = None) -> "QuickPlan | None":
    from app.cortex.quick import QuickPlan
    from app.household import tally

    if siris.tools.get("keep_count") is None:
        return None
    text = " ".join(text.replace("\u2019", "'").split()).strip(" .!")
    if text.endswith("?"):
        return None

    def add(what: str, n: float, when: str | None, minutes: bool = False) -> QuickPlan:
        return QuickPlan("keep_count", {"action": "add", "what": what, "number": n, **({"minutes": True} if minutes else {}), **_day(siris, when)}, None)

    if m := _FOR_TIME.match(text):
        verb, what = m.group("verb").lower(), (m.group("what") or "").strip()
        if verb in ("did", "done", "played") and not what or what and _ELSEWHERE.search(what):
            return None
        if verb == "played" and tally.find(siris, what) is None and what.lower() not in ("guitar", "piano", "drums", "violin", "bass", "chess", "keyboard", "ukulele", "cello", "saxophone", "flute"):
            return None
        return add(what or _NOUN[verb], _minutes(m.group("t")), m.group("when"), True)
    if (m := _TIME_OF.match(text)) and not _ELSEWHERE.search(m.group("what")):
        return add(m.group("what"), _minutes(m.group("t")), m.group("when"), True)
    if m := _DID.match(text) or _LOGGED.match(text):
        what, verb = m.group("what"), (m.groupdict().get("verb") or ("add" if m.group("add") else "log")).lower()
        known = tally.find(siris, what) is not None
        sure = verb in ("did", "done", "knocked out", "smashed out", "log", "count", "record") or verb == "read" and _READ.match(what) or verb in ("swam", "wrote") and what.lower() in ("laps", "lengths", "words", "pages")
        if _ELSEWHERE.search(what) or not (known or sure) or m.group("n").lower() in ("one", "another") and not known:
            return None   # "I read 2 emails", "add 2 eggs"
        return add(what, _number(m.group("n")), m.group("when"))
    if m := _FIX.match(text):
        last = _last_said(siris, conversation_id) if conversation_id else None
        row = tally.latest(siris)
        if last and row and re.search(r"\d", last) and re.match(r"^(?:Noted|Changed to)\b", last) and set(tally.key(row["what"]).split()) <= set(tally.key(last).split()):
            return QuickPlan("keep_count", {"action": "change", "number": _number(m.group("n"))}, None)
        return None
    if (m := _AIM.match(text)) and not _ELSEWHERE.search(m.group("what")):
        return QuickPlan("keep_count", {"action": "aim", "what": m.group("what"), "per": m.group("per").lower(), "number": _minutes(m.group("t")) if m.group("t") else _number(m.group("n")), **({"minutes": True} if m.group("t") else {})}, None)
    if (m := _STOP.match(text)) and tally.key(m.group("what")) == tally.find(siris, m.group("what")) and _counted(siris, m.group("what")):
        return QuickPlan("keep_count", {"action": "forget", "what": m.group("what")}, None)
    if (m := _NO_AIM.match(text)) and tally.find(siris, m.group("what")):
        return QuickPlan("keep_count", {"action": "aim", "what": m.group("what"), "number": 0}, None)
    return None


def _total(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.household import tally

    said = (m.groupdict().get("what") or m.groupdict().get("what2") or "").strip()
    if not said or siris.tools.get("counted") is None or tally.find(siris, said) is None:
        return None   # not something that's counted: a question for one of the others
    period = {None: "today", "so far": "ever", "in total": "ever", "altogether": "ever", "all up": "ever"}.get(m.group("when"), m.group("when"))

    def say(r: Any) -> str:
        if not r.get("known"):
            raise _Miss
        when = "in total" if period == "ever" else period
        lead = tally.show(r["total"], r["what"], r["minutes"]) if r["total"] else f"No {r['what']}"
        parts = [f"{lead} {when}{f', over {r["days"]} days' if r['days'] > 1 else ''}"]
        if r.get("by_now_last_week"):
            was = r["by_now_last_week"]
            parts.append("the same as by this day last week" if was == r["total"] else f"{'up' if r['total'] > was else 'down'} from {tally.show(was, '').strip() if not r['minutes'] else tally.show(was, 'it', True).removesuffix(' of it')} by this day last week")
        aim = r.get("aim")
        fits = aim and {"day": "today", "week": "this week", "month": "this month"}[aim["per"]] == period
        return f"{', '.join(parts)}.{tally._to_go(aim) if fits else ''}"  # noqa: SLF001

    return Instant([("counted", {"what": said, "period": period})], say)


def _best(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.household import tally

    if siris.tools.get("counted") is None or tally.find(siris, m.group("what")) is None:
        return None

    def say(r: Any) -> str:
        if not r.get("best"):
            raise _Miss
        on = date.fromisoformat(r["best"]["on"])
        return f"Your most is {tally.show(r['best']['n'], r['what'], r['minutes'])}, on {on:%A} {on.day} {on:%B}{f' {on.year}' if on.year != _now(siris).year else ''}."

    return Instant([("counted", {"what": m.group("what"), "period": "ever"})], say)


def _all(siris: "SirisAI", m: re.Match[str]) -> Instant:
    from app.household import tally

    def say(found: Any) -> str:
        rows = found["counted"]
        if not rows:
            return "Nothing yet. Tell me when you do something, like \"I did 20 push ups\" or \"I practised guitar for half an hour\", and I'll add it up."
        said = []
        for r in rows[:8]:
            aim = r["aim"]
            n = tally.show(r["this_week"], r["what"], r["minutes"]) if r["this_week"] else f"no {r['what']}"
            said.append(f"{n} this week" + (f" (your target is {tally.show(aim['n'], '').strip() if not aim['min'] else tally.show(aim['n'], 'it', True).removesuffix(' of it')} a {aim['per']})" if aim else ""))
        text = f"{_join(said)}."
        return text[0].upper() + text[1:]

    return Instant([("counted", {})], say)


def _start(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    what = m.group("what").strip()
    if siris.tools.get("keep_count") is None or _ELSEWHERE.search(what) or len(what.split()) > 3 or not what.endswith("s"):
        return None
    return Instant([], lambda: f"Happy to. Tell me as you go, like \"I did 10 {what}\", and ask \"how many {what} this week?\" whenever you like.")


SHAPES = [("best count", _BEST, _best), ("counting", _ALL, _all), ("count this", _START, _start), ("how many done", _MANY, _total), ("how much done", _MUCH, _total)]

__all__ = ["SHAPES", "command"]
