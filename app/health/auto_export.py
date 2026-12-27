"""The one reader for health data from Apple Health (SirisAI 3.51).

Formats:
- **Health Auto Export's JSON** (the iPhone app's "REST API" automation):
  {"data": {"metrics": [...], "workouts": [...]}}. Each metric has a `name`,
  `units` and `data` (readings with a `date` like "2026-10-28 00:00:00
  +1100" and a `qty`). With "Aggregate data: Day" there's one reading a
  day; without it there are many, combined per day the way each adds up:
  counts and energy summed, rates and heart figures averaged, body
  measurements the last of the day. Sleep (`sleep_analysis`) gives hours,
  the stages and when it started and ended; sleep belongs to the morning
  you woke up. Workouts give time, distance, energy and heart rate, and
  runs add up to `running_km`.
- **SirisAI's own shape**, {"metrics": {day: {metric: value}}, "sleep":
  {day: {start, end}}, "workouts": {day: [...]}}, which is what SirisOS
  kept before 5.8; it sends its history across in this form once.

The day is the reading's own local date, as the phone wrote it. Units are
converted to kg, km, kcal, °C and percent.

**Overnight HRV** (3.62): when readings carry their time (aggregated by hour,
or not at all), the HRV taken while asleep (inside the night's sleep, else
before 7am) is also kept as `hrv_overnight`, for the wake-up day. An
`hrv_overnight` metric sent with the export (the SirisOS iPhone app, 4.44)
takes its place for the days it covers. The whole
day's HRV falls with every workout and stressful hour, so readiness uses the
overnight figure. **Hourly** buckets of heart rate, active energy, steps,
HRV and mindful minutes come back as `intraday` for the energy score
(app/health/battery.py). A day-aggregated export (every reading at
midnight) has neither. SirisOS used to keep its own
copies of this reader; since 5.8 it passes the raw export here instead.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from math import log10
from statistics import mean
from typing import Any

# Health Auto Export name -> (metric, how a day adds up)
METRICS: dict[str, tuple[str, str]] = {
    "step_count": ("steps", "sum"),
    "active_energy": ("active_energy_kcal", "sum"),
    "basal_energy_burned": ("basal_energy_kcal", "sum"),
    "apple_exercise_time": ("exercise_minutes", "sum"),
    "apple_stand_hour": ("stand_hours", "sum"),
    "walking_running_distance": ("walk_run_km", "sum"),
    "flights_climbed": ("flights", "sum"),
    "mindful_minutes": ("mindful_minutes", "sum"),
    "time_in_daylight": ("daylight_minutes", "sum"),
    "dietary_water": ("water_ml", "sum"),
    "dietary_caffeine": ("caffeine_mg", "sum"),
    "dietary_energy": ("dietary_kcal", "sum"),
    "protein": ("protein_g", "sum"),
    # 4.49: more of Apple Health for what's costing sleep.
    "number_of_alcoholic_beverages": ("alcohol_drinks", "sum"),
    "alcoholic_beverages": ("alcohol_drinks", "sum"),
    "sleeping_breathing_disturbances": ("breathing_disturbances", "mean"),
    "apple_sleeping_breathing_disturbances": ("breathing_disturbances", "mean"),
    "breathing_disturbances": ("breathing_disturbances", "mean"),
    "resting_heart_rate": ("resting_heart_rate", "mean"),
    "heart_rate_variability": ("heart_rate_variability", "mean"),
    "heart_rate_variability_sdnn": ("heart_rate_variability", "mean"),
    "hrv_overnight": ("hrv_overnight", "mean"),  # 4.44: worked out on the iPhone from the readings taken asleep
    "walking_heart_rate_average": ("walking_heart_rate", "mean"),
    "respiratory_rate": ("respiratory_rate", "mean"),
    "blood_oxygen_saturation": ("blood_oxygen", "mean"),
    "oxygen_saturation": ("blood_oxygen", "mean"),
    "apple_sleeping_wrist_temperature": ("wrist_temperature", "mean"),
    "vo2_max": ("vo2_max", "last"),
    "weight_body_mass": ("weight_kg", "last"),
    "body_mass": ("weight_kg", "last"),
    "body_fat_percentage": ("body_fat_pct", "last"),
    "body_mass_index": ("bmi", "last"),
    "lean_body_mass": ("lean_mass_kg", "last"),
}
SLEEP_FIELDS = {"totalSleep": "sleep_hours", "asleep": "sleep_hours", "deep": "sleep_deep_h", "rem": "sleep_rem_h",
                "core": "sleep_core_h", "awake": "sleep_awake_h", "inBed": "in_bed_h"}
# How each metric adds up within a day (for the ones not listed above).
COMBINE: dict[str, str] = {metric: how for metric, how in METRICS.values()}
COMBINE.update({m: "sum" for m in SLEEP_FIELDS.values()})
COMBINE.update({"mood_valence": "mean", "mood_entries": "sum"})  # State of Mind (6.18)
# 4.49: caffeine after 2pm and food after 8pm, from when each was logged (not when the export groups by day).
LATE = {"dietary_caffeine": ("caffeine_late_mg", 14), "dietary_energy": ("dietary_kcal_late", 20)}
COMBINE.update({"alcohol_after_midnight": "sum", "caffeine_late_mg": "sum", "dietary_kcal_late": "sum", "nap_hours": "sum"})
COMBINE.update({"heart_rate_min": "min", "heart_rate_max": "max", "heart_rate_avg": "mean", "running_km": "sum", "hrv_overnight": "mean"})


# NEXT_VERSION: how loud the evening was, near bedtime: the loudest hour from 9pm to midnight, from the Watch's sound levels.
NOISE = {"environmental_audio_exposure", "environmental_sound_levels"}
NOISE_FROM = 21
COMBINE["noise_evening_db"] = "max"
# One figure for a whole night, whichever hours it's sent under: the part before midnight is the next morning's (NEXT_VERSION;
# it used to be mixed into the night before's).
BY_NIGHT = {"wrist_temperature", "breathing_disturbances"}
NIGHT_FROM = 18


# 4.79.0: toothbrushing (an electric toothbrush writes each brush to Apple Health). Only the evening's is kept, as
# 1 on the day the evening began: from 5pm, and until 4am for a late night, which is still the night before.
BRUSHING = {"toothbrushing", "toothbrushing_event", "tooth_brushing"}
BRUSH_FROM, BRUSH_UNTIL = 17, 4
COMBINE["brushed_night"] = "max"

# How broken the night was, on the day you woke up: from the stages the iPhone sends, so not known for a summarised night.
NIGHT_FIELDS = ("sleep_wakeups", "sleep_awake_longest_h", "sleep_latency_min")
COMBINE.update({m: "max" for m in NIGHT_FIELDS})
WAKE_MIN = timedelta(minutes=5)      # awake for less than this isn't a wake-up: a Watch notes many you won't remember
SPLIT_GAP = timedelta(hours=4)       # up for longer than NIGHT_GAP but back to sleep within this: still the same night
LATENCY_MAX = timedelta(hours=3)


def brushed_night(date: Any, by_day: bool) -> str | None:
    """The day whose night this brush was, or None for one in the day. An export grouped by day has no time to go on, so
    a brush counts for its own day."""
    day, t = _day(date), when(date)
    if day is None or by_day:
        return day
    if t is None:
        return None
    if t.hour < BRUSH_UNTIL:
        return (t.date() - timedelta(days=1)).isoformat()
    return day if t.hour >= BRUSH_FROM else None


def looks_like(body: Any) -> bool:
    data = body.get("data") if isinstance(body, dict) else None
    return isinstance(data, dict) and (isinstance(data.get("metrics"), list) or isinstance(data.get("workouts"), list)
                                       or isinstance(_moods(data), list))


# Apple Health's State of Mind (6.18): each entry's valence, -1 (very unpleasant) to 1 (very pleasant). Health Auto Export
# sends it as its own data type ("stateOfMind"); an entry with only a classification gets that band's middle.
VALENCE = {"veryunpleasant": -0.857, "unpleasant": -0.571, "slightlyunpleasant": -0.286, "neutral": 0.0,
           "slightlypleasant": 0.286, "pleasant": 0.571, "verypleasant": 0.857}


def _moods(data: dict[str, Any]) -> Any:
    for key in ("stateOfMind", "state_of_mind", "statesOfMind", "stateOfMinds"):
        if key in data:
            return data[key]
    return None


def moods(data: dict[str, Any]) -> list[tuple[str, float]]:
    """(day, valence) for each State of Mind entry."""
    out = []
    for e in _moods(data) or []:
        if not isinstance(e, dict) or not (day := _day(e.get("start") or e.get("date") or e.get("end"))):
            continue
        v = _num(e.get("valence"))
        if v is None:
            v = VALENCE.get(str(e.get("valenceClassification") or e.get("valence_classification") or "").replace("_", "").replace(" ", "").lower())
        if v is not None:
            out.append((day, max(-1.0, min(1.0, v))))
    return out


def looks_native(body: Any) -> bool:
    return isinstance(body, dict) and isinstance(body.get("metrics"), dict) and all(
        isinstance(v, dict) for v in body["metrics"].values()
    ) and any(len(k) == 10 and k[4] == "-" for k in body["metrics"])


def _day(value: Any) -> str | None:
    text = str(value or "").strip()
    return text[:10] if len(text) >= 10 and text[4] == "-" and text[7] == "-" else None


def when(value: Any) -> datetime | None:
    """The reading's local wall-clock time ("2026-10-28 03:00:00 +1100")."""
    text = str(value or "").strip().replace("T", " ")
    try:
        return datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        try:
            return datetime.strptime(text[:16], "%Y-%m-%d %H:%M")
        except ValueError:
            return None


