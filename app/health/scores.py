"""Health scores, each against your own recent normal rather than a
population average. Moved here from SirisOS 5.7 (SirisAI 3.51) so chat,
voice, the brief and SirisOS all use the same numbers.

**Readiness** (0 to 100): how ready your body is to take on strain today.
It's a morning score, from the night (3.62): overnight HRV, resting heart
rate, sleep and overnight vitals. Once the night is in and it's past
SIRISAI_HEALTH_READINESS_LOCK_HOUR (10am; 2pm at the latest) it's kept as it
was (app/health/overview.py), so a hard session or a stressful afternoon
doesn't rewrite it. How the day is going is the energy score
(app/health/battery.py).
- Heart rate variability while asleep against your last 30 nights (28%):
  higher than your usual is good.
- HRV trend (6%, 4.86.0): the last 7 days' average, with at least 3 of
  them, against the 30 days before. One reading jumps about; the week doesn't.
- Resting heart rate against your usual (19%): lower is good.
- Last night's sleep against the sleep target set in Health (25%; 7.5 h unless
  changed, 4.63: it was what you usually sleep, so a short night after a run
  of short nights still scored 100). 60% of the target scores 0, all of it 100.
- Sleep debt (4.53; hours owed since 4.60; 4.63 any of it): the hours owed
  against the same target over the last 14 nights, at least 7 on file; a long
  night pays some back, and it's never below nothing. It takes points off the
  score, 3 for every 7 hours owed, up to 15 (35 h owed), so having none never
  lifts the score. It can be left out of readiness altogether
  (`DebtRule.in_readiness`, a setting kept in step with My SETSTRA:
  app/health/sleep_debt.py).
- How restful it was (8%, 4.86.0): the average of what's known of time
  awake (as the sleep score has it), wake-ups over your usual (20 off for each)
  and deep sleep against your usual (all of it 100, 40% of it 0).
- Vitals (7%): respiratory rate a breath a minute over your usual, wrist
  temperature 0.5 °C over, or blood oxygen under 94% each count against you.
  Together they're an early sign of getting sick.
- Recent training (7%): how hard the last three days were, yesterday in full,
  the day before by half and the one before that by a quarter, against what
  that usually comes to for you. By effort (`training_load`) since
  4.86.0; exercise minutes when there are no workouts to go on.
What you log yourself (drinks, how rested you feel, a symptom) goes on top:
app/health/logged.py. 4.86.0's weights were 35, 20, 30, 10 and 5 before.
Missing parts are left out and the rest re-weighted; with neither HRV nor
sleep there's no score. 70 and over is **Primed**, 45 to 69 **Steady**, under
45 **Recover**. Until there are 7 days of history it's marked as early.

**Sleep score** (as My SETSTRA scores it since 4.52, see sleep_score):
hours against need (50%), how restful the night was (15%), deep and REM sleep
as a share of it (15%, when the watch records stages), and how close to your
usual bedtime you went to bed (20%). Good, Fair or Poor.

**Load**: your exercise minutes this week (acute) against the last four
weeks (chronic). 0.8 to 1.3 is the sweet spot; over 1.5 is a sharp jump.

**Weight trend**: an exponentially smoothed weight (a tenth of each new
weigh-in), so one salty dinner doesn't look like a kilo gained, and the
change per week over the last four weeks.

**Getting sick**: wrist temperature 0.5 °C or more over your usual, resting
heart rate 4 bpm or more over it, and HRV 15% or more under it. Two of the
three, on each of the last two days, is the early warning.
"""

from __future__ import annotations

import math

from dataclasses import dataclass

from datetime import date, datetime, timedelta
from statistics import mean, pstdev
from typing import Any

Days = dict[str, dict[str, float]]

