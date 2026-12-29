"""Everything the Health section shows, worked out in one place (SirisAI
3.51): readiness (kept as it was each morning, 3.62), energy (3.62), sleep, activity and load, vitals, the weight trend, the
getting-sick warning, recent notes, and how the imports are doing. SirisOS
shows this (GET /siris/hub/v1/health/overview); chat and voice read it
through health_overview."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock
from app.core.user_context import get_current_user_id
from app.health import battery, logged, scores, sleep_debt, strain

if TYPE_CHECKING:
    from app.core.siris import SirisAI

IMPORTS_KEY = "health_imports"
LATEST_LOCK_HOUR = 14
HISTORY_DAYS = 90


FULL_NIGHT_H = 3.0  # 4.53.1: less than this is a night still coming in (a sync just after midnight), not the night


def night_changed(kept: dict[str, Any], data: scores.Days, on: date) -> bool:
    """4.53.1: last night's sleep or overnight HRV isn't what a kept morning was worked out from: the night arrived
    late, or was sent again. Daytime HRV, a workout or a nap never move these. The same rule as SETSTRA's
    `Readiness.nightChanged`."""
    m = data.get(on.isoformat()) or {}
    parts = {c.get("key"): c for c in kept.get("contributors") or []}
    sleep, was = m.get("sleep_hours"), (parts.get("sleep_hours") or {}).get("value")
    if sleep is not None and (was is None or abs(round(float(sleep), 1) - float(was)) > 0.01):
        return True
    hrv, p = m.get("hrv_overnight"), parts.get("heart_rate_variability")
    if hrv is not None and scores.baseline(data, "hrv_overnight", on):
        if p is None or not str(p.get("text") or "").startswith("Overnight HRV") or p.get("value") != round(float(hrv)):
            return True
    return False


def morning_readiness(siris: "SirisAI", on: date, data: scores.Days, now: datetime | None = None) -> dict[str, Any] | None:
    """A morning's readiness with what you logged on top (4.86.0, `logged`): drinks, how rested you feel, a symptom.
    Those count whenever they're logged; the night underneath is kept (`night_readiness`)."""
    ready = night_readiness(siris, on, data, now)
    if not ready:
        return None
    ready = logged.on_top(siris, {on.isoformat(): ready})[on.isoformat()]
    return {**ready, "without_sleep": _without_sleep(siris, ready, on, data, now)} if unslept(ready) else ready


NO_SLEEP = "Without last night's sleep"


def unslept(ready: dict[str, Any]) -> bool:
    """A score with no sleep in it: the Watch wasn't worn, or the night isn't in yet. My SETSTRA's say so by their
    parts too; one it sent without any parts can't be told, so it isn't labelled."""
    parts = ready.get("contributors") or []
    return bool(parts) and not any(p.get("key") == "sleep_hours" and p.get("value") is not None for p in parts)


def _without_sleep(siris: "SirisAI", ready: dict[str, Any], on: date, data: scores.Days, now: datetime | None) -> dict[str, Any]:
    """The label for such a score, and why in a sentence. The score itself is left as it is."""
    now = now or clock.now_local(siris.settings.timezone).replace(tzinfo=None)
    waiting = now.date() == on and now.hour < LATEST_LOCK_HOUR
    if (data.get(on.isoformat()) or {}).get("sleep_hours"):
        text = "Readiness was worked out before last night's sleep came in."
    elif waiting:
        text = "Last night's sleep isn't in yet, so readiness is worked out without it."
    else:
        text = "No sleep was recorded last night, so readiness is worked out without it."
    if older := ready.get("day_before"):
        named = " and ".join(older)
        text += f" {named[0].upper() + named[1:]} {'are' if len(older) > 1 else 'is'} from the day before."
    return {"label": NO_SLEEP, "text": text, "waiting": waiting}


def spoken_label(ready: dict[str, Any]) -> str:
    """" Last night's sleep isn't in yet...", to go after a score that's said or written out; "" for any other."""
    return f" {ready['without_sleep']['text']}" if ready.get("without_sleep") else ""