def _zone_of(raw: str) -> tzinfo | None:
    """The offset a stamp was recorded with: "+1100", "+11:00" or "Z"."""
    found = re.search(r"([+-])(\d{2}):?(\d{2})$|Z$", raw.strip())
    if not found or len(raw) < 19:
        return None
    if found.group(1) is None:
        return UTC
    away = timedelta(hours=int(found.group(2)), minutes=int(found.group(3)))
    return timezone(-away if found.group(1) == "-" else away)


def night_of(t: datetime, windows: dict[str, tuple[datetime, datetime]]) -> str | None:
    """The wake-up day whose sleep this moment falls in, else (no sleep
    recorded around it) its own day if it's before 7am."""
    for day, (start, end) in windows.items():
        if start <= t <= end:
            return day
    near = any(abs((t - end).total_seconds()) < 18 * 3600 for _, end in windows.values())
    return t.date().isoformat() if not near and t.hour < 7 else None


INTRADAY = {"heart_rate": "hr", "active_energy": "kcal", "step_count": "steps", "heart_rate_variability": "hrv",
            "heart_rate_variability_sdnn": "hrv", "mindful_minutes": "mindful"}


def _num(value: Any) -> float | None:
    if isinstance(value, dict):
        value = value.get("qty")
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def convert(metric: str, units: str, qty: float) -> float:
    u = units.lower()
    if metric.endswith("_kcal") and u in ("kj", "kilojoule", "kilojoules"):
        return qty / 4.184
    if metric in ("weight_kg", "lean_mass_kg") and u in ("lb", "lbs"):
        return qty * 0.45359237
    if metric == "walk_run_km" and u in ("mi", "miles"):
        return qty * 1.609344
    if metric == "water_ml" and u in ("l", "litre", "liter"):
        return qty * 1000
    if metric == "water_ml" and u in ("fl_oz_us", "fl oz", "floz"):
        return qty * 29.5735
    if metric in ("blood_oxygen", "body_fat_pct") and qty <= 1.0:
        return qty * 100
    if metric == "wrist_temperature" and u in ("degf", "°f", "f"):
        return (qty - 32) * 5 / 9
    return qty


