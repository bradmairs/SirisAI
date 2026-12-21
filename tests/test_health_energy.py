"""Readiness from the night, kept once the morning's over, and the day's energy (3.62)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.siris import SirisAI
from app.core.user_context import set_current_user_id
from app.db.models import HealthReading, HealthSample, HealthSleep, HealthWorkout
from app.db.session import SessionLocal
from app.health import auto_export, battery, overview, scores, strain

USER = "health-energy-user"
H = {"X-Siris-User": USER}
ON = date(2026, 10, 20)


@pytest.fixture(autouse=True)
def _clean(client: TestClient):
    with SessionLocal() as session:
        for model in (HealthReading, HealthSample, HealthSleep, HealthWorkout):
            session.query(model).filter(model.user_id == USER).delete(synchronize_session=False)
        session.commit()
    s = SirisAI(settings=Settings())
    for key in (f"health_readiness:{USER}", f"health_intraday:{USER}", overview.IMPORTS_KEY, f"gym_hr_history:{USER}"):
        s.state.delete(key)
    set_current_user_id(USER)
    yield
    set_current_user_id("default")


def _siris(**settings: Any) -> SirisAI:
    return SirisAI(settings=Settings(**{"timezone": "UTC", **settings}))


def _history(siris: SirisAI, nights: int = 14) -> None:
    for i in range(1, nights + 1):
        d = (ON - timedelta(days=i)).isoformat()
        siris.health.record({"sleep_hours": 7.5, "heart_rate_variability": 50, "hrv_overnight": 70, "resting_heart_rate": 55,
                             "exercise_minutes": 30}, d, USER, source="health_auto_export")


def _hae(hrv: list[tuple[str, float]], sleep: tuple[str, str] | None = ("2026-10-19 22:30:00 +1100", "2026-10-20 06:30:00 +1100"),
         hours: float = 7.6, extra: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    metrics: list[dict[str, Any]] = [{"name": "heart_rate_variability", "units": "ms", "data": [{"date": t, "qty": v} for t, v in hrv]}]
    if sleep:
        metrics.append({"name": "sleep_analysis", "units": "hr", "data": [
            {"date": "2026-10-20 00:00:00 +1100", "totalSleep": hours, "deep": 1.2, "rem": 1.6, "sleepStart": sleep[0], "sleepEnd": sleep[1]}]})
    return {"data": {"metrics": metrics + (extra or [])}}


def test_overnight_hrv_is_only_what_was_taken_asleep() -> None:
    parsed = auto_export.parse(_hae([("2026-10-19 23:30:00 +1100", 80), ("2026-10-20 03:00:00 +1100", 70),
                                     ("2026-10-20 17:00:00 +1100", 25)]))
    day = parsed["metrics"]["2026-10-20"]
    assert day["hrv_overnight"] == 75  # the 11:30pm reading belongs to the night that ended on the 20th
    assert parsed["intraday"]["2026-10-20"]["17"]["hrv"] == 25


def test_the_iphone_apps_own_overnight_hrv_stands_in_for_the_hourly_guess() -> None:
    """4.44: the SirisOS iPhone app works the night's HRV out from the readings taken asleep and sends it."""
    sent = {"name": "hrv_overnight", "units": "ms", "data": [{"date": "2026-10-20 00:00:00 +1100", "qty": 64}]}
    parsed = auto_export.parse(_hae([("2026-10-19 23:00:00 +1100", 80), ("2026-10-20 06:00:00 +1100", 30),
                                     ("2026-10-20 17:00:00 +1100", 25)], extra=[sent]))
    day = parsed["metrics"]["2026-10-20"]
    assert day["hrv_overnight"] == 64 and day["heart_rate_variability"] == 27.5
    assert parsed["intraday"]["2026-10-20"]["17"]["hrv"] == 25  # still read by the hour


def test_an_export_aggregated_by_day_has_no_overnight_or_hours() -> None:
    parsed = auto_export.parse(_hae([("2026-10-20 00:00:00 +1100", 60)]))
    assert "hrv_overnight" not in parsed["metrics"]["2026-10-20"] and parsed["intraday"] == {}


def test_readiness_uses_overnight_hrv_so_an_afternoon_workout_doesnt_move_it() -> None:
    siris = _siris()
    _history(siris)
    morning = auto_export.parse(_hae([("2026-10-20 03:00:00 +1100", 72)]))
    siris.health.store_parsed(morning, "health_auto_export", USER)
    first = scores.readiness(overview.days(siris, ON), ON)
    evening = auto_export.parse(_hae([("2026-10-20 03:00:00 +1100", 72), ("2026-10-20 16:00:00 +1100", 20), ("2026-10-20 17:00:00 +1100", 22)]))
    siris.health.store_parsed(evening, "health_auto_export", USER)
    later = scores.readiness(overview.days(siris, ON), ON)
    assert later["score"] == first["score"]
    assert any(c["text"].startswith("Overnight HRV 72") for c in later["contributors"])