LABELS: dict[str, tuple[str, str]] = {
    "heart_rate_variability": ("HRV", "ms"),
    "hrv_overnight": ("Overnight HRV", "ms"),
    "resting_heart_rate": ("Resting heart rate", "bpm"),
    "sleep_hours": ("Sleep", "h"),
    "sleep_debt": ("Sleep debt", "h"),
    "hrv_trend": ("HRV this week", "ms"),
    "sleep_quality": ("Restful sleep", ""),
    "vitals": ("Vitals", ""),
    "load": ("Recent training", ""),
    "respiratory_rate": ("Respiratory rate", "/min"),
    "wrist_temperature": ("Wrist temperature", "°C"),
    "blood_oxygen": ("Blood oxygen", "%"),
    "vo2_max": ("VO₂ max", "ml/kg/min"),
    "walking_heart_rate": ("Walking heart rate", "bpm"),
    "weight_kg": ("Weight", "kg"),
    "body_fat_pct": ("Body fat", "%"),
    "steps": ("Steps", ""),
    "active_energy_kcal": ("Active energy", "kcal"),  # 4.42: kcal, as kept (was kJ)
    "exercise_minutes": ("Exercise", "min"),
}
VITALS = ["hrv_overnight", "heart_rate_variability", "resting_heart_rate", "respiratory_rate", "blood_oxygen", "wrist_temperature",
          "walking_heart_rate", "vo2_max", "weight_kg", "body_fat_pct"]


def clamp(v: float, lo: float = 0, hi: float = 100) -> float:
    return max(lo, min(hi, v))


def baseline(days: Days, metric: str, before: date, window: int = 30, minimum: int = 5) -> tuple[float, float] | None:
    start = (before - timedelta(days=window)).isoformat()
    vals = [float(m[metric]) for d, m in days.items() if start <= d < before.isoformat() and m.get(metric) is not None]
    if len(vals) < minimum:
        return None
    return mean(vals), pstdev(vals)


def latest(days: Days, metric: str, on: date, back: int = 1) -> tuple[str, float] | None:
    """Today's value, else the day before's (the morning's HRV may not be in yet)."""
    for i in range(back + 1):
        d = (on - timedelta(days=i)).isoformat()
        v = (days.get(d) or {}).get(metric)
        if v is not None:
            return d, float(v)
    return None


SLEEP_TARGET_H = 7.5  # 4.60: sleep debt is the hours owed against 7.5 hours a night (8 in 4.53), unless changed
DEBT_NIGHTS, DEBT_MIN_NIGHTS = 14, 7
DEBT_SIGNIFICANT_H = 7.0  # about a night's sleep owed (insights' earlier bedtime; readiness counted only from here to 4.62)
DEBT_ZERO_H = 35.0        # hours owed that score nothing
DEBT_MAX_POINTS = 15.0    # 4.63: points sleep debt takes off readiness at most (at DEBT_ZERO_H owed), in proportion below


@dataclass(frozen=True)
class DebtRule:
    """How sleep debt is worked out (4.60): the hours a night it's counted against, and whether it counts in readiness.
    Brad's setting, kept in step with My SETSTRA's (`Readiness.DebtRule`)."""
    target_h: float = SLEEP_TARGET_H
    in_readiness: bool = True

    @property
    def signature(self) -> str:
        """What a kept morning was scored by, so a change scores them all again."""
        return f"{self.target_h:.2f}:{'on' if self.in_readiness else 'off'}"


def sleep_debt(days: Days, on: date, rule: DebtRule = DebtRule()) -> tuple[float, int] | None:
    """Sleep debt (4.60): the hours owed against the target over the last 14 nights, last night included, with at least
    7 of them on file. A long night pays some back; it's never below nothing. Same rule as My SETSTRA's
    `Readiness.sleepDebt`."""
    hours = [float(h) for i in range(DEBT_NIGHTS)
             if (h := (days.get((on - timedelta(days=i)).isoformat()) or {}).get("sleep_hours")) is not None]
    if len(hours) < DEBT_MIN_NIGHTS:
        return None
    return max(0.0, sum(rule.target_h - h for h in hours)), len(hours)


def _hours(v: float) -> str:
    """7.5 → "7.5", 8.0 → "8"."""
    return f"{v:.2f}".rstrip("0").rstrip(".")


def _z(value: float, base: tuple[float, float], floor_share: float) -> float:
    mu, sd = base
    return (value - mu) / max(sd, abs(mu) * floor_share, 1e-6)


