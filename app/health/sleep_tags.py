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

4.82.0: last night too (Brad: awake for more than an hour, the number of wake-ups that hurts his sleep, and so on).
NIGHT holds the night's own tags: awake over an hour, woke up a lot, slow to fall asleep, late to bed, awake early, little
deep sleep. Apple Health ticks them from the night after the evening, and yours still win; they're kept on the evening's
day like the rest. How many wake-ups count as a lot is learned: the number from which you've felt clearly less rested
(`often`), OFTEN until there are enough rated mornings. They join a list that already exists, unless you took them off.

4.93.0: ten more that Brad asked for by name (ASKED). Apple Health ticks little REM, running warm, disturbed breathing,
barely moved and a noisy evening; busy mind, sore or in pain, blocked nose, disturbed by someone and a sleep aid are his to
tap. They join every list, one looked over this week too, and are in front for their first MORNINGS days; after that they
stay or go like the rest. "Than usual" is against the middle of the USUAL_DAYS before, so a slow change isn't a tick.

4.105.1: two more he asked for by name. Sleepbuds is something done that evening, so the night's hours count toward what
it does for you; woke with a headache belongs to the night. Both are his to tap, and get the same first MORNINGS days.

4.121.1: Sleepbuds became "No sleepbuds" (he wears them most nights, so the tag is for the nights he doesn't). It means
the opposite, so nothing kept under the old name is rewritten: `yours` reads it the other way round. From the day the new
tag joins your list, a night you left it alone counts as one with them in, if you used the tags or rated your sleep that
morning; untagged nights before then still say nothing either way. 4.122.0: the same goes for every tag (`left_alone`).

4.135.0: any evening in the last year can be looked back at (`history`) and changed. Readiness, sleep factors, what a
tag has taught and what My SETSTRA is sent all read the tags afresh, so a change counts at once; the weekly insights are the
one thing kept, and are worked out again after it (`_worked_out_again`). For a tag there are three answers: yes, no, and
taken back (None), which leaves the evening to Apple Health, or to say nothing. Turned off is a real "no", so an evening whose
last tag is turned off still counts as one you looked at; one with everything taken back doesn't.

NEXT_VERSION: any meditation or mindful minutes in Apple Health, from MINDFUL_MIN, tick Mindful session, and put it on a list that
doesn't have it at once (`_meditated`), unless you turned it down. Apple Health sends nothing for a day without any, so for
sleep factors such a day is one without, if the Watch was worn (`left_alone`).

Kept per person in state, `health_tags_list:<user>`.
"""

from __future__ import annotations

import contextvars
import logging
import re
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from statistics import mean, median
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

WATER_ML = 2000  # enough water, a day
LATE_CAFFEINE_MG = 40
LATE_MEAL_KCAL = 300
LOTS_CAFFEINE_MG = 200
LITTLE_DAYLIGHT_MIN = 20
MINDFUL_MIN = 1  # the same as SirisOS's meditation habit, so one session ticks both (5 until NEXT_VERSION)
STEPS = 10_000

FRONT = 10          # tags shown before you open the rest
REVIEW_DAYS = 7     # how often the list is looked over
MORNINGS = 21       # mornings a tag gets before it can go
REST_DAYS = 60      # ticked by Apple Health this recently: it's in use
LOOK_BACK = 365
DATA_DAYS = 28      # Apple Health has sent something for it this recently
KEEP_AT_LEAST = 5
AWAKE_LONG_H = 1.0       # awake this long in the night, at once or in all
OFTEN = 3                # wake-ups that are a lot, until yours is learned
OFTEN_RANGE = range(2, 8)
OFTEN_EACH = 5           # rated mornings needed each side of the number
OFTEN_DROP = 0.5         # how much less rested (of 5) makes it clear
SLOW_TO_SLEEP_MIN = 30
OFF_USUAL_MIN = 60       # to bed this much later, or awake this much earlier, than your usual
LITTLE_DEEP = 0.10       # deep sleep as a share of the night
USUAL_NIGHTS, USUAL_NEEDS = 14, 5
LITTLE_REM = 0.15        # REM sleep as a share of the night
USUAL_DAYS = 30          # what's usual for a figure: the middle of this many days before, given USUAL_NEEDS of them
WARM_C = 0.5             # wrist temperature this far above usual (readiness flags the same)
BREATHING_TIMES, BREATHING_MORE = 1.5, 1.0  # breathing disturbances: half as many again as usual, and at least this many more
BARELY = 0.5             # steps under this share of a usual day
LOUD_DB = 70             # the loudest hour from 9pm, on average: a loud restaurant. A quiet room is about 40, talk about 60
STATE = "health_tags_list"


@dataclass(frozen=True)
class Night:
    """The night after the evening: its figures, how far off your usual times it was, and how many wake-ups are a lot."""

    m: dict[str, float] = field(default_factory=dict)
    late_min: float | None = None
    early_min: float | None = None
    often: int = OFTEN
    usual: dict[str, float] = field(default_factory=dict)  # USUAL's figures before then


@dataclass(frozen=True)
class Day:
    """What a tag needs to know beyond the day's own figures."""

    late: bool = False           # a workout from 7pm
    hard: float | None = None    # active energy that makes it a hard day
    night: Night = Night()       # the night that followed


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
    # 4.93.0
    ("barely_moved", "Barely moved", "a day you barely moved",
     lambda m, d: m["steps"] < d.night.usual["steps"] * BARELY if m.get("steps") is not None and "steps" in d.night.usual else None),
    ("noisy_evening", "Noisy evening", "a noisy evening", _at_least("noise_evening_db", LOUD_DB)),
    ("sore", "Sore or in pain", "a day you were sore or in pain", None),
    ("sleep_aid", "Sleep aid", "a sleep aid", None),
    ("no_sleepbuds", "No sleepbuds", "going to bed without Sleepbuds", None),   # 4.121.1; "sleepbuds" since 4.105.1
]


