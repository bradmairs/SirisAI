"""What a tool found, in a form a small model reads right (NEXT_VERSION).

- **Times.** Home Assistant and the servers give times in UTC ("2026-12-27T20:00:00+00:00"). A model asked "when does it
  finish?" said "8 pm" for 7 in the morning, or got the day wrong. Every time with a zone is now in the house's own, with
  the day in words: "2026-12-28T07:00+11:00 (Monday 7:00 am, tomorrow)"; and a bare date gets its day.
- **Long lists.** A result bigger than the model can take in was cut off at the end, wherever that was, so the one thing
  asked about could be in the part that went. Now the longest list keeps the rows that share words with the question,
  then the first ones, and says how many were left out.

The conversation keeps the whole result as it came; only what the model reads is changed.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, tzinfo
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

MOST_CHARS = 9000       # about 2,500 tokens: a result this size still leaves room for the question and the answer
MOST_TIMES = 60         # past this many, times are only put in the right zone: the words would be longer than the data
_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SMALL = frozenset("the and for with what whats which when where who whos how are was were did does has have had can could you your our any all there this that "
                   "from out about please tell show give list check much many now right today is it its in on of to my me do i a an at be by or so".split())


def _day(on: date, today: date) -> str:
    gap = (on - today).days
    near = {0: "today", 1: "tomorrow", -1: "yesterday"}.get(gap)
    return near or (f"in {gap} days" if 1 < gap <= 7 else f"{-gap} days ago" if -7 <= gap < -1 else "")


def _in_words(value: str, zone: tzinfo, today: date, words: bool) -> str:
    if _TIME.match(value):
        try:
            at = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(zone)
        except ValueError:
            return value
        short = at.isoformat(timespec="minutes")
        near = _day(at.date(), today)
        return f"{short} ({at:%A} {at:%-I:%M} {at:%p}{', ' + near if near else ''})".replace(" AM", " am").replace(" PM", " pm") if words else short
    if words and _DATE.match(value):
        try:
            on = date.fromisoformat(value)
        except ValueError:
            return value
        near = _day(on, today)
        return f"{value} ({on:%A}{', ' + near if near else ''})"
    return value


def _count(value: Any) -> int:
    if isinstance(value, str):
        return 1 if _TIME.match(value) or _DATE.match(value) else 0
    if isinstance(value, dict):
        return sum(map(_count, value.values()))
    return sum(map(_count, value)) if isinstance(value, (list, tuple)) else 0


def times(value: Any, zone: tzinfo, today: date) -> Any:
    words = _count(value) <= MOST_TIMES

    def walk(v: Any) -> Any:
        if isinstance(v, str):
            return _in_words(v, zone, today, words)
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        return [walk(x) for x in v] if isinstance(v, (list, tuple)) else v

    return walk(value)


def _size(value: Any) -> int:
    return len(json.dumps(value, default=str))


def _stems(text: str) -> set[str]:
    return {w[:-1] if w.endswith("s") and len(w) > 3 else w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _SMALL and len(w) > 1}


def _longest(value: Any, depth: int = 0) -> tuple[Any, Any, list[Any]] | None:
    """(what holds it, its key, the list): the biggest list of rows in there."""
    best: tuple[Any, Any, list[Any]] | None = None
    if depth > 3:
        return None
    for key, v in (value.items() if isinstance(value, dict) else ()):
        found = (value, key, v) if isinstance(v, list) and len(v) > 3 else _longest(v, depth + 1)
        if found is not None and (best is None or _size(found[2]) > _size(best[2])):
            best = found
    return best


def shorten(value: Any, asked: str, most: int = MOST_CHARS) -> Any:
    """`value` with its longest lists down to the rows that matter for `asked`, when it's too big to take in."""
    if _size(value) <= most or not isinstance(value, (dict, list)):
        return value
    out = {"results": value} if isinstance(value, list) else json.loads(json.dumps(value, default=str))
    wanted = _stems(asked)
    for _ in range(4):
        over = _size(out) - most
        found = _longest(out) if over > 0 else None
        if found is None:
            break
        holder, key, rows = found
        room = max(_size(rows) - over - 120, most // 4)
        score = [len(wanted & _stems(json.dumps(r, default=str))) for r in rows]
        kept: set[int] = set()
        used = 0
        for i in sorted(range(len(rows)), key=lambda i: (-score[i], i)):
            size = _size(rows[i]) + 2
            if used + size > room and kept:
                break
            kept.add(i)
            used += size
        if len(kept) == len(rows):
            break
        holder[key] = [r for i, r in enumerate(rows) if i in kept]
        holder[f"{key}_left_out"] = f"{len(rows) - len(kept)} more of {len(rows)} aren't shown: these are the ones closest to the question"
    return out


def readable(output: Any, zone: tzinfo, now: datetime, asked: str = "") -> Any:
    return times(shorten(output, asked), zone, now.astimezone(zone).date())


def for_turn(siris: "SirisAI | None", output: Any) -> Any:
    """`output` for this turn's question, in the house's time. As it came if anything goes wrong."""
    from app.core.clock import get_zone
    from app.core.user_context import get_turn_question

    try:
        zone = get_zone(siris.settings.timezone if siris is not None else "UTC")
        return readable(output, zone, datetime.now(zone), get_turn_question())
    except Exception:  # noqa: BLE001
        return output


def again(siris: "SirisAI", content: str) -> str:
    """A result from earlier in the conversation, its times the same way."""
    if "T" not in content or not re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", content):
        return content
    from app.core.clock import get_zone

    try:
        zone = get_zone(siris.settings.timezone)
        return json.dumps(times(json.loads(content), zone, datetime.now(zone).date()), default=str)
    except Exception:  # noqa: BLE001 - not JSON, or cut short
        return content


__all__ = ["again", "for_turn", "readable", "shorten", "times"]