def night_readiness(siris: "SirisAI", on: date, data: scores.Days, now: datetime | None = None) -> dict[str, Any] | None:
    """Readiness, kept once the morning is over (3.62). It's worked out live
    until the night is in (at least FULL_NIGHT_H of today's sleep has arrived) and it's past
    SIRISAI_HEALTH_READINESS_LOCK_HOUR, or until 2pm whatever's arrived;
    from then on the kept one is returned, so daytime HRV, a workout or a
    nap don't move it. Past days are kept the first time they're asked for.
    4.53.1: a kept morning is worked out again when last night's sleep or overnight HRV changes (`night_changed`):
    one kept from a sync that had only the first 20 minutes of the night said "Slept 0.3 h" all day."""
    now = now or clock.now_local(siris.settings.timezone).replace(tzinfo=None)
    rescore_once(siris)
    if (theirs := app_morning(siris, on)) is not None:  # 4.63: My SETSTRA's own, so the two never differ
        return theirs
    key = f"health_readiness:{get_current_user_id()}"
    kept = dict(siris.state.get(key) or {})
    mine = kept.get(on.isoformat())
    rule = sleep_debt.rule(siris)
    if mine is not None:
        if not night_changed(mine, data, on):
            return mine
        live = scores.readiness(data, on, rule)
        if live is None:
            return mine
        kept[on.isoformat()] = {**live, "locked": True, "locked_at": mine.get("locked_at"), "rules": RULES}
        siris.state.set(key, kept)
        return kept[on.isoformat()]
    live = scores.readiness(data, on, rule)
    night_in = float((data.get(on.isoformat()) or {}).get("sleep_hours") or 0) >= FULL_NIGHT_H
    hour = now.hour if now.date() == on else 24 if now.date() > on else -1
    if live is None or not (hour >= LATEST_LOCK_HOUR or (night_in and hour >= siris.settings.health_readiness_lock_hour)):
        return {**live, "locked": False, "locked_at": None} if live else None
    kept[on.isoformat()] = {**live, "locked": True, "locked_at": now.isoformat(timespec="minutes"), "rules": RULES}
    for day in sorted(kept)[:-120]:
        kept.pop(day)
    siris.state.set(key, kept)
    return kept[on.isoformat()]


RULES = 8  # 4.86.0: HRV over the week, how restful the night was, three days of training, and what you log on top; 4.66.3: this morning's is scored again too when the rules change (it kept 4.63's old score all day); 4.63: sleep against the target set in Health, and any sleep debt takes points off; 4.52: sleep worked out as My SETSTRA does; 4.53: sleep debt; 4.53.1: mornings kept from part of a night; 4.60: sleep debt as hours owed; kept mornings from before are scored again
READINESS_INPUTS = ("sleep_hours", "hrv_overnight", "heart_rate_variability", "resting_heart_rate", "respiratory_rate",
                    "wrist_temperature", "blood_oxygen", "exercise_minutes", "sleep_awake_h", "sleep_wakeups", "sleep_deep_h")


def rescore(siris: "SirisAI", since: str | None = None, include_today: bool = False) -> int:
    """Score the kept mornings again from what's on file now (4.52), from `since` on (every one without it), keeping
    when each was kept; this morning's only with `include_today`. Readiness is the same rule in SirisAI and My SETSTRA; when the figures it's worked out from
    change (sleep now counted as My SETSTRA counts it, or a day sent again), the history follows them, so the trend
    lines up with the app's. `include_today` scores this morning's again too (the rules or the sleep target changed).
    Returns how many changed."""
    key = f"health_readiness:{get_current_user_id()}"
    kept = dict(siris.state.get(key) or {})
    now = today(siris).isoformat()
    wanted = sorted(d for d in kept if (since is None or d >= since) and (d < now or (include_today and d == now)))
    if not wanted:
        return 0
    first, last = date.fromisoformat(wanted[0]), date.fromisoformat(wanted[-1])
    data = _with_training(siris, siris.health.days((first - timedelta(days=70)).isoformat(), last.isoformat()))
    changed, rule = 0, sleep_debt.rule(siris)
    for d in wanted:
        old = kept[d] if isinstance(kept[d], dict) else {}
        live = scores.readiness({k: v for k, v in data.items() if k <= d}, date.fromisoformat(d), rule)
        if live is None:
            continue
        new = {**live, "locked": True, "locked_at": old.get("locked_at"), "rules": RULES}
        if new.get("score") != old.get("score"):
            changed += 1
        kept[d] = new
    siris.state.set(key, kept)
    return changed


def rescore_all(siris: "SirisAI") -> int:
    """Every kept morning scored again, this morning's included (4.60): the sleep debt settings changed, so the whole
    readiness history follows them, in SirisOS and in My SETSTRA alike."""
    return rescore(siris, include_today=True)