def test_a_nap_or_a_partial_export_doesnt_replace_the_night() -> None:
    siris = _siris()
    siris.health.store_parsed(auto_export.parse(_hae([], hours=7.6)), "health_auto_export", USER)
    nap = auto_export.parse(_hae([], sleep=("2026-10-19 22:30:00 +1100", "2026-10-20 15:10:00 +1100"), hours=8.4))
    siris.health.store_parsed(nap, "health_auto_export", USER)
    tail = auto_export.parse(_hae([], sleep=("2026-10-20 03:00:00 +1100", "2026-10-20 06:30:00 +1100"), hours=3.5))
    siris.health.store_parsed(tail, "health_auto_export", USER)
    assert siris.health.days("2026-10-20")["2026-10-20"]["sleep_hours"] == 7.6
    # Sent mid-sleep first, then the whole night: the whole night wins.
    fuller = auto_export.parse(_hae([], sleep=("2026-10-19 22:30:00 +1100", "2026-10-20 07:15:00 +1100"), hours=8.2))
    siris.health.store_parsed(fuller, "health_auto_export", USER)
    assert siris.health.days("2026-10-20")["2026-10-20"]["sleep_hours"] == 8.2


def test_readiness_is_kept_once_the_morning_is_over() -> None:
    siris = _siris(health_readiness_lock_hour=10)
    _history(siris)
    siris.health.record({"sleep_hours": 7.5, "hrv_overnight": 72, "resting_heart_rate": 54}, ON.isoformat(), USER, source="health_auto_export")
    early = overview.morning_readiness(siris, ON, overview.days(siris, ON), datetime(2026, 10, 20, 8, 0))
    assert early["locked"] is False
    kept = overview.morning_readiness(siris, ON, overview.days(siris, ON), datetime(2026, 10, 20, 10, 5))
    assert kept["locked"] is True
    # The day's HRV, a hard afternoon and a nap don't move it (4.53.1: overnight HRV and last night's sleep do).
    siris.health.record({"heart_rate_variability": 20, "resting_heart_rate": 70, "exercise_minutes": 120}, ON.isoformat(), USER,
                        source="health_auto_export")
    after = overview.morning_readiness(siris, ON, overview.days(siris, ON), datetime(2026, 10, 20, 18, 0))
    assert after["score"] == kept["score"]


def test_the_overview_carries_90_mornings_of_kept_readiness_for_the_trend() -> None:
    """4.44: SirisOS Health draws the trend from readiness_history, oldest first."""
    siris = _siris()
    kept = {(ON - timedelta(days=i)).isoformat(): {"score": 50 + i, "band": "Steady"} for i in range(100)}
    siris.state.set(f"health_readiness:{USER}", kept)
    history = overview.build(siris, ON, datetime(2026, 10, 20, 18, 0))["readiness_history"]
    assert len(history) == overview.HISTORY_DAYS
    assert history[-1]["date"] == ON.isoformat() and history[0]["date"] == (ON - timedelta(days=89)).isoformat()
    assert history[0]["score"] == 139


def test_without_last_nights_sleep_it_waits_until_2pm() -> None:
    siris = _siris(health_readiness_lock_hour=10)
    _history(siris)
    days = overview.days(siris, ON)
    assert overview.morning_readiness(siris, ON, days, datetime(2026, 10, 20, 11, 0))["locked"] is False
    assert overview.morning_readiness(siris, ON, days, datetime(2026, 10, 20, 14, 0))["locked"] is True


def test_energy_starts_from_readiness_and_drains_with_a_run_and_stress() -> None:
    wake = datetime(2026, 10, 20, 6, 30)
    hours = {"07": {"kcal": 600, "hr": 150}, "10": {"kcal": 10, "hr": 85}, "11": {"kcal": 10, "hr": 85}, "13": {"kcal": 5, "hr": 57}}
    e = battery.compute({"score": 80}, hours, wake, datetime(2026, 10, 20, 14, 0), resting_hr=55)
    assert e["start"] == 85 and not e["estimated"]
    assert e["spent"]["activity"] >= 30 and e["spent"]["stress"] >= 5 and e["regained"] >= 1
    assert e["now"] < 45 and e["timeline"][0] == {"time": "06:30", "value": 85}
    calm = battery.compute({"score": 80}, {}, wake, datetime(2026, 10, 20, 14, 0), resting_hr=55)
    assert calm["now"] > e["now"]


def test_energy_is_estimated_from_the_days_totals_without_hours() -> None:
    e = battery.compute({"score": 60}, {}, datetime(2026, 10, 20, 7, 0), datetime(2026, 10, 20, 12, 0), 55,
                        workouts=[{"start": "2026-10-20 08:00:00 +1100", "kcal": 400}], day_kcal=600)
    assert e["estimated"] and e["start"] == 70 and e["spent"]["activity"] == 33