def _awake_long(m: dict[str, float], d: Day) -> bool | None:
    known = [v for k in ("sleep_awake_h", "sleep_awake_longest_h") if (v := d.night.m.get(k)) is not None]
    return max(known) >= AWAKE_LONG_H if known else None


def _woke_often(m: dict[str, float], d: Day) -> bool | None:
    return n >= d.night.often if (n := d.night.m.get("sleep_wakeups")) is not None else None


def _little_deep(m: dict[str, float], d: Day) -> bool | None:
    n = d.night.m
    if not n.get("sleep_hours") or n.get("sleep_core_h") is None:  # no stages: no telling
        return None
    return (n.get("sleep_deep_h") or 0) / n["sleep_hours"] < LITTLE_DEEP


def _little_rem(m: dict[str, float], d: Day) -> bool | None:
    n = d.night.m
    if not n.get("sleep_hours") or n.get("sleep_core_h") is None:
        return None
    return (n.get("sleep_rem_h") or 0) / n["sleep_hours"] < LITTLE_REM


def _warm(m: dict[str, float], d: Day) -> bool | None:
    now, usual = d.night.m.get("wrist_temperature"), d.night.usual.get("wrist_temperature")
    return now - usual >= WARM_C if now is not None and usual is not None else None


def _breathing(m: dict[str, float], d: Day) -> bool | None:
    now, usual = d.night.m.get("breathing_disturbances"), d.night.usual.get("breathing_disturbances")
    return now >= usual * BREATHING_TIMES and now - usual >= BREATHING_MORE if now is not None and usual is not None else None