def metric_is_alcohol(name: str) -> bool:
    return name in METRICS and METRICS[name][0] == "alcohol_drinks"


def combine(metric: str, values: list[float]) -> float:
    how = COMBINE.get(metric, "mean")
    v = sum(values) if how == "sum" else min(values) if how == "min" else max(values) if how == "max" else values[-1] if how == "last" else mean(values)
    return round(v, 2)


def workout_entry(name: Any, start: Any, duration_s: float | None, km: float | None, kcal: float | None,
                  avg_hr: float | None = None, max_hr: float | None = None) -> dict[str, Any]:
    minutes = round(duration_s / 60) if duration_s and duration_s > 300 else round(duration_s) if duration_s else None
    return {"name": str(name or "Workout")[:60], "start": str(start or "")[:25], "minutes": minutes,
            "km": round(km, 2) if km else None, "kcal": round(kcal) if kcal else None, "avg_hr": avg_hr, "max_hr": max_hr}


def parse(body: dict[str, Any]) -> dict[str, Any]:
    """{"metrics": {day: {metric: value}}, "sleep": {day: {start, end}},
    "workouts": {day: [...]}, "ignored": [names not used]}"""
    if looks_native(body):
        return {
            "metrics": {d: {k: float(v) for k, v in m.items() if isinstance(v, (int, float))} for d, m in body["metrics"].items() if _day(d)},
            "sleep": {d: t for d, t in (body.get("sleep") or {}).items() if _day(d) and isinstance(t, dict)},
            "workouts": {d: list(ws) for d, ws in (body.get("workouts") or {}).items() if _day(d) and isinstance(ws, list)},
            "ignored": [],
            "intraday": {},
            "meta": None,
        }
    data = body.get("data") or {}
    readings: dict[tuple[str, str], list[float]] = defaultdict(list)
    sleep_times: dict[str, dict[str, str]] = {}
    ignored: set[str] = set()
    windows: dict[str, tuple[datetime, datetime]] = {}
    wakes: dict[str, dict[str, Any]] = {}
    for m in data.get("metrics") or []:
        if isinstance(m, dict) and str(m.get("name") or "").strip().lower() == "sleep_analysis":
            for day, night in nights(m.get("data") or [], str(m.get("units") or "")).items():
                for metric, v in night["hours"].items():
                    readings[(day, metric)].append(v)
                if night.get("start") is not None:
                    windows[day] = (night["start"] - timedelta(minutes=15), night["end"])
                    sleep_times[day] = {"start": night["raw_start"], "end": night["raw_end"]}
                if night.get("wakes"):
                    wakes[day] = night["wakes"]
    hourly: dict[str, dict[str, dict[str, list[float]]]] = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    # 4.17: every summed metric hour by hour, so a sync split into several requests adds up instead of replacing the day.
    sums: dict[str, dict[str, dict[str, float]]] = defaultdict(lambda: defaultdict(lambda: defaultdict(float)))
    hr_samples: list[list[Any]] = []
    loud: dict[tuple[str, int], list[float]] = defaultdict(list)
    # 5.01: grouped by minute (or not at all), each minute is kept on its own ("HH:MM"), so a sync split mid-hour adds up
    # instead of the second part replacing the first. Grouped by hour, it's the hour ("HH"), as before.
    grouped = describe(data).get("aggregation")
    by_hour = grouped == "hour"
    for m in data.get("metrics") or []:
        if not isinstance(m, dict):
            continue
        name = str(m.get("name") or "").strip().lower()
        units = str(m.get("units") or "")
        if name in BRUSHING:
            for r in m.get("data") or []:
                # Grouping is judged on the whole export: a lone brush just after midnight looks grouped by day.
                if isinstance(r, dict) and (_num(r.get("qty")) or 0) > 0 and (night := brushed_night(r.get("date"), grouped == "day")):
                    readings[(night, "brushed_night")].append(1.0)
            continue
        if name in NOISE:
            for r in m.get("data") or []:
                if isinstance(r, dict) and grouped != "day" and (t := when(r.get("date"))) and t.hour >= NOISE_FROM:
                    v = _num(r.get("qty") if r.get("qty") is not None else r.get("Avg"))
                    if v is not None and 0 < v < 200:
                        loud[(t.date().isoformat(), t.hour)].append(v)
            continue
        if name not in METRICS and name not in ("sleep_analysis", "heart_rate"):
            ignored.add(name)
            continue
        by_day = _midnight_only(m)
        for r in m.get("data") or []:
            if not isinstance(r, dict) or not (day := _day(r.get("date"))):
                continue
            if name == "sleep_analysis":
                continue  # read whole nights above (nights())
            elif name == "heart_rate":
                for field, metric in (("Avg", "heart_rate_avg"), ("Min", "heart_rate_min"), ("Max", "heart_rate_max")):
                    v = _num(r.get(field) if r.get(field) is not None else r.get("qty"))  # qty: each reading, not aggregated
                    if v is not None:
                        readings[(day, metric)].append(v)
            else:
                metric = METRICS[name][0]
                v = _num(r.get("qty"))
                if v is not None:
                    t = when(r.get("date"))
                    tonight = metric in BY_NIGHT and not by_day and t is not None and t.hour >= NIGHT_FROM
                    readings[((t + timedelta(days=1)).date().isoformat() if t is not None and tonight else day, metric)].append(convert(metric, units, v))
            t = when(r.get("date"))
            if t is None or by_day:
                continue  # aggregated by day: no time of day to go on
            if name in METRICS and METRICS[name][1] == "sum" and (v := _num(r.get("qty"))) is not None:
                metric = METRICS[name][0]
                sums[day][metric][f"{t.hour:02d}" if by_hour else f"{t.hour:02d}:{t.minute:02d}"] += convert(metric, units, v)
            if name in LATE and (v := _num(r.get("qty"))) is not None:
                late_metric, from_hour = LATE[name]
                readings[(day, late_metric)].append(convert(METRICS[name][0], units, v) if t.hour >= from_hour else 0.0)
            if metric_is_alcohol(name) and (v := _num(r.get("qty"))) is not None:
                # Drinks before 5am are the evening before's (app/health/logged.py).
                readings[(day, "alcohol_after_midnight")].append(v if t.hour < 5 else 0.0)
            if name == "heart_rate" and (pt := _points([r])):
                hr_samples.append(pt[0])  # 4.39: each reading, for lining sets up with heart rate
            if name in INTRADAY:
                v = _num(r.get("Avg") if name == "heart_rate" and r.get("Avg") is not None else r.get("qty"))
                if v is not None:
                    v = convert("active_energy_kcal", units, v) if name == "active_energy" else v
                    hourly[day][f"{t.hour:02d}"][INTRADAY[name]].append(v)
            if name in ("heart_rate_variability", "heart_rate_variability_sdnn") and (v := _num(r.get("qty"))) is not None:
                if (night := night_of(t, windows)):
                    readings[(night, "hrv_overnight")].append(v)
    for (day, _), levels in loud.items():   # decibels average by their energy: a loud ten minutes counts for more than a quiet hour
        readings[(day, "noise_evening_db")].append(10 * log10(mean(10 ** (v / 10) for v in levels)))
    # 4.44: the SirisOS iPhone app sends each night's HRV itself, from the readings taken asleep, which is exact where
    # the hourly averages above can only guess at the edges of the night. Where it sent one, it stands alone.
    for m in data.get("metrics") or []:
        if isinstance(m, dict) and str(m.get("name") or "").strip().lower() == "hrv_overnight":
            sent: dict[str, list[float]] = defaultdict(list)
            for r in m.get("data") or []:
                if isinstance(r, dict) and (day := _day(r.get("date"))) and (v := _num(r.get("qty"))) is not None:
                    sent[day].append(v)
            for day, values in sent.items():
                readings[(day, "hrv_overnight")] = values
    workouts: dict[str, list[dict[str, Any]]] = defaultdict(list)
    series: list[dict[str, Any]] = []
    for w in data.get("workouts") or []:
        if not isinstance(w, dict) or not (day := _day(w.get("start"))):
            continue
        dist = w.get("distance")
        km = _num(dist)
        if km is not None and isinstance(dist, dict) and str(dist.get("units") or "").lower() in ("mi", "miles"):
            km *= 1.609344
        energy = w.get("activeEnergyBurned") or w.get("activeEnergy")
        kcal = _num(energy)
        if kcal is not None and isinstance(energy, dict) and str(energy.get("units") or "").lower() == "kj":
            kcal /= 4.184
        entry = workout_entry(w.get("name"), w.get("start"), _num(w.get("duration")), km, kcal,
                              _num(w.get("avgHeartRate") or w.get("heartRateAvg")), _num(w.get("maxHeartRate")))
        workouts[day].append(entry)
        if (s := workout_series(w)) is not None:
            series.append(s)
        if "run" in entry["name"].lower() and km:
            readings[(day, "running_km")].append(km)
    for day, v in moods(data):
        readings[(day, "mood_valence")].append(v)
        readings[(day, "mood_entries")].append(1)
    metrics: dict[str, dict[str, float]] = defaultdict(dict)
    for (day, metric), values in readings.items():
        metrics[day][metric] = combine(metric, values)
    intraday = {day: {hour: {k: round(sum(v) if k in ("kcal", "steps", "mindful") else mean(v), 1) for k, v in vals.items()}
                      for hour, vals in hours.items()} for day, hours in hourly.items()}
    return {"metrics": dict(metrics), "sleep": sleep_times, "workouts": dict(workouts), "ignored": sorted(ignored), "intraday": intraday,
            "hour_sums": {d: {m: dict(h) for m, h in ms.items()} for d, ms in sums.items()}, "workout_series": series, "hr_samples": hr_samples, "wakes": wakes,
            "meta": describe(data)}


