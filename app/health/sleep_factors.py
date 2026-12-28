"""What goes with better or worse sleep (6.58): health_sleep_factors.

Over the last 6 weeks, for each evening it compares the next night's sleep
(hours) and the next morning's readiness after evenings with and without:
alcohol (any drinks logged), a lot of caffeine (200 mg or more that day), a
late workout (starting at 7pm or later), and screen time (when Health Auto
Export sends it, the day's screen time above your median). A factor needs
at least 4 evenings each way. The two clearest differences are reported
("After a drink you slept 40 minutes less and readiness was 9 lower, over
6 evenings"). These are patterns in your data, not proof of cause.

4.49: more of Apple Health is weighed: caffeine after 2pm (from when it was logged), eating late (300 kcal or more
after 8pm), little daylight (under 20 minutes), a mindful session, a low mood that day (State of Mind), and a hard
day (active energy in your top quarter). Each also says how rested you felt the next morning, when you've rated it.

4.63: yesterday's tags (app/health/sleep_tags.py: late caffeine, alcohol, enough water, a late meal, late screen time,
a late workout, stress, a nap, feeling sick, travel) are weighed too, the ones you set first and Apple Health's guess
where you didn't.

4.72: the caffeine, daylight, mindful, mood and hard day tests are tags too, so what you say about a day counts there.
Every tag is weighed when it's known, whether or not it's on your list.

4.82.0: last night's own tags (awake over an hour, many wake-ups, late to bed, ...) are weighed as well, by how
rested you felt and your readiness: a broken night is a short one anyway, so its hours don't count toward the weight.
They come as `night` factors, and one of them at most is among the clearest, so what you did in the evening still shows.

4.84.0: a factor without 4 evenings each way in the 6 weeks is looked for over the last year instead, and says so. The
iPhone app sends every night your Watch recorded, so a drink now and then, or a trip, can be weighed too.

NEXT_VERSION: only what stands clear of your usual ups and downs is in `factors` (`clear_of_chance`): with thirty-odd tags
weighed, a few look costly by luck alone. What was weighed and made no clear difference is in `unclear`, and tags still
short of evenings are in `waiting`. A tag you left alone on a day you looked counts as an evening without it.
"""

from __future__ import annotations

import statistics
from collections.abc import Callable
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

DAYS = 42
YEAR = 365
MIN_EACH = 4
CHANCE = 2.3  # how many times its own uncertainty a difference has to be, and more with few evenings


def _late(siris: "SirisAI", workouts: list[dict[str, Any]]) -> set[str]:
    from app.core import clock

    zone = clock.get_zone(siris.settings.timezone)
    out = set()
    for w in workouts:
        text = str(w.get("start") or "")
        try:
            when = datetime.strptime(text, "%Y-%m-%d %H:%M:%S %z").astimezone(zone)
        except ValueError:
            try:
                when = datetime.fromisoformat(text)
                when = when.astimezone(zone) if when.tzinfo else when
            except ValueError:
                continue
        if when.hour >= 19:
            out.add(when.date().isoformat())
    return out


def clear_of_chance(a: list[float], b: list[float]) -> bool:
    """Whether the gap between two sets is bigger than nights differ anyway."""
    if len(a) < MIN_EACH or len(b) < MIN_EACH:
        return False
    gap = abs(statistics.mean(a) - statistics.mean(b))
    wobble = (statistics.variance(a) / len(a) + statistics.variance(b) / len(b)) ** 0.5
    return gap > 0 and gap >= wobble * (CHANCE + 4 / min(len(a), len(b)))