def night_hrv(days: Days, on: date) -> tuple[str, tuple[str, float] | None, tuple[float, float] | None]:
    """Last night's HRV against your usual overnight HRV (3.62). Falls back to
    the whole day's average (which exercise and stress pull down) only until
    there are five nights of overnight readings to compare with."""
    night = (days.get(on.isoformat()) or {}).get("hrv_overnight")
    base = baseline(days, "hrv_overnight", on)
    if night is not None and base:
        return "hrv_overnight", (on.isoformat(), float(night)), base
    return "heart_rate_variability", latest(days, "heart_rate_variability", on), baseline(days, "heart_rate_variability", on)


def band(score: float) -> str:
    return "Primed" if score >= 70 else "Steady" if score >= 45 else "Recover"


ADVICE = {
    "Primed": "A good day to push: a hard session or a long run will land well.",
    "Steady": "Train as planned, but keep the hard efforts measured.",
    "Recover": "Go easy: a walk, mobility or rest. Hard training today costs more than it gives.",
}


def summary(contributors: list[dict[str, Any]]) -> str:
    """The part that most explains the score (lowest first): the lowest when it's under 50, else the best."""
    if not contributors:
        return ""
    return contributors[0]["text"] if (contributors[0].get("score") or 0) < 50 else contributors[-1]["text"]


def hrv_trend(days: Days, on: date, key: str) -> tuple[float, float, float] | None:
    """The last 7 days' average HRV, the average of the 30 days before them, and how far apart they are in spreads
    (a week's average moves about half as much as a day's reading)."""
    week = [float(v) for i in range(7) if (v := (days.get((on - timedelta(days=i)).isoformat()) or {}).get(key)) is not None]
    base = baseline(days, key, on - timedelta(days=6))
    if len(week) < 3 or base is None:
        return None
    now = mean(week)
    return now, base[0], (now - base[0]) / max(base[1] / 2, abs(base[0]) * 0.04, 1e-6)


def restful(days: Days, on: date) -> tuple[float, str] | None:
    """How restful last night was, 0 to 100, from what's known of it, and why."""
    m = days.get(on.isoformat()) or {}
    asleep = float(m.get("sleep_hours") or 0)
    if asleep <= 0:
        return None
    marks: list[float] = []
    words: list[str] = []
    if (awake := m.get("sleep_awake_h")) is not None:
        marks.append(clamp((asleep / (asleep + float(awake)) - 0.7) / 0.2 * 100))
        words.append(f"awake for {float(awake) * 60:.0f} min")
    if (woke := m.get("sleep_wakeups")) is not None and (base := baseline(days, "sleep_wakeups", on)):
        marks.append(clamp(100 - 20 * max(0.0, float(woke) - base[0])))
        words.append(f"woke {float(woke):.0f} {'time' if round(float(woke)) == 1 else 'times'}")
    if (deep := m.get("sleep_deep_h")) and (base := baseline(days, "sleep_deep_h", on)) and base[0] > 0:
        marks.append(clamp((float(deep) / base[0] - 0.4) / 0.6 * 100))
        words.append(f"{float(deep):.1f} h of deep sleep, usually {base[0]:.1f}")
    if not marks:
        return None
    text = ", ".join(words)
    return mean(marks), text[0].upper() + text[1:]


def recent_training(days: Days, on: date) -> tuple[float, float, float] | None:
    """How hard the last three days were (yesterday 1, the day before 0.5, the one before that 0.25), what that usually
    comes to, and how far over it is in spreads. By `training_load` when there's any in the last five weeks, where a day on
    file without a workout is a rest day; else by exercise minutes."""
    def day(i: int) -> dict[str, float] | None:
        return days.get((on - timedelta(days=i)).isoformat())

    by_load = any((day(i) or {}).get("training_load") for i in range(1, 34))

    def hard(i: int) -> float | None:
        m = day(i)
        if m is None:
            return None
        v = m.get("training_load") if by_load else m.get("exercise_minutes")
        return float(v) if v is not None else 0.0 if by_load else None

    def over_three(i: int) -> float | None:
        first = hard(i)
        return None if first is None else first + 0.5 * (hard(i + 1) or 0) + 0.25 * (hard(i + 2) or 0)

    now = over_three(1)
    usual = [v for i in range(2, 32) if (v := over_three(i)) is not None]
    if now is None or len(usual) < 5:
        return None
    mu = mean(usual)
    return now, mu, (now - mu) / max(pstdev(usual), mu * 0.25, 10.0)