def test_hourly_buckets_from_the_import_feed_the_overview(client: TestClient) -> None:
    hours = [{"name": "active_energy", "units": "kcal", "data": [{"date": "2026-10-31 07:00:00 +0000", "qty": 500}]},
             {"name": "heart_rate", "units": "count/min", "data": [{"date": "2026-10-31 07:00:00 +0000", "Avg": 150, "Min": 90, "Max": 170}]}]
    r = client.post("/siris/health/metrics", json={"data": {"metrics": hours}}, headers=H)
    assert r.status_code == 200
    siris = _siris()
    assert battery.intraday(siris, "2026-10-31")["07"] == {"kcal": 500, "hr": 150}
    siris.health.record({"sleep_hours": 7.5, "hrv_overnight": 70}, "2026-10-31", USER, source="health_auto_export")
    built = overview.build(siris, now=datetime(2026, 10, 31, 9, 0))
    assert built["energy"]["spent"]["activity"] >= 27
    assert "Energy is at" in overview.text(built)


def test_history_compares_a_stretch_with_the_month_before() -> None:
    """3.93: 'how did I sleep the week before the deadline' answered from the store."""
    from app.plugins.builtin.health_data import HealthHistoryTool

    siris = _siris()
    for i in range(1, 41):
        d = (ON - timedelta(days=i)).isoformat()
        siris.health.record({"sleep_hours": 6.0 if i <= 7 else 7.5, "steps": 8000}, d, USER, source="health_auto_export")
    siris.state.set(f"health_readiness:{USER}", {(ON - timedelta(days=2)).isoformat(): {"score": 41}})
    out = HealthHistoryTool(siris).run(start=(ON - timedelta(days=7)).isoformat(), end=(ON - timedelta(days=1)).isoformat(), metrics="sleep_hours")
    sleep = out["metrics"]["sleep_hours"]
    assert sleep["average"] == 6.0 and sleep["usual_before"] == 7.5 and sleep["change_pct"] == -20.0 and sleep["days"] == 7
    assert "steps" not in out["metrics"] and out["readiness_by_day"] == {(ON - timedelta(days=2)).isoformat(): 41}
    from app.cortex.orchestrator import PRIVATE_TOOLS

    assert "health_history" in PRIVATE_TOOLS  # never sent to a cloud model


def test_strain_from_workouts_and_the_day_with_a_target() -> None:
    """4.03: an hour at 70-80% of max is about 14; the target follows readiness."""
    from app.health import strain

    assert strain.to_strain(60 * 3) == 13.9
    assert strain.zone_weight(150, 190) == 3 and strain.zone_weight(80, 190) == 0.5
    value, each = strain.day_strain([{"name": "Outdoor Run", "start": "2026-10-20 07:00:00 +1100", "minutes": 60, "avg_hr": 150}],
                                    {"07": {"hr": 150}, "12": {"hr": 120}}, 190)
    assert each[0]["strain"] == 13.9 and value > 13.9  # the hour of the run isn't counted twice; noon adds a little
    siris = _siris()
    siris.health.record_workouts({ON.isoformat(): [{"name": "Outdoor Run", "start": f"{ON.isoformat()} 07:00:00 +1100", "minutes": 30,
                                                    "avg_hr": 160, "max_hr": 182}]}, USER)
    built = strain.build(siris, {"band": "Recover"}, ON)
    assert built["target"] == [4, 9] and built["max_hr"] == 182 and built["status"] in ("in range", "over")
    assert [d["date"] for d in built["week"]][-1] == ON.isoformat()


def test_the_week_of_sleep_in_one_report() -> None:
    from app.health import scores

    days = {(ON - timedelta(days=i)).isoformat(): {"sleep_hours": 7.5} for i in range(8, 40)}
    for i, h in enumerate([6.0, 7.8, 5.5, 7.0, 6.2, 7.9, 6.4]):
        days[(ON - timedelta(days=i)).isoformat()] = {"sleep_hours": h}
    times = {(ON - timedelta(days=i)).isoformat(): {"start": f"{(ON - timedelta(days=i + 1)).isoformat()} {22 + i % 2}:{'00' if i % 3 else '45'}:00"}
             for i in range(7)}
    week = scores.sleep_week(days, times, ON, [{"text": "After a meeting past 8pm you sleep 38 minutes less."}])
    assert week["worst"]["hours"] == 5.5 and week["best"]["hours"] == 7.9 and week["nights"] == 7
    assert week["debt"] > 3 and week["tip"].startswith("You're") and week["factors"] == ["After a meeting past 8pm you sleep 38 minutes less."]


