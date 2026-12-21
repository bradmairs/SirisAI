"""Eight hours, a step at a time (4.49): health_sleep_plan.

Brad was getting 6.5 to 7.5 hours and wanted 8, every night. The plan:

- **A target and a fixed lights-out.** The hours wanted (8 unless changed) and the time to be up (set, or the usual
  wake-up from the last two weeks) give the lights-out time to aim for: wake minus the hours minus 15 minutes to fall
  asleep. A calendar event early tomorrow still brings tonight's forward (insights.bedtime).
- **Moved earlier in steps.** Going straight from 7 hours to 8 rarely sticks, so tonight's lights-out starts at the
  usual time you fall asleep and moves 15 minutes earlier each week, once you've made it on 5 nights of the week before
  (asleep within 15 minutes of it). It stops at the goal.
- **The caffeine cut-off**: 8 hours before tonight's lights-out.
- **How rested you feel**: a morning rating from 1 to 5, kept as the day's "rested" metric (5 is 100%, 4 is 80%).
- **What's costing you sleep**: sleep_factors, with how rested you felt as well as hours and readiness.
- **When sleep doesn't fix it.** Three weeks averaging close to the target while rating most mornings tired says so,
  and suggests a GP. Guidance only: it never says what's wrong.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from statistics import mean, median
from typing import TYPE_CHECKING, Any

from app.core import clock
from app.health import overview, scores

if TYPE_CHECKING:
    from app.core.siris import SirisAI

PLAN_KEY = "health_sleep_plan"
DEFAULT_TARGET_H = 8.0
FALL_ASLEEP_MIN = 15
STEP_MIN = 15
MADE_NIGHTS = 5          # of a week's nights, to take the next step
MADE_GRACE_MIN = 15      # asleep this soon after lights-out still counts
CAFFEINE_HOURS = 8
GP_DAYS = 21
GP_RATINGS = 10
GP_RESTED_PCT = 50


def _zone(siris: "SirisAI"):
    return clock.get_zone(siris.settings.timezone)


def _hhmm(text: Any) -> int | None:
    """Minutes since midnight for "HH:MM", else None."""
    try:
        h, m = (int(x) for x in str(text).split(":"))
    except (TypeError, ValueError):
        return None
    return h * 60 + m if 0 <= h < 24 and 0 <= m < 60 else None


def _fmt(minutes: float) -> str:
    m = int(round(minutes)) % (24 * 60)
    return f"{m // 60:02d}:{m % 60:02d}"


def _evening(minutes: int) -> int:
    """Bedtimes compared across midnight: minutes after noon (00:30 is later than 23:30)."""
    return (minutes - 12 * 60) % (24 * 60)


def _local(siris: "SirisAI", stamp: Any) -> datetime | None:
    from app.health.insights import _parse

    t = _parse(stamp)
    if t is None:
        return None
    return t.astimezone(_zone(siris)) if t.tzinfo else t


def rested_pct(rating: float) -> float:
    """A 1-5 rating as a percentage: 5 is 100%, 4 is 80%."""
    return max(0.0, min(100.0, float(rating) * 20))


def settings(siris: "SirisAI") -> dict[str, Any]:
    stored = siris.state.get(PLAN_KEY) or {}
    return {"on": stored.get("on", True), "target_h": float(stored.get("target_h") or DEFAULT_TARGET_H),
            "wake": stored.get("wake"), "bed": stored.get("bed"), "checked_week": stored.get("checked_week"),
            "history": list(stored.get("history") or [])}


def save(siris: "SirisAI", changes: dict[str, Any]) -> dict[str, Any]:
    """Change the plan: on, target_h (6-10), wake ("HH:MM", or None for the usual wake-up). A new target or wake time
    starts the steps again from where you are."""
    current = siris.state.get(PLAN_KEY) or {}
    out = dict(current)
    if "on" in changes and changes["on"] is not None:
        out["on"] = bool(changes["on"])
    if changes.get("target_h") is not None:
        target = float(changes["target_h"])
        if not 6 <= target <= 10:
            raise ValueError("The target is between 6 and 10 hours.")
        if target != current.get("target_h"):
            out["target_h"], out["bed"] = target, None
    if "wake" in changes:
        wake = changes["wake"] or None
        if wake is not None and _hhmm(wake) is None:
            raise ValueError("The wake-up time is HH:MM.")
        if wake != current.get("wake"):
            out["wake"], out["bed"] = wake, None
    siris.state.set(PLAN_KEY, out)
    return out


def _nights(siris: "SirisAI", on: date, days: int) -> list[dict[str, Any]]:
    """[{date (the morning), start, end (local), hours}] for the last `days` mornings, oldest first."""
    times = siris.health.sleep_times((on - timedelta(days=days)).isoformat())
    data = overview.days(siris, on, days + 1)
    out = []
    for day in sorted(times):
        if day > on.isoformat():
            continue
        start, end = _local(siris, times[day].get("start")), _local(siris, times[day].get("end"))
        if start is None or end is None:
            continue
        out.append({"date": day, "start": start, "end": end, "hours": (data.get(day) or {}).get("sleep_hours")})
    return out


def usual_wake(siris: "SirisAI", on: date) -> int | None:
    ends = [n["end"].hour * 60 + n["end"].minute for n in _nights(siris, on, 14)]
    return int(median(ends)) if ends else None


def _usual_asleep(nights: list[dict[str, Any]]) -> int | None:
    starts = [_evening(n["start"].hour * 60 + n["start"].minute) for n in nights]
    return (int(median(starts)) + 12 * 60) % (24 * 60) if starts else None


def _made(nights: list[dict[str, Any]], bed: int) -> int:
    return sum(1 for n in nights if _evening(n["start"].hour * 60 + n["start"].minute) <= _evening(bed) + MADE_GRACE_MIN)


def _week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _steps(siris: "SirisAI", on: date, stored: dict[str, Any], goal: int) -> dict[str, Any]:
    """Tonight's step, after looking at each week finished since the last look."""
    out = dict(stored)
    nights = _nights(siris, on, 35)
    if out.get("bed") is None or _hhmm(out.get("bed")) is None:
        start = _usual_asleep(nights[-14:])
        # Only a real bedtime (7pm to 3am) to start from, and never earlier than the goal.
        if start is None or not 7 * 60 <= _evening(start) <= 15 * 60 or _evening(start) <= _evening(goal):
            start = goal
        start = int(round(start / 5) * 5)
        out.update({"bed": _fmt(start), "checked_week": _week_start(on).isoformat(), "started": on.isoformat()})
        return out
    this_week = _week_start(on)
    checked = date.fromisoformat(out.get("checked_week") or this_week.isoformat())
    history = list(out.get("history") or [])
    week = checked
    while week < this_week:
        bed = _hhmm(out["bed"]) or goal
        days = {(week + timedelta(days=i + 1)).isoformat() for i in range(7)}  # the mornings after that week's evenings
        those = [n for n in nights if n["date"] in days]
        made = _made(those, bed)
        stepped = made >= MADE_NIGHTS and _evening(bed) > _evening(goal)
        if stepped:
            out["bed"] = _fmt(max(_evening(goal), _evening(bed) - STEP_MIN) + 12 * 60)
        history.append({"week": week.isoformat(), "bed": _fmt(bed), "made": made, "nights": len(those), "stepped": stepped})
        week += timedelta(days=7)
    out["history"] = history[-26:]
    out["checked_week"] = this_week.isoformat()
    return out