# The night's own (their factor's words follow "On nights ..."). {n} is how many wake-ups are a lot.
NIGHT: list[tuple[str, str, str, Auto | None]] = [
    ("awake_long", "Awake over an hour", "you were awake for over an hour", _awake_long),
    ("woke_often", "Woke {n}+ times", "you woke {n} times or more", _woke_often),
    ("slow_to_sleep", "Slow to fall asleep", "you took over half an hour to fall asleep",
     lambda m, d: v >= SLOW_TO_SLEEP_MIN if (v := d.night.m.get("sleep_latency_min")) is not None else None),
    ("late_to_bed", "Late to bed", "you fell asleep an hour later than usual",
     lambda m, d: d.night.late_min >= OFF_USUAL_MIN if d.night.late_min is not None else None),
    ("woke_early", "Awake early", "you woke an hour earlier than usual",
     lambda m, d: d.night.early_min >= OFF_USUAL_MIN if d.night.early_min is not None else None),
    ("little_deep", "Little deep sleep", "you had little deep sleep", _little_deep),
    # 4.93.0
    ("little_rem", "Little REM sleep", "you had little REM sleep", _little_rem),
    ("running_warm", "Running warm", "your wrist was warmer than usual", _warm),
    ("disturbed_breathing", "Disturbed breathing", "your breathing was more disturbed than usual", _breathing),
    ("busy_mind", "Busy mind", "you had a busy mind", None),
    ("blocked_nose", "Blocked nose", "your nose was blocked", None),
    ("disturbed", "Disturbed by someone", "someone or something woke you", None),
    ("woke_headache", "Woke with headache", "you woke with a headache", None),   # 4.105.1
]
NIGHT_KEYS = [t[0] for t in NIGHT]
KEYS = [t[0] for t in TAGS] + NIGHT_KEYS
NIGHT_START = ["awake_long", "woke_often"]  # on everyone's list; the other night tags join when Apple Health fills them in
ASKED = ["little_rem", "running_warm", "disturbed_breathing", "barely_moved", "noisy_evening",
         "busy_mind", "sore", "blocked_nose", "disturbed", "sleep_aid", "no_sleepbuds", "woke_headache"]  # asked for by name: they join whether or not there's data yet
START = KEYS[:10]  # on everyone's list to begin with
START_IF_KNOWN = ["little_daylight", "hard_day", "mindful", "low_mood"]  # and these, when Apple Health fills them in
_BY_KEY = {t[0]: t for t in [*TAGS, *NIGHT]}
TURNED = {"no_sleepbuds": "sleepbuds"}  # a tag that replaced one meaning the opposite


def metric(key: str) -> str:
    return f"tag_{key}"


def yours(key: str, m: dict[str, float]) -> float | None:
    """What you said about a tag that evening, one kept under the opposite name before it changed included."""
    if (mine := m.get(metric(key))) is not None:
        return mine
    before = m.get(metric(TURNED[key])) if key in TURNED else None
    return None if before is None else 0.0 if before >= 0.5 else 1.0


def left_alone(kept: dict[str, Any], key: str, day: str, m: dict[str, float], rated: bool) -> bool | None:
    """A tag you could have tapped and didn't: "no", from the day it joined your list, on a day you looked. One Apple Health
    fills in isn't guessed at: nothing from it means not known.

    Every tag since 4.122.0 (No sleepbuds first, 4.121.1). SirisOS sends a tap as yes and nothing for the rest, so the
    ones only you can tap had no evenings without them, and were never weighed at all."""
    theirs = _BY_KEY[key][3] is not None and key in kept.get("known", [])
    if key == "mindful" and theirs and m.get("active_energy_kcal"):
        return False
    since = kept["since"].get(key) if key in kept["active"] and not theirs else None
    return False if since and day >= since and (rated or any(name.startswith("tag_") for name in m)) else None


def hard_day_kcal(data: dict[str, dict[str, float]]) -> float | None:
    """The active energy that starts your top quarter of days."""
    energy = sorted(float(m["active_energy_kcal"]) for m in data.values() if (m or {}).get("active_energy_kcal") is not None)
    return energy[int(len(energy) * 0.75)] if len(energy) >= 8 else None


def _late_workouts(siris: "SirisAI", day: date) -> set[str]:
    from app.health import sleep_factors

    return sleep_factors._late(siris, siris.health.workouts(day.isoformat()))  # noqa: SLF001


def label(key: str, often: int = OFTEN) -> str:
    return _BY_KEY[key][1].format(n=often)