def test_the_setup_check_says_which_setting_to_change(client: TestClient, monkeypatch) -> None:
    """4.03: grouped by day, a partial day, and no workouts each name the fix.
    4.04: an export sent today that stops at yesterday ("Previous 7 Days") says to use Default."""
    from datetime import datetime as dt
    from zoneinfo import ZoneInfo

    sent = {"day": "2026-10-31"}
    monkeypatch.setattr(overview.clock, "now_local", lambda tz=None: dt.fromisoformat(f"{sent['day']}T15:00:00").replace(tzinfo=ZoneInfo("Australia/Melbourne")))
    by_day = {"data": {"metrics": [{"name": "step_count", "units": "count", "data": [{"date": "2026-10-30 00:00:00 +1100", "qty": 9000},
                                                                                    {"date": "2026-10-31 00:00:00 +1100", "qty": 3000}]}]}}
    assert client.post("/siris/health/metrics", json=by_day, headers=H).status_code == 200
    siris = _siris()
    check = overview.setup_check(siris)
    assert any("Time Grouping" in p and "Minutes" in p for p in check["problems"])
    assert any("Workouts" in p for p in check["problems"])
    partial = {"data": {"metrics": [{"name": "step_count", "units": "count", "data": [{"date": "2026-10-31 14:00:00 +1100", "qty": 300}]}],
                        "workouts": [{"name": "Outdoor Run", "start": "2026-10-31 07:00:00 +1100", "duration": 1800}]}}
    client.post("/siris/health/metrics", json=partial, headers=H)
    check = overview.setup_check(siris)
    assert any("part of today" in p and "Default" in p for p in check["problems"]) and not any("Aggregate" in p for p in check["problems"])
    assert not any("Workouts" in p for p in check["problems"])
    sent["day"] = "2026-11-01"  # the next morning, the export still ends on the 31st
    client.post("/siris/health/metrics", json=partial, headers=H)
    check = overview.setup_check(siris)
    assert any("stopped at yesterday" in p and "Default" in p for p in check["problems"])


def test_a_sirisgym_session_counts_in_strain_unless_the_watch_has_it() -> None:
    """4.06: SirisOS sends the day's gym sessions; one the Watch also recorded isn't counted twice."""
    gym = {"source": "sirisgym", "name": "SirisGym: Push", "start": "2026-11-02 18:00:00 +1100", "minutes": 60}
    watch = {"source": "health_auto_export", "name": "Traditional Strength Training", "start": "2026-11-02 18:04:00 +1100", "minutes": 58, "avg_hr": 120}
    assert strain.without_doubles([gym, watch]) == [watch]
    assert strain.without_doubles([gym]) == [gym] and strain.workout_load(gym, 190) == 90
    native = {"metrics": {"2026-11-02": {}}, "workouts": {"2026-11-02": [{k: v for k, v in gym.items() if k != "source"}]}}
    assert auto_export.parse(native)["workouts"]["2026-11-02"][0]["minutes"] == 60


def test_gym_progress_answers_from_sirisgyms_summary(client: TestClient) -> None:
    """4.16: SirisOS posts a summary after each workout; the tool answers from it."""
    summary = {"total_sessions": 120, "streak_weeks": 6, "week": {"sessions": 2, "volume": 15200, "sets_by_muscle": {"chest": 12}},
               "muscles": [{"muscle": "back", "sets": 4, "target": [10, 20], "status": "under"}],
               "lifts": {"Bench Press": {"best": 116.7, "last": [{"date": "2026-10-01", "e1rm": 110.0, "top": 95}, {"date": "2026-10-29", "e1rm": 116.7, "top": 100}]}},
               "records_30d": ["Bench Press: heaviest ever, 100"], "deload": {"active": False, "suggest": False, "why": []},
               "next": {"routine": "Push, pull, legs", "day": "Push", "exercises": [{"name": "Bench Press", "sets": 3, "reps": "5-8", "weight": 102.5, "why": ""}]}}
    assert client.post("/siris/health/gym", json=summary, headers=H).json() == {"kept": True, "lifts": 1}
    siris = _siris()
    out = siris.run_tool("gym_progress", {"exercise": "bench"})
    assert out["text"].startswith("Bench Press: estimated 1RM 116.7 kg on 2026-10-29 (top set 100 kg), up 6.7 kg over 2 sessions")
    whole = siris.run_tool("gym_progress", {})["text"]
    assert "120 workouts logged, 6 weeks in a row." in whole and "Under 10-20 sets this week: back." in whole
    assert "Next: Push, pull, legs, Push: Bench Press 3×5-8 at 102.5 kg." in whole
    summary["next"].update(rest_day=True, on="Thursday")  # 4.18: days on set weekdays
    client.post("/siris/health/gym", json=summary, headers=H)
    assert "Today's a rest day. Next on Thursday: Push, pull, legs, Push" in siris.run_tool("gym_progress", {})["text"]
    from app.cortex.orchestrator import PRIVATE_TOOLS
    from app.plugins.selector import ToolSelector
    assert "gym_progress" in PRIVATE_TOOLS
    specs = [{"type": "function", "function": {"name": f"tool_{i}", "description": "something else", "parameters": {}}} for i in range(40)]
    specs.append({"type": "function", "function": {"name": "gym_progress", "description": "strength training", "parameters": {}}})
    picked = ToolSelector(max_tools=8).select("how's my bench trending", specs)
    assert any((s.get("function") or s).get("name") == "gym_progress" for s in picked)