def readiness(days: Days, on: date, rule: DebtRule = DebtRule()) -> dict[str, Any] | None:
    parts: list[tuple[str, float, float, dict[str, Any]]] = []  # key, weight, score, detail
    history = sum(1 for d in days if d < on.isoformat())
    older: list[str] = []  # figures that are the day before's, for the label on a score without last night's sleep

    def add(key: str, weight: float, score: float, value: float | None, base: float | None, text: str) -> None:
        label, unit = LABELS.get(key, (key, ""))
        parts.append((key, weight, clamp(score), {"key": key, "label": label, "unit": unit, "value": value, "baseline": base,
                                                   "score": round(clamp(score)), "text": text}))

    hrv_key, hrv, base = night_hrv(days, on)
    if hrv and base:
        z = _z(hrv[1], base, 0.08)
        what = "Overnight HRV" if hrv_key == "hrv_overnight" else "HRV"
        add("heart_rate_variability", 0.28, 60 + 22 * z, round(hrv[1]), round(base[0]),
            f"{what} {hrv[1]:.0f} ms, {'above' if z > 0.3 else 'below' if z < -0.3 else 'around'} your usual {base[0]:.0f}")
        if hrv[0] != on.isoformat():
            older.append("HRV")
    if trend := hrv_trend(days, on, hrv_key):
        now, usual, z = trend
        add("hrv_trend", 0.06, 60 + 22 * z, round(now), round(usual),
            f"7-day HRV {now:.0f} ms, {'above' if z > 0.5 else 'below' if z < -0.5 else 'around'} your usual {usual:.0f}")
    rhr, base = latest(days, "resting_heart_rate", on), baseline(days, "resting_heart_rate", on)
    if rhr and base:
        z = _z(rhr[1], base, 0.03)
        add("resting_heart_rate", 0.19, 60 - 22 * z, round(rhr[1]), round(base[0]),
            f"Resting heart rate {rhr[1]:.0f}, {'up on' if z > 0.3 else 'down on' if z < -0.3 else 'in line with'} your usual {base[0]:.0f}")
        if rhr[0] != on.isoformat():
            older.append("resting heart rate")
    sleep = latest(days, "sleep_hours", on, back=0)
    if sleep:  # 4.63: against the sleep target set in Health, not what you usually sleep
        target = rule.target_h
        ratio = sleep[1] / target
        add("sleep_hours", 0.25, (ratio - 0.6) / 0.4 * 100, round(sleep[1], 1), target,
            f"Slept {sleep[1]:.1f} h of your {_hours(target)} h target" if round(sleep[1], 1) < target
            else f"Slept {sleep[1]:.1f} h, your {_hours(target)} h target met")
    if rest := restful(days, on):
        add("sleep_quality", 0.08, rest[0], None, None, rest[1])
    debt = sleep_debt(days, on, rule) if rule.in_readiness else None
    penalty = 0.0
    if debt and debt[0] > 0:  # 4.63: any debt takes points off; none never adds any
        penalty = min(DEBT_MAX_POINTS, DEBT_MAX_POINTS * debt[0] / DEBT_ZERO_H)
        label, unit = LABELS["sleep_debt"]
        debt_score = round(clamp(100 - 100 * debt[0] / DEBT_ZERO_H))
        debt_part = {"key": "sleep_debt", "label": label, "unit": unit, "value": round(debt[0], 1), "baseline": rule.target_h,
                     "score": debt_score, "points": -round(penalty, 1),
                     "text": f"Sleep debt: {debt[0]:.1f} h owed against {_hours(rule.target_h)} h a night over the last {debt[1]} nights"}
    if not any(p[0] in ("heart_rate_variability", "sleep_hours") for p in parts):
        return None
    flags = []
    for key, limit, direction, text in (("respiratory_rate", 1.0, 1, "breathing faster than usual overnight"),
                                        ("wrist_temperature", 0.5, 1, "wrist temperature up overnight")):
        v, b = latest(days, key, on), baseline(days, key, on)
        if v and b and (v[1] - b[0]) * direction >= limit:
            flags.append(text)
    spo2 = latest(days, "blood_oxygen", on)
    if spo2 and spo2[1] < 94:
        flags.append(f"blood oxygen {spo2[1]:.0f}%")
    if any(latest(days, k, on) for k in ("respiratory_rate", "wrist_temperature", "blood_oxygen")):
        add("vitals", 0.07, 100 - 55 * len(flags), None, None, "Vitals normal" if not flags else "Watch out: " + ", ".join(flags))
    if training := recent_training(days, on):
        now, usual, z = training
        add("load", 0.07, 100 - 35 * max(0.0, z - 0.5), round(now), round(usual),
            f"The last three days' training was {'much harder than' if z >= 1.5 else 'harder than' if z > 0.5 else 'lighter than' if z < -0.5 else 'about'} your usual")
    total = sum(w for _, w, _, _ in parts)
    base_score = clamp(sum(w * s for _, w, s, _ in parts) / total - penalty)
    # What a night after drinks already lost, so alcohol doesn't take it off twice (logged.py).
    drop = sum(w * max(0.0, 60 - s) for k, w, s, _ in parts if k in ("heart_rate_variability", "resting_heart_rate")) / total
    score = round(base_score)
    where = band(score)
    details = [d for *_, d in parts] + ([debt_part] if penalty > 0 else [])
    contributors = sorted(details, key=lambda d: d["score"])  # a tie keeps the order they were added in
    advice = ADVICE[where]
    if flags:
        advice = "Your vitals suggest you might be coming down with something. Rest, drink water and see how tomorrow looks."
    return {"date": on.isoformat(), "score": score, "band": where, "advice": advice, "early": history < 7,
            "contributors": contributors, "summary": summary(contributors), "flags": flags, "base": round(base_score, 4), "drop": round(drop, 4),
            **({"day_before": older} if older else {})}