def rescore_once(siris: "SirisAI") -> None:
    """The kept mornings scored again once by the current rules (4.52), this morning's included (4.66.3): it was left out
    at first, so on the day the rules changed Health still showed the old score."""
    flag = f"health_readiness_rules:{get_current_user_id()}"
    if siris.state.get(flag) == RULES:
        return
    rescore(siris, include_today=True)
    siris.state.set(flag, RULES)


def rescore_changed(siris: "SirisAI", before: scores.Days, after: scores.Days) -> int:
    """After an import (4.52): when a day's figures that readiness uses changed, the kept mornings from that day on are
    scored again (each morning compares with the 30 days before it)."""
    now = today(siris).isoformat()
    changed = sorted(d for d in after if d < now and any(abs(float((before.get(d) or {}).get(k) or 0) - float((after.get(d) or {}).get(k) or 0)) > 0.01
                                             for k in READINESS_INPUTS))
    count = rescore(siris, changed[0]) if changed else 0
    on = today(siris)
    if on.isoformat() in after:  # 4.53.1: this morning's too, when last night arrived late (`night_changed`)
        morning_readiness(siris, on, days(siris, on))
    return count


def recent_readiness(siris: "SirisAI", on: date, n: int = 5) -> list[dict[str, Any]]:
    """The kept readiness of the last n mornings, oldest first (4.06). 4.63: My SETSTRA's, where it sent them."""
    kept = kept_mornings(siris)
    days = [(on - timedelta(days=i)).isoformat() for i in range(n - 1, -1, -1)]
    return [{"date": d, "score": kept[d].get("score"), "band": kept[d].get("band"), **({"without_sleep": True} if unslept(kept[d]) else {})}
            for d in days if isinstance(kept.get(d), dict)]


def kept_mornings(siris: "SirisAI") -> dict[str, dict[str, Any]]:
    """Every kept morning by day, by the current rules (4.66.3: scored again first, whoever asks first)."""
    rescore_once(siris)
    return logged.on_top(siris, {**dict(siris.state.get(f"health_readiness:{get_current_user_id()}") or {}), **app_mornings(siris)})


# -- 4.63: My SETSTRA's own mornings. It reads Apple Health on the iPhone itself, a little differently from the import
# (HRV samples, when the night starts), so worked out twice the two could differ by a few points (91 and 93, Brad,
# 2026-12-21). It sends what it worked out instead (PUT /siris/hub/v1/health/readiness/app), and those are used here as
# they are: SirisOS, chat, the brief and My SETSTRA all show the same score. Days it hasn't sent are worked out here.

APP_KEY = "health_readiness_app"
# 4.86.0: My SETSTRA's `Readiness.rules` that are this module's RULES. Mornings an older app sent are by the old rule, so
# they're worked out here instead until the app's updated and sends them again.
APP_RULES = 7


def _app_key() -> str:
    return f"{APP_KEY}:{get_current_user_id()}"


def _from_app(day: dict[str, Any]) -> dict[str, Any] | None:
    """SETSTRA's `Readiness` (day, score, band, advice, early, parts, summary, flags) in this module's shape."""
    try:
        score = int(day["score"])
    except (KeyError, TypeError, ValueError):
        return None
    parts = []
    for p in day.get("parts") or []:
        if isinstance(p, dict) and p.get("key"):
            parts.append({"key": str(p["key"]), "label": str(p.get("label") or ""), "unit": str(p.get("unit") or ""),
                          "value": p.get("value"), "baseline": p.get("usual"), "score": p.get("score"), "text": str(p.get("text") or "")})
    return {"date": str(day.get("day")), "score": max(0, min(100, score)),
            "band": str(day.get("band") or ("Primed" if score >= 70 else "Steady" if score >= 45 else "Recover")),
            "advice": str(day.get("advice") or ""), "early": bool(day.get("early")), "contributors": parts,
            "summary": str(day.get("summary") or ""), "flags": [str(f) for f in day.get("flags") or []],
            "locked": True, "source": "My SETSTRA", "base": day.get("base"), "drop": day.get("drop")}