def _weigh(span: int, on: date, data: dict[str, dict[str, float]], ready: dict[str, float], late: set[str], rested: dict[str, float],
           night: Callable[[str], Any], keys: dict[str, str], kept: dict[str, Any], short: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Each factor with MIN_EACH evenings either way in the last `span` days, against the night and morning that followed.
    The tags without that many go in `short`."""
    from app.health import sleep_tags

    recent = {d: m for d, m in data.items() if d >= (on - timedelta(days=span + 2)).isoformat()}
    screen_key = next((k for k in ("screen_time_minutes", "screen_time_h", "screen_time") if any(k in (m or {}) for m in recent.values())), None)
    screens = [float(m[screen_key]) for m in recent.values() if screen_key and (m or {}).get(screen_key) is not None]
    screen_median = statistics.median(screens) if screens else None
    hard = sleep_tags.hard_day_kcal(recent)

    def tagged(key: str):  # yours first, then Apple Health's (4.63)
        def said(d: str, m: dict[str, float]) -> bool | None:
            has = sleep_tags.value(key, m, d in late, hard, night(d))
            return has if has is not None else sleep_tags.left_alone(kept, key, d, m, (date.fromisoformat(d) + timedelta(days=1)).isoformat() in rested)
        return said

    tests = {
        **{words: tagged(key) for words, key in keys.items()},
        "more screen time than usual": lambda d, m: (float(m[screen_key]) > screen_median) if screen_key and m.get(screen_key) is not None and screen_median is not None else None,
    }
    results = []
    for name, test in tests.items():
        with_sleep, without_sleep, with_ready, without_ready = [], [], [], []
        with_rested, without_rested = [], []
        for i in range(1, span + 1):
            evening = on - timedelta(days=i)
            morning = (evening + timedelta(days=1)).isoformat()
            m = data.get(evening.isoformat()) or {}
            has = test(evening.isoformat(), m)
            if has is None:
                continue
            slept = (data.get(morning) or {}).get("sleep_hours")
            if slept is not None:
                (with_sleep if has else without_sleep).append(float(slept))
            if morning in ready:
                (with_ready if has else without_ready).append(float(ready[morning]))
            if morning in rested:
                (with_rested if has else without_rested).append(rested[morning])
        if len(with_sleep) < MIN_EACH or len(without_sleep) < MIN_EACH:
            if name in keys:
                short[keys[name]] = {"factor": name, "tag": keys[name], "evenings": len(with_sleep), "others": len(without_sleep), "needs": MIN_EACH}
            continue
        sleep_diff = statistics.mean(with_sleep) - statistics.mean(without_sleep)
        ready_diff = (statistics.mean(with_ready) - statistics.mean(without_ready)) if len(with_ready) >= MIN_EACH and len(without_ready) >= MIN_EACH else None
        rested_diff = (statistics.mean(with_rested) - statistics.mean(without_rested)) if len(with_rested) >= MIN_EACH and len(without_rested) >= MIN_EACH else None
        of_night = keys.get(name) in sleep_tags.NIGHT_KEYS
        weight = (0 if of_night else abs(sleep_diff) / 0.25) + (abs(ready_diff) / 4 if ready_diff is not None else 0) + (abs(rested_diff) / 10 if rested_diff is not None else 0)
        # What's clear, the hours first; a night tag's hours don't count (4.82.0).
        by = ("sleep" if not of_night and clear_of_chance(with_sleep, without_sleep) else "rested" if clear_of_chance(with_rested, without_rested)
              else "readiness" if clear_of_chance(with_ready, without_ready) else None)
        results.append({"factor": name, "evenings": len(with_sleep), "others": len(without_sleep), "sleep_diff_h": round(sleep_diff, 2),
                        "readiness_diff": round(ready_diff) if ready_diff is not None else None,
                        "rested_diff": round(rested_diff) if rested_diff is not None else None, "weight": round(weight, 2), "night": of_night, "days": span, "sure": by is not None, "by": by})
    return results


def _some(names: list[str], most: int = 6) -> str:
    return ", ".join(names[:most]) + (f" and {len(names) - most} more" if len(names) > most else "")


def find(siris: "SirisAI", on: date | None = None) -> dict[str, Any]:
    from app.health import overview, sleep_tags

    on = on or overview.today(siris)
    since = on - timedelta(days=YEAR + 2)
    data = overview.days(siris, on, YEAR + 2)
    ready = {r["date"]: r["score"] for r in overview.recent_readiness(siris, on, YEAR + 1) if r.get("score") is not None}
    late = _late(siris, siris.health.workouts(since.isoformat()))
    rested = {d: float(m["rested"]) * 20 for d, m in data.items() if (m or {}).get("rested") is not None}
    kept = sleep_tags.the_list(siris, on)
    often = kept["often"]
    night = lru_cache(maxsize=None)(sleep_tags.nights(data, siris.health.sleep_times((since - timedelta(days=sleep_tags.USUAL_NIGHTS)).isoformat()), often))
    keys = {words.format(n=often): key for key, _, words, _ in [*sleep_tags.TAGS, *sleep_tags.NIGHT]}
    short: dict[str, dict[str, Any]] = {}
    results = _weigh(DAYS, on, data, ready, late, rested, night, keys, kept, short)
    known = {r["factor"] for r in results if r["sure"]}
    # The year settles what six weeks can't: too few evenings, or (NEXT_VERSION) no clear difference in them.
    year = [r for r in _weigh(YEAR, on, data, ready, late, rested, night, keys, kept, short) if r["factor"] not in known]
    weighed = {r["factor"] for r in results}
    results = [r for r in results if r["sure"] or not any(y["factor"] == r["factor"] and y["sure"] for y in year)]
    results += [y for y in year if y["sure"] or y["factor"] not in weighed]
    results.sort(key=lambda r: -r["weight"])
    weighed = {r["factor"] for r in results}
    waiting = sorted((w for w in short.values() if w["factor"] not in weighed and w["evenings"] and w["tag"] in kept["active"]), key=lambda w: -w["evenings"])
    unclear = [r for r in results if not r["sure"]]
    strong = [r for r in results if r["weight"] >= 1 and r["sure"]]
    clear = [r for r in strong if not r["night"]][:2] + [r for r in strong if r["night"]][:1]

    def phrase(r: dict[str, Any]) -> str:
        mins = round(abs(r["sleep_diff_h"]) * 60)
        year = " in the last year" if r["days"] > DAYS else ""
        ready = f"readiness was {abs(r['readiness_diff'])} {'lower' if r['readiness_diff'] < 0 else 'higher'}" if r["readiness_diff"] else ""
        rested = f"you felt {abs(r['rested_diff'])}% {'less' if r['rested_diff'] < 0 else 'more'} rested" if r["rested_diff"] else ""
        slept = f"you slept {mins} minutes {'less' if r['sleep_diff_h'] < 0 else 'more'}"
        if r["night"]:  # how you felt comes first; the hours only when they differ
            said = [x for x in (rested, ready, slept if mins >= 5 else "") if x] or ["you felt and slept about the same"]
            return f"On nights {r['factor']}, " + ", ".join(said[:-1]) + (" and " if said[1:] else "") + said[-1] + f", over {r['evenings']} nights{year}"
        return f"After {r['factor']} {slept}" + (f" and {ready}" if ready else "") + (f", and {rested}" if rested else "") + f", over {r['evenings']} evenings{year}"

    if clear:
        text = ". ".join(phrase(r) for r in clear) + f". These are patterns in your data over the last {'year' if any(r['days'] > DAYS for r in clear) else '6 weeks'}, not proof of cause."
    elif any(not r["night"] for r in results):
        text = "Nothing stands clear of your usual ups and downs: " + _some([r["factor"] for r in results if not r["night"]]) + f" made no clear difference to your sleep over the last {'year' if any(r['days'] > DAYS for r in results) else '6 weeks'}."
    else:
        text = "Not enough to go on yet: each thing needs at least 4 evenings with it and 4 without. Tag your evenings in Health each morning, and I'll work it out."
    if not clear and (soon := [w for w in waiting if w["evenings"] < MIN_EACH][:3]):
        text += " Still counting nights: " + ", ".join(f"{sleep_tags.label(w['tag'], often)} ({MIN_EACH - w['evenings']} more)" for w in soon) + "."
    for r in results:
        r["text"] = phrase(r)
        felt = r["rested_diff"] if r["rested_diff"] is not None else r["readiness_diff"]
        told = {"sleep": r["sleep_diff_h"], "rested": r["rested_diff"], "readiness": r["readiness_diff"]}.get(r["by"] or "")
        r["costs"] = told < 0 if told is not None else felt < 0 if r["night"] and felt is not None else r["sleep_diff_h"] < 0
        r["tag"] = keys.get(r["factor"])
    return {"factors": [r for r in results if r["sure"]], "clearest": clear, "text": text, "unclear": unclear, "waiting": waiting}