def _minutes_after_6pm(stamp: str) -> float | None:
    try:
        t = datetime.fromisoformat(stamp.replace(" +", "+").replace(" -", "-")[:25].replace(" ", "T", 1))
    except ValueError:
        try:
            t = datetime.strptime(stamp[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
    m = t.hour * 60 + t.minute - 18 * 60
    return m if m >= 0 else m + 24 * 60


def sleep(days: Days, times: dict[str, dict[str, str]], on: date, nights: int = 14, rule: DebtRule = DebtRule()) -> dict[str, Any]:
    need = rule.target_h  # 4.66.3: the target set in Health, everywhere; it was what you usually sleep
    out = []
    for i in range(nights - 1, -1, -1):
        d = (on - timedelta(days=i)).isoformat()
        m = days.get(d) or {}
        out.append({"date": d, "hours": m.get("sleep_hours"), "deep": m.get("sleep_deep_h"), "rem": m.get("sleep_rem_h"),
                    "core": m.get("sleep_core_h"), "awake": m.get("sleep_awake_h"), "in_bed": m.get("in_bed_h"),
                    "start": (times.get(d) or {}).get("start"), "end": (times.get(d) or {}).get("end")})
    last = out[-1] if out[-1]["hours"] else None
    week = [n for n in out[-7:] if n["hours"]]
    debt = round(sum(max(0.0, need - n["hours"]) for n in week), 1)
    starts = [x for n in out[-7:] if n["start"] and (x := _minutes_after_6pm(n["start"])) is not None]
    spread = pstdev(starts) if len(starts) >= 3 else None
    before = [x for d in sorted(times) if d < on.isoformat() and (times[d] or {}).get("start")
              and (x := _minutes_after_6pm(times[d]["start"])) is not None][-14:]
    scored = sleep_score(last, need, before) if last else None
    owed = sleep_debt(days, on, rule)
    return {"debt_h": round(owed[0], 1) if owed else None, "debt_nights": owed[1] if owed else 0,  # 4.60: hours owed, 14 nights
            "debt_target_h": rule.target_h, "debt_in_readiness": rule.in_readiness,"need": need, "last_night": last, "score": scored["score"] if scored else None,
            "band": scored["band"] if scored else None, "parts": scored["parts"] if scored else [],
            "advice": scored["advice"] if scored else None, "debt_7d": debt, "bedtime_spread_min": round(spread) if spread is not None else None,
            "average_7d": round(mean(n["hours"] for n in week), 1) if week else None, "nights": out}


def _whole(v: float) -> int:
    """Rounded half away from zero, as Swift's rounded() (My SETSTRA)."""
    return int(math.floor(v + 0.5)) if v >= 0 else -int(math.floor(-v + 0.5))


def sleep_score(night: dict[str, Any], need: float, before: list[float]) -> dict[str, Any] | None:
    """A night's sleep, scored 0 to 100 exactly as My SETSTRA scores it (4.52;
    SETSTRA's SleepScore, 0.43), so SirisOS and the app agree:
    - Duration (50%): asleep against your sleep target (4.66.3; what you usually sleep before); 60% of it scores 0, all 100.
    - Restful (15%): asleep as a share of asleep and awake; 70% scores 0, 90% 100.
    - Deep and REM (15%), when the Watch recorded stages: their share of the sleep; 20% scores 0, 40% 100.
    - Regular (20%), with five of the last 14 bedtimes to go on: within 30 minutes of your usual scores 100,
      two hours off 0.
    80 and over is Good, 60 to 79 Fair, under 60 Poor. Before 4.52 it was duration (60%), deep and REM (20%) and
    how much the week's bedtimes varied (20%). `before` is the minutes after 6pm you went to bed on earlier nights.
    Guidance for training, not a medical measurement."""
    asleep = float(night.get("hours") or 0)
    if asleep <= 0:
        return None
    awake = float(night.get("awake") or 0)
    deep, rem, core = (float(night.get(k) or 0) for k in ("deep", "rem", "core"))
    parts: list[tuple[float, dict[str, Any]]] = []

    def add(weight: float, key: str, label: str, value: float, text: str) -> None:
        parts.append((weight, {"key": key, "label": label, "score": _whole(clamp(value)), "text": text}))

    ratio = asleep / max(need, 1)
    add(0.5, "duration", "Duration", (ratio - 0.6) / 0.4 * 100,
        f"{asleep:.1f} h of your {_hours(need)} h target" if round(asleep, 1) < need else f"{asleep:.1f} h, your {_hours(need)} h target met")
    efficiency = asleep / max(asleep + awake, 0.1)
    add(0.15, "efficiency", "Restful", (efficiency - 0.7) / 0.2 * 100,
        f"Asleep {_whole(efficiency * 100)}% of the night" + (f", awake for {_whole(awake * 60)} min" if awake >= 0.5 else ""))
    if deep + rem + core > 0:
        add(0.15, "stages", "Deep and REM", ((deep + rem) / max(asleep, 0.1) - 0.2) / 0.2 * 100, f"Deep {deep:.1f} h, REM {rem:.1f} h")
    start = _minutes_after_6pm(night["start"]) if night.get("start") else None
    if start is not None and len(before) >= 5:
        off = abs(start - mean(before))
        add(0.2, "timing", "Regular", 100 - (off - 30) / 90 * 100,
            "To bed around your usual time" if off <= 30 else f"To bed {_whole(off)} min off your usual")
    score = _whole(sum(w * p["score"] for w, p in parts) / sum(w for w, _ in parts))
    band = "Good" if score >= 80 else "Fair" if score >= 60 else "Poor"
    worst = min((p for _, p in parts), key=lambda p: p["score"])
    advice = ("A good night: you're set up to train well." if band == "Good" else {
        "duration": "Short on sleep. An earlier night tonight helps more than anything else.",
        "timing": "A later night than usual. A regular bedtime makes sleep count for more.",
        "efficiency": "A broken night. Keep the room cool and dark, and caffeine to the morning.",
    }.get(worst["key"], "Not your deepest night. Keep hard sessions measured today."))
    return {"score": score, "band": band, "parts": sorted((p for _, p in parts), key=lambda p: p["score"]), "advice": advice}


def load(days: Days, on: date) -> dict[str, Any]:
    def avg(n: int) -> float:
        return sum(float((days.get((on - timedelta(days=i)).isoformat()) or {}).get("exercise_minutes") or 0) for i in range(n)) / n
    acute, chronic = round(avg(7), 1), round(avg(28), 1)
    ratio = round(acute / chronic, 2) if chronic >= 5 else None
    zone = None if ratio is None else "low" if ratio < 0.8 else "sweet spot" if ratio <= 1.3 else "building" if ratio <= 1.5 else "spike"
    return {"acute_min_per_day": acute, "chronic_min_per_day": chronic, "ratio": ratio, "zone": zone}


def series(days: Days, metric: str, on: date, n: int = 30) -> list[dict[str, Any]]:
    return [{"date": (d := (on - timedelta(days=i)).isoformat()), "value": (days.get(d) or {}).get(metric)} for i in range(n - 1, -1, -1)]


def vitals(days: Days, on: date) -> list[dict[str, Any]]:
    out = []
    for key in VITALS:
        now = latest(days, key, on, back=7)
        if not now:
            continue
        base = baseline(days, key, on, 30, 5)
        state = "normal"
        if base and base[1] > 0 and abs(now[1] - base[0]) > 1.5 * max(base[1], abs(base[0]) * 0.02):
            state = "high" if now[1] > base[0] else "low"
        label, unit = LABELS[key]
        out.append({"key": key, "label": label, "unit": unit, "value": round(now[1], 1), "date": now[0],
                    "baseline": round(base[0], 1) if base else None, "spread": round(base[1], 1) if base else None,
                    "state": state, "series": series(days, key, on)})
    return out


def weight_trend(days: Days, on: date, goal_kg: float | None = None) -> dict[str, Any] | None:
    readings = sorted((d, float(m["weight_kg"])) for d, m in days.items() if m.get("weight_kg") is not None and d <= on.isoformat())
    if not readings:
        return None
    smoothed: list[tuple[str, float]] = []
    level = readings[0][1]
    for d, w in readings:
        level += 0.1 * (w - level)
        smoothed.append((d, round(level, 2)))
    now_day, now = smoothed[-1]
    month_ago = (on - timedelta(days=28)).isoformat()
    earlier = [v for d, v in smoothed if d <= month_ago] or [smoothed[0][1]]
    span_days = max(1, (date.fromisoformat(now_day) - date.fromisoformat(next((d for d, v in smoothed if d <= month_ago), smoothed[0][0]))).days)
    per_week = round((now - earlier[-1]) / span_days * 7, 2) if len(smoothed) > 1 else 0.0
    out: dict[str, Any] = {"latest": readings[-1][1], "latest_date": readings[-1][0], "trend": now, "per_week": per_week,
                           "series": [{"date": d, "weight": w, "trend": t} for (d, w), (_, t) in list(zip(readings, smoothed))[-60:]]}
    if goal_kg:
        to_go = round(now - goal_kg, 1)
        out["goal_kg"] = goal_kg
        out["to_go_kg"] = to_go
        heading = per_week < 0 if to_go > 0 else per_week > 0
        out["weeks_to_goal"] = round(abs(to_go / per_week)) if per_week and heading and abs(to_go) > 0.1 else None
    return out


def illness_signals(days: Days, on: date) -> list[str]:
    """Which of temperature, resting heart rate and HRV are off on one day."""
    signals = []
    t, tb = (days.get(on.isoformat()) or {}).get("wrist_temperature"), baseline(days, "wrist_temperature", on)
    if t is not None and tb and t - tb[0] >= 0.5:
        signals.append(f"wrist temperature +{t - tb[0]:.1f} °C")
    r, rb = (days.get(on.isoformat()) or {}).get("resting_heart_rate"), baseline(days, "resting_heart_rate", on)
    if r is not None and rb and r - rb[0] >= 4:
        signals.append(f"resting heart rate +{r - rb[0]:.0f} bpm")
    key, hv, hb = night_hrv(days, on)
    h = hv[1] if hv and hv[0] == on.isoformat() else None
    if h is not None and hb and hb[0] > 0 and (hb[0] - h) / hb[0] >= 0.15:
        signals.append(f"HRV {round((hb[0] - h) / hb[0] * 100)}% down")
    return signals


def getting_sick(days: Days, on: date) -> dict[str, Any] | None:
    """Two of the three signs two days running is `likely`; two of them
    today alone is an `early` heads-up, a day before it's sure (3.82)."""
    today, yesterday = illness_signals(days, on), illness_signals(days, on - timedelta(days=1))
    if len(today) >= 2 and len(yesterday) >= 2:
        return {"date": on.isoformat(), "today": today, "yesterday": yesterday, "level": "likely"}
    if len(today) >= 2:
        return {"date": on.isoformat(), "today": today, "yesterday": yesterday, "level": "early"}
    return None


# (metric, higher is better?) for the week-against-your-month trends.
TREND_METRICS = [("hrv_overnight", True), ("heart_rate_variability", True), ("resting_heart_rate", False), ("sleep_hours", True),
                 ("respiratory_rate", False), ("steps", True), ("exercise_minutes", True), ("vo2_max", True)]


def trends(days: Days, on: date) -> list[dict[str, Any]]:
    """This week's average against your last 30 days (3.82): each metric
    with at least 4 days this week and 10 in the month before it. A change
    of under 3% is "steady"; otherwise up or down, and whether that's good."""
    week_start, month_start = (on - timedelta(days=6)).isoformat(), (on - timedelta(days=36)).isoformat()
    out = []
    for key, higher_good in TREND_METRICS:
        if key == "heart_rate_variability" and any(t["key"] == "hrv_overnight" for t in out):
            continue  # the overnight figure says it better
        week = [float(m[key]) for d, m in days.items() if week_start <= d <= on.isoformat() and m.get(key) is not None]
        month = [float(m[key]) for d, m in days.items() if month_start <= d < week_start and m.get(key) is not None]
        if len(week) < 4 or len(month) < 10:
            continue
        w, b = mean(week), mean(month)
        change = (w - b) / b * 100 if b else 0.0
        direction = "steady" if abs(change) < 3 else "up" if change > 0 else "down"
        good = None if direction == "steady" else (direction == "up") == higher_good
        label, unit = LABELS.get(key, (key, ""))
        out.append({"key": key, "label": label, "unit": unit, "week": round(w, 1), "baseline": round(b, 1),
                    "change_pct": round(change, 1), "direction": direction, "good": good})
    return out


def sleep_week(days: Days, times: dict[str, dict[str, str]], on: date, factors: list[dict[str, Any]] | None = None,
               rule: DebtRule = DebtRule()) -> dict[str, Any] | None:
    """The week's sleep in one report (4.03): average against your target, debt,
    how regular bedtime was, the best and worst nights, what went with
    shorter sleep (the insights), and one thing to try next week."""
    s = sleep(days, times, on, nights=7, rule=rule)
    nights = [n for n in s["nights"] if n["hours"]]
    if len(nights) < 3:
        return None
    best = max(nights, key=lambda n: n["hours"])
    worst = min(nights, key=lambda n: n["hours"])
    short = sum(1 for n in nights if n["hours"] < s["need"] - 1)
    spread = s["bedtime_spread_min"]
    if spread is not None and spread > 60:
        tip = f"Bedtimes varied by about {spread} minutes: keep them within half an hour of each other next week."
    elif s["debt_7d"] >= 3:
        tip = f"You're {s['debt_7d']:.1f} h short this week: two nights 45 minutes earlier would pay most of it back."
    elif (s["average_7d"] or 0) < s["need"] - 0.25:
        tip = f"Averaging {s['average_7d']} h against your {_hours(s['need'])} h target: aim for 20 minutes earlier each night."
    else:
        tip = "A good week: keep the same routine."
    return {"nights": len(nights), "average": s["average_7d"], "need": s["need"], "debt": s["debt_7d"], "bedtime_spread_min": spread,
            "short_nights": short, "best": {"date": best["date"], "hours": best["hours"]}, "worst": {"date": worst["date"], "hours": worst["hours"]},
            "factors": [f["text"] for f in (factors or [])[:2]], "tip": tip}