def keep_app_mornings(siris: "SirisAI", days: list[dict[str, Any]], signature: str, app_version: str = "",
                      rules: int | None = None) -> dict[str, Any]:
    """Keep the mornings My SETSTRA sent, replacing what it sent before for those days. They count only while they were
    scored by the sleep debt settings in use here (`signature`), which the two keep in step: a change scores everything
    again on both sides, and the app sends them again."""
    kept = dict(siris.state.get(_app_key()) or {})
    mornings = dict(kept.get("days") or {})
    took = 0
    for day in days:
        mine = _from_app(day) if isinstance(day, dict) else None
        if mine is None or not _is_day(mine["date"]):
            continue
        mornings[mine["date"]] = mine
        took += 1
    for d in sorted(mornings)[:-150]:
        mornings.pop(d)
    siris.state.set(_app_key(), {"days": mornings, "signature": signature, "app_version": app_version, "rules": rules,
                                 "at": datetime.now(UTC).isoformat(timespec="seconds")})
    return {"kept": took, "days": len(mornings), "used": signature == sleep_debt.rule(siris).signature and (rules or 0) >= APP_RULES}


def _is_day(text: str) -> bool:
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def app_mornings(siris: "SirisAI") -> dict[str, dict[str, Any]]:
    """The mornings My SETSTRA sent, by day, when they're by the sleep debt settings in use now. 4.66.3: one whose sleep
    was scored against something else (what you usually sleep, before 0.83) is worked out here instead, until the app
    sends it scored again."""
    kept = siris.state.get(_app_key()) or {}
    rule = sleep_debt.rule(siris)
    if not isinstance(kept, dict) or kept.get("signature") != rule.signature or (kept.get("rules") or 0) < APP_RULES:
        return {}
    return {d: m for d, m in (kept.get("days") or {}).items() if isinstance(m, dict) and _by_target(m, rule.target_h)}


def _by_target(morning: dict[str, Any], target_h: float) -> bool:
    for p in morning.get("contributors") or []:
        if p.get("key") == "sleep_hours" and p.get("baseline") is not None:
            return abs(float(p["baseline"]) - target_h) < 0.01
    return True


def app_morning(siris: "SirisAI", on: date) -> dict[str, Any] | None:
    return app_mornings(siris).get(on.isoformat())


def today(siris: "SirisAI") -> date:
    return clock.now_local(siris.settings.timezone).date()


def days(siris: "SirisAI", on: date, n: int = 70) -> scores.Days:
    return _with_training(siris, siris.health.days((on - timedelta(days=n)).isoformat(), on.isoformat()))


def _with_training(siris: "SirisAI", data: scores.Days) -> scores.Days:
    """Each day's `training_load` beside its figures: how hard its workouts were, by My SETSTRA's charge rule (battery)."""
    if not data:
        return data
    since, until = min(data), max(data)
    each: dict[str, list[dict[str, Any]]] = {}
    for w in siris.health.workouts(since):
        if w["date"] <= until:
            each.setdefault(w["date"], []).append(w)
    if not each:
        return data
    maximum = strain.max_hr(siris, [w for ws in each.values() for w in ws])
    return {**data, **{d: {**(data.get(d) or {}), "training_load": battery.training_load(ws, (data.get(d) or {}).get("resting_heart_rate"), maximum)}
                       for d, ws in each.items()}}


def note_import(siris: "SirisAI", source: str, result: dict[str, Any], meta: dict[str, Any] | None = None) -> None:
    """Keep when each source last sent, and (Health Auto Export, 4.03) what the
    export looked like, metrics and workouts separately, for setup_check."""
    kept = dict(siris.state.get(IMPORTS_KEY) or {})
    entry = {"at": datetime.now(UTC).isoformat(), "sent_on": clock.now_local(siris.settings.timezone).date().isoformat(),
             **{k: result.get(k) for k in ("days", "readings", "workouts")}, **(meta or {})}
    key = f"{source}:workouts" if meta and meta.get("kind") == "workouts" else source
    kept[key] = entry
    siris.state.set(IMPORTS_KEY, kept)


def imports(siris: "SirisAI") -> dict[str, Any]:
    return dict(siris.state.get(IMPORTS_KEY) or {})


def _factors(siris: "SirisAI") -> list[dict[str, Any]]:
    from app.health import insights

    try:
        return list(insights.current(siris) or [])
    except Exception:  # noqa: BLE001 - the report stands without them
        return []


