"""How things are, and how they went, without the model (NEXT_VERSION).

"Is anything wrong?", "any problems?", "is everything ok?" and "status report" are one question with one answer
(app/upkeep/checkup.py). "How was my day?", "how did last week go?" (app/planning/looking_back.py). And "what's the IP
address of the NAS?".
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _count, _join, _Miss, _now, _rows, _rx, _some

if TYPE_CHECKING:
    from app.core.siris import SirisAI

_NOW_ = r"(?: (?:right now|now|today|at the moment|at home|in the house|around the house))?"
_FINE = r"(?:ok(?:ay)?|all right|alright|fine|good|working|running|healthy|up|under control)"
_WRONG = _rx(rf"(?:is |are )?(?:there )?(?:any|(?<=there )a)(?: (?:problems?|issues?|trouble|faults?|errors?|warnings))(?: (?:to know about|i should know about))?{_NOW_}|(?:is |has )?(?:there )?(?:anything|something) (?:gone )?(?:wrong|broken|down|not working|failing|playing up|offline){_NOW_}"
             rf"|is everything(?: else)?(?: still)? {_FINE}(?: (?:ok(?:ay)?|properly|smoothly|well))?{_NOW_}|(?:what(?:'s| is)|is) (?:wrong|broken|not working){_NOW_}"
             rf"|(?:how(?:'s| is) everything|how are things)(?: (?:going|running|looking|doing))?{_NOW_}|(?:(?:give me|what(?:'s| is)) (?:a |the |your )?)?(?:(?:system|full|home|house|quick) )?status(?: (?:report|update|check))?"
             rf"|(?:do|run) a (?:full |quick )?(?:system )?(?:check|checkup|check-up|health check)(?: of everything| on everything)?|check everything(?: is (?:ok(?:ay)?|working))?")


def _wrong(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        wrong, waiting, fine, missed = (list(found[k]) for k in ("wrong", "waiting", "fine", "unchecked"))
        if not (wrong or waiting or fine):
            raise _Miss
        parts = []
        if wrong:
            shown = "; ".join(wrong[:5]) + (f"; and {len(wrong) - 5} more" if len(wrong) > 5 else "")
            parts.append(f"{_count(len(wrong), 'thing')} {'isn' if len(wrong) == 1 else 'aren'}'t right: {shown}.")
        if waiting:
            parts.append(f"{'Also in' if wrong else 'In'} your inbox: {_some(waiting, 3)}.")
        if fine:
            all_well = not wrong and not waiting and not missed
            parts.append(f"{'Everything' + chr(39) + 's fine' if all_well else 'Fine'}: {_join(fine)}.")
        if missed:
            parts.append(f"I couldn't check {_join(missed)}.")
        stopped = [w.removesuffix(" has stopped") for w in wrong if w.endswith(" has stopped")]
        if len(stopped) == 1 and siris.tools.get("docker_restart_container") is not None:
            parts.append(f"Say \"restart {stopped[0]}\" and I'll try that.")
        return " ".join(parts)

    return Instant([("check_everything", {})], say)


_MY = r"(?:my |the |our )?"
_BACK = _rx(rf"how (?:was|were|did) (?:{_MY}(?P<a>day|week)(?: go)?(?: (?:today|so far))?|(?P<b>today|yesterday|this week|last week)(?: go)?)|how(?:'s| has| is) {_MY}(?P<c>week)(?: been)?(?: going)?(?: so far)?"
            rf"|(?:give me |tell me |what(?:'s| is) )?(?:a |the )?(?:summary|recap|review|run ?down) of (?:{_MY}(?P<d>day|week)|(?P<e>today|yesterday|this week|last week))(?: so far)?|(?:recap|review|sum up) (?:{_MY}(?P<f>day|week)|(?P<g>today|yesterday|this week|last week))"
            rf"|(?:did i have|have i had) a good (?P<h>day|week)|how (?:am|have) i (?:going|doing|been doing) (?P<i>today|this week)|weekly (?P<j>review|recap|summary)|(?:daily|day's) (?P<k>review|recap|summary)")


def _hours(h: float) -> str:
    whole, mins = divmod(round(h * 60), 60)
    return f"{whole} h" + (f" {mins} min" if mins else "")


def _against(now: float, was: float | None, close: float, said: str) -> str:
    """" (up from 7,400)"."""
    if was is None:
        return ""
    return " (about the same)" if abs(now - was) <= close else f" ({'up' if now > was else 'down'} from {said})"


def told(siris: "SirisAI", found: dict[str, Any]) -> str:
    period, before = found["period"], found.get("before") or {}
    week = period.endswith("week")
    parts: list[str] = []
    if events := found.get("events"):
        parts.append(f"{_count(len(events), 'thing')} in your calendar" + ("" if week else f": {_some(events, 4)}"))
    if done := found.get("done"):
        was = f" ({len(before['done'])} the week before)" if week and "done" in before else ""
        parts.append(f"{_count(len(done), 'task')} ticked off{was}" + (f": {_some(done, 4)}" if not week else ""))
    if found.get("workouts") or week and before.get("workouts"):
        gym = found["workouts"]
        was = f" ({len(before['workouts'])} the week before)" if week and "workouts" in before else ""
        parts.append(f"{_count(len(gym), 'workout') if gym else 'no workouts'}{was}" + (f": {_some(gym, 3)}" if gym and not week else ""))
    if walks := found.get("walks"):
        parts.append(f"{_count(len(walks), 'walk')}: {_some(walks, 3)}")
    if steps := found.get("steps"):
        parts.append(f"{steps:,} steps{' a day' + _against(steps, before.get('steps'), max(300, steps * .05), f'{before.get("steps") or 0:,}') if week else ' so far' if period == 'today' else ''}")
    if sleep := found.get("sleep_hours"):
        parts.append(f"{_hours(sleep)} sleep{' a night' + _against(sleep, before.get('sleep_hours'), .25, _hours(before.get('sleep_hours') or 0)) if week else ' the night before'}")
    if found.get("spent"):
        was = f" (${before['spent']:,.0f} the week before)" if week and before.get("spent") is not None else ""
        parts.append(f"${found['spent']:,.0f} spent{was}")
    missed = f" I couldn't check {_join(found['couldnt_check'])}." if found.get("couldnt_check") else ""
    lead = {"today": "Today", "yesterday": "Yesterday", "this-week": "This week so far", "last-week": "Last week"}[period]
    if not parts:
        if not missed and not {"done", "events", "steps"} & set(found):
            raise _Miss   # nothing is connected that could say
        return f"{lead}: nothing's been recorded.{missed}"
    return f"{lead}: {'; '.join(parts)}.{missed}"


def _back(siris: "SirisAI", m: re.Match[str]) -> Instant:
    said = next((v for v in m.groupdict().values() if v), "day").lower()
    if said in ("review", "recap", "summary"):
        said = "week" if m.group("j") else "day"
    period = {"day": "today", "week": "this-week"}.get(said, said.replace(" ", "-"))
    now = _now(siris)
    asked_of_past = re.match(r"^\W*(?:how (?:was|were|did)|did i|weekly|give|what|recap|review|sum|a |the |summary)", m.group(0), re.I)
    if said == "week" and now.weekday() == 0 and asked_of_past and "so far" not in m.group(0).lower():
        period = "last-week"   # asked on a Monday, it's the one that just ended
    if said == "day" and now.hour < 5:
        period = "yesterday"   # still up after midnight
    return Instant([("look_back", {"period": period})], lambda found: told(siris, found))


_IP = _rx(r"what(?:'s| is) (?:the )?ip(?: address)? (?:of|for) (?:the |my )?(?P<n>[\w' .\-]+?)|what(?:'s| is) (?:the |my )?(?P<n2>[\w' .\-]+?)(?:'s)? ip(?: address)?|what ip(?: address)? (?:is|does) (?:the |my )?(?P<n3>[\w' .\-]+?)(?: (?:on|have|using))?")


def _ip(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    name = (m.group("n") or m.group("n2") or m.group("n3") or "").strip().lower()
    words = re.findall(r"[a-z0-9]+", name)
    if not words or set(words) & {"my", "public", "external", "your", "our", "local", "home", "current"}:
        return None

    def say(found: Any) -> str:
        rows = [(str(c.get("name") or c.get("hostname") or ""), str(c.get("ip") or "")) for c in _rows(found)]
        hits = [(n, ip) for n, ip in rows if ip and set(words) <= set(re.findall(r"[a-z0-9]+", n.lower()))]
        if not hits:
            return f"I can't see anything called {name} on the network right now."
        return " ".join(f"{n} is at {ip}." for n, ip in hits[:4])

    return Instant([("unifi_list_clients", {})], say)


SHAPES = [("anything wrong", _WRONG, _wrong), ("how it went", _BACK, _back), ("ip", _IP, _ip)]

__all__ = ["SHAPES", "told"]
