"""Yesterday's tags (4.63): what the evening before had, as Oura asks each morning, beside How rested you feel.

Each tag is kept as a metric on the evening's day, `tag_<key>`: 1 for yes, 0 for no. Some are ticked for you from Apple
Health where it knows (caffeine after 2pm, a drink, enough water, a nap, little daylight, ...), and marked so; yours
always win over those. Sleep factors (app/health/sleep_factors.py) weigh each tag against the next night's sleep,
readiness and how rested you felt, so SirisAI learns what makes your sleep better and worse.

4.72: the list looks after itself (Brad: a few important ones, not a massive list; what he never taps goes).

- **On the list:** the first ten tags, plus those Apple Health already fills in for you. FRONT of them show, the most
  used first; the rest are a tap away.
- **What goes:** once a week, a tag you've never tapped and Apple Health hasn't ticked in REST_DAYS, once it's had
  MORNINGS mornings on which you used the tags or rated your sleep. Weeks away don't count against any. What you
  recorded stays, sleep factors still weigh it, and you can put it back.
- **What's offered instead:** one at a time, when the list is shorter than it started. What Apple Health can fill in for
  you comes first. One you turn down is never offered again.

Kept per person in state, `health_tags_list:<user>`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from app.core.siris import SirisAI

WATER_ML = 2000  # enough water, a day
LATE_CAFFEINE_MG = 40
LATE_MEAL_KCAL = 300
LOTS_CAFFEINE_MG = 200
LITTLE_DAYLIGHT_MIN = 20
MINDFUL_MIN = 5
STEPS = 10_000

FRONT = 10          # tags shown before you open the rest
REVIEW_DAYS = 7     # how often the list is looked over
MORNINGS = 21       # mornings a tag gets before it can go
REST_DAYS = 60      # ticked by Apple Health this recently: it's in use
LOOK_BACK = 365
DATA_DAYS = 28      # Apple Health has sent something for it this recently
KEEP_AT_LEAST = 5
STATE = "health_tags_list"


@dataclass(frozen=True)
class Day:
    """What a tag needs to know beyond the day's own figures."""

    late: bool = False           # a workout from 7pm
    hard: float | None = None    # active energy that makes it a hard day


Auto = Callable[[dict[str, float], Day], bool | None]


def _at_least(metric_name: str, amount: float) -> Auto:
    return lambda m, d: m[metric_name] >= amount if m.get(metric_name) is not None else None


def _below(metric_name: str, amount: float) -> Auto:
    return lambda m, d: m[metric_name] < amount if m.get(metric_name) is not None else None


# key, label, the factor's words (sleep factors: "After ..."), and how Apple Health ticks it (None: only yours)
TAGS: list[tuple[str, str, str, Auto | None]] = [
    ("late_caffeine", "Late caffeine", "late caffeine", _at_least("caffeine_late_mg", LATE_CAFFEINE_MG)),
    ("alcohol", "Alcohol", "alcohol", _at_least("alcohol_drinks", 1)),
    ("enough_water", "Enough water", "enough water", _at_least("water_ml", WATER_ML)),
    ("late_meal", "Late meal", "a late meal", _at_least("dietary_kcal_late", LATE_MEAL_KCAL)),
    ("late_screen", "Late screen time", "late screen time", None),
    # The Watch was worn and sent no late workout: a no, which sleep factors need to compare with (4.72).
    ("late_workout", "Late workout", "a late workout", lambda m, d: True if d.late else False if m.get("active_energy_kcal") else None),
    ("stressed", "Stressed", "a stressful day", None),
    ("nap", "Nap", "a nap", lambda m, d: m["nap_hours"] > 0 if m.get("nap_hours") is not None else None),
    ("sick", "Feeling sick", "feeling sick", None),
    ("travel", "Travel", "travel", None),
    # 4.72
    ("little_daylight", "Little daylight", "little daylight", _below("daylight_minutes", LITTLE_DAYLIGHT_MIN)),
    ("hard_day", "Hard day", "a hard day",
     lambda m, d: m["active_energy_kcal"] >= d.hard if d.hard is not None and m.get("active_energy_kcal") is not None else None),
    ("mindful", "Mindful session", "a mindful session", _at_least("mindful_minutes", MINDFUL_MIN)),
    ("low_mood", "Low mood", "a low mood day", _below("mood_valence", 0)),
    ("lots_caffeine", "Lots of caffeine", "200 mg of caffeine or more", _at_least("caffeine_mg", LOTS_CAFFEINE_MG)),
    ("steps_10k", "10,000 steps", "10,000 steps", _at_least("steps", STEPS)),
    ("wind_down", "Wound down first", "winding down before bed", None),
    ("warm_room", "Warm bedroom", "a night in a warm bedroom", None),
    ("worked_late", "Worked late", "working late", None),
]
KEYS = [t[0] for t in TAGS]
START = KEYS[:10]  # on everyone's list to begin with
START_IF_KNOWN = ["little_daylight", "hard_day", "mindful", "low_mood"]  # and these, when Apple Health fills them in
_BY_KEY = {t[0]: t for t in TAGS}


