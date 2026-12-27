"""When a washer, dryer or dishwasher ran, without the model (NEXT_VERSION).

"When did the washing machine finish?", "how long has the dryer been going?", "has the dishwasher been run today?", from
its own status, its running sensor or its smart plug's power. A pause in the middle of a wash isn't the end of it.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _now, _rx
from app.cortex.mine import _asks

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

PAUSE = timedelta(minutes=6)    # a wash that soaks draws nothing for a while
SHORT = timedelta(minutes=3)    # a blip, not a run
BACK = timedelta(days=5)

_M = r"(?:the |my |our )?(?P<{0}>(?:wash(?:ing|er)?(?: machine)?|laundry|dryer|drier|tumble dryer|dish ?washer|oven|robot vacuum))"
_ENDED = _rx(rf"(?:when|what time) did {_M.format('n')} (?P<how>finish|end|stop|start|go on|come on|last run|last finish)(?: running)?|(?:when was|when did) {_M.format('n2')} (?:last (?:run|on|used)|run)(?: last)?|did {_M.format('n3')} finish(?: (?:yet|while i was (?:out|away|gone)))?")
_GOING = _rx(rf"how long(?:'s| has| have) {_M.format('n')} been (?:going|running|on)(?: for)?")
_TODAY = _rx(rf"(?:has|have|did) {_M.format('n')} (?:been (?:run|on|used)|run|gone on)(?: (?P<when>today|yesterday|last night|this week))?|did (?:i|we|anyone) (?:run|put on|start|use) {_M.format('n2')}(?: (?P<when2>today|yesterday|last night|this week))?")


def runs(points: list[tuple[datetime, bool | None]]) -> list[tuple[datetime, datetime | None]]:
    """(from, to) for each run, oldest first; `to` is None for one that's still going. An unknown reading changes nothing."""
    spells: list[list[datetime | None]] = []
    on = False
    for at, now in points:
        if now is None or now == on:
            continue
        on = now
        if now:
            if spells and spells[-1][1] is not None and at - spells[-1][1] <= PAUSE:
                spells[-1][1] = None
            else:
                spells.append([at, None])
        else:
            spells[-1][1] = at
    return [(a, b) for a, b in spells if a is not None and (b is None or b - a >= SHORT)]


def _test(siris: "SirisAI", name: str) -> tuple[str, dict[str, Any], str] | None:
    """(entity, the test for it having finished, what it's called)."""
    from app.cortex import clarify, whenever

    states = clarify.states(siris)
    for said in dict.fromkeys((name, "washing machine" if re.match(r"wash|laundry", name, re.I) else "dryer" if name.lower().startswith(("dri", "tumble")) else name.replace("dish washer", "dishwasher"), "washer" if re.match(r"wash|laundry", name, re.I) else name)):
        found = whenever._done_test(f"{said} finishes", states)  # noqa: SLF001
        if found is not None:
            return found[0]["entities"][0], found[0], said
    return None


def _running(value: str, test: dict[str, Any]) -> bool | None:
    if value.lower() in ("unavailable", "unknown", ""):
        return None
    if "below" in test:
        try:
            return float(value) >= float(test["below"])
        except ValueError:
            return None
    return value.lower() not in {str(v).lower() for v in test["is"]}


def _look(siris: "SirisAI", name: str, back: timedelta = BACK) -> tuple[list[tuple[datetime, datetime | None]], str] | None:
    client = getattr(siris, "_home_assistant_client", None)
    if client is None or not _asks(siris, "home_history"):
        return None
    try:
        found = _test(siris, name)
        if found is None:
            return None
        entity, test, said = found
        end = datetime.now(UTC)
        history = client.get_history_many([entity], end - back, end).get(entity) or []
    except Exception:  # noqa: BLE001 - Home Assistant isn't answering: the model says so
        logger.info("Couldn't read when a machine ran", exc_info=True)
        return None
    if not history:
        return None
    return runs([(at, _running(str(v), test)) for at, v in sorted(history, key=lambda p: p[0])]), said


def _at(siris: "SirisAI", at: datetime) -> str:
    from app.cortex.house_history import _when

    return _when(siris, at.isoformat())


def _long(a: datetime, b: datetime) -> str:
    from app.cortex.house_history import _length

    return _length((b - a).total_seconds() / 60)


def _ended(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    found = _look(siris, m.group("n") or m.group("n2") or m.group("n3"))
    if found is None:
        return None
    spells, name = found
    if not spells:
        return Instant([], lambda: f"The {name} hasn't run in the last {BACK.days} days.")
    a, b = spells[-1]
    if b is None:
        since = f"It started {_at(siris, a)}, {_long(a, datetime.now(UTC))} ago"
        return Instant([], lambda: f"It hasn't finished: the {name} is still going. {since}." if (m.group("how") or "").lower() not in ("start", "go on", "come on") else f"The {name} started {_at(siris, a)} and is still going.")
    if (m.group("how") or "").lower() in ("start", "go on", "come on"):
        return Instant([], lambda: f"The {name} last started {_at(siris, a)}, and finished {_at(siris, b)}.")
    lead = "Yes, the" if m.group("n3") else "The"
    return Instant([], lambda: f"{lead} {name} finished {_at(siris, b)}, after {_long(a, b)}.")


def _going(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    found = _look(siris, m.group("n"))
    if found is None:
        return None
    spells, name = found
    if not spells or spells[-1][1] is not None:
        tail = f" It finished {_at(siris, spells[-1][1])}." if spells and spells[-1][1] else ""
        return Instant([], lambda: f"The {name} isn't running.{tail}")
    a = spells[-1][0]
    before = [y - x for x, y in spells[:-1] if y is not None and y - x >= timedelta(minutes=15)]
    usual = f" It usually takes about {_long(a, a + sum(before, timedelta()) / len(before))}." if len(before) >= 2 else ""
    return Instant([], lambda: f"{_long(a, datetime.now(UTC)).capitalize()}, since {_at(siris, a).removeprefix('at ')}.{usual}")


def _today(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex.lately import _span

    found = _look(siris, m.group("n") or m.group("n2"))
    if found is None:
        return None
    spells, name = found
    start, end, said = _span(siris, m.group("when") or m.group("when2"))
    hits = [(a, b) for a, b in spells if a.astimezone(_now(siris).tzinfo) <= end and (b is None or b.astimezone(_now(siris).tzinfo) >= start)]
    if not hits:
        last = f" It last finished {_at(siris, spells[-1][1])}." if spells and spells[-1][1] else ""
        return Instant([], lambda: f"No, the {name} hasn't run {said}.{last}" if said == "today" else f"No, the {name} didn't run {said}.{last}")
    a, b = hits[-1]
    often = f"{'Twice' if len(hits) == 2 else f'{len(hits)} times'} {said}, last" if len(hits) > 1 else "Yes,"
    return Instant([], lambda: f"{often} {'it is on now, since ' + _at(siris, a).removeprefix('at ') if b is None else f'it finished {_at(siris, b)}, after {_long(a, b)}'}.")


SHAPES = [("machine ended", _ENDED, _ended), ("machine going", _GOING, _going), ("machine today", _TODAY, _today)]

__all__ = ["SHAPES", "runs"]