def often(data: dict[str, dict[str, float]]) -> int:
    """How many wake-ups are a lot for you: of the numbers that split your rated mornings with enough each side, the one
    with the clearest drop in how rested you felt. OFTEN while there's nothing clear."""
    pairs = [(float(m["sleep_wakeups"]), float(m["rested"])) for m in data.values()
             if (m or {}).get("sleep_wakeups") is not None and m.get("rested") is not None]
    best, drop = OFTEN, 0.0
    for n in OFTEN_RANGE:
        fewer, more = [r for w, r in pairs if w < n], [r for w, r in pairs if w >= n]
        if min(len(fewer), len(more)) >= OFTEN_EACH and (d := mean(fewer) - mean(more)) >= OFTEN_DROP and d > drop + 0.01:
            best, drop = n, d
    return best


def _clock_min(stamp: str | None) -> float | None:
    """Minutes after noon, so a bedtime either side of midnight compares."""
    from app.health.auto_export import when

    t = when(stamp)
    return ((t.hour * 60 + t.minute) - 720) % 1440 if t else None


def nights(data: dict[str, dict[str, float]], times: dict[str, dict[str, str]], often_n: int = OFTEN) -> Callable[[str], Night]:
    """The night after an evening (its date), from each morning's figures and when you fell asleep and woke."""
    slept = {d: (_clock_min(t.get("start")), _clock_min(t.get("end"))) for d, t in times.items()}
    order = sorted(slept)
    kept: dict[str, Night] = {}

    def middle(day: str, name: str) -> float | None:
        on = date.fromisoformat(day)
        before = [float(v) for i in range(1, USUAL_DAYS + 1) if (v := (data.get((on - timedelta(days=i)).isoformat()) or {}).get(name)) is not None]
        return median(before) if len(before) >= USUAL_NEEDS else None

    def off(day: str, which: int) -> float | None:
        mine = slept[day][which] if day in slept else None
        before = [v for d in order if d < day and (v := slept[d][which]) is not None][-USUAL_NIGHTS:]
        return mine - median(before) if mine is not None and len(before) >= USUAL_NEEDS else None

    def night(evening: str) -> Night:
        if evening not in kept:
            kept[evening] = work_out(evening)
        return kept[evening]

    def work_out(evening: str) -> Night:
        day = (date.fromisoformat(evening) + timedelta(days=1)).isoformat()
        m = data.get(day) or {}
        # Up for hours in the middle: only the longer part's times are kept, so they don't say when you went to bed or got up.
        split = (m.get("sleep_awake_longest_h") or 0) >= 2
        late, woke = (None, None) if split else (off(day, 0), off(day, 1))
        usual = {"steps": middle(evening, "steps"), **{k: middle(day, k) for k in ("wrist_temperature", "breathing_disturbances")}}
        return Night(m, late, -woke if woke is not None else None, often_n, {k: v for k, v in usual.items() if v is not None})

    return night


def value(key: str, m: dict[str, float], late: bool, hard: float | None = None, night: Night = Night()) -> bool | None:
    """Yes, no or not known, for sleep factors: yours first, then Apple Health's."""
    if (mine := yours(key, m)) is not None:
        return mine >= 0.5
    auto = _BY_KEY[key][3]
    return auto(m, Day(late, hard, night)) if auto else None


# -- by saying it (4.93.0) ---------------------------------------------------------------------------------------