def _points(items: Any) -> list[list[Any]]:
    out = []
    for p in items if isinstance(items, list) else []:
        if not isinstance(p, dict):
            continue
        t = str(p.get("date") or p.get("start") or "")[:25]
        avg = _num(p.get("Avg") if p.get("Avg") is not None else p.get("avg") if p.get("avg") is not None else p.get("qty"))
        top = _num(p.get("Max") if p.get("Max") is not None else p.get("max"))
        if t and avg is not None:
            out.append([t, round(avg, 1), round(top if top is not None else avg, 1)])
    return out


def workout_series(w: dict[str, Any]) -> dict[str, Any] | None:
    """A workout's heart rate over time (4.28), from Health Auto Export's
    workout heart-rate data (one point a minute, or each sample, with Avg/Max
    or qty), and its active energy over time when sent. None when the export
    has neither (the Workouts automation needs heart-rate data turned on)."""
    hr: list[list[Any]] = []
    for key in ("heartRateData", "heartRate", "heart_rate", "heartRateSamples"):
        if isinstance(w.get(key), list):
            hr = _points(w[key])
            if hr:
                break
    kcal = []
    energy = w.get("activeEnergy")
    if isinstance(energy, list):
        kcal = [[p[0], p[1]] for p in _points(energy)]
    if not hr:
        return None
    return {"name": str(w.get("name") or "Workout")[:60], "start": str(w.get("start") or "")[:25], "end": str(w.get("end") or "")[:25],
            "hr": thin(sorted(hr)), "kcal": sorted(kcal)}


