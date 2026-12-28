"""Health insights (SirisAI 3.51): the getting-sick warning, what your sleep
goes with, tonight's bedtime, and goals tied to a health number.

- **Getting sick** (daily at SIRISAI_HEALTH_CHECK_HOUR_LOCAL, 10am, after the
  morning's data is in): temperature, resting heart rate and HRV pointing
  the same way two days running (scores.getting_sick) raises "Your body may
  be fighting something off" in the feed and on the phone, listing this
  evening's plans, with **Block my evening** (a "Rest" event, 5–10pm, if a
  writable calendar is set up). SirisOS's training plan rests that day.
- **What your sleep goes with** (weekly, and `health_insights`): nights with
  and without each of these are compared, with at least 4 nights each way
  and a 20-minute difference to count:
  - a calendar event ending after 8pm;
  - a workout starting after 7pm;
  - caffeine (200 mg or more, logged or from Health);
  - alcohol (logged);
  - a warm bedroom (SIRISAI_HEALTH_BEDROOM_TEMPERATURE_ENTITY over 22 °C,
    10pm to 6am, from Home Assistant);
  - a screen on late (SIRISAI_HEALTH_SCREEN_ENTITY on after 10pm).
  "After a meeting past 8pm you sleep 42 minutes less (6 nights vs 23)."
- **The next morning** (6.78): the same things, plus a day of 10,000 steps
  or 30 minutes' exercise, against the next morning's HRV (8% or more
  different) and resting heart rate (2 bpm or more), four mornings each way:
  "After a drink your HRV is 18% lower the next morning (9 mornings vs 30)."
  Sleep also gets the two activity factors.
- **The month's trends** (6.78): resting heart rate, HRV, sleep and steps,
  the last four weeks against the four before (10 days of data each).
- Each insight says whether it's good news (`good`), for the colour of its dot.
- **Bedtime** (each evening): wake time is your usual (the median of the
  last two weeks' wake-ups) or earlier when tomorrow's first event needs it
  (SIRISAI_HEALTH_MORNING_BUFFER_MINUTES, 75, before it). Bedtime is wake
  time minus what you need plus some of your sleep debt (4.60: half an hour
  for each 7 hours owed over two weeks, up to half an hour)
  and 15 minutes to fall asleep. SIRISAI_HEALTH_WIND_DOWN_MINUTES (45)
  before it, the feed and phone say so, with **Wind down** (the wind_down
  protocol: lights dimmed, a reminder) or, with SIRISAI_HEALTH_WIND_DOWN
  "auto", it just runs.
- **Goals** (`health_set_goal`): "run 1,000 km this year" becomes a SirisAI
  goal tied to a metric; progress is worked out from the data and posted
  with the weekly health note, on pace or behind.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, time, timedelta
from statistics import mean, median
from typing import TYPE_CHECKING, Any

from app.core import clock
from app.health import overview, scores
from app.hub.attention import action, register_action

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

INSIGHTS_KEY = "health_insights"
GOALS_KEY = "health_goals"
WIND_DOWN_KEY = "health_wind_down_last"
MIN_NIGHTS = 4
MIN_MINUTES = 20


def _zone(siris: "SirisAI"):
    return clock.get_zone(siris.settings.timezone)


def _parse(stamp: Any) -> datetime | None:
    raw = str(stamp or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S %z", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(raw[:32], fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


# -- getting sick ---------------------------------------------------------------------------


def check_sick(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any] | None:
    on = overview.today(siris) if now is None else now.astimezone(_zone(siris)).date()
    data = overview.days(siris, on, 45)
    found = scores.getting_sick(data, on)
    if not found:
        return None
    if found.get("level") == "early":
        # One day of it (3.82): a heads-up a day before it's sure, without blocking anything.
        siris.attention.raise_item(
            f"health:sick-early:{on.isoformat()}", "notice", "Early signs you may be getting run down", source="health", severity="info",
            body="Today: " + ", ".join(found["today"]) + ". Nothing certain yet; an easy day and an early night help if it is something. "
            "If it's the same tomorrow, SirisAI will say so.",
        )
        _push(siris, "Early signs you may be getting run down", ", ".join(found["today"]) + ". An easy day and an early night help.")
        return found
    evening = _evening_events(siris, on)
    plans = "\n".join(f"- {e['summary']} at {str(e['start'])[11:16]}" for e in evening[:6]) or "Nothing in the calendar this evening."
    actions = [action("acknowledge", "Got it")]
    if siris.calendar is not None and getattr(siris.calendar, "writable", lambda: False)():
        actions.insert(0, action("block", "Block my evening", "primary", confirm="Add a Rest event to your calendar, 5pm to 10pm?"))
    siris.attention.raise_item(
        f"health:sick:{on.isoformat()}",
        "alert",
        "Your body may be fighting something off",
        source="health",
        severity="attention",
        body="Two days running: " + ", ".join(found["today"]) + ". Go easy today: rest, drink water, an early night. "
        "The training plan rests today.\n\nThis evening:\n" + plans,
        actions=actions,
        payload={"day": on.isoformat()},
    )
    _push(siris, "Your body may be fighting something off", "Two days running: " + ", ".join(found["today"]) + ". Take it easy today.")
    return found


def _evening_events(siris: "SirisAI", on: date) -> list[dict[str, Any]]:
    if siris.calendar is None:
        return []
    start = datetime.combine(on, time(17, 0), _zone(siris))
    try:
        return [e for e in siris.calendar.events_between(start, start + timedelta(hours=6)) if len(str(e.get("start") or "")) > 10]
    except Exception:  # noqa: BLE001 - the warning stands without the list
        logger.exception("Reading this evening's calendar failed")
        return []


def _block_evening(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
    day = date.fromisoformat(payload["day"])
    start = datetime.combine(day, time(17, 0), _zone(siris))
    result = siris.calendar.create_event("Rest (feeling unwell)", start, start + timedelta(hours=5))  # type: ignore[union-attr]
    siris.audit.record("calendar_create_event", {"summary": "Rest (feeling unwell)", "start": start.isoformat()}, result=result, trigger=trigger)
    return result, "Evening blocked for rest"


# -- what your sleep goes with --------------------------------------------------------------


def _nightly(siris: "SirisAI", on: date, nights: int) -> dict[str, dict[str, Any]]:
    """Night (keyed by the evening's date) -> sleep that followed and the factors."""
    data = overview.days(siris, on, nights + 2)
    zone = _zone(siris)
    out: dict[str, dict[str, Any]] = {}
    for i in range(1, nights + 1):
        evening = on - timedelta(days=i)
        woke = (evening + timedelta(days=1)).isoformat()
        hours = (data.get(woke) or {}).get("sleep_hours")
        if hours:
            day_m = data.get(evening.isoformat()) or {}
            morning = data.get(woke) or {}
            out[evening.isoformat()] = {"sleep": float(hours), "factors": set(), "caffeine": day_m.get("caffeine_mg"), "alcohol": day_m.get("alcohol_drinks"),
                                        # 6.78: the next morning's recovery, and the day's activity
                                        "hrv": morning.get("hrv_overnight") or morning.get("heart_rate_variability"),
                                        "rhr": morning.get("resting_heart_rate"), "steps": day_m.get("steps"),
                                        "exercise": day_m.get("exercise_minutes")}
    if not out:
        return out
    first = min(out)
    for night, entry in out.items():
        if (entry["caffeine"] or 0) >= 200:
            entry["factors"].add("caffeine")
        if (entry["alcohol"] or 0) >= 1:
            entry["factors"].add("alcohol")
        if (entry.get("steps") or 0) >= 10000:
            entry["factors"].add("active_day")
        if (entry.get("exercise") or 0) >= 30:
            entry["factors"].add("exercise_day")
    for w in siris.health.workouts(first):
        start = _parse(w.get("start"))
        if start and w["date"] in out and (start.astimezone(zone) if start.tzinfo else start).hour >= 19:
            out[w["date"]]["factors"].add("late_workout")
    if siris.calendar is not None:
        try:
            events = siris.calendar.events_between(datetime.combine(date.fromisoformat(first), time(0), zone), datetime.combine(on, time(0), zone))
        except Exception:  # noqa: BLE001
            events = []
        for e in events:
            end = _parse(e.get("end"))
            if end is None or len(str(e.get("end") or "")) <= 10:
                continue
            local = end.astimezone(zone) if end.tzinfo else end
            if local.hour >= 20 and local.date().isoformat() in out:
                out[local.date().isoformat()]["factors"].add("late_meeting")
    _ha_factors(siris, out, zone)
    from app.health import sleep_tags

    for night, entry in out.items():   # NEXT_VERSION: what you said about an evening wins here too, whenever you said it
        for tag, factor in sleep_tags.IN_INSIGHTS.items():
            if (mine := sleep_tags.yours(tag, data.get(night) or {})) is not None:
                (entry["factors"].add if mine >= 0.5 else entry["factors"].discard)(factor)
                entry["unknown"].discard(factor)
    return out


HOUSE_KEY = "health_house_nights"   # :<user> -> {"temperature": id, "screens": [ids], "nights": {evening: {"warm": bool, "screen": bool}}}
HOUSE_BACK = 14                     # Home Assistant forgets after ten days, unless it's been told otherwise
WARM_C = 22.0


def _house_sensors(siris: "SirisAI") -> tuple[str, list[str]]:
    """The bedroom's temperature and the TVs: the ones set, or else the sensor "What woke you" goes by and every TV there is."""
    from app.health import woke

    temp, screen = siris.settings.health_bedroom_temperature_entity, siris.settings.health_screen_entity
    if temp and screen:
        return temp, [screen]
    try:
        if not temp:
            chosen = woke._load(siris)["sensors"] or woke._guess(siris, woke.choices(siris))  # noqa: SLF001
            temp = (chosen.get("temperature") or [""])[0]
        screens = [screen] if screen else sorted(
            s["entity_id"] for s in siris._home_assistant_client.list_states()  # type: ignore[union-attr]  # noqa: SLF001
            if s["entity_id"].startswith("media_player.") and (s.get("attributes") or {}).get("device_class") == "tv")
    except Exception:  # noqa: BLE001 - Home Assistant is away: what's been kept still counts
        logger.info("Couldn't look for the bedroom's sensors", exc_info=True)
        return temp, [screen] if screen else []
    return temp, screens


def _read_house(history: dict[str, list[tuple[datetime, str]]], temp_id: str, screens: list[str], evening: date, zone: Any) -> dict[str, bool]:
    """{"warm", "screen"} for one night; one there were no readings for is left out."""
    out: dict[str, bool] = {}
    lo, hi = datetime.combine(evening, time(22), zone), datetime.combine(evening + timedelta(days=1), time(6), zone)
    before: list[float] = []
    during: list[float] = []
    for when, value in history.get(temp_id, []) if temp_id else []:
        try:
            degrees = float(value)
        except ValueError:
            continue
        if when < lo:
            before = [degrees]
        elif when <= hi:
            during.append(degrees)
    if temps := [*before, *during]:
        out["warm"] = mean(temps) > WARM_C
    late = datetime.combine(evening + timedelta(days=1), time(3), zone)
    on = known = False
    for screen in screens:
        states = [(w, v) for w, v in history.get(screen, []) if w <= late]
        earlier = [v for w, v in states if w <= lo]
        known = known or bool(earlier)
        on = on or (bool(earlier) and earlier[-1] in ("on", "playing")) or any(w > lo and v in ("on", "playing") for w, v in states)
    if on or known:
        out["screen"] = on
    return out


def _ha_factors(siris: "SirisAI", out: dict[str, dict[str, Any]], zone: Any) -> None:
    """A warm bedroom and a late TV. 4.123.0: each night's is kept, as Home Assistant has only the last ten days or
    so; and a night it has nothing for counts as neither, not as a cool room with the TV off."""
    from app.core.user_context import get_current_user_id
    from app.health import woke

    for n in out.values():
        n["unknown"] = {"warm_bedroom", "late_screen"}
    ha = getattr(siris, "_home_assistant_client", None)
    if ha is None:
        return
    temp_id, screens = _house_sensors(siris)
    key = f"{HOUSE_KEY}:{get_current_user_id()}"
    kept = siris.state.get(key) or {}
    nights: dict[str, dict[str, bool]] = kept.get("nights") or {}
    if temp_id and kept.get("temperature") not in (None, "", temp_id):
        nights = {d: {k: v for k, v in n.items() if k != "warm"} for d, n in nights.items()}   # another sensor's nights don't compare
    last = date.fromisoformat(max(out))
    wanted = [d for d in out if len(nights.get(d) or {}) < bool(temp_id) + bool(screens) and (last - date.fromisoformat(d)).days < HOUSE_BACK]
    if wanted and (temp_id or screens):
        first = datetime.combine(date.fromisoformat(min(wanted)), time(12), zone)
        until = datetime.combine(last + timedelta(days=1), time(6), zone)
        try:
            history = ha.get_history_many([x for x in (temp_id, *screens) if x], first.astimezone(UTC), until.astimezone(UTC))
        except Exception:  # noqa: BLE001
            logger.exception("Reading Home Assistant history for sleep insights failed")
            history = {}
        for night in wanted:
            if read := _read_house(history, temp_id, screens, date.fromisoformat(night), zone):
                nights[night] = {**read, **(nights.get(night) or {})}
        siris.state.set(key, {"temperature": temp_id or kept.get("temperature"), "screens": screens or kept.get("screens"), "nights": {d: nights[d] for d in sorted(nights)[-400:]}})
    try:   # the nights "What woke you" had already read
        slept = {d: (n.get("read") or {}).get("temperature") for d, n in woke._load(siris)["nights"].items()}  # noqa: SLF001
    except Exception:  # noqa: BLE001
        slept = {}
    for night, entry in out.items():
        read = dict(nights.get(night) or {})
        room = slept.get((date.fromisoformat(night) + timedelta(days=1)).isoformat())
        if "warm" not in read and room and room.get("mean") is not None:
            read["warm"] = room["mean"] > WARM_C
        for word, factor in (("warm", "warm_bedroom"), ("screen", "late_screen")):
            if word in read:
                entry["unknown"].discard(factor)
                if read[word]:
                    entry["factors"].add(factor)


FACTOR_TEXT = {
    "late_meeting": "a meeting past 8pm",
    "late_workout": "a workout after 7pm",
    "caffeine": "200 mg or more of caffeine",
    "alcohol": "a drink",
    "warm_bedroom": "a bedroom over 22 °C",
    "late_screen": "the TV on after 10pm",
    "active_day": "a day of 10,000 steps or more",
    "exercise_day": "30 minutes or more of exercise",
}
# 6.78: what each factor does to the next morning, as well as the night's sleep.
MIN_HRV_SHARE = 0.08   # HRV 8% or more different
MIN_RHR_BPM = 2.0      # resting heart rate 2 bpm or more different


def _recovery(nightly: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    from app.health.sleep_factors import clear_of_chance

    found = []
    for factor, text in FACTOR_TEXT.items():
        for metric, label in (("hrv", "HRV"), ("rhr", "resting heart rate")):
            yes = [n[metric] for n in nightly.values() if factor in n["factors"] and n.get(metric)]
            no = [n[metric] for n in nightly.values() if factor not in n["factors"] and factor not in n["unknown"] and n.get(metric)]
            if len(yes) < MIN_NIGHTS or len(no) < MIN_NIGHTS or not clear_of_chance(yes, no):
                continue
            a, b = mean(yes), mean(no)
            if metric == "hrv":
                share = (a - b) / b if b else 0
                if abs(share) < MIN_HRV_SHARE:
                    continue
                said, good = f"{abs(share) * 100:.0f}% {'higher' if share > 0 else 'lower'}", share > 0
            else:
                if abs(a - b) < MIN_RHR_BPM:
                    continue
                said, good = f"{abs(a - b):.0f} bpm {'higher' if a > b else 'lower'}", a < b
            found.append({"factor": f"{metric}:{factor}", "kind": "recovery", "good": good, "size": abs(a - b) / (b or 1),
                          "text": f"After {text} your {label} is {said} the next morning ({len(yes)} mornings vs {len(no)})."})
    return found


def _trends(siris: "SirisAI", on: date) -> list[dict[str, Any]]:
    """The last four weeks against the four before: resting heart rate, HRV, sleep and steps."""
    data = overview.days(siris, on, 57)
    from app.health.sleep_factors import clear_of_chance

    def values(metric: str, start: int, end: int, *alts: str) -> list[float]:
        vals = []
        for i in range(start, end):
            m = data.get((on - timedelta(days=i)).isoformat()) or {}
            v = next((m.get(k) for k in (metric, *alts) if m.get(k)), None)
            if v:
                vals.append(float(v))
        return vals
    out = []
    checks = [
        ("resting_heart_rate", "Your resting heart rate", 2.0, "bpm", False, ()),
        ("hrv_overnight", "Your HRV", 0.08, "%", True, ("heart_rate_variability",)),
        ("sleep_hours", "Your sleep", 0.25, "h", True, ()),
        ("steps", "Your daily steps", 0.15, "%", True, ()),
    ]
    for metric, label, threshold, unit, up_is_good, alts in checks:
        lately, earlier = values(metric, 1, 29, *alts), values(metric, 29, 57, *alts)
        # 4.123.0: and more than two months of the same thing differ by anyway
        if min(len(lately), len(earlier)) < 10 or not (before := mean(earlier)) or not clear_of_chance(lately, earlier):
            continue
        now = mean(lately)
        change = now - before
        if unit == "%":
            share = change / before
            if abs(share) < threshold:
                continue
            said = f"{abs(share) * 100:.0f}%"
        else:
            if abs(change) < threshold:
                continue
            said = f"{abs(change) * 60:.0f} minutes" if unit == "h" else f"{abs(change):.0f} {unit}"
        good = (change > 0) == up_is_good
        why = {"resting_heart_rate": " (fitter, or better rested)" if good else " (tired, ill or stressed shows here first)"}.get(metric, "")
        out.append({"factor": f"trend:{metric}", "kind": "trend", "good": good, "size": abs(change) / before,
                    "text": f"{label} is {'up' if change > 0 else 'down'} {said} on the month before{why}."})
    return out


def compute(siris: "SirisAI", now: datetime | None = None, nights: int = 60) -> list[dict[str, Any]]:
    on = overview.today(siris) if now is None else now.astimezone(_zone(siris)).date()
    from app.health.sleep_factors import clear_of_chance

    nightly = _nightly(siris, on, nights)
    found = []
    for factor, text in FACTOR_TEXT.items():
        yes = [n["sleep"] for n in nightly.values() if factor in n["factors"]]
        no = [n["sleep"] for n in nightly.values() if factor not in n["factors"] and factor not in n["unknown"]]
        if len(yes) < MIN_NIGHTS or len(no) < MIN_NIGHTS:
            continue
        diff = round((mean(yes) - mean(no)) * 60)
        if abs(diff) < MIN_MINUTES or not clear_of_chance(yes, no):   # 4.122.0: nights differ by this much anyway
            continue
        found.append({
            "factor": factor, "minutes": diff, "nights_with": len(yes), "nights_without": len(no), "kind": "sleep", "good": diff > 0,
            "text": f"After {text} you sleep {abs(diff)} minutes {'less' if diff < 0 else 'more'} ({len(yes)} nights vs {len(no)}).",
        })
    found.sort(key=lambda f: f["minutes"])
    # 6.78: the next morning's HRV and resting heart rate after each, and the month's trends.
    found += sorted(_recovery(nightly), key=lambda f: -f["size"])[:4]
    found += _trends(siris, on)
    try:  # 4.78.0: what the tape says that the scales don't
        from app.health import body

        found += body.findings(siris, on)
    except Exception:  # noqa: BLE001 - never at the cost of the rest
        logger.debug("No body measurement insight", exc_info=True)
    for f in found:
        f.pop("size", None)
    siris.state.set(INSIGHTS_KEY, {"at": datetime.now(UTC).isoformat(), "insights": found})
    return found


def current(siris: "SirisAI") -> list[dict[str, Any]]:
    return list((siris.state.get(INSIGHTS_KEY) or {}).get("insights") or [])


# -- bedtime -------------------------------------------------------------------------------


def bedtime(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any] | None:
    now = now or datetime.now(UTC)
    zone = _zone(siris)
    local = now.astimezone(zone)
    on = local.date()
    data = overview.days(siris, on, 30)
    if not any(m.get("sleep_hours") for m in data.values()):
        return None
    from app.health import sleep_debt

    sleep = scores.sleep(data, siris.health.sleep_times((on - timedelta(days=40)).isoformat()), on, rule=sleep_debt.rule(siris))
    wakes = []
    for night in sleep["nights"]:
        end = _parse(night.get("end"))
        if end:
            end = end.astimezone(zone) if end.tzinfo else end
            wakes.append(end.hour * 60 + end.minute)
    usual = int(median(wakes)) if wakes else 7 * 60
    tomorrow = on + timedelta(days=1)
    wake = datetime.combine(tomorrow, time(usual // 60, usual % 60), zone)
    because = "your usual wake-up"
    if siris.calendar is not None:
        lo, hi = datetime.combine(tomorrow, time(4), zone), datetime.combine(tomorrow, time(12), zone)

        def _local(e: dict[str, Any]) -> datetime | None:
            t = _parse(e.get("start")) if len(str(e.get("start") or "")) > 10 else None
            return (t.astimezone(zone) if t.tzinfo else t.replace(tzinfo=zone)) if t else None

        try:
            # Only what *starts* tomorrow morning (4.04): a trip that began today
            # and runs into tomorrow overlaps the window too, and set "bed by 07:28".
            first = next((e for e in sorted(siris.calendar.events_between(lo, hi), key=lambda e: str(e.get("start") or ""))
                          if (t := _local(e)) and lo <= t < hi), None)
        except Exception:  # noqa: BLE001
            first = None
        if first:
            start = _local(first)
            needed = start - timedelta(minutes=siris.settings.health_morning_buffer_minutes) if start else None
            if needed and needed < wake:
                wake, because = needed, f"{first.get('summary') or 'your first event'} at {start:%H:%M}"
    from app.health import sleep_plan

    planned = sleep_plan.tonight(siris, on, wake if because != "your usual wake-up" else None)
    if planned is not None:  # 4.49: the 8-hour plan's lights-out, unless something early tomorrow needs it sooner
        p, bed = planned["plan"], planned["at"]
        moved = because != "your usual wake-up" and bed.strftime("%H:%M") != p["bed"]
        text = (f"Lights out {bed:%H:%M} for {p['target_h']:g} h before {because} ({wake:%H:%M})." if moved else p["text"])
        return {"bedtime": bed.strftime("%H:%M"), "bedtime_at": bed.isoformat(), "wake": wake.strftime("%H:%M") if moved else p["wake"],
                "sleep_target_h": p["target_h"], "debt_7d": sleep["debt_7d"], "debt_h": sleep["debt_h"], "because": because if moved else "your 8-hour plan",
                "text": text, "plan": True, "caffeine_by": p["caffeine_by"]}
    extra = min(1.0, (sleep["debt_h"] or 0) / scores.DEBT_SIGNIFICANT_H) / 2  # 4.60: from the hours owed
    target = sleep["need"] + extra
    bed = wake - timedelta(hours=target, minutes=15)
    return {
        "bedtime": bed.strftime("%H:%M"), "bedtime_at": bed.isoformat(), "wake": wake.strftime("%H:%M"),
        "sleep_target_h": round(target, 2), "debt_7d": sleep["debt_7d"], "debt_h": sleep["debt_h"], "because": because,
        "text": f"Bed by {bed:%H:%M} for {target:.1f} h before {because} ({wake:%H:%M})"
        + (f", catching up {extra * 60:.0f} min of your sleep debt." if extra >= 0.1 else "."),
    }


def wind_down_check(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any] | None:
    mode = siris.settings.health_wind_down
    if mode == "off":
        return None
    now = now or datetime.now(UTC)
    local = now.astimezone(_zone(siris))
    local_day = local.date().isoformat()
    done = siris.state.get(WIND_DOWN_KEY) or {}
    _expire_wind_down(siris, done, now)
    tonight = done.get("plan") or {}
    if tonight.get("plan") and tonight.get("bedtime_at") and done.get("day"):
        # 4.50: lights out and its follow-ups run on past midnight, still tonight's.
        bed = datetime.fromisoformat(tonight["bedtime_at"])
        if bed <= now < bed + timedelta(hours=2):
            return _nag(siris, done, tonight, now) if done.get("sent") else _lights_out(siris, tonight, now, done["day"], mode)
    if local.hour < 17:
        return None
    if done.get("day") == local_day and done.get("sent"):
        plan = done.get("plan") or {}
        return _nag(siris, done, plan, now) if plan.get("plan") else None
    if done.get("day") == local_day:
        plan = done.get("plan")  # worked out once an evening, not every tick
    else:
        plan = bedtime(siris, now)
        siris.state.set(WIND_DOWN_KEY, {"day": local_day, "plan": plan, "sent": False})
    if not plan:
        return None
    if plan.get("plan"):
        return _lights_out(siris, plan, now, local_day, mode)
    at = datetime.fromisoformat(plan["bedtime_at"]) - timedelta(minutes=siris.settings.health_wind_down_minutes)
    if not (at <= now < at + timedelta(minutes=30)):
        return None
    siris.state.set(WIND_DOWN_KEY, {"day": local_day, "plan": plan, "sent": True})
    if mode == "auto" and siris.tools.get("run_protocol") is not None:
        siris.run_tool("run_protocol", {"name": "wind_down"}, confirmed=True, trigger="health: wind-down time (SIRISAI_HEALTH_WIND_DOWN=auto)")
        _push(siris, "Time to wind down", plan["text"] + " Lights dimmed.")
        return {"ran": True, **plan}
    actions = [action("dismiss", "Not tonight")]
    if siris.tools.get("run_protocol") is not None:
        actions.insert(0, action("wind_down", "Wind down", "primary"))
    siris.attention.raise_item(f"health:wind-down:{local_day}", "suggestion", "Time to wind down", source="health", severity="info",
                               body=plan["text"], actions=actions)
    _push(siris, "Time to wind down", plan["text"])
    return {"offered": True, **plan}


def still_up(siris: "SirisAI") -> bool | None:
    """4.49: anything on that says you're still up (a light, or a TV or speaker playing), from Home Assistant. None
    when Home Assistant can't say."""
    ha = getattr(siris, "_home_assistant_client", None)
    if ha is None:
        return None
    try:
        states = ha.list_states()
    except Exception:  # noqa: BLE001
        return None
    for s in states:
        eid, state = str(s.get("entity_id") or ""), str(s.get("state") or "")
        if eid.startswith("light.") and state == "on":
            return True
        if eid.startswith("media_player.") and state in ("playing", "on"):
            return True
    return False


def _lights_out(siris: "SirisAI", plan: dict[str, Any], now: datetime, local_day: str, mode: str) -> dict[str, Any] | None:
    """4.49: one cue at lights-out, in place of winding down before it: only while you're clearly still up (when Home
    Assistant can say), never the next day, and nothing to ask SirisAI about."""
    at = datetime.fromisoformat(plan["bedtime_at"])
    if not (at <= now < at + timedelta(minutes=30)):
        return None
    up = still_up(siris)
    if up is False:
        siris.state.set(WIND_DOWN_KEY, {"day": local_day, "plan": plan, "sent": True, "skipped": "nothing on"})
        return None
    siris.state.set(WIND_DOWN_KEY, {"day": local_day, "plan": plan, "sent": True, "up": up})
    body = f"{plan['sleep_target_h']:g} hours needs lights out now ({plan['bedtime']})."
    if mode == "auto" and siris.tools.get("run_protocol") is not None:
        try:
            siris.run_tool("run_protocol", {"name": "wind_down"}, confirmed=True, trigger="health: lights out (SIRISAI_HEALTH_WIND_DOWN=auto)")
            body += " Lights dimmed."
        except Exception:  # noqa: BLE001
            pass
    # 4.50: "attention", so SirisOS pushes it to the phone (its iPhone app or web push, whichever is on) as a bedtime
    # nudge it never holds for "asleep". Not through ntfy as well: once is enough, and ntfy holds it in quiet hours.
    siris.attention.raise_item(f"health:wind-down:{local_day}", "suggestion", "Lights out", source="health", severity="attention",
                               body=body, actions=[action("going_now", "Going now")])
    return {"lights_out": True, **plan}


def _nag(siris: "SirisAI", done: dict[str, Any], plan: dict[str, Any], now: datetime) -> dict[str, Any] | None:
    """4.50: still up after lights out: a follow-up every 20 minutes, different each time, until the lights go off, you
    tap "Going now", or the last one. With Home Assistant unable to say, one follow-up at most."""
    from app.health import bedtime_nags

    if siris.settings.health_bedtime_nags == "off":
        return None
    n = bedtime_nags.due(done, plan, now)
    if n is None:
        return None
    up = still_up(siris)
    day = done["day"]
    if up is False:  # everything's off: in bed. Goodnight, and no more.
        siris.state.set(WIND_DOWN_KEY, {**done, "stopped": "lights off"})
        siris.attention.resolve_key(_nag_key(day, int(done.get("nags") or 0)), "Lights off")
        return None
    if up is None and n > 1:
        return None
    key, text = bedtime_nags.pick(siris, n, bedtime_nags.facts(siris, plan, now, _zone(siris)))
    siris.state.set(WIND_DOWN_KEY, {**done, "nags": n, "last_nag": key})
    title = "Bed now" if n >= bedtime_nags.NAG_MOST else "Still up?"
    # A card of its own each time (SirisOS pushes each new one once), the last one closed.
    siris.attention.resolve_key(_nag_key(day, n - 1), "Followed up")
    siris.attention.raise_item(_nag_key(day, n), "suggestion", title, source="health", severity="attention",
                               body=text, actions=[action("going_now", "Going now")])
    return {"nag": n, "line": key, "text": text}


def _nag_key(day: str, n: int) -> str:
    return f"health:wind-down:{day}" if n <= 0 else f"health:wind-down:{day}:{n}"


def _going_now(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
    """4.50: "Going now": no more nudges tonight."""
    done = siris.state.get(WIND_DOWN_KEY) or {}
    siris.state.set(WIND_DOWN_KEY, {**done, "stopped": "going now"})
    for n in range(0, int(done.get("nags") or 0) + 1):
        if done.get("day"):
            siris.attention.resolve_key(_nag_key(done["day"], n), "Going now")
    return None, "Goodnight."


def _expire_wind_down(siris: "SirisAI", done: dict[str, Any], now: datetime) -> None:
    """4.48.1: the wind-down card goes once bedtime's passed. It stayed open until it was tapped, so the next morning
    still said "Time to wind down"."""
    day = done.get("day")
    plan = done.get("plan") or {}
    if not day or done.get("expired"):
        return
    try:
        bed = datetime.fromisoformat(plan["bedtime_at"]) if plan.get("bedtime_at") else None
    except ValueError:
        bed = None
    if bed is not None and plan.get("plan"):
        bed += timedelta(hours=2)  # 4.49: the lights-out cue comes at lights-out; 4.50: its follow-ups run 80 minutes
    passed = now >= bed if bed is not None else now.astimezone(_zone(siris)).date().isoformat() > day
    if not passed:
        return
    siris.attention.resolve_key(f"health:wind-down:{day}", "Bedtime passed")
    for n in range(1, int(done.get("nags") or 0) + 1):  # 4.50: and the follow-ups
        siris.attention.resolve_key(f"health:wind-down:{day}:{n}", "Bedtime passed")
    siris.state.set(WIND_DOWN_KEY, {**done, "expired": True})


def _wind_down(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
    """Dim the lights that are on to a third, and the reminder. 4.48.1: never an error: when Home Assistant can't be
    reached the card still closes, saying the lights weren't dimmed. A failure became a "That didn't work" card that
    offered Ask SirisAI, which can't dim the lights either."""
    from app.protocols.service import summary

    try:
        result = siris.run_tool("run_protocol", {"name": "wind_down"}, confirmed=True, trigger=trigger)
    except Exception as exc:  # noqa: BLE001
        logger.info("Wind down failed: %s", exc)
        return None, "Winding down. The lights couldn't be dimmed: Home Assistant didn't answer."
    steps = (result or {}).get("steps") if isinstance(result, dict) else None
    if steps and all(s.get("status") == "error" for s in steps):
        return result, "Winding down. The lights couldn't be dimmed: Home Assistant didn't answer."
    note = summary(result) if isinstance(result, dict) else ""
    # "Done, except dim the lights that are on: Home Assistant couldn't be reached." Still counts as winding down.
    return result, f"Winding down. {note}".strip() if note else "Winding down"


# -- goals ---------------------------------------------------------------------------------

GOAL_METRICS = {"running_km": "km run", "walk_run_km": "km walked or run", "exercise_minutes": "minutes of exercise",
                "steps": "steps", "active_energy_kcal": "kcal of active energy", "mindful_minutes": "mindful minutes"}


def set_goal(siris: "SirisAI", metric: str, target: float, start: str, end: str, title: str | None = None) -> dict[str, Any]:
    if metric not in GOAL_METRICS:
        raise ValueError(f"A goal can track one of: {', '.join(GOAL_METRICS)}")
    date.fromisoformat(start), date.fromisoformat(end)
    title = title or f"{target:,.0f} {GOAL_METRICS[metric]} by {end}"  # 4.42: kcal, as kept
    goal = siris.goals.create_goal(title, [f"Tracked from health data ({metric}), {start} to {end}"])
    goals = dict(siris.state.get(GOALS_KEY) or {})
    goals[str(goal["id"])] = {"metric": metric, "target": target, "start": start, "end": end, "title": title}
    siris.state.set(GOALS_KEY, goals)
    return {"goal_id": goal["id"], **goals[str(goal["id"])], **progress_for(siris, goals[str(goal["id"])])}


def progress_for(siris: "SirisAI", g: dict[str, Any], on: date | None = None) -> dict[str, Any]:
    on = on or overview.today(siris)
    start, end = date.fromisoformat(g["start"]), date.fromisoformat(g["end"])
    done = sum(v for d, v in siris.health.series(g["metric"], g["start"]) if d <= min(on, end).isoformat())
    span = max(1, (end - start).days + 1)
    elapsed = min(span, max(0, (on - start).days + 1))
    expected = g["target"] * elapsed / span
    left_days = max(0, (end - on).days)
    return {"done": round(done, 1), "expected_by_now": round(expected, 1), "percent": round(done / g["target"] * 100, 1) if g["target"] else None,
            "on_pace": done >= expected, "needed_per_week": round((g["target"] - done) / max(1, left_days) * 7, 1) if left_days else None}


def goals_progress(siris: "SirisAI") -> list[dict[str, Any]]:
    out = []
    for goal_id, g in (siris.state.get(GOALS_KEY) or {}).items():
        g = dict(g)
        if g.get("metric") == "active_energy_kcal" and " kJ of active energy" in str(g.get("title") or ""):  # 4.42: titled in kJ before
            g["title"] = f"{g['target']:,.0f} {GOAL_METRICS['active_energy_kcal']} by {g['end']}"
        out.append({"goal_id": int(goal_id), **g, **progress_for(siris, g)})
    return out


def remove_goal(siris: "SirisAI", goal_id: int) -> dict[str, Any]:
    """4.42: stop tracking a health goal (SirisOS's Remove on Health's Goals). Its goal is marked abandoned, not
    deleted, and its weekly progress card is closed."""
    goals = dict(siris.state.get(GOALS_KEY) or {})
    gone = goals.pop(str(int(goal_id)), None)
    if gone is None:
        raise ValueError("There's no health goal with that id.")
    siris.state.set(GOALS_KEY, goals)
    try:
        siris.goals.update_goal_status(int(goal_id), "abandoned")
    except Exception:  # noqa: BLE001 - the tracking is what matters
        pass
    try:
        siris.attention.resolve_key(f"health:goal:{int(goal_id)}", "Goal removed")
    except Exception:  # noqa: BLE001
        pass
    return {"removed": int(goal_id), "title": gone.get("title")}


# -- weekly --------------------------------------------------------------------------------


def weekly(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any]:
    """Refresh the sleep insights and post goal progress."""
    found = compute(siris, now)
    goals = goals_progress(siris)
    for g in goals:
        pace = "on pace" if g["on_pace"] else f"behind: {g['needed_per_week']:,.0f} {GOAL_METRICS[g['metric']]} a week to make it" if g["needed_per_week"] else "behind"
        siris.attention.raise_item(f"health:goal:{g['goal_id']}", "notice", f"{g['title']}: {g['done']:,.0f} so far, {pace}", source="health",
                                   severity="info", body=f"{g['percent']}% done; by now you'd want {g['expected_by_now']:,.0f}.")
    from app.health import tag_lessons

    if learned := tag_lessons.news(siris):   # 4.122.0: what your tags made clear, each once
        siris.attention.raise_item(f"health:tag:{learned['tag']}", "notice", f"Learned from your sleep tags: {learned['text']}", source="health",
                                   severity="info", body="A pattern in your nights, not proof of cause. Ask \"what affects my sleep?\" for the rest.")
    return {"insights": found, "goals": goals, "learned": learned}


def _push(siris: "SirisAI", title: str, message: str) -> None:
    if siris.tools.get("notify") is None:
        return
    try:
        siris.run_tool("notify", {"title": title, "message": message}, trigger="health: insight")
    except Exception:  # noqa: BLE001
        logger.exception("Health push failed")


register_action("health", "block", _block_evening)
register_action("health", "wind_down", _wind_down)
register_action("health", "going_now", _going_now)


# -- what changed (4.17) ---------------------------------------------------------------------


def explain(siris: "SirisAI", on: date | None = None, days: int = 7) -> dict[str, Any]:
    """Why readiness was low: each of the last `days` mornings' kept score,
    and for the low ones (Recover, or under 50) what pulled it down (its
    weakest contributors) and what the evening before had (a late workout or
    meeting, caffeine, a drink, a warm bedroom, late TV, a hard day's strain)."""
    from app.health import strain as strain_mod

    on = on or overview.today(siris)
    data = overview.days(siris, on, days + 40)
    evenings = _nightly(siris, on + timedelta(days=1), days + 1)
    hist = siris.health.workouts((on - timedelta(days=days + 1)).isoformat())
    hr_max = strain_mod.max_hr(siris, hist)
    mornings = []
    for i in range(days - 1, -1, -1):
        d = on - timedelta(days=i)
        r = overview.morning_readiness(siris, d, overview.days(siris, d, 40))
        if not r:
            continue
        entry: dict[str, Any] = {"date": d.isoformat(), "score": r.get("score"), "band": r.get("band")}
        if r.get("band") == "Recover" or (r.get("score") or 100) < 50:
            entry["why"] = [c["text"] for c in (r.get("contributors") or []) if c.get("score", 100) < 50][:3]
            before = (d - timedelta(days=1)).isoformat()
            factors = sorted(FACTOR_TEXT[f] for f in (evenings.get(before) or {}).get("factors") or set())
            day_strain, _ = strain_mod.day_strain(strain_mod.without_doubles([w for w in hist if w["date"] == before]), {}, hr_max)
            if day_strain >= 14:
                factors.append(f"a hard day (strain {day_strain:g})")
            entry["evening_before"] = factors
        mornings.append(entry)
    scores = [m["score"] for m in mornings if m["score"] is not None]
    low = [m for m in mornings if "why" in m]
    lines = []
    if scores:
        lines.append(f"Readiness averaged {mean(scores):.0f} over the last {len(scores)} mornings.")
    for m in low:
        day = date.fromisoformat(m["date"]).strftime("%A")
        bits = "; ".join(m["why"]) or "several things a little under your usual"
        lines.append(f"{day} was {m['score']} ({m['band']}): {bits}." + (f" The evening before had {', '.join(m['evening_before'])}." if m["evening_before"] else ""))
    if scores and not low:
        lines.append("No low mornings: nothing to explain.")
    common = {}
    for m in low:
        for f in m["evening_before"]:
            common[f] = common.get(f, 0) + 1
    fine = [(evenings.get((date.fromisoformat(m["date"]) - timedelta(days=1)).isoformat()) or {}).get("factors") or set() for m in mornings if "why" not in m]
    # 4.123.0: not what came before the good mornings as often
    common = {f: n for f, n in common.items() if not fine or f not in FACTOR_TEXT.values() or n / len(low) > sum(f in {FACTOR_TEXT[x] for x in had} for had in fine) / len(fine)}
    if (top := max(common.items(), key=lambda t: t[1], default=None)) and top[1] >= 2:
        lines.append(f"{top[0][0].upper() + top[0][1:]} came before {top[1]} of the low mornings.")
    return {"text": " ".join(lines) or "Not enough readiness history yet.", "mornings": mornings}


def monthly(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any]:
    """The month's training and health (4.17), in the attention feed
    on the 1st: readiness, sleep, workouts, the weight trend, and
    SirisGym's lifts and measurements. Kept on this server, like the weekly one."""
    from app.health import gym

    today = overview.today(siris) if now is None else now.astimezone(_zone(siris)).date()
    last = today.replace(day=1) - timedelta(days=1)
    first = last.replace(day=1)
    days = [(first + timedelta(days=i)) for i in range((last - first).days + 1)]
    data = overview.days(siris, last, len(days) + 1)
    lines = []
    ready = [r["score"] for d in days if (r := overview.morning_readiness(siris, d, overview.days(siris, d, 40))) and r.get("score") is not None]
    if ready:
        lines.append(f"- Readiness averaged {mean(ready):.0f} (lowest {min(ready)}, highest {max(ready)})")
    sleeps = [data[d.isoformat()]["sleep_hours"] for d in days if (data.get(d.isoformat()) or {}).get("sleep_hours")]
    if sleeps:
        lines.append(f"- Slept {mean(sleeps):.1f} h a night over {len(sleeps)} nights")
    workouts = [w for w in siris.health.workouts(first.isoformat()) if w["date"] <= last.isoformat()]
    if workouts:
        lines.append(f"- {len(workouts)} workouts, {sum(w['minutes'] or 0 for w in workouts):.0f} min"
                     + (f", {sum(w['km'] or 0 for w in workouts):.1f} km" if any(w["km"] for w in workouts) else ""))
    weights = [(d.isoformat(), data[d.isoformat()]["weight_kg"]) for d in days if (data.get(d.isoformat()) or {}).get("weight_kg")]
    if len(weights) >= 2:
        lines.append(f"- Weight {weights[0][1]:.1f} → {weights[-1][1]:.1f} kg ({weights[-1][1] - weights[0][1]:+.1f})")
    g = gym.latest(siris)
    if g:
        for name, lift in list((g.get("lifts") or {}).items())[:4]:
            pts = [p for p in lift.get("last") or [] if p.get("date", "") <= last.isoformat()]
            if pts:
                lines.append(f"- {name}: estimated 1RM {pts[-1]['e1rm']:g} kg (best {lift.get('best'):g})")
        from app.health import body

        if measured := body.month_line(g, first, last):
            lines.append(measured)
    try:  # 6.58: the month's workouts from SirisGym itself, set by set
        from app.health import gym_week

        training = gym_week.month_training(siris, first, last)
        if training:
            lines += training["lines"]
    except Exception:  # noqa: BLE001
        logger.debug("No SirisGym detail for the monthly report", exc_info=True)
    if not lines:
        return {"skipped": "no health data last month"}
    # 4.58: only the attention feed, where SirisOS shows it. Siris doesn't get a copy: the data is all in Health.
    siris.attention.raise_item(f"health:monthly:{first:%Y-%m}", "notice", f"Your {first:%B} in training and health",
                               source="health-monthly", severity="info", body="\n".join(lines))
    return {"reported": "feed", "month": first.strftime("%Y-%m"), "lines": len(lines)}