# Other ways of naming a tag: the whole of what's named, with "the", "a" and the like left out.
_BUDS = r"(?:(?:bose|ozlo) )?sleep ?buds?(?: in)?"
_CALLED: dict[str, str] = {
    "busy_mind": r"(?:racing|busy) (?:mind|thoughts)|couldn'?t switch off|mind (?:was )?racing|overthinking",
    "sore": r"sore|in pain|pain|aching|achy|sore (?:back|neck|legs|shoulders?|muscles)|(?:back|neck) (?:pain|ache)",
    "blocked_nose": r"(?:blocked|stuffy|blocked up|runny) nose|hay ?fever|congested|congestion|nose blocked",
    "disturbed": r"disturbed|disturbed by (?:someone|something|noise|the \w+)|woken up|woken by .{2,30}",
    "sleep_aid": r"sleep(?:ing)? (?:aid|tablets?|pills?)|melatonin|magnesium|melatonin and magnesium|magnesium and melatonin",
    "no_sleepbuds": rf"(?:no|without|not? wearing|forgot|forgetting|skipped)(?: (?:my|the|any))? {_BUDS}",
    "woke_headache": r"(?:w[ao]ke|waking|woken)(?: up)? with (?:a |an )?(?:\w+ )?(?:headache|migraine)|morning headache|headache (?:this morning|on waking|when i woke(?: up)?)",
    "alcohol": r"alcohol|drinks?|drinking|wine|beers?",
    "late_caffeine": r"late (?:caffeine|coffee)|coffee late",
    "late_meal": r"late (?:meal|dinner)|ate late|eating late",
    "late_screen": r"late screens?(?: time)?|screens? (?:late|in bed)|phone in bed",
    "stressed": r"stress(?:ed)?(?: out)?|(?:a )?stressful days?",
    "sick": r"(?:feeling |felt )?(?:sick|unwell|ill)",
    "travel": r"travel(?:led|ling)?",
    "warm_room": r"(?:warm|hot) (?:bed)?room|too hot|hot night",
    "wind_down": r"w(?:ou|i)nd(?:ed|ing)? down(?: first)?|reading in bed",
    "worked_late": r"work(?:ed|ing)? late|late work",
    "nap": r"nap(?:ped)?",
    "noisy_evening": r"noisy(?: evening| night)?|loud (?:evening|night)",
    "barely_moved": r"barely moved|lazy day",
}


def key_for(said: str) -> str | None:
    """The tag someone means, or None."""
    text = re.sub(r"^(?:(?:a|an|the|my|some|having|had|being|feeling)\s+)+", "", " ".join(said.lower().replace("\u2019", "'").split())).strip(" .")
    for key, name, _, _ in [*TAGS, *NIGHT]:
        if text in (key, key.replace("_", " "), name.format(n=OFTEN).lower()):
            return key
    return next((k for k, pattern in _CALLED.items() if re.fullmatch(pattern, text)), None)


def meant(said: str, on: bool = True) -> tuple[str, bool] | None:
    """The tag, and whether it was so. "Sleepbuds", which is no longer a tag, says that No sleepbuds wasn't."""
    if key := key_for(said):
        return key, on
    return ("no_sleepbuds", not on) if re.fullmatch(rf"(?:(?:a|the|my|wearing|with|wore|used)\s+)*{_BUDS}", said.strip(" ."), re.I) else None