def setup_check(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any]:
    """Is Health Auto Export set up the way SirisAI needs (4.03)? From what the
    last imports looked like: grouped by hour, sending whole days (the
    previous 7), and a workouts automation too. Each problem says which
    setting to change. 4.04: the date range to use is **Default** (all of
    yesterday plus today so far). "Previous 7 Days" means the seven *full*
    days before today, so today never arrived: no sleep, steps, strain or
    energy for today. An export sent today that stops at yesterday is
    flagged."""
    kept = imports(siris)
    hae = {k: v for k, v in kept.items() if k.startswith("health_auto_export")}
    metrics, workouts = hae.get("health_auto_export"), hae.get("health_auto_export:workouts")
    problems = []
    if not hae:
        return {"connected": False, "problems": ["Nothing from Health Auto Export yet: set up the automation (SirisOS → Training → Apple Health)."]}
    if metrics and metrics.get("aggregation") == "day":
        problems.append("Health metrics arrive grouped by day: set Time Grouping to Minutes (or Hours), so readiness can use your overnight HRV and energy can follow the day.")
    if metrics and metrics.get("last_day") and metrics.get("sent_on") and metrics["last_day"] < metrics["sent_on"]:
        problems.append("The last health export stopped at yesterday, so today's sleep, steps, strain and energy are missing: "
                        "set Date Range to Default (all of yesterday plus today so far). \"Previous 7 Days\" leaves today out.")
    elif metrics and metrics.get("days_covered") == 1 and (metrics.get("first_hour") or 0) >= 3:
        problems.append("The last health export only held part of today: set Date Range to Default (all of yesterday plus today so far), so each sync sends whole days.")
    if not workouts:
        problems.append("No workouts have arrived: add a second automation for Workouts (Date Range Default, hourly), or running km and strain won't count.")
    return {"connected": True, "metrics": metrics, "workouts": workouts, "problems": problems}


def build(siris: "SirisAI", on: date | None = None, now: datetime | None = None) -> dict[str, Any]:
    now = now or clock.now_local(siris.settings.timezone).replace(tzinfo=None)
    on = on or now.date()
    data = days(siris, on)
    ready = morning_readiness(siris, on, data, now)
    since = (on - timedelta(days=21)).isoformat()
    workouts = siris.health.workouts(since)
    today_m = data.get(on.isoformat()) or {}
    return {
        "today": on.isoformat(),
        "available": bool(data),
        "sources": {"days": len(data), "imports": imports(siris)},
        "readiness": ready,
        "readiness_recent": recent_readiness(siris, on),
        "readiness_history": recent_readiness(siris, on, HISTORY_DAYS),  # 4.44: SirisOS Health's trend graph
        "energy": battery.today(siris, ready, data, on, now) if on == now.date() else None,
        "strain": strain.build(siris, ready, on),
        "sleep": scores.sleep(data, siris.health.sleep_times((on - timedelta(days=40)).isoformat()), on, rule=sleep_debt.rule(siris)),
        "sleep_debt_settings": sleep_debt.settings(siris),  # 4.60
        "rested_learning": _safe_learning(siris, on),  # 4.63: how the scores line up with How rested you feel
        "tags": _safe_tags(siris, on),  # 4.63: yesterday's tags, for the morning card
        "sleep_week": scores.sleep_week(data, siris.health.sleep_times((on - timedelta(days=8)).isoformat()), on, _factors(siris),
                                        rule=sleep_debt.rule(siris)),
        "setup": setup_check(siris, now),
        "activity": {
            "steps": today_m.get("steps"), "active_energy_kcal": today_m.get("active_energy_kcal"),
            "exercise_minutes": today_m.get("exercise_minutes"), "stand_hours": today_m.get("stand_hours"),
            "load": scores.load(data, on),
            "exercise_series": scores.series(data, "exercise_minutes", on, 28),
            "steps_series": scores.series(data, "steps", on, 14),
            "workouts": workouts[:12],
        },
        "vitals": scores.vitals(data, on),
        "weight": scores.weight_trend(data, on, siris.settings.health_weight_goal_kg),
        "body": _safe_body(siris, on),  # 4.78.0: waist, arms and the rest, and goals for them
        "getting_sick": scores.getting_sick(data, on),
        "trends": scores.trends(data, on),
        "logged": {
            "water_ml": today_m.get("water_ml"), "caffeine_mg": today_m.get("caffeine_mg"),
            "alcohol_drinks": today_m.get("alcohol_drinks"), "mood": today_m.get("mood"),
            "notes": siris.health.notes((on - timedelta(days=7)).isoformat())[:20],
        },
    }


def _safe_learning(siris: "SirisAI", on: date) -> dict[str, Any] | None:
    from app.health import rested_learning

    try:
        return rested_learning.build(siris, on)
    except Exception:  # noqa: BLE001 - one section never blanks the page
        return None


def _safe_body(siris: "SirisAI", on: date) -> dict[str, Any] | None:
    from app.health import body

    try:
        return body.latest(siris, on)
    except Exception:  # noqa: BLE001 - one section never blanks the page
        return None