def metric(key: str) -> str:
    return f"tag_{key}"


def hard_day_kcal(data: dict[str, dict[str, float]]) -> float | None:
    """The active energy that starts your top quarter of days."""
    energy = sorted(float(m["active_energy_kcal"]) for m in data.values() if (m or {}).get("active_energy_kcal") is not None)
    return energy[int(len(energy) * 0.75)] if len(energy) >= 8 else None


def _late_workouts(siris: "SirisAI", day: date) -> set[str]:
    from app.health import sleep_factors

    return sleep_factors._late(siris, siris.health.workouts(day.isoformat()))  # noqa: SLF001


def value(key: str, m: dict[str, float], late: bool, hard: float | None = None) -> bool | None:
    """Yes, no or not known, for sleep factors: yours first, then Apple Health's."""
    if (mine := m.get(metric(key))) is not None:
        return mine >= 0.5
    auto = _BY_KEY[key][3]
    return auto(m, Day(late, hard)) if auto else None


# -- the list ---------------------------------------------------------------------------------------------------------

def _key() -> str:
    from app.core.user_context import get_current_user_id

    return f"{STATE}:{get_current_user_id()}"


def _review(kept: dict[str, Any], data: dict[str, dict[str, float]], late: set[str], today: date) -> dict[str, Any]:
    """The list looked over: what's never used goes, and the most used come first. `data` is the last year's days."""
    hard = hard_day_kcal({d: m for d, m in data.items() if d >= (today - timedelta(days=44)).isoformat()})
    recent, fresh = (today - timedelta(days=REST_DAYS)).isoformat(), (today - timedelta(days=DATA_DAYS)).isoformat()
    tapped = {k: sum(1 for m in data.values() if metric(k) in m) for k in KEYS}
    guesses = {k: {d: g for d, m in data.items() if d >= recent and _BY_KEY[k][3]
                   and (g := _BY_KEY[k][3](m, Day(d in late, hard))) is not None} for k in KEYS}
    ticked = {k: sum(guesses[k].values()) for k in KEYS}
    known = [k for k in KEYS if any(d >= fresh for d in guesses[k])]

    def used_on(d: str) -> bool:
        after = (date.fromisoformat(d) + timedelta(days=1)).isoformat()
        return any(name.startswith("tag_") for name in data[d]) or (data.get(after) or {}).get("rested") is not None

    if not kept:
        active = START + [k for k in START_IF_KNOWN if k in known]
        kept = {"active": active, "since": {k: today.isoformat() for k in active}, "removed": {}, "declined": [], "size": len(active)}
    active, removed = [k for k in kept["active"] if k in KEYS], dict(kept["removed"])
    mornings = [d for d in data if used_on(d)]
    unused = [k for k in KEYS if k in active and not tapped[k] and not ticked[k]]
    for k in sorted(unused, key=lambda k: (k in known, -KEYS.index(k))):  # what Apple Health fills in goes last
        if len(active) > KEEP_AT_LEAST and sum(d >= kept["since"].get(k, today.isoformat()) for d in mornings) >= MORNINGS:
            active.remove(k)
            removed[k] = today.isoformat()
    active.sort(key=lambda k: (-(tapped[k] + ticked[k]), k not in known, KEYS.index(k)))
    return {**kept, "active": active, "removed": removed, "known": known, "reviewed": today.isoformat()}