THIN_S = 5


def thin(points: list[list[Any]], every_s: int = THIN_S) -> list[list[Any]]:
    """Heart rate grouped by second (5.01) is a point a second: a 150-workout history of those is tens of MB, rewritten
    on every sync. Keep one point per `every_s` seconds, with the window's average and its peak, which is still far
    finer than lining sets up with heart rate needs. Sparser series (a point a minute) pass through as they are."""
    out: list[list[Any]] = []
    window: list[list[Any]] = []
    start: datetime | None = None
    for p in points:
        t = when(p[0])
        if t is None:
            continue
        if start is not None and (t - start).total_seconds() < every_s:
            window.append(p)
            continue
        if window:
            out.append([window[0][0], round(mean(x[1] for x in window), 1), max(x[2] for x in window)])
        window, start = [p], t
    if window:
        out.append([window[0][0], round(mean(x[1] for x in window), 1), max(x[2] for x in window)])
    return out


SEGMENT_STAGES = {"core": "core", "deep": "deep", "rem": "rem", "awake": "awake", "inbed": "inBed", "asleep": "asleep", "unspecified": "asleep",
                  "asleepcore": "core", "asleepdeep": "deep", "asleeprem": "rem", "asleepunspecified": "asleep"}
NIGHT_GAP = timedelta(hours=2)


