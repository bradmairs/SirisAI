"""The energy score (3.62): a Body Battery for the day, alongside readiness.

Readiness is the morning's verdict on the night and stays put. Energy starts
there and moves with the day:
- **Charge at waking**: 25 + 0.75 x readiness (readiness 100 starts you at
  100, 60 at 70), or 70 with no readiness.
- **Being awake** drains 1.6 an hour.
- **Activity** drains with active energy: about 5.5 per 100 kcal, so a 600
  kcal run costs 33.
- **Stress**: an hour whose average heart rate sits more than 15 bpm over
  your resting rate while you're barely moving (under 60 kcal) drains up to
  4 more.
- **Rest** puts a little back: a still hour near your resting heart rate
  (+1.2), and mindful minutes (+0.15 each).
Hourly figures come from Health Auto Export when it's set to aggregate by
hour (or not at all); they're kept for three days in app state. Exported by
day, there are no hours to go on, so it's estimated from the day's active
energy and workouts so far (`estimated`).

**My SETSTRA's charge** (4.71): the same idea in the app, by a simpler rule, so
the two never agreed (Brad, 2026-12-22). When the app has sent today's charge
(PUT /siris/hub/v1/health/charge/app), energy *is* that charge: where it
started, when you woke and what each workout took are the app's own, and the
hours since are taken off here by the app's rule (`from_app`), so it stays the
app's number while the app is closed. Before the app's first send of the day,
the same rule runs on what's known here (`estimated`). The rule above is for
when there's no My SETSTRA. `tests/data/charge_cases.json` is the same file as
in My SETSTRA's tests: change the rule in both or neither.
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock
from app.core.user_context import get_current_user_id
from app.health import auto_export, scores

if TYPE_CHECKING:
    from app.core.siris import SirisAI

AWAKE_DRAIN = 1.6
KCAL_DRAIN = 0.055
REST_GAIN = 1.2
MINDFUL_GAIN = 0.15


def _key() -> str:
    return f"health_intraday:{get_current_user_id()}"


def keep_intraday(siris: "SirisAI", intraday: dict[str, dict[str, dict[str, float]]], keep_days: int = 3) -> None:
    """Merge an export's hourly buckets in: an hour sent again replaces itself."""
    if not intraday:
        return
    kept = dict(siris.state.get(_key()) or {})
    for day, hours in intraday.items():
        merged = dict(kept.get(day) or {})
        for hour, values in hours.items():
            merged[hour] = {**(merged.get(hour) or {}), **values}
        kept[day] = merged
    for day in sorted(kept)[:-keep_days]:
        kept.pop(day)
    siris.state.set(_key(), kept)


def intraday(siris: "SirisAI", day: str) -> dict[str, dict[str, float]]:
    return dict((siris.state.get(_key()) or {}).get(day) or {})


def start_charge(readiness: dict[str, Any] | None) -> float:
    return scores.clamp(25 + 0.75 * readiness["score"]) if readiness else 70.0


def compute(readiness: dict[str, Any] | None, hours: dict[str, dict[str, float]], wake: datetime, now: datetime,
            resting_hr: float | None, workouts: list[dict[str, Any]] | None = None, day_kcal: float | None = None) -> dict[str, Any]:
    start = start_charge(readiness)
    level = start
    spent = {"awake": 0.0, "activity": 0.0, "stress": 0.0}
    regained = 0.0
    timeline = [{"time": wake.strftime("%H:%M"), "value": round(level)}]
    estimated = not any(h.get("kcal") is not None or h.get("hr") is not None for h in hours.values())
    by_hour_kcal: dict[int, float] = {}
    if estimated:
        # No hours: put each workout's energy at its start, and the rest of
        # the day's active energy evenly over the hours awake so far.
        for w in workouts or []:
            t = auto_export.when(w.get("start"))
            if t and wake <= t <= now:
                by_hour_kcal[t.hour] = by_hour_kcal.get(t.hour, 0) + float(w.get("kcal") or (w.get("minutes") or 0) * 8)
        awake_h = max((now - wake).total_seconds() / 3600, 1)
        rest = max(float(day_kcal or 0) - sum(by_hour_kcal.values()), 0)
        for h in range(wake.hour, now.hour + 1):
            by_hour_kcal[h] = by_hour_kcal.get(h, 0) + rest / awake_h
    t = wake
    while t < now:
        step_end = min(t.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1), now)
        share = (step_end - t).total_seconds() / 3600
        bucket = hours.get(f"{t.hour:02d}") or {}
        kcal = (bucket.get("kcal") if not estimated else by_hour_kcal.get(t.hour, 0)) or 0
        hr = bucket.get("hr")
        awake = AWAKE_DRAIN * share
        activity = kcal * KCAL_DRAIN * share
        stress = 0.0
        gain = 0.0
        if hr and resting_hr:
            if kcal < 60 and hr > resting_hr + 15:
                stress = min(4.0, (hr - resting_hr - 15) * 0.2) * share
            elif kcal < 15 and hr <= resting_hr + 6:
                gain += REST_GAIN * share
        gain += (bucket.get("mindful") or 0) * MINDFUL_GAIN * share
        spent["awake"] += awake
        spent["activity"] += activity
        spent["stress"] += stress
        regained += gain
        level = scores.clamp(level - awake - activity - stress + gain)
        t = step_end
        timeline.append({"time": t.strftime("%H:%M"), "value": round(level)})
    now_v = round(level)
    if now_v >= 60:
        summary = "Plenty in the tank."
    elif now_v >= 30:
        summary = "Pace yourself: keep the rest of the day steady."
    else:
        summary = "Running low: an easy evening and an early night will refill it."
    biggest = max(spent, key=lambda k: spent[k])
    if spent[biggest] >= 10 and biggest != "awake":
        summary += {"activity": " Training took the most today.", "stress": " Stress took more than training today."}[biggest]
    return {"now": now_v, "start": round(start), "wake": wake.strftime("%H:%M"), "timeline": timeline[-24:],
            "spent": {k: round(v) for k, v in spent.items()}, "regained": round(regained), "summary": summary, "estimated": estimated}


