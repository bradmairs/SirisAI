"""What you log yourself, and what it does to a morning's readiness (4.86.0, Brad's request 2026-12-26).

`scores.readiness` works the body's part out from the night. This puts what only you can say on top of it, in SirisAI and
in My SETSTRA by the same rule (`Readiness.applying`; `tests/data/readiness_cases.json` is the same file in both, so
change the rule in both or neither). It's put on whenever a morning is read, never kept with it, so a drink logged late, a
rating given at noon, or a note taken back changes the score at once, and the kept night stays as it was.

- **Alcohol**: the drinks of the day and evening before, and those after midnight. 3 points for each of the first two
  drinks and 4 for each after, up to 20 (3 drinks: 10). Drinking already shows in the night's HRV and resting heart rate,
  so what those two took off comes out of it first, but at least half of it always counts. Overnight recovery fell by 9,
  24 and 39 points in 100 with light, moderate and heavy drinking in 4,098 people (Pietilä et al., JMIR Mental Health
  2018). The Alcohol tag with no number counts as two drinks and says so; tapped off, that evening had none, whatever
  Apple Health says. No drinks logged says nothing either way: it never adds points.
- **How rested you feel** (1 to 5): 10 or 5 points off for 1 or 2, nothing for 3, 3 or 5 on for 4 or 5. Not answered, it's
  left out. How you feel follows training load better than most measurements (Saw et al. 2016).
- Tired after drinks is one bad night, not two: with both, the bigger counts in full and the other by half.
- **A symptom** you logged holds the score down, whatever the night says. Fever, vomiting, flu, COVID, chest pain and the
  like: 40 at most (Recover) the day it's logged and the day after, then 60 the day after that. A cold, sore throat, cough,
  migraine, nausea and the like: 60 at most (Steady) the day it's logged and the day after. Anything else, like a sore
  knee, does nothing. Take the note back and it lifts.

Guidance for training, not a diagnosis.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from app.health import scores

if TYPE_CHECKING:
    from app.core.siris import SirisAI

ALCOHOL_MOST = 20.0
RESTED = {1: (-10.0, 0), 2: (-5.0, 30), 3: (0.0, 60), 4: (3.0, 85), 5: (5.0, 100)}  # points, and how the part reads
TAG_DRINKS = 2.0  # the Alcohol tag, with no number logged
SEVERE_CAP, MILD_CAP = 40, 60
AFTER_MIDNIGHT_H = 5  # a drink before 5am belongs to the evening before

_SEVERE = re.compile(r"\b(fever\w*|high temp\w*|chills|flu|influenza|covid\w*|vomit\w*|throwing up|threw up|gastro\w*|food poisoning|"
                     r"chest pain\w*|chest infection|pneumonia|faint\w*|passed out|infection)\b", re.I)
_MILD = re.compile(r"\b(cold|sore throat|cough\w*|congest\w*|blocked nose|runny nose|sinus\w*|migraine\w*|nausea\w*|nauseous|dizz\w*|"
                   r"diarrh\w*|run ?down|unwell|sick|ill|body aches?|swollen glands?)\b", re.I)
_NONE = re.compile(r"\b(no|not|without|never|isn'?t)\b(\W+\w+){1,3}", re.I)
_GONE = re.compile(r"\b(gone|better|cleared|passed|recovered|is over|over it)\b(?! out)", re.I)
_COLD_THINGS = re.compile(r"\bcold (hands?|feet|foot|shower|water|room|toes|fingers|weather|sores?)\b|\bsick of\b", re.I)


@dataclass(frozen=True)
class Logged:
    """What you logged that bears on one morning."""

    drinks: float | None = None
    rested: int | None = None
    cap: int | None = None
    tagged: bool = False  # you tapped the Alcohol tag and never said how many, so `drinks` is TAG_DRINKS

    def __bool__(self) -> bool:
        return bool(self.drinks) or self.rested is not None or self.cap is not None


def symptom_cap(text: str) -> int | None:
    """How far a symptom note holds readiness down on the day it's logged. A clause that says it's gone, or that there
    isn't one ("no fever"), does nothing."""
    found = None
    for clause in re.split(r"[.,;!?\n]|\bbut\b", _COLD_THINGS.sub(" ", text)):
        if _GONE.search(clause):
            continue
        clause = _NONE.sub(" ", clause)
        if _SEVERE.search(clause):
            return SEVERE_CAP
        if _MILD.search(clause):
            found = MILD_CAP
    return found


def alcohol_points(drinks: float) -> float:
    return min(ALCOHOL_MOST, 3 * min(drinks, 2) + 4 * max(drinks - 2, 0))


def _short(v: float) -> str:
    return f"{round(v, 1):.1f}".removesuffix(".0")