def test_a_split_sync_adds_up_and_a_resend_never_doubles(client: TestClient) -> None:
    """4.17: Batch Requests send a day in parts; summed metrics merge hour by hour."""
    def part(hours: range, qty: float = 100) -> dict:
        return {"data": {"metrics": [{"name": "step_count", "units": "count",
                                      "data": [{"date": f"2026-10-20 {h:02d}:00:00 +1100", "qty": qty} for h in hours]}]}}
    for body in (part(range(0, 12)), part(range(12, 24)), part(range(12, 24))):  # the second half sent twice
        assert client.post("/siris/health/metrics", json=body, headers=H).status_code == 200
    siris = _siris()
    assert siris.health.days("2026-10-20")["2026-10-20"]["steps"] == 2400
    client.post("/siris/health/metrics", json=part(range(5, 6), 900), headers=H)  # an hour corrected
    assert siris.health.days("2026-10-20")["2026-10-20"]["steps"] == 3200


def test_minute_grouped_syncs_split_mid_hour_add_up_and_switching_from_hours_never_doubles(client: TestClient) -> None:
    """5.01: grouped by minute, a sync split part-way through an hour adds up (it used to replace the hour), and a day
    that switched from hours to minutes counts each hour once."""
    def minutes(day: str, start: int, end: int, qty: float = 10) -> dict:
        return {"data": {"metrics": [{"name": "step_count", "units": "count",
                                      "data": [{"date": f"{day} {m // 60:02d}:{m % 60:02d}:00 +1100", "qty": qty} for m in range(start, end)]}]}}
    day = "2026-11-02"
    for body in (minutes(day, 600, 637), minutes(day, 637, 660), minutes(day, 637, 660)):  # 10:00-10:36, then 10:37-10:59 twice
        assert client.post("/siris/health/metrics", json=body, headers=H).status_code == 200
    siris = _siris()
    assert siris.health.days(day)[day]["steps"] == 600  # 60 minutes of 10, not 230
    switch = "2026-11-03"
    hourly = {"data": {"metrics": [{"name": "step_count", "units": "count", "data": [
        {"date": f"{switch} {h:02d}:00:00 +1100", "qty": 500} for h in (9, 10)]}]}}
    client.post("/siris/health/metrics", json=hourly, headers=H)  # hours, earlier in the day
    client.post("/siris/health/metrics", json=minutes(switch, 600, 660, 20), headers=H)  # then minutes for 10:00-10:59
    assert siris.health.days(switch)[switch]["steps"] == 500 + 1200  # 9am's hour kept, 10am's replaced by its minutes
    from app.health import auto_export
    assert auto_export.describe(minutes(day, 600, 602)["data"])["aggregation"] == "minute"
    # Workouts grouped by second: thinned to one point per 5 s, with each window's peak kept.
    per_second = [{"date": f"2026-11-02 18:{s // 60:02d}:{s % 60:02d} +1100", "Avg": 100 + (s % 5), "Max": 100 + (s % 5)} for s in range(600)]
    series = auto_export.workout_series({"name": "Traditional Strength Training", "start": "2026-11-02 18:00:00 +1100", "heartRateData": per_second})
    assert len(series["hr"]) == 120 and series["hr"][0] == ["2026-11-02 18:00:00 +1100", 102.0, 104.0]
    per_minute = per_second[::60]
    assert len(auto_export.workout_series({"start": "x", "heartRateData": per_minute})["hr"]) == 10


def test_a_dry_run_keeps_nothing_and_the_inspector_shows_each_source(client: TestClient) -> None:
    body = {"data": {"metrics": [{"name": "step_count", "units": "count", "data": [{"date": "2026-10-21 09:00:00 +1100", "qty": 50}]}]}}
    r = client.post("/siris/health/metrics?dry_run=1", json=body, headers=H).json()
    assert r["dry_run"] and r["days"] == {"2026-10-21": {"steps": 50.0}} and r["meta"]["last_day"] == "2026-10-21"
    siris = _siris()
    assert "2026-10-21" not in siris.health.days("2026-10-21")
    client.post("/siris/health/metrics", json=body, headers=H)
    client.post("/siris/health/metrics", json={"date": "2026-10-21", "metrics": {"steps": 70}}, headers=H)
    src = client.get("/siris/health/sources?day=2026-10-21", headers=H).json()
    steps = next(m for m in src["metrics"] if m["metric"] == "steps")
    assert steps["trusted"] == "health_auto_export" and steps["value"] == 50 and [s["source"] for s in steps["sources"]] == ["health_auto_export", "shortcut"]