NAP_FROM, NAP_UNTIL = 9, 21  # a nap starts from 9am and before 9pm (4.72)
NAP_MIN_H, NAP_MAX_H = 1 / 6, 4.0


def _is_nap(start: datetime, end: datetime, hours: float) -> bool:
    return NAP_FROM <= start.hour < NAP_UNTIL and start.date() == end.date() and NAP_MIN_H <= hours <= NAP_MAX_H


def nap_hours(sessions: list[tuple[datetime, datetime, float]]) -> dict[str, float]:
    """Hours napped, by day (4.72): sleeps that began in the day, whichever was taken as the night. A day that has its
    night and no nap says 0, so a day without one is known too."""
    out: dict[str, float] = {}
    for start, end, hours in sessions:
        day = end.date().isoformat()
        out[day] = round(out.get(day, 0.0) + (hours if _is_nap(start, end, hours) else 0.0), 2)
    return out


def nights(records: list[Any], units: str = "hr") -> dict[str, dict[str, Any]]:
    """Health Auto Export's sleep, whichever way it's sent (4.04), as one
    night per wake-up day: {day: {hours: {metric: h}, start, end, raw_start,
    raw_end}}.
    - Summarised a night at a time (one record with sleepStart/sleepEnd).
    - Summarised but grouped by hour: several records for one night, some
      dated before midnight. They're joined back into the night, which
      belongs to the morning you woke up (before 4.04 the part before
      midnight went to the previous day and the night looked short).
    - Not summarised: a segment per stage (startDate, endDate, value "Core"/
      "Deep"/"REM"/"Awake"/"In Bed"). Before 4.04 these were dropped, so
      sleep showed nothing.
    Pieces less than two hours apart are one sleep; when a day has more than
    one (a nap), the longest is the night."""
    per_hour = 1 / 60 if units.lower().startswith("min") else 1.0
    pieces: list[tuple[datetime, datetime, str, str, dict[str, float]]] = []
    segments: list[tuple[datetime, datetime, str, str, str]] = []
    untimed: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for r in records:
        if not isinstance(r, dict):
            continue
        stage = str(r.get("value") or "").lower().replace(" ", "").replace("_", "")
        if r.get("startDate") and r.get("endDate") and stage:
            a, b = when(r.get("startDate")), when(r.get("endDate"))
            field = SEGMENT_STAGES.get(stage)
            if a and b and b > a and field:
                segments.append((a, b, str(r["startDate"])[:25], str(r["endDate"])[:25], field))
            continue
        hours: dict[str, float] = {}
        for field in SLEEP_FIELDS:
            v = _num(r.get(field))
            if v is not None and not (field == "asleep" and r.get("totalSleep") is not None):
                hours[field] = v * per_hour
        raw_a = r.get("sleepStart") or r.get("inBedStart")
        raw_b = r.get("sleepEnd") or r.get("inBedEnd")
        a, b = when(raw_a), when(raw_b)
        if a and b and b >= a:
            pieces.append((a, b, str(raw_a)[:25], str(raw_b)[:25], hours))
        elif (day := _day(r.get("date"))):
            for field, v in hours.items():
                untimed[day][field] += v
    sessions: list[dict[str, Any]] = []
    for a, b, ra, rb, hours in sorted(pieces, key=lambda p: p[0]):
        cur = sessions[-1] if sessions else None
        if cur and a <= cur["end"] + NIGHT_GAP:
            if b > cur["end"]:
                cur["end"], cur["raw_end"] = b, rb
            for field, v in hours.items():
                cur["fields"][field] = cur["fields"].get(field, 0.0) + v
        else:
            sessions.append({"start": a, "end": b, "raw_start": ra, "raw_end": rb, "fields": dict(hours)})
            cur = sessions[-1]
    out: dict[str, dict[str, Any]] = {}
    for sess in sessions:
        day = sess["end"].date().isoformat()
        if day in out and (out[day]["end"] - out[day]["start"]) >= (sess["end"] - sess["start"]):
            continue  # a nap: the night stands
        out[day] = sess
    result: dict[str, dict[str, Any]] = {}
    for day, sess in out.items():
        f = dict(sess["fields"])
        result[day] = {"hours": {SLEEP_FIELDS[k]: round(v, 2) for k, v in f.items()}, "start": sess["start"], "end": sess["end"],
                       "raw_start": sess["raw_start"], "raw_end": sess["raw_end"]}
    for day, h in nap_hours([(x["start"], x["end"], x["fields"].get("totalSleep") or x["fields"].get("asleep")
                              or (x["end"] - x["start"]).total_seconds() / 3600) for x in sessions]).items():
        result[day]["hours"]["nap_hours"] = h
    result.update(segment_nights(segments))  # 4.52: a segment per stage, worked out as My SETSTRA does
    for day, f in untimed.items():
        if day not in result:
            result[day] = {"hours": {SLEEP_FIELDS[k]: round(v, 2) for k, v in f.items()}}
    return result