# -- My SETSTRA's charge (4.71) ----------------------------------------------------------------------------------------

APP_AWAKE = 2.5  # SetstraPlan's PlanEngine.awakeDrain, at most APP_AWAKE_MOST a day
APP_AWAKE_MOST = 45
APP_LEAST = 5
APP_GONE = 7  # days without the app sending: back to the rule above
# An outside workout with no heart rate, by its name (SetstraPlan's PlanEngine.intensity)
APP_KINDS = ((("hiit", "interval", "cross", "mixed"), 0.7), (("run",), 0.6), (("row", "swim", "stair", "step"), 0.55),
             (("strength", "gym", "core"), 0.5), (("cycl", "ride", "bik", "elliptical"), 0.45), (("hik",), 0.35), (("walk",), 0.15))


def _app_key() -> str:
    return f"health_charge_app:{get_current_user_id()}"


def _half_up(value: float) -> int:
    """Swift's .rounded(), as the app does: 12.5 is 13 (Python's round() says 12)."""
    return math.floor(value + 0.5)


def keep_app_charge(siris: "SirisAI", charge: dict[str, Any]) -> dict[str, Any]:
    """Today's charge as My SETSTRA has it. One for an earlier day than the one kept is left out."""
    kept = siris.state.get(_app_key()) or {}
    if str(kept.get("day") or "") > charge["day"]:
        return {"kept": False, "day": kept["day"]}
    siris.state.set(_app_key(), {**charge, "at": datetime.now(UTC).isoformat(timespec="seconds")})
    return {"kept": True, "day": charge["day"]}


def _advice(now: int) -> tuple[str, str]:
    """SETSTRA's band and line (`DayCharge`)."""
    if now >= 70:
        return "Charged", "Plenty left for a hard session."
    if now >= 45:
        return "Steady", "Enough for your planned workout."
    if now >= 25:
        return "Low", "Running low: a lighter session or fewer sets would suit."
    return "Drained", "Mostly spent: rest, or keep it easy."


def from_app(start: int, woke: datetime, drains: list[dict[str, Any]], now: datetime, estimated: bool = False) -> dict[str, Any]:
    """The charge at `now` by My SETSTRA's rule, in energy's shape. `woke` and each drain's `at` are local, like `now`."""
    def parts(t: datetime) -> tuple[int, int]:
        hours = max(0.0, (t - woke).total_seconds() / 3600)
        return min(APP_AWAKE_MOST, _half_up(hours * APP_AWAKE)), sum(int(d["points"]) for d in drains if d["at"] <= t)

    def level(t: datetime) -> int:
        awake, trained = parts(t)
        return max(APP_LEAST, min(100, start - awake - trained))

    times = [woke] if woke < now else []
    t = woke.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    while t < now:
        times.append(t)
        t += timedelta(hours=1)
    times.append(now)
    awake, trained = parts(now)
    value = level(now)
    band, advice = _advice(value)
    return {"now": value, "start": start, "wake": woke.strftime("%H:%M"),
            "timeline": [{"time": x.strftime("%H:%M"), "value": level(x)} for x in times][-24:],
            "spent": {"awake": awake, "activity": trained, "stress": 0}, "regained": 0, "summary": advice, "estimated": estimated,
            "band": band, "source": "My SETSTRA",
            "workouts": [{"label": d["label"], "time": d["at"].strftime("%H:%M"), "points": int(d["points"])} for d in drains if d["at"] <= now]}