def test_why_readiness_was_low_and_the_monthly_report(client: TestClient) -> None:
    """4.17: health_explain names the low mornings and what came before; monthly posts the month to the feed, not to Siris."""
    from app.health import insights

    siris = _siris()
    on = date(2026, 10, 20)
    for i in range(40, 0, -1):
        d = (on - timedelta(days=i)).isoformat()
        siris.health.record({"sleep_hours": 7.6, "heart_rate_variability": 60, "hrv_overnight": 62, "resting_heart_rate": 55}, d, source="health_auto_export")
    siris.health.record({"sleep_hours": 4.9, "heart_rate_variability": 38, "hrv_overnight": 36, "resting_heart_rate": 64}, on.isoformat(), source="health_auto_export")
    siris.health.record({"alcohol_drinks": 3}, (on - timedelta(days=1)).isoformat(), source="health_auto_export")
    out = insights.explain(siris, on=on, days=3)
    low = [m for m in out["mornings"] if "why" in m]
    assert low and low[-1]["date"] == "2026-10-20" and "a drink" in low[-1]["evening_before"]
    assert "Tuesday was" in out["text"] and "The evening before had a drink" in out["text"]
    learned = []
    from types import SimpleNamespace
    from datetime import timezone
    siris.second_brain = SimpleNamespace(learn=lambda items: learned.extend(items))  # type: ignore[assignment]
    r = insights.monthly(siris, datetime(2026, 11, 1, 19, tzinfo=timezone.utc))
    assert r["month"] == "2026-10" and r["reported"] == "feed" and r["lines"] >= 1
    assert learned == []  # 4.58: health numbers stay in Health


def test_a_sirisgym_session_links_to_the_watch_and_each_set_gets_its_heart_rate(client: TestClient) -> None:
    """4.28: the Watch workout's heart rate (Health Auto Export) is aligned with each set SirisGym timed."""
    from app.health import gym_effort

    z = " +1100"
    # 18:00-18:30 local; bench sets at 18:04 and 18:08 hit 150; squats at 18:15 and 18:19 hit 172; rests drop to ~110.
    def bpm(minute: int) -> tuple[float, float]:
        if minute in (4, 8):
            return 140, 150
        if minute in (15, 19):
            return 165, 172
        return 110, 115
    hr = [{"date": f"2026-11-02 18:{m:02d}:00{z}", "Avg": bpm(m)[0], "Max": bpm(m)[1], "Min": 100, "units": "count/min"} for m in range(0, 31)]
    watch = {"data": {"workouts": [{"name": "Traditional Strength Training", "start": f"2026-11-02 18:00:30{z}", "end": f"2026-11-02 18:30:00{z}",
                                    "duration": 1770, "heartRateData": hr, "activeEnergy": [{"date": f"2026-11-02 18:{m:02d}:00{z}", "qty": 6, "units": "kcal"} for m in range(30)]}]}}
    assert client.post("/siris/health/metrics", json=watch, headers=H).status_code == 200
    utc = lambda hhmmss: f"2026-11-02T{hhmmss}+00:00"  # noqa: E731 - 18:xx in Melbourne is 07:xx UTC
    sets = [{"exercise": "bench-press", "name": "Bench Press", "set": 1, "weight": 80, "reps": 8, "rpe": 7, "at": utc("07:04:40")},
            {"exercise": "bench-press", "name": "Bench Press", "set": 2, "weight": 80, "reps": 8, "at": utc("07:08:40")},
            {"exercise": "back-squat", "name": "Back Squat", "set": 1, "weight": 120, "reps": 5, "rpe": 9, "at": utc("07:15:40")},
            {"exercise": "back-squat", "name": "Back Squat", "set": 2, "weight": 120, "reps": 5, "at": utc("07:19:40")}]
    client.post("/siris/health/gym/session", json={"id": "s1", "title": "Push", "started_at": utc("07:00:00"), "ended_at": utc("07:30:00"), "sets": sets}, headers=H)
    a = client.get("/siris/health/gym/session/s1/analysis", headers=H).json()
    assert a["linked"] and a["watch"]["name"] == "Traditional Strength Training" and a["resolution_s"] == 60
    by = {e["exercise"]: e for e in a["exercises"]}
    assert by["Bench Press"]["peak_hr"] == 150 and by["Back Squat"]["peak_hr"] == 172
    assert by["Back Squat"]["effort"] > by["Bench Press"]["effort"] and by["Back Squat"]["e1rm"] == 140.0
    assert a["sets"][0]["recovery_bpm"] == 40 and a["kj"] == round(180 * 4.184)
    assert "Hardest: Back Squat" in a["text"] and "a minute at a time" in a["text"]
    nolink = client.post("/siris/health/gym/session", json={"id": "s2", "title": "Pull", "started_at": utc("23:00:00"), "sets": []}, headers=H)
    assert nolink.status_code == 200 and not client.get("/siris/health/gym/session/s2/analysis", headers=H).json()["linked"]
    assert gym_effort._e1rm(100, 5) == 116.7