def _safe_tags(siris: "SirisAI", on: date) -> dict[str, Any] | None:
    from app.health import sleep_tags

    try:
        day = on - timedelta(days=1)
        return {"date": day.isoformat(), "tags": sleep_tags.for_day(siris, day)}
    except Exception:  # noqa: BLE001
        return None


def text(overview: dict[str, Any]) -> str:
    """A spoken-length summary (voice, and a privacy-safe chat answer)."""
    parts = []
    r = overview.get("readiness")
    if r:
        parts.append(f"Readiness {r['score']}, {r['band'].lower()}: {r['advice']}{spoken_label(r)}")
    st = overview.get("strain")
    if st:
        parts.append(f"Strain {st['today']} today, {st['status']} for a {st['target'][0]}-{st['target'][1]} target.")
    e = overview.get("energy")
    if e:
        parts.append(f"Energy is at {e['now']} (it started at {e['start']}). {e['summary']}")
    last = (overview.get("sleep") or {}).get("last_night")
    if last and last.get("hours"):
        score = overview["sleep"].get("score")
        parts.append(f"You slept {last['hours']:.1f} hours" + (f" (sleep score {score})" if score is not None else "") + ".")
    sick = overview.get("getting_sick")
    if sick:
        lead = "Early signs your body may be fighting something off" if sick.get("level") == "early" else "Your body may be fighting something off"
        parts.append(f"{lead}: " + ", ".join(sick["today"]) + ".")
    w = overview.get("weight")
    if w and w.get("per_week") is not None:
        parts.append(f"Weight trend {w['trend']:.1f} kg ({w['per_week']:+.1f} kg a week).")
    if overview.get("body") and overview.get("today"):
        from app.health import body

        if line := body.overview_line(overview["body"], date.fromisoformat(overview["today"])):
            parts.append(line)
    load = (overview.get("activity") or {}).get("load") or {}
    if load.get("zone"):
        parts.append(f"Training load is in the {load['zone']} zone.")
    return " ".join(parts) or "No health data yet: connect Health Auto Export (see SirisOS → Training → Apple Health)."


def check_stale(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any] | None:
    """'Health data has stopped arriving' when nothing new has come in for
    SIRISAI_HEALTH_STALE_HOURS (6 since 4.17; it was 36). Health Auto Export
    fails quietly (iOS stops background refresh, the phone stays locked, a key
    changes); this says so, and goes to the phone as a push through SirisOS's
    inbox. 4.17: it goes by Health Auto Export's own last import (SirisGym and
    Shortcuts don't count), only between 10am and 10pm (a phone asleep
    overnight is normal), and it also says when exports keep arriving without
    today in them (a Date Range that stops at yesterday). Each closes itself
    when data arrives again."""
    hours = siris.settings.health_stale_hours
    now = now or datetime.now(UTC)
    local = now.astimezone(clock.get_zone(siris.settings.timezone))
    awake = 10 <= local.hour < 22
    if not awake:   # the phone is asleep, so nothing's known: closing the card at ten each night made it a new one each morning
        return None
    hae = imports(siris).get("health_auto_export") or {}
    last = hae.get("at") or siris.health.last_day()
    wanted = []
    if hae.get("last_day") and hae["last_day"] < local.date().isoformat() and awake and hae.get("sent_on") == local.date().isoformat():
        wanted.append({
            "key": "health:today", "kind": "alert", "severity": "attention",
            "title": "Today's health data isn't arriving",
            "body": f"Health Auto Export is sending, but its last export only went up to {hae['last_day']}. In the app, set Date Range to Default "
                    "(all of yesterday plus today so far) on both automations.",
        })
    if hours and last and awake:
        age = (now - datetime.fromisoformat(last)).total_seconds() / 3600
        if age > hours:
            wanted.append({
                "key": "health:stale",
                "kind": "alert",
                "title": f"Health data hasn't arrived for {age / 24:.1f} days" if age >= 48 else f"Health data hasn't arrived for {age:.0f} hours",
                "body": "The last import was " + last[:16].replace("T", " ") + " UTC. Open Health Auto Export on the phone (it only sends while unlocked), "
                        "check its automation is enabled, and see SirisOS → Training → Apple Health for what the phone sent lately.",
                "severity": "attention",
            })
    siris.attention.sync("health-import", wanted, outcome="Health data is arriving again", now=now)
    return wanted[0] if wanted else None