def apply(ready: dict[str, Any] | None, log: Logged) -> dict[str, Any] | None:
    """A morning's readiness with what you logged on top. `base` is its score unrounded and `drop` the points HRV and
    resting heart rate already took; one kept without them (an older one that can't be worked out again) goes by its score."""
    if ready is None or not log:
        return ready
    base = float(ready["base"]) if ready.get("base") is not None else float(ready["score"])
    drop = float(ready.get("drop") or 0)
    alcohol, felt = 0.0, 0.0
    if log.drinks and log.drinks > 0:
        full = alcohol_points(log.drinks)
        alcohol = max(full / 2, full - drop)
    if log.rested is not None:
        felt = RESTED[log.rested][0]
    if alcohol > 0 and felt < 0:
        if alcohol >= -felt:
            felt /= 2
        else:
            alcohol /= 2
    parts = []
    if alcohol > 0 and log.drinks:
        full = alcohol_points(log.drinks)
        parts.append({"key": "alcohol", "label": "Alcohol", "unit": "drinks", "value": round(log.drinks, 1), "baseline": None,
                      "score": round(scores.clamp(100 - 5 * full)), "points": -round(alcohol, 1),
                      "text": (f"Alcohol the evening before, counted as {_short(log.drinks)} drinks: " if log.tagged else
                               f"{_short(log.drinks)} {'drink' if log.drinks == 1 else 'drinks'} the evening before: ")
                              + f"{_short(alcohol)} "
                              f"{'point' if _short(alcohol) == '1' else 'points'} off"
                              + (", as part of it already shows in your HRV and heart rate" if drop > 0 else "")})
    if log.rested is not None:
        parts.append({"key": "rested", "label": "How rested you feel", "unit": "of 5", "value": float(log.rested), "baseline": None,
                      "score": RESTED[log.rested][1], "points": round(felt, 1), "text": f"You felt {log.rested} out of 5 rested"})
    total = scores.clamp(base - alcohol + felt)
    if log.cap is not None:
        parts.append({"key": "symptom", "label": "Symptom", "unit": "", "value": None, "baseline": None,
                      "score": 0 if log.cap <= SEVERE_CAP else 40,
                      "text": f"You logged a symptom, so readiness is held to {log.cap} at most"})
        total = min(total, float(log.cap))
    score = round(total)
    band = scores.band(score)
    contributors = sorted([*(ready.get("contributors") or []), *parts], key=lambda p: p.get("score") if p.get("score") is not None else 100)
    advice = str(ready.get("advice") or "")
    if log.cap is not None and log.cap <= SEVERE_CAP:
        advice = "You logged a symptom that calls for rest. Take it easy today and see how tomorrow looks."
    elif band != ready.get("band") and not ready.get("flags"):
        advice = scores.ADVICE[band]
    return {**ready, "score": score, "band": band, "advice": advice, "contributors": contributors, "summary": scores.summary(contributors)}


# -- what's on file ---------------------------------------------------------------------------------------------------

def by_day(siris: "SirisAI", since: date, until: date) -> dict[str, Logged]:
    """What you logged that bears on each morning from `since` to `until` (days with nothing are left out)."""
    first = (since - timedelta(days=2)).isoformat()
    data = siris.health.days(first, until.isoformat())
    drinks = siris.health.most("alcohol_drinks", first, until.isoformat())
    late = siris.health.most("alcohol_after_midnight", first, until.isoformat())
    caps: dict[str, int] = {}
    for n in siris.health.notes(first):
        if n["kind"] != "symptom" or (cap := symptom_cap(n["text"])) is None:
            continue
        day = date.fromisoformat(n["day"])
        held = [cap, cap, MILD_CAP] if cap <= SEVERE_CAP else [cap, cap]
        for i, c in enumerate(held):
            d = (day + timedelta(days=i)).isoformat()
            caps[d] = min(c, caps.get(d, 100))
    out: dict[str, Logged] = {}
    for i in range((until - since).days + 1):
        on = since + timedelta(days=i)
        d, eve = on.isoformat(), (on - timedelta(days=1)).isoformat()
        had = max(0.0, drinks.get(eve, 0.0) - late.get(eve, 0.0)) + late.get(d, 0.0)
        tag = (data.get(eve) or {}).get("tag_alcohol")  # what you tapped for that evening (app/health/sleep_tags.py)
        tagged = bool(tag) and had <= 0
        if tag is not None:
            had = 0.0 if not tag else had or TAG_DRINKS
        rated = (data.get(d) or {}).get("rested")
        log = Logged(drinks=round(had, 2) if had > 0 else None,
                     rested=max(1, min(5, math.floor(float(rated) + 0.5))) if rated is not None else None, cap=caps.get(d), tagged=tagged)
        if log:
            out[d] = log
    return out


def drinks(m: dict[str, float]) -> float | None:
    """A day's drinks for a report (NEXT_VERSION), by the same rule as readiness: the Alcohol tag turned off is none, on
    with no number is TAG_DRINKS, and with nothing said it's what was logged, or not known."""
    had, tag = m.get("alcohol_drinks"), m.get("tag_alcohol")
    return had if tag is None else 0.0 if not tag else had or TAG_DRINKS


def on_top(siris: "SirisAI", mornings: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Each of these mornings with what you logged on top."""
    if not mornings:
        return {}
    logs = by_day(siris, date.fromisoformat(min(mornings)), date.fromisoformat(max(mornings)))
    return {d: apply(m, logs[d]) or m if d in logs and isinstance(m, dict) else m for d, m in mornings.items()}


def wire(siris: "SirisAI", on: date, days: int = 150) -> list[dict[str, Any]]:
    """For My SETSTRA, which puts them on its own mornings. Never the words of a note, only how far it holds the score."""
    return [{"day": d, "drinks": v.drinks, "rested": v.rested, "cap": v.cap, "tagged": v.tagged}
            for d, v in sorted(by_day(siris, on - timedelta(days=days - 1), on).items())]