def test_effort_is_against_what_each_exercise_usually_gets_your_heart_rate_to(client: TestClient) -> None:
    """4.39 (was 4.28's range): a lift that never raises heart rate much isn't 'easy'. Effort is against what this exercise
    usually gets your heart rate to (the 80th percentile of its sessions, or sets you rated hard), so reaching your
    usual top reads 9 on a curl as on a squat. Before an exercise has two sessions, it's against what a hard set of a
    lift that size usually reaches."""
    from app.health import gym_effort

    assert gym_effort.personal_effort([120], 130) is None                                  # one session: no usual top yet
    assert gym_effort.personal_effort([120, 125, 130], 128) == (9.0, 128.0, 130)           # at its usual top: 9
    assert gym_effort.personal_effort([120, 125, 130], 140)[0] == 10.0                     # past it: up to 10
    assert gym_effort.personal_effort([120, 125, 130], 113)[0] == 4.5                      # 15 bpm under: halfway
    assert gym_effort.personal_effort([150, 150, 150], 133, hard=[135])[0] == 8.4          # rated hard sets set the top
    assert gym_effort.expected_share("Dumbbell Lateral Raise") < gym_effort.expected_share("Bench Press") < gym_effort.expected_share("Back Squat")
    # The old way, against a 190 maximum, put a 130 bpm shoulder raise at 4.7. Against a raise's expected top (125 bpm) it's 9.9.
    assert gym_effort.scale(130, round(0.66 * 190, 1)) == 9.9

    test_a_sirisgym_session_links_to_the_watch_and_each_set_gets_its_heart_rate(client)  # the Watch workout and session s1
    s = SirisAI(settings=Settings())
    set_current_user_id(USER)
    # Bench Press has peaked at 120-128 bpm before; the squat has no history.
    s.state.set(f"gym_hr_history:{USER}", {"built": True, "exercises": {"bench-press": {
        "old1": ["2026-10-01T07:00:00+00:00", 120.0], "old2": ["2026-10-08T07:00:00+00:00", 125.0], "old3": ["2026-10-15T07:00:00+00:00", 128.0]}}})
    a = client.get("/siris/health/gym/session/s1/analysis", headers=H).json()
    by = {e["id"]: e for e in a["exercises"]}
    bench = by["bench-press"]
    # 150 bpm is well past Bench Press's usual top (126.8): 10 from heart rate, blended with RPE 7.
    assert bench["effort_basis"] == "personal" and bench["usual_top"] == 127 and bench["effort"] == 8.5 and bench["method"] == 2
    assert by["back-squat"]["effort_basis"] == "expected"
    # This session is now part of Bench Press's history; analysing it again doesn't add it twice.
    client.get("/siris/health/gym/session/s1/analysis", headers=H)
    rows = s.state.get(f"gym_hr_history:{USER}")["exercises"]["bench-press"]
    assert len(rows) == 4 and rows["s1"][1] == 150.0


def test_setstras_own_effort_is_reported_as_it_is(client: TestClient) -> None:
    """4.62: SirisOS sends SETSTRA's effort with the workout (heart rate, weight and how it felt, against the exercise's
    own history), and SirisAI reports that number, so the app, SirisOS and SirisAI agree."""
    test_a_sirisgym_session_links_to_the_watch_and_each_set_gets_its_heart_rate(client)  # the Watch workout and session s1
    utc = lambda hhmmss: f"2026-11-02T{hhmmss}+00:00"  # noqa: E731
    sets = [{"exercise": "bench-press", "name": "Bench Press", "set": 1, "weight": 80, "reps": 8, "at": utc("07:04:40")},
            {"exercise": "back-squat", "name": "Back Squat", "set": 1, "weight": 120, "reps": 5, "at": utc("07:15:40")}]
    client.post("/siris/health/gym/session", headers=H, json={
        "id": "s3", "title": "Push", "started_at": utc("07:00:00"), "ended_at": utc("07:30:00"), "sets": sets,
        "effort": {"bench-press": {"effort": 7.8, "basis": "personal", "usual_top": 150}}})
    a = client.get("/siris/health/gym/session/s3/analysis", headers=H).json()
    by = {e["id"]: e for e in a["exercises"]}
    assert by["bench-press"]["effort"] == 7.8 and by["bench-press"]["effort_basis"] == "setstra" and by["bench-press"]["usual_top"] == 150
    assert by["bench-press"]["peak_hr"] == 150  # its heart rate is still SirisAI's own reading
    assert by["back-squat"]["effort_basis"] != "setstra"  # one SETSTRA didn't score keeps SirisAI's