def _union_hours(spans: list[tuple[datetime, datetime]]) -> float:
    """Hours covered, where spans that overlap (the iPhone and the Watch both recording) count once."""
    total, end = 0.0, None
    for a, b in sorted(spans):
        start = a if end is None else max(a, end)
        if b > start:
            total += (b - start).total_seconds()
        end = b if end is None else max(end, b)
    return total / 3600


def _joined(spans: list[tuple[datetime, datetime]], gap: timedelta = timedelta()) -> list[tuple[datetime, datetime]]:
    out: list[tuple[datetime, datetime]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1] + gap:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _same_night(first: dict[str, Any], then: dict[str, Any]) -> bool:
    """Two sleeps with a long time up between them, but one night: neither is a nap in the day."""
    return (then["start"] - first["end"] <= SPLIT_GAP
            and not any(NAP_FROM <= s["start"].hour < NAP_UNTIL for s in (first, then)))


def wake_spells(sess: dict[str, Any], sessions: list[dict[str, Any]],
                segments: list[tuple[datetime, datetime, str, str, str]]) -> list[tuple[datetime, datetime]] | None:
    """The times awake for 5 minutes or more in a night, or None when it's one plain "Asleep" and there's no telling."""
    start, end = sess["start"], sess["end"]
    asleep = _joined([(a, b) for a, b, _ in sess["pieces"]])
    awake = [(max(a, start), min(b, end)) for a, b, _, _, f in segments if f == "awake" and b > start and a < end]
    awake += [(a[1], b[0]) for a, b in zip(asleep, asleep[1:])]
    i = sessions.index(sess)
    if i > 0 and _same_night(sessions[i - 1], sess):
        awake.append((sessions[i - 1]["end"], start))
    if i + 1 < len(sessions) and _same_night(sess, sessions[i + 1]):
        awake.append((end, sessions[i + 1]["start"]))
    if not awake and all(f == "asleep" for _, _, f in sess["pieces"]):
        return None
    return [(a, b) for a, b in _joined(awake) if b - a >= WAKE_MIN]


def broken_sleep(sess: dict[str, Any], sessions: list[dict[str, Any]], segments: list[tuple[datetime, datetime, str, str, str]]) -> dict[str, float]:
    """How broken a night was: times awake for 5 minutes or more, the longest of them (hours), and how long it took to
    fall asleep (minutes, when time in bed was recorded). A time up of 2 to 4 hours, which leaves the night's hours as
    My SETSTRA counts them (the longer part), still counts as awake here. What isn't known is left out."""
    start = sess["start"]
    i = sessions.index(sess)
    split_before = i > 0 and _same_night(sessions[i - 1], sess)
    out: dict[str, float] = {}
    spells = wake_spells(sess, sessions, segments)
    if spells is not None:
        out["sleep_wakeups"] = float(len(spells))
        out["sleep_awake_longest_h"] = round(max((b - a for a, b in spells), default=timedelta()).total_seconds() / 3600, 2)
    before = _joined([(a, b) for a, b, _, _, f in segments if f in ("awake", "inBed") and a < start], WAKE_MIN)
    if not split_before and before and before[-1][1] >= start - WAKE_MIN and start - before[-1][0] <= LATENCY_MAX:
        out["sleep_latency_min"] = round((start - before[-1][0]).total_seconds() / 60)
    return out


