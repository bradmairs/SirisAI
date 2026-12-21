"""Yesterday's tags (4.63): what the evening before had, as Oura asks each morning, beside How rested you feel.

Each tag is kept as a metric on the evening's day, `tag_<key>`: 1 for yes, 0 for no. Some are ticked for you from Apple
Health where it knows (caffeine after 2pm, a drink, enough water, a meal after 8pm, a workout from 7pm), and marked so;
yours always win over those. Sleep factors (app/health/sleep_factors.py) weigh each tag against the next night's
sleep, readiness and how rested you felt, so SirisAI learns what makes your sleep better and worse.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from app.core.siris import SirisAI

WATER_ML = 2000  # enough water, a day
LATE_CAFFEINE_MG = 40
LATE_MEAL_KCAL = 300

Auto = Callable[[dict[str, float], bool], bool | None]

# key, label, the factor's words (sleep factors: "After ..."), and how Apple Health ticks it (None: only yours)
TAGS: list[tuple[str, str, str, Auto | None]] = [
    ("late_caffeine", "Late caffeine", "late caffeine",
     lambda m, late: (m["caffeine_late_mg"] >= LATE_CAFFEINE_MG) if "caffeine_late_mg" in m else None),
    ("alcohol", "Alcohol", "alcohol", lambda m, late: (m["alcohol_drinks"] >= 1) if "alcohol_drinks" in m else None),
    ("enough_water", "Enough water", "enough water", lambda m, late: (m["water_ml"] >= WATER_ML) if "water_ml" in m else None),
    ("late_meal", "Late meal", "a late meal",
     lambda m, late: (m["dietary_kcal_late"] >= LATE_MEAL_KCAL) if "dietary_kcal_late" in m else None),
    ("late_screen", "Late screen time", "late screen time", None),
    ("late_workout", "Late workout", "a late workout", lambda m, late: True if late else None),
    ("stressed", "Stressed", "a stressful day", None),
    ("nap", "Nap", "a nap", None),
    ("sick", "Feeling sick", "feeling sick", None),
    ("travel", "Travel", "travel", None),
]
KEYS = [t[0] for t in TAGS]


def metric(key: str) -> str:
    return f"tag_{key}"


def _late_workouts(siris: "SirisAI", day: date) -> set[str]:
    from app.health import sleep_factors

    return sleep_factors._late(siris, siris.health.workouts(day.isoformat()))  # noqa: SLF001


def for_day(siris: "SirisAI", day: date, m: dict[str, float] | None = None, late: set[str] | None = None) -> list[dict[str, Any]]:
    """Each tag for an evening: on or off, and whether that's yours, from Apple Health, or not known yet."""
    if m is None:
        m = siris.health.days(day.isoformat(), day.isoformat()).get(day.isoformat()) or {}
    if late is None:
        late = _late_workouts(siris, day)
    out = []
    for key, label, _, auto in TAGS:
        mine = m.get(metric(key))
        guess = auto(m, day.isoformat() in late) if auto else None
        on = bool(mine >= 0.5) if mine is not None else bool(guess) if guess is not None else False
        out.append({"key": key, "label": label, "on": on,
                    "source": "you" if mine is not None else "apple_health" if guess is not None else None})
    return out


def value(key: str, m: dict[str, float], late: bool) -> bool | None:
    """Yes, no or not known, for sleep factors: yours first, then Apple Health's."""
    if (mine := m.get(metric(key))) is not None:
        return mine >= 0.5
    auto = next(t[3] for t in TAGS if t[0] == key)
    return auto(m, late) if auto else None


def save(siris: "SirisAI", day: date, tags: dict[str, bool]) -> list[dict[str, Any]]:
    unknown = [k for k in tags if k not in KEYS]
    if unknown:
        raise ValueError(f"Unknown tag: {unknown[0]}")
    if day > date.today() + timedelta(days=1) or day < date.today() - timedelta(days=60):
        raise ValueError("Tags are for the last 60 days.")
    if tags:
        siris.health.record({metric(k): 1.0 if on else 0.0 for k, on in tags.items()}, day.isoformat(), source="sirisos")
    return for_day(siris, day)


def parse_day(text: str | None, siris: "SirisAI") -> date:
    from app.health import overview

    if not text:
        return overview.today(siris) - timedelta(days=1)
    return datetime.strptime(text, "%Y-%m-%d").date()