def rested(siris: "SirisAI", on: date, days: int) -> dict[str, Any]:
    data = overview.days(siris, on, days)
    ratings = [(d, float(m["rested"])) for d, m in sorted(data.items()) if (m or {}).get("rested") is not None]
    pcts = [rested_pct(r) for _, r in ratings]
    return {"average_pct": round(mean(pcts)) if pcts else None, "ratings": len(ratings),
            "today": next((r for d, r in ratings if d == on.isoformat()), None)}


def _gp(siris: "SirisAI", on: date, target: float) -> str | None:
    data = overview.days(siris, on, GP_DAYS)
    hours = [float(m["sleep_hours"]) for m in data.values() if (m or {}).get("sleep_hours")]
    felt = rested(siris, on, GP_DAYS)
    if len(hours) < GP_DAYS // 2 or felt["ratings"] < GP_RATINGS or felt["average_pct"] is None:
        return None
    if mean(hours) >= target - 0.25 and felt["average_pct"] <= GP_RESTED_PCT:
        return (f"You've averaged {mean(hours):.1f} hours over the last three weeks but rated yourself tired most mornings. "
                "Tiredness that more sleep doesn't fix is worth mentioning to a GP. This is a pattern in your data, not a diagnosis.")
    return None


def build(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any] | None:
    """The plan as SirisOS shows it, or None when it's off."""
    stored = siris.state.get(PLAN_KEY) or {}
    plan = settings(siris)
    if not plan["on"]:
        return None
    now = now or clock.now_local(siris.settings.timezone)
    local = now.astimezone(_zone(siris)) if now.tzinfo else now
    on = local.date()
    target = plan["target_h"]
    wake = _hhmm(plan["wake"]) if plan["wake"] else usual_wake(siris, on)
    wake_from = "your wake-up time" if plan["wake"] else "your usual wake-up"
    if wake is None:
        wake, wake_from = 7 * 60, "7:00 until there's sleep to go on"
    goal = int(wake - target * 60 - FALL_ASLEEP_MIN) % (24 * 60)
    stepped = _steps(siris, on, stored, goal)
    if stepped != stored:
        siris.state.set(PLAN_KEY, {**stored, **stepped})
    bed = _hhmm(stepped["bed"]) or goal
    at_goal = _evening(bed) <= _evening(goal)
    week = _week_start(on)
    nights = [n for n in _nights(siris, on, 7) if n["date"] > week.isoformat()]
    data = overview.days(siris, on, 30)
    week_hours = [float((data.get(n["date"]) or {}).get("sleep_hours") or 0) for n in nights if (data.get(n["date"]) or {}).get("sleep_hours")]
    month_hours = [float(m["sleep_hours"]) for m in data.values() if (m or {}).get("sleep_hours")]
    eight = sum(1 for h in month_hours if h >= target - 0.1)
    caffeine = bed - CAFFEINE_HOURS * 60
    from app.health import sleep_factors

    factors = sleep_factors.find(siris, on)
    from app.health import rested_learning

    learned = rested_learning.build(siris, on)
    step_text = (f"Lights out {_fmt(bed)}: {target:g} hours asleep before {_fmt(wake)} ({wake_from}), with 15 minutes to fall asleep."
                 if at_goal else
                 f"Lights out {_fmt(bed)} this week, on the way to {_fmt(goal)} for {target:g} hours before {_fmt(wake)} ({wake_from}). "
                 f"Make it on {MADE_NIGHTS} nights and it moves {STEP_MIN} minutes earlier next week.")
    return {
        "on": True, "target_h": target, "wake": _fmt(wake), "wake_set": plan["wake"] is not None, "goal_bed": _fmt(goal),
        "bed": _fmt(bed), "at_goal": at_goal, "step_min": STEP_MIN, "made_needed": MADE_NIGHTS,
        "week": {"start": week.isoformat(), "made": _made(nights, bed), "nights": len(nights),
                 "average_h": round(mean(week_hours), 2) if week_hours else None},
        "history": stepped.get("history") or [],
        "month": {"average_h": round(mean(month_hours), 2) if month_hours else None, "nights": len(month_hours), "at_target": eight},
        "caffeine_by": _fmt(caffeine), "caffeine_text": f"Last coffee by {_fmt(caffeine)}, {CAFFEINE_HOURS} hours before lights out.",
        "rested": rested(siris, on, 30), "factors": factors, "gp": _gp(siris, on, target), "text": step_text,
        "learned": learned,  # 4.63: the scores against How rested you feel
    }


def tonight(siris: "SirisAI", on: date, wake_override: datetime | None = None) -> dict[str, Any] | None:
    """Tonight's lights-out from the plan, as a datetime, and its target; None when the plan is off."""
    plan = build(siris, datetime.combine(on, time(12), _zone(siris)))
    if plan is None:
        return None
    bed_min = _hhmm(plan["bed"]) or 0
    day = on if bed_min >= 12 * 60 else on + timedelta(days=1)
    bed = datetime.combine(day, time(bed_min // 60, bed_min % 60), _zone(siris))
    if wake_override is not None:
        needed = wake_override - timedelta(hours=plan["target_h"], minutes=FALL_ASLEEP_MIN)
        bed = min(bed, needed)
    return {"at": bed, "plan": plan}


def record_rested(siris: "SirisAI", rating: int, day: str | None = None) -> dict[str, Any]:
    if not 1 <= int(rating) <= 5:
        raise ValueError("Rested is 1 to 5.")
    day = day or clock.now_local(siris.settings.timezone).date().isoformat()
    siris.health.record({"rested": float(rating)}, day, source="sirisos")
    return {"date": day, "rating": int(rating), "pct": rested_pct(rating)}