def the_list(siris: "SirisAI", today: date | None = None) -> dict[str, Any]:
    """{active (in order), removed: {key: day}, declined, known, ...}, looked over once a week."""
    from app.health import overview

    today = today or overview.today(siris)
    kept = siris.state.get(_key()) or {}
    if kept and kept["reviewed"] > (today - timedelta(days=REVIEW_DAYS)).isoformat():
        return kept
    since = today - timedelta(days=LOOK_BACK)
    data = siris.health.days(since.isoformat(), (today - timedelta(days=1)).isoformat())
    kept = _review(kept, data, _late_workouts(siris, today - timedelta(days=REST_DAYS)), today)
    siris.state.set(_key(), kept)
    return kept


def _pool(kept: dict[str, Any]) -> list[str]:
    """Tags that could be offered: what Apple Health fills in for you, then your own, then what it could if you logged it."""
    out = [k for k in KEYS if k not in kept["active"] and k not in kept["removed"] and k not in kept["declined"]]
    return sorted(out, key=lambda k: (0 if k in kept["known"] else 1 if _BY_KEY[k][3] is None else 2, KEYS.index(k)))


def change_list(siris: "SirisAI", key: str, action: str) -> None:
    """Add a tag (a suggestion, or one that went), or turn a suggestion down for good."""
    from app.health import overview

    if key not in KEYS:
        raise ValueError(f"Unknown tag: {key}")
    kept = dict(the_list(siris))
    if action == "add":
        if key not in kept["active"]:
            kept["active"] = [key, *kept["active"]]  # first, so you see it
            kept["since"] = {**kept["since"], key: overview.today(siris).isoformat()}
        kept["removed"] = {k: d for k, d in kept["removed"].items() if k != key}
        kept["declined"] = [k for k in kept["declined"] if k != key]
    elif key not in kept["active"] and key not in kept["declined"]:
        kept["declined"] = [*kept["declined"], key]
    siris.state.set(_key(), kept)


# -- a day ------------------------------------------------------------------------------------------------------------

def for_day(siris: "SirisAI", day: date, kept: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Each tag on your list for an evening: on or off, and whether that's yours, from Apple Health, or not known yet."""
    kept = kept or the_list(siris)
    data = siris.health.days((day - timedelta(days=43)).isoformat(), day.isoformat())
    m = data.get(day.isoformat()) or {}
    on_day = Day(day.isoformat() in _late_workouts(siris, day), hard_day_kcal(data))
    out = []
    for i, key in enumerate(kept["active"]):
        _, label, _, auto = _BY_KEY[key]
        mine = m.get(metric(key))
        guess = auto(m, on_day) if auto else None
        on = mine >= 0.5 if mine is not None else bool(guess)
        out.append({"key": key, "label": label, "on": on, "source": "you" if mine is not None else "apple_health" if guess is not None else None,
                    "front": i < FRONT, "auto": auto is not None})
    return out


def page(siris: "SirisAI", day: date) -> dict[str, Any]:
    """An evening's tags, one to try when the list has room, and the ones that went."""
    kept = the_list(siris)
    offer = next(iter(_pool(kept)), None) if len(kept["active"]) < kept["size"] else None
    return {"tags": for_day(siris, day, kept),
            "suggest": {"key": offer, "label": _BY_KEY[offer][1], "auto": offer in kept["known"]} if offer else None,
            "removed": [{"key": k, "label": _BY_KEY[k][1], "on": d} for k, d in sorted(kept["removed"].items(), key=lambda x: x[1], reverse=True) if k in KEYS]}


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