def several(said: str, on: bool = True) -> list[tuple[str, bool]] | None:
    """"Late meal and stressed" is two (4.137.4). None when any of them isn't a tag: half of it done would look like all of it."""
    if one := meant(said, on):
        return [one]
    found = [meant(t, on) for t in re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+|\s*&\s*|\s+plus\s+", said.strip(" .,")) if t.strip()]
    return None if not found or None in found or len(found) > 8 else [f for f in found if f]


# -- the list ---------------------------------------------------------------------------------------------------------

def _key() -> str:
    from app.core.user_context import get_current_user_id

    return f"{STATE}:{get_current_user_id()}"


def _review(kept: dict[str, Any], data: dict[str, dict[str, float]], late: set[str], today: date,
            times: dict[str, dict[str, str]] | None = None) -> dict[str, Any]:
    """The list looked over: what's never used goes, and the most used come first. `data` is the last year's days."""
    often_n = often(data)
    night = nights(data, times or {}, often_n)
    data = {d: m for d, m in data.items() if d < today.isoformat()}  # today is only last night's morning: no evening yet
    hard = hard_day_kcal({d: m for d, m in data.items() if d >= (today - timedelta(days=44)).isoformat()})
    recent, fresh = (today - timedelta(days=REST_DAYS)).isoformat(), (today - timedelta(days=DATA_DAYS)).isoformat()
    tapped = {k: sum(1 for m in data.values() if yours(k, m) is not None) for k in KEYS}
    guesses = {k: {d: g for d, m in data.items() if d >= recent and _BY_KEY[k][3]
                   and (g := _BY_KEY[k][3](m, Day(d in late, hard, night(d)))) is not None} for k in KEYS}
    ticked = {k: sum(guesses[k].values()) for k in KEYS}
    known = [k for k in KEYS if any(d >= fresh for d in guesses[k])]

    def used_on(d: str) -> bool:
        after = (date.fromisoformat(d) + timedelta(days=1)).isoformat()
        return any(name.startswith("tag_") for name in data[d]) or (data.get(after) or {}).get("rested") is not None

    if not kept:
        active = START + [k for k in START_IF_KNOWN if k in known]
        kept = {"active": active, "since": {k: today.isoformat() for k in active}, "removed": {}, "declined": [], "size": len(active)}
    # 4.82.0: last night's tags join the list, a kept one too, as Apple Health starts filling them in.
    new = [k for k in KEYS if (k in ASKED or k in NIGHT_START or (k in NIGHT_KEYS and k in known))
           and k not in kept["active"] and k not in kept["removed"] and k not in kept["declined"]]
    kept = {**kept, "active": [*kept["active"], *new], "since": {**kept["since"], **{k: today.isoformat() for k in new}},
            "size": kept["size"] + len(new)}
    active, removed = [k for k in kept["active"] if k in KEYS], dict(kept["removed"])
    mornings = [d for d in data if used_on(d)]
    unused = [k for k in KEYS if k in active and not tapped[k] and not ticked[k]]
    for k in sorted(unused, key=lambda k: (k in known, -KEYS.index(k))):  # what Apple Health fills in goes last
        if len(active) > KEEP_AT_LEAST and sum(d >= kept["since"].get(k, today.isoformat()) for d in mornings) >= MORNINGS:
            active.remove(k)
            removed[k] = today.isoformat()
    active.sort(key=lambda k: (-(tapped[k] + ticked[k]), k not in known, KEYS.index(k)))
    return {**kept, "active": active, "removed": removed, "known": known, "often": often_n, "reviewed": today.isoformat()}


def _meditated(siris: "SirisAI", kept: dict[str, Any], today: date) -> dict[str, Any]:
    """The list with Mindful session on it, once Apple Health has a session: first, so you see it."""
    if "mindful" in kept["active"] or "mindful" in kept["declined"]:
        return kept
    lately = siris.health.days((today - timedelta(days=DATA_DAYS)).isoformat(), today.isoformat())
    if not any((m.get("mindful_minutes") or 0) >= MINDFUL_MIN for m in lately.values()):
        return kept
    kept = {**kept, "active": ["mindful", *kept["active"]], "since": {**kept["since"], "mindful": today.isoformat()}, "size": kept["size"] + ("mindful" not in kept["removed"]),
            "removed": {k: d for k, d in kept["removed"].items() if k != "mindful"}, "known": [k for k in KEYS if k == "mindful" or k in kept["known"]]}
    siris.state.set(_key(), kept)
    return kept


def the_list(siris: "SirisAI", today: date | None = None) -> dict[str, Any]:
    """{active (in order), removed: {key: day}, declined, known, ...}, looked over once a week."""
    from app.health import overview

    today = today or overview.today(siris)
    kept = siris.state.get(_key()) or {}
    for new, old in TURNED.items():
        if old in kept.get("active", []) and new not in kept["active"]:   # 4.121.1: in its place
            kept = {**kept, "active": [new if k == old else k for k in kept["active"]], "since": {**{k: d for k, d in kept["since"].items() if k != old}, new: today.isoformat()}}
            siris.state.set(_key(), kept)
    have = {*kept.get("active", []), *kept.get("removed", {}), *kept.get("declined", [])}
    if kept and "often" in kept and have.issuperset(ASKED) and kept["reviewed"] > (today - timedelta(days=REVIEW_DAYS)).isoformat():
        return _meditated(siris, kept, today)
    since = today - timedelta(days=LOOK_BACK)
    data = siris.health.days(since.isoformat(), today.isoformat())
    kept = _review(kept, data, _late_workouts(siris, today - timedelta(days=REST_DAYS)), today, siris.health.sleep_times(since.isoformat()))
    siris.state.set(_key(), kept)
    return _meditated(siris, kept, today)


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
    since = (day - timedelta(days=43)).isoformat()
    data = siris.health.days(since, (day + timedelta(days=1)).isoformat())
    night = nights(data, siris.health.sleep_times(since), kept["often"])(day.isoformat())
    data = {d: v for d, v in data.items() if d <= day.isoformat()}
    m = data.get(day.isoformat()) or {}
    on_day = Day(day.isoformat() in _late_workouts(siris, day), hard_day_kcal(data), night)
    out = []
    # What you said that evening shows even when the tag has gone from the list since.
    keys = [*kept["active"], *(k for k in KEYS if k not in kept["active"] and yours(k, m) is not None)]
    evening = [k for k in keys if k not in NIGHT_KEYS]
    trying = (day - timedelta(days=MORNINGS)).isoformat()  # asked for, and still having their first mornings: in front, to be seen
    for key in keys:
        auto = _BY_KEY[key][3]
        mine = yours(key, m)
        guess = auto(m, on_day) if auto else None
        on = mine >= 0.5 if mine is not None else bool(guess)
        out.append({"key": key, "label": label(key, kept["often"]), "on": on, "source": "you" if mine is not None else "apple_health" if guess is not None else None,
                    "front": key in NIGHT_KEYS or key not in kept["active"] or evening.index(key) < FRONT or (key in ASKED and kept["since"].get(key, "") > trying), "auto": auto is not None, "night": key in NIGHT_KEYS})
    return out


def _length(hours: float) -> str:
    mins = round(hours * 60)
    return f"{mins // 60} h {mins % 60:02d} min" if mins >= 60 else f"{mins} min"


def night_text(siris: "SirisAI", day: date) -> str | None:
    """How broken the night after `day` was, in a line: why its tags are ticked."""
    morning = (day + timedelta(days=1)).isoformat()
    m = siris.health.days(morning, morning).get(morning) or {}
    woke, longest = m.get("sleep_wakeups"), m.get("sleep_awake_longest_h") or 0
    awake = max(m.get("sleep_awake_h") or 0, longest) if "sleep_awake_h" in m or woke is not None else None
    if awake is None:
        return None
    if woke is None:
        return f"Awake for {_length(awake)} in all."
    if not woke:
        return "You slept through, with nothing over 5 minutes awake."
    times = "once" if woke == 1 else f"{int(woke)} times"
    return f"Woke {times} for 5 minutes or more" + (f", the longest {_length(longest)}" if woke > 1 else f", for {_length(longest)}") + f". Awake for {_length(awake)} in all."


def page(siris: "SirisAI", day: date) -> dict[str, Any]:
    """An evening's tags, one to try when the list has room, and the ones that went."""
    kept = the_list(siris)
    offer = next(iter(_pool(kept)), None) if len(kept["active"]) < kept["size"] else None
    tags = for_day(siris, day, kept)
    return {"tags": tags, "night": night_text(siris, day),
            "first": first_day(siris).isoformat(), "yours": any(t["source"] == "you" for t in tags),
            "suggest": {"key": offer, "label": label(offer, kept["often"]), "auto": offer in kept["known"]} if offer else None,
            "removed": [{"key": k, "label": label(k, kept["often"]), "on": d} for k, d in sorted(kept["removed"].items(), key=lambda x: x[1], reverse=True) if k in KEYS]}


def first_day(siris: "SirisAI") -> date:
    """The earliest evening that can be looked at and changed: as far back as sleep factors weigh."""
    from app.health import overview

    return overview.today(siris) - timedelta(days=LOOK_BACK)


def save(siris: "SirisAI", day: date, tags: dict[str, bool | None]) -> list[dict[str, Any]]:
    """Set an evening's tags: yes, no, or None to take back what you said."""
    from app.health import overview

    for new, old in TURNED.items():   # a page still open from before the change
        if old in tags:
            was = tags[old]
            tags = {new: None if was is None else not was, **{k: on for k, on in tags.items() if k != old}}
    unknown = [k for k in tags if k not in KEYS]
    if unknown:
        raise ValueError(f"Unknown tag: {unknown[0]}")
    if day > overview.today(siris):
        raise ValueError("That evening hasn't happened yet.")
    if day < first_day(siris):
        raise ValueError("Tags go back a year.")
    said = {metric(k): 1.0 if on else 0.0 for k, on in tags.items() if on is not None}
    back = [metric(name) for k, on in tags.items() if on is None for name in (k, TURNED.get(k)) if name]
    if said:
        siris.health.record(said, day.isoformat(), source="sirisos")
    if back:
        siris.health.forget(back, day.isoformat(), source="sirisos")
    if set(tags) & IN_INSIGHTS.keys():
        _worked_out_again(siris)
    return for_day(siris, day)


IN_INSIGHTS = {"alcohol": "alcohol", "lots_caffeine": "caffeine", "late_workout": "late_workout", "late_screen": "late_screen", "warm_room": "warm_bedroom"}
_again = threading.Lock()


def _worked_out_again(siris: "SirisAI") -> None:
    """The kept insights, in the background: they read the calendar and Home Assistant too, and a tap shouldn't wait on those.
    A tap while they're being worked out is picked up by one more go."""
    from app.core.user_context import DEFAULT_USER_ID, get_current_user_id
    from app.health import insights

    if get_current_user_id() != DEFAULT_USER_ID:   # the kept ones are the owner's
        return
    siris._insights_due = True  # type: ignore[attr-defined]  # noqa: SLF001
    if not _again.acquire(blocking=False):
        return

    def work() -> None:
        try:
            while getattr(siris, "_insights_due", False):
                siris._insights_due = False  # type: ignore[attr-defined]  # noqa: SLF001
                insights.compute(siris)
        except Exception:  # noqa: BLE001 - the weekly job does them again
            logger.info("Working the insights out again after a tag failed", exc_info=True)
        finally:
            _again.release()

    threading.Thread(target=contextvars.copy_context().run, args=(work,), name="insights-again", daemon=True).start()


def history(siris: "SirisAI", until: date, days: int = 14) -> list[dict[str, Any]]:
    """Evenings up to `until`, newest first: the tags each had, and the night that followed (4.135.0)."""
    from app.health import overview

    since = max(until - timedelta(days=days - 1), first_day(siris))
    kept, back = the_list(siris), (since - timedelta(days=43)).isoformat()
    data = siris.health.days(back, (until + timedelta(days=1)).isoformat())
    night = nights(data, siris.health.sleep_times(back), kept["often"])
    late = _late_workouts(siris, since)
    mornings = {d: r for d, r in overview.kept_mornings(siris).items() if isinstance(r, dict)}
    ready = {d: r.get("score") for d, r in mornings.items()}
    out = []
    for i in range((until - since).days + 1):
        on = until - timedelta(days=i)
        day, morning = on.isoformat(), (on + timedelta(days=1)).isoformat()
        m, after = data.get(day) or {}, data.get(morning) or {}
        first = (on - timedelta(days=43)).isoformat()
        about = Day(day in late, hard_day_kcal({d: v for d, v in data.items() if first <= d <= day}), night(day))
        tags = []
        for key in KEYS:
            mine, auto = yours(key, m), _BY_KEY[key][3]
            if mine is None and key not in kept["active"]:
                continue
            if mine >= 0.5 if mine is not None else auto is not None and auto(m, about):
                tags.append({"key": key, "label": label(key, kept["often"]), "source": "you" if mine is not None else "apple_health", "night": key in NIGHT_KEYS})
        out.append({"date": day, "tags": tags, "yours": any(yours(k, m) is not None for k in KEYS), "sleep_h": round(float(after["sleep_hours"]), 2) if after.get("sleep_hours") else None,
                    "readiness": ready.get(morning), "rested": int(after["rested"]) if after.get("rested") is not None else None,
                    **({"without_sleep": True} if overview.unslept(mornings.get(morning) or {}) else {})})
    return out


def parse_day(text: str | None, siris: "SirisAI") -> date:
    from app.health import overview

    if not text:
        return overview.today(siris) - timedelta(days=1)
    return datetime.strptime(text, "%Y-%m-%d").date()