def test_each_heart_rate_reading_lines_sets_up_finely_and_finds_the_settle_time(client: TestClient) -> None:
    """4.39: Health Metrics heart rate sent reading by reading is used instead of the workout's minute-by-minute heart rate."""
    from datetime import datetime, timedelta

    z = " +1100"
    start = datetime(2026, 11, 3, 18, 0, 0)
    tick = datetime(2026, 11, 3, 18, 4, 40)

    def bpm(t: datetime) -> float:
        if datetime(2026, 11, 3, 18, 4, 8) <= t <= tick + timedelta(seconds=20):
            return 160.0
        if tick + timedelta(seconds=20) < t <= tick + timedelta(seconds=80):
            return 160.0 - (t - tick - timedelta(seconds=20)).total_seconds()
        return 100.0
    pts = [{"date": (start + timedelta(seconds=5 * i)).strftime("%Y-%m-%d %H:%M:%S") + z, "qty": bpm(start + timedelta(seconds=5 * i))} for i in range(360)]
    body = {"data": {"metrics": [{"name": "heart_rate", "units": "count/min", "data": pts}]}}
    assert client.post("/siris/health/metrics", json=body, headers=H).status_code == 200
    sets = [{"exercise": "bench-press", "name": "Bench Press", "set": 1, "weight": 80, "reps": 8, "at": "2026-11-03T07:04:40+00:00"},
            {"exercise": "bench-press", "name": "Bench Press", "set": 2, "weight": 80, "reps": 8, "at": "2026-11-03T07:09:40+00:00"}]
    client.post("/siris/health/gym/session", json={"id": "fine1", "title": "Push", "started_at": "2026-11-03T07:00:00+00:00",
                                                    "ended_at": "2026-11-03T07:20:00+00:00", "sets": sets}, headers=H)
    a = client.get("/siris/health/gym/session/fine1/analysis", headers=H).json()
    assert a["linked"] and a["watch"]["source"] == "readings" and a["resolution_s"] == 5
    assert a["sets"][0]["peak_hr"] == 160 and a["sets"][0]["settle_s"] == 50 and a["sets"][0]["id"] == "bench-press"
    assert a["exercises"][0]["id"] == "bench-press" and a["exercises"][0]["settle_s"] is not None
    assert "a minute at a time" not in a["text"]


def test_the_training_summary_mentions_cardio_niggles_and_heart_rate_at_the_same_weight() -> None:
    from app.health import gym

    t = gym.text({"total_sessions": 3, "streak_weeks": 1, "week": {"sessions": 2, "volume": 5000, "cardio_min": 30, "cardio_km": 4.8},
                  "niggles": [{"area": "knee", "since": "2026-11-01", "note": "after running"}],
                  "same_weight": ["Bench Press: At 80 kg your heart rate peaks 11 bpm lower than on 2026-10-01 (150 → 139 bpm): fitter at the same weight."]})
    assert "30 min of cardio (4.8 km)" in t and "Sore: knee since 2026-11-01 (after running)" in t and "11 bpm lower" in t


def test_a_night_still_coming_in_doesnt_lock_the_morning_and_a_late_night_fixes_a_kept_one() -> None:
    """4.53.1: Brad's morning. A sync just after midnight had the first 20 minutes of the night (0.3 h); at 10am that
    counted as the night, the morning was kept with "Slept 0.3 h" and scored 41, and the whole 8.3 h night arriving later
    didn't change it."""
    siris = _siris(health_readiness_lock_hour=10)
    _history(siris)
    siris.health.record({"sleep_hours": 0.3, "resting_heart_rate": 54}, ON.isoformat(), USER, source="sirisos")
    early = overview.morning_readiness(siris, ON, overview.days(siris, ON), datetime(2026, 10, 20, 10, 5))
    assert early["locked"] is False  # 20 minutes isn't the night
    # A morning kept that way before 4.53.1:
    siris.state.set(f"health_readiness:{USER}", {ON.isoformat(): {**early, "locked": True, "locked_at": "2026-10-20T10:05", "rules": overview.RULES}})
    before = siris.health.days(ON.isoformat(), ON.isoformat())
    siris.health.record({"sleep_hours": 8.3, "hrv_overnight": 72}, ON.isoformat(), USER, source="sirisos")
    overview.rescore_changed(siris, before, siris.health.days(ON.isoformat(), ON.isoformat()))
    kept = siris.state.get(f"health_readiness:{USER}")[ON.isoformat()]
    sleep = next(c for c in kept["contributors"] if c["key"] == "sleep_hours")
    assert sleep["value"] == 8.3 and kept["score"] > early["score"] + 20
    assert kept["locked"] is True and kept["locked_at"] == "2026-10-20T10:05"
    # Asked again, it stays as it is.
    assert overview.morning_readiness(siris, ON, overview.days(siris, ON), datetime(2026, 10, 20, 18, 0)) == kept


def test_a_kept_morning_with_the_wrong_night_is_put_right_when_asked() -> None:
    siris = _siris(health_readiness_lock_hour=10)
    _history(siris)
    siris.health.record({"sleep_hours": 7.8, "hrv_overnight": 71, "resting_heart_rate": 54}, ON.isoformat(), USER, source="sirisos")
    stale = scores.readiness({**overview.days(siris, ON), ON.isoformat(): {"sleep_hours": 0.3}}, ON)
    siris.state.set(f"health_readiness:{USER}", {ON.isoformat(): {**stale, "locked": True, "locked_at": "x", "rules": overview.RULES}})
    fixed = overview.morning_readiness(siris, ON, overview.days(siris, ON), datetime(2026, 10, 20, 12, 0))
    assert next(c for c in fixed["contributors"] if c["key"] == "sleep_hours")["value"] == 7.8
    assert fixed["score"] > stale["score"]
    assert overview.night_changed(fixed, overview.days(siris, ON), ON) is False