def segment_nights(segments: list[tuple[datetime, datetime, str, str, str]]) -> dict[str, dict[str, Any]]:
    """Sleep sent a segment per stage (the SirisOS iPhone app), one night per
    wake-up day, worked out exactly as My SETSTRA does (4.52), so the two
    show the same hours and the same score:
    - the night is made of the pieces asleep (Core, Deep, REM or plain
      Asleep) less than two hours apart; awake and in-bed pieces don't join
      or stretch it. When a day has two (a nap), the longer is the night.
    - its hours asleep count time covered by two sources (the iPhone and the
      Watch) once. Before 4.52 every piece was added up, so a night both
      recorded came out long.
    - awake is the time awake between falling asleep and waking."""
    asleep = sorted((s for s in segments if s[4] in ("core", "deep", "rem", "asleep")), key=lambda s: s[0])
    sessions: list[dict[str, Any]] = []
    for a, b, ra, rb, field in asleep:
        cur = sessions[-1] if sessions else None
        if cur and a <= cur["end"] + NIGHT_GAP:
            if b > cur["end"]:
                cur["end"], cur["raw_end"] = b, rb
            cur["pieces"].append((a, b, field))
        else:
            sessions.append({"start": a, "end": b, "raw_start": ra, "raw_end": rb, "pieces": [(a, b, field)]})
    nights: dict[str, dict[str, Any]] = {}
    for sess in sessions:
        day = sess["end"].date().isoformat()
        if day in nights and (nights[day]["end"] - nights[day]["start"]) >= (sess["end"] - sess["start"]):
            continue  # a nap: the night stands
        nights[day] = sess
    out: dict[str, dict[str, Any]] = {}
    for day, sess in nights.items():
        start, end = sess["start"], sess["end"]
        hours: dict[str, float] = {"asleep": _union_hours([(a, b) for a, b, _ in sess["pieces"]])}
        for stage in ("core", "deep", "rem"):
            if (h := sum((b - a).total_seconds() for a, b, f in sess["pieces"] if f == stage) / 3600):
                hours[stage] = h
        awake = sum(max(0.0, (min(b, end) - max(a, start)).total_seconds()) for a, b, _, _, f in segments if f == "awake") / 3600
        hours["awake"] = awake  # 0 too, so a night sent again doesn't keep an old figure
        in_bed = _union_hours([(max(a, start - NIGHT_GAP), min(b, end + NIGHT_GAP)) for a, b, _, _, f in segments
                               if f == "inBed" and b > start - NIGHT_GAP and a < end + NIGHT_GAP])
        if in_bed:
            hours["inBed"] = in_bed
        out[day] = {"hours": {**{SLEEP_FIELDS[k]: round(v, 2) for k, v in hours.items()}, **broken_sleep(sess, sessions, segments)},
                    "start": start, "end": end,
                    "raw_start": sess["raw_start"], "raw_end": sess["raw_end"]}
        spells = wake_spells(sess, sessions, segments)
        if spells is not None:  # for what woke you up (app/health/woke.py)
            zone = _zone_of(sess["raw_start"])  # the clock on the wall, back on the real time line for Home Assistant
            real = lambda t: t.replace(tzinfo=zone).isoformat()  # noqa: E731, B023
            out[day]["wakes"] = {"start": real(min([start, *(a for a, _ in spells)])), "end": real(max([end, *(b for _, b in spells)])),
                                 "wakes": [{"at": real(a), "minutes": round((b - a).total_seconds() / 60)} for a, b in spells]}
    for day, h in nap_hours([(x["start"], x["end"], _union_hours([(a, b) for a, b, _ in x["pieces"]])) for x in sessions]).items():
        out[day]["hours"]["nap_hours"] = h
    return out


def describe(data: dict[str, Any]) -> dict[str, Any]:
    """What an export looked like (4.03), for the setup check: metrics or
    workouts, grouped by day, hour or not at all, how many days it covered,
    and the first hour it held of its last day (a 'since last sync' export
    starts late in the day)."""
    if not data.get("metrics") and not data.get("workouts") and _moods(data):
        return {"kind": "state_of_mind", "entries": len(_moods(data) or [])}
    times = [t for m in data.get("metrics") or [] if isinstance(m, dict) and str(m.get("name") or "").lower() != "sleep_analysis"
             for r in m.get("data") or [] if isinstance(r, dict) and (t := when(r.get("date")))]
    workout_days = {d for w in data.get("workouts") or [] if isinstance(w, dict) and (d := _day(w.get("start")))}
    if not times:
        return {"kind": "workouts", "days_covered": len(workout_days), "workouts_sent": len(data.get("workouts") or [])}
    if all((t.hour, t.minute, t.second) == (0, 0, 0) for t in times):
        aggregation = "day"
    elif all((t.minute, t.second) == (0, 0) for t in times):
        aggregation = "hour"
    elif all(t.second == 0 for t in times):
        aggregation = "minute"
    else:
        aggregation = "none"
    last = max(t.date() for t in times)
    return {"kind": "metrics", "aggregation": aggregation, "days_covered": len({t.date() for t in times}), "last_day": last.isoformat(),
            "first_hour": min(t.hour for t in times if t.date() == last), "workouts_sent": len(data.get("workouts") or []),
            "workout_days": len(workout_days)}


def _midnight_only(metric: dict[str, Any]) -> bool:
    """Every reading at midnight: the export is aggregated by day."""
    times = [str(r.get("date") or "")[11:19] for r in metric.get("data") or [] if isinstance(r, dict)]
    return bool(times) and all(t in ("00:00:00", "") for t in times)