def _app_drains(siris: "SirisAI", workouts: list[dict[str, Any]], resting: float | None, on: date) -> list[dict[str, Any]]:
    """What today's workouts take by the app's rule, from what's known here, until the app sends its own."""
    from app.health import strain

    maximum = strain.max_hr(siris, siris.health.workouts((on - timedelta(days=180)).isoformat()))
    rest = resting or 60.0
    out = []
    for w in strain.without_doubles(workouts):
        at = auto_export.when(w.get("start"))
        if at is None:
            continue
        points = _points(w, rest, maximum)
        if points > 0:
            out.append({"label": str(w.get("name") or "Workout"), "at": at, "points": points})
    return sorted(out, key=lambda d: d["at"])


def _kind(w: dict[str, Any]) -> float:
    name = str(w.get("name") or "").lower()
    return 0.5 if w.get("source") == "sirisgym" else next((v for words, v in APP_KINDS if any(x in name for x in words)), 0.4)


def _points(w: dict[str, Any], rest: float, maximum: float) -> int:
    """What a workout takes from the charge: its minutes by how hard it was, from its heart rate where there is one."""
    hard = _kind(w)
    if w.get("avg_hr") and maximum > rest:
        hard = min(1.0, max(0.1, 0.2 + 0.8 * (float(w["avg_hr"]) - rest) / (maximum - rest)))
    return min(50, _half_up(float(w.get("minutes") or 0) * hard * 0.8))


def training_load(workouts: list[dict[str, Any]], resting: float | None, maximum: float) -> float:
    """How hard a day's training was, for readiness: what its workouts take from the charge, added up. Lifting counts at
    least as much as it would with no heart rate, as sets to failure tire you more than your pulse shows. The same workout
    from two apps (one covers half the other or more) counts once, the harder one. My SETSTRA's `TrainingLoad.day`."""
    from app.health import strain

    each = []
    for w in strain.without_doubles(workouts):
        at, minutes = auto_export.when(w.get("start")), float(w.get("minutes") or 0)
        if at is None or minutes <= 0:
            continue
        points = _points(w, resting or 60.0, maximum)
        if _kind(w) == 0.5:
            points = max(points, min(50, _half_up(minutes * 0.5 * 0.8)))
        each.append((points, at, at + timedelta(minutes=minutes)))
    kept: list[tuple[int, datetime, datetime]] = []
    for p, a, b in sorted(each, key=lambda x: (-x[0], x[1])):
        if not any((min(b, d) - max(a, c)) * 2 >= min(b - a, d - c) for _, c, d in kept):
            kept.append((p, a, b))
    return float(sum(p for p, _, _ in kept))


def _app_today(siris: "SirisAI", readiness: dict[str, Any] | None, wake: datetime, resting: float | None,
               workouts: list[dict[str, Any]], on: date, now: datetime) -> dict[str, Any] | None:
    """Energy as My SETSTRA's charge, or None when the app isn't in use."""
    kept = siris.state.get(_app_key()) or {}
    try:
        day = date.fromisoformat(str(kept.get("day")))
    except ValueError:
        return None
    if day == on:
        zone = clock.now_local(siris.settings.timezone).tzinfo

        def local(text: str) -> datetime:
            return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(zone).replace(tzinfo=None)

        drains = [{**d, "at": local(d["at"])} for d in kept.get("workouts") or []]
        # NEXT_VERSION: it started at this morning's readiness, which a drink or a rating logged since may have moved.
        start = int(readiness["score"]) if readiness and readiness.get("source") == "My SETSTRA" else int(kept["start"])
        return from_app(start, local(kept["woke"]), drains, now)
    if not timedelta(0) < on - day <= timedelta(days=APP_GONE) or now <= wake:
        return None
    return from_app(int(readiness["score"]) if readiness else 70, wake, _app_drains(siris, workouts, resting, on), now, estimated=True)


def today(siris: "SirisAI", readiness: dict[str, Any] | None, data: scores.Days, on: date, now: datetime) -> dict[str, Any] | None:
    """Energy for `on` as of `now` (local, naive). None before waking or with no data at all."""
    if not data.get(on.isoformat()) and not readiness and (siris.state.get(_app_key()) or {}).get("day") != on.isoformat():
        return None
    sleep = (siris.health.sleep_times(on.isoformat()) or {}).get(on.isoformat()) or {}
    wake = auto_export.when(sleep.get("end"))
    if wake is None or wake.date() != on:
        wake = datetime.combine(on, datetime.min.time()).replace(hour=7)
    rhr = (data.get(on.isoformat()) or {}).get("resting_heart_rate")
    if rhr is None:
        base = scores.baseline(data, "resting_heart_rate", on)
        rhr = base[0] if base else None
    workouts = [w for w in siris.health.workouts(on.isoformat()) if w["date"] == on.isoformat()]
    app = _app_today(siris, readiness, wake, rhr, workouts, on, now)
    if app is not None:
        return app
    if now <= wake:
        return None
    return compute(readiness, intraday(siris, on.isoformat()), wake, now, rhr, workouts,
                   (data.get(on.isoformat()) or {}).get("active_energy_kcal"))
