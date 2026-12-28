"""What your sleep tags have taught (NEXT_VERSION), for a question about one tag, last night, or what's new.

`one` is a single tag: the clear difference it makes, that there's none to speak of, or how many more evenings it needs.
`last_night` sets the night beside your usual and says which of that evening's tags are known to go with worse sleep for
you. `news` is what became clear since it was last told, one at a time, for the weekly health job.
"""

from __future__ import annotations

from datetime import date, timedelta
from statistics import median
from typing import TYPE_CHECKING, Any

from app.health import sleep_factors, sleep_tags

if TYPE_CHECKING:
    from app.core.siris import SirisAI

TOLD = "health_tag_lessons_told"
USUAL_NIGHTS = 30
BAD_BY_H = 0.75          # this much under your usual is a short night
LOW_READINESS = 50
AWAKE_LONG_H = 1.0


def one(siris: "SirisAI", key: str, on: date | None = None) -> dict[str, Any]:
    """What's known about one tag."""
    from app.health import overview

    on = on or overview.today(siris)
    found = sleep_factors.find(siris, on)
    clear = next((f for f in found["factors"] if f["tag"] == key), None)
    unclear = next((f for f in found["unclear"] if f["tag"] == key), None)
    short = next((f for f in found["waiting"] if f["tag"] == key), None)
    kept = sleep_tags.the_list(siris, on)
    name = sleep_tags.label(key, kept["often"])
    if clear:
        text = f"{clear['text']}. That's a pattern in your nights, not proof."
    elif unclear:
        text = f"No clear difference. {unclear['text']}, which is no more than your nights vary anyway."
    elif short and short["evenings"] >= short["needs"]:
        text = f"I can't compare it yet: {_n(short['evenings'], 'night')} tagged {name}, but only {_n(short['others'], 'night')} without. I need {short['needs']} of each."
    else:
        have = short["evenings"] if short else 0
        listed = "" if key in kept["active"] else " It isn't on your list of tags now, so add it back first."
        text = f"Not enough to go on yet: {_n(have, 'night') if have else 'no nights'} tagged {name}, and I need {sleep_factors.MIN_EACH}.{listed}"
    return {"tag": key, "label": name, "clear": clear, "unclear": unclear, "waiting": short, "text": text}


def _n(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def evenings(siris: "SirisAI", key: str, on: date | None = None, days: int = 30) -> dict[str, Any]:
    """The evenings that had a tag, newest first, over the last `days` and the last one in a year."""
    from app.health import overview

    on = on or overview.today(siris)
    since = on - timedelta(days=sleep_tags.LOOK_BACK)
    data = siris.health.days(since.isoformat(), on.isoformat())
    kept = sleep_tags.the_list(siris, on)
    night = sleep_tags.nights(data, siris.health.sleep_times(since.isoformat()), kept["often"])
    recent = {d: m for d, m in data.items() if d >= (on - timedelta(days=sleep_factors.DAYS)).isoformat()}
    hard = sleep_tags.hard_day_kcal(recent)
    late = sleep_tags._late_workouts(siris, since)  # noqa: SLF001
    had = [d for d in sorted(data, reverse=True) if d < on.isoformat() and sleep_tags.value(key, data[d], d in late, hard, night(d))]
    return {"tag": key, "label": sleep_tags.label(key, kept["often"]), "days": days, "last": had[0] if had else None,
            "evenings": [d for d in had if d >= (on - timedelta(days=days)).isoformat()], "night": key in sleep_tags.NIGHT_KEYS}


def last_night(siris: "SirisAI", on: date | None = None) -> dict[str, Any]:
    """The night into `on`: how it compares, how broken it was, and what the evening had."""
    from app.health import overview

    on = on or overview.today(siris)
    data = overview.days(siris, on, USUAL_NIGHTS + 1)
    m = data.get(on.isoformat()) or {}
    hours = m.get("sleep_hours")
    if not hours:
        return {"date": on.isoformat(), "hours": None, "text": "There's no sleep from last night to go on yet."}
    before = [float(v["sleep_hours"]) for d, v in data.items() if d < on.isoformat() and (v or {}).get("sleep_hours")]
    usual = median(before) if len(before) >= sleep_tags.USUAL_NEEDS else None
    score = next((r["score"] for r in overview.recent_readiness(siris, on, 1)), None)
    evening = on - timedelta(days=1)
    tags = [t for t in sleep_tags.for_day(siris, evening) if t["on"]]
    found = sleep_factors.find(siris, on)
    known = [f for f in found["factors"] if f["costs"] and not f["night"] and f["tag"] in {t["key"] for t in tags}]
    broken = sleep_tags.night_text(siris, evening)
    awake = max(float(m.get("sleep_awake_h") or 0), float(m.get("sleep_awake_longest_h") or 0))
    rated = m.get("rested")
    short = usual is not None and hours <= usual - BAD_BY_H
    bad = short or awake >= AWAKE_LONG_H or score is not None and score < LOW_READINESS or rated is not None and rated <= 2
    parts = [f"You slept {sleep_tags._length(float(hours))}" + (f", against {sleep_tags._length(usual)} usually" if usual is not None else "")]  # noqa: SLF001
    if score is not None:
        parts[0] += f", and readiness is {score:.0f}"
    parts[0] += "."
    if not bad:
        parts.insert(0, "By the numbers it wasn't a bad night.")
    if broken and awake:
        parts.append(broken)
    if known:
        parts += [f"{f['text']}." for f in known[:2]]
    own = [t["label"] for t in tags if t["label"] and t["key"] not in {f["tag"] for f in known} and t["key"] not in _GOOD and not (t["key"] in _SAID and broken)]
    if own:
        parts.append(f"Also tagged for that night: {_join(own[:5])}." if known else f"Tagged for that night: {_join(own[:5])}." + (" None of those is clearly a cause for you so far." if bad else ""))
    elif bad and not known:
        parts.append("Nothing tagged for that evening explains it.")
    return {"date": on.isoformat(), "hours": hours, "usual": usual, "readiness": score, "bad": bad, "tags": [t["key"] for t in tags], "known": known, "text": " ".join(parts)}


_GOOD = frozenset({"enough_water", "mindful", "steps_10k", "wind_down"})   # nothing to blame a bad night on
_SAID = frozenset({"awake_long", "woke_often"})                            # night_text has these already


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def news(siris: "SirisAI", on: date | None = None) -> dict[str, Any] | None:
    """The strongest thing that's clear and hasn't been told; told once, unless it turns round. None when there's nothing."""
    from app.core.user_context import get_current_user_id

    key = f"{TOLD}:{get_current_user_id()}"
    told = dict(siris.state.get(key) or {})
    for f in sleep_factors.find(siris, on)["factors"]:   # strongest first
        way = "worse" if f["costs"] else "better"
        if f["tag"] is None or f["night"] or f["weight"] < 1 or told.get(f["tag"]) == way:
            continue
        siris.state.set(key, {**told, f["tag"]: way})
        return {**f, "way": way}
    return None


__all__ = ["evenings", "last_night", "news", "one"]
