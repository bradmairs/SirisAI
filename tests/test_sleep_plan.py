"""The 8-hour sleep plan (4.49): a fixed lights-out, moved earlier in steps; the caffeine cut-off; how rested you
feel; the lights-out cue; and more of Apple Health in what's costing sleep."""

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.siris import SirisAI, get_siris
from app.health import auto_export, insights, sleep_factors, sleep_plan
from app.main import app

H = {"X-Siris-User": "sleep-plan-user"}


@pytest.fixture(autouse=True)
def _fresh_plan():
    """The suite shares one state store: leave no plan behind for the hub examples."""
    yield
    SirisAI(settings=Settings(timezone="UTC")).state.delete(sleep_plan.PLAN_KEY)


def _siris() -> SirisAI:
    siris = SirisAI(settings=Settings(timezone="UTC"))
    siris.state.set(sleep_plan.PLAN_KEY, {})
    return siris


def _night(siris: SirisAI, morning: date, asleep: str, wake: str = "06:15", hours: float | None = None, **metrics: Any) -> None:
    evening = morning - timedelta(days=1)
    start_day = evening if asleep >= "12:00" else morning
    siris.health.record_sleep({morning.isoformat(): {"start": f"{start_day.isoformat()} {asleep}:00 +0000", "end": f"{morning.isoformat()} {wake}:00 +0000"}})
    if hours is None:
        a = datetime.fromisoformat(f"{start_day.isoformat()}T{asleep}")
        hours = (datetime.fromisoformat(f"{morning.isoformat()}T{wake}") - a).total_seconds() / 3600
    siris.health.record({"sleep_hours": hours, **metrics}, morning.isoformat(), source="health_auto_export")


MONDAY = date(2026, 11, 30)


def test_lights_out_starts_where_you_are_and_steps_earlier_each_week_you_make_it() -> None:
    siris = _siris()
    for i in range(1, 22):
        _night(siris, MONDAY - timedelta(days=i - 1), "23:00")
    plan = sleep_plan.build(siris, datetime(2026, 11, 30, 12, tzinfo=UTC))
    assert plan["target_h"] == 8 and plan["wake"] == "06:15" and plan["goal_bed"] == "22:00"
    assert plan["bed"] == "23:00" and not plan["at_goal"] and plan["caffeine_by"] == "15:00"
    assert "Lights out 23:00 this week, on the way to 22:00" in plan["text"]

    for i in range(1, 8):  # a week asleep by 23:00: made it
        _night(siris, MONDAY + timedelta(days=i), "23:00")
    plan = sleep_plan.build(siris, datetime(2026, 12, 7, 12, tzinfo=UTC))
    assert plan["bed"] == "22:45" and plan["history"][-1] == {"week": "2026-11-30", "bed": "23:00", "made": 7, "nights": 7, "stepped": True}

    for i in range(1, 8):  # a week of 23:30: not made, so no step
        _night(siris, MONDAY + timedelta(days=7 + i), "23:30")
    plan = sleep_plan.build(siris, datetime(2026, 12, 14, 12, tzinfo=UTC))
    assert plan["bed"] == "22:45" and plan["history"][-1]["stepped"] is False and plan["history"][-1]["made"] == 0

    # Tonight's bedtime is the plan's, with the caffeine cut-off.
    tonight = insights.bedtime(siris, datetime(2026, 12, 14, 12, tzinfo=UTC))
    assert tonight["bedtime"] == "22:45" and tonight["plan"] and tonight["caffeine_by"] == "14:45"

    # A set wake-up time and target start the steps again from where you are.
    sleep_plan.save(siris, {"wake": "05:45", "target_h": 7.5})
    plan = sleep_plan.build(siris, datetime(2026, 12, 14, 12, tzinfo=UTC))
    assert plan["wake"] == "05:45" and plan["wake_set"] and plan["goal_bed"] == "22:00" and plan["bed"] == "23:15"  # the last two weeks: half 23:00, half 23:30


def test_how_rested_you_feel_and_when_sleep_doesnt_fix_it() -> None:
    siris = _siris()
    on = date(2026, 12, 20)
    for i in range(0, 22):
        _night(siris, on - timedelta(days=i), "22:00", hours=8.0)
        sleep_plan.record_rested(siris, 2, (on - timedelta(days=i)).isoformat())
    plan = sleep_plan.build(siris, datetime(2026, 12, 20, 9, tzinfo=UTC))
    assert plan["rested"] == {"average_pct": 40, "ratings": 22, "today": 2.0}
    assert plan["gp"] and "GP" in plan["gp"] and "not a diagnosis" in plan["gp"]
    for i in range(0, 22):
        sleep_plan.record_rested(siris, 4, (on - timedelta(days=i)).isoformat())
    plan = sleep_plan.build(siris, datetime(2026, 12, 20, 9, tzinfo=UTC))
    assert plan["rested"]["average_pct"] == 80 and plan["gp"] is None


class Lights:
    def __init__(self, on: bool) -> None:
        self.on = on

    def list_states(self, domain: str | None = None) -> list[dict[str, Any]]:
        return [{"entity_id": "light.lounge", "state": "on" if self.on else "off"}, {"entity_id": "media_player.tv", "state": "off"}]


def test_one_lights_out_cue_only_while_you_are_still_up() -> None:
    siris = _siris()
    for i in range(0, 21):
        _night(siris, MONDAY - timedelta(days=i), "23:00")
    siris._home_assistant_client = Lights(on=True)  # type: ignore[attr-defined]
    plan = insights.bedtime(siris, datetime(2026, 11, 30, 12, tzinfo=UTC))
    at = datetime.fromisoformat(plan["bedtime_at"])
    assert insights.wind_down_check(siris, at - timedelta(minutes=30)) is None  # no wind-down beforehand
    assert insights.wind_down_check(siris, at + timedelta(minutes=2))["lights_out"]
    item = next(i for i in siris.attention.list() if i["source"] == "health" and i["title"] == "Lights out")
    assert "8 hours needs lights out now (23:00)" in item["body"] and [a["id"] for a in item["actions"]] == ["dismiss"]
    assert insights.wind_down_check(siris, at + timedelta(minutes=10)) is None  # once a night
    insights.wind_down_check(siris, at + timedelta(minutes=70))
    assert not any(i["title"] == "Lights out" for i in siris.attention.list() if i["source"] == "health")  # gone after an hour

    quiet = _siris()
    for i in range(0, 21):
        _night(quiet, MONDAY - timedelta(days=i), "23:00")
    quiet._home_assistant_client = Lights(on=False)  # type: ignore[attr-defined]
    at = datetime.fromisoformat(insights.bedtime(quiet, datetime(2026, 11, 30, 12, tzinfo=UTC))["bedtime_at"])
    assert insights.wind_down_check(quiet, at + timedelta(minutes=2)) is None  # everything's off: already in bed
    assert not any(i["title"] == "Lights out" for i in quiet.attention.list() if i["source"] == "health")


def test_caffeine_after_2pm_costs_sleep_and_rest() -> None:
    siris = _siris()
    on = date(2026, 12, 20)
    for i in range(1, 30):
        evening = on - timedelta(days=i)
        late = i % 3 == 0
        siris.health.record({"caffeine_mg": 150, "caffeine_late_mg": 90 if late else 0}, evening.isoformat(), source="health_auto_export")
        morning = evening + timedelta(days=1)
        _night(siris, morning, "23:00", hours=6.6 if late else 7.5)
        sleep_plan.record_rested(siris, 2 if late else 4, morning.isoformat())
    found = sleep_factors.find(siris, on)
    late = next(f for f in found["factors"] if f["factor"] == "caffeine after 2pm")
    assert late["sleep_diff_h"] < -0.8 and late["rested_diff"] == -40 and late["costs"]
    assert late["text"].startswith("After caffeine after 2pm you slept 54 minutes less") and "40% less rested" in late["text"]


def test_apple_health_late_caffeine_food_alcohol_and_breathing_come_in() -> None:
    body = {"data": {"metrics": [
        {"name": "dietary_caffeine", "units": "mg", "data": [{"date": "2026-12-01 09:00:00 +1100", "qty": 120}, {"date": "2026-12-01 15:00:00 +1100", "qty": 80}]},
        {"name": "dietary_energy", "units": "kcal", "data": [{"date": "2026-12-01 12:00:00 +1100", "qty": 600}, {"date": "2026-12-01 21:00:00 +1100", "qty": 450}]},
        {"name": "number_of_alcoholic_beverages", "units": "count", "data": [{"date": "2026-12-01 19:00:00 +1100", "qty": 2}]},
        {"name": "sleeping_breathing_disturbances", "units": "count/hr", "data": [{"date": "2026-12-01 03:00:00 +1100", "qty": 3.5}]},
    ]}}
    day = auto_export.parse(body)["metrics"]["2026-12-01"]
    assert day["caffeine_mg"] == 200 and day["caffeine_late_mg"] == 80
    assert day["dietary_kcal"] == 1050 and day["dietary_kcal_late"] == 450
    assert day["alcohol_drinks"] == 2 and day["breathing_disturbances"] == 3.5


def test_the_plan_and_rested_over_the_hub(client: TestClient) -> None:
    siris = _siris()
    app.dependency_overrides[get_siris] = lambda: siris
    try:
        r = client.put("/siris/hub/v1/health/sleep-plan", json={"target_h": 8, "wake": "06:00"}, headers=H)
        assert r.status_code == 200, r.text
        assert r.json()["plan"]["wake"] == "06:00" and r.json()["plan"]["goal_bed"] == "21:45"
        assert client.put("/siris/hub/v1/health/sleep-plan", json={"target_h": 12}, headers=H).status_code == 422
        r = client.post("/siris/hub/v1/health/rested", json={"rating": 4, "date": "2026-12-18"}, headers=H)
        assert r.status_code == 200 and r.json() == {"guest_mode": False, "date": "2026-12-18", "rating": 4, "pct": 80.0}
        assert client.post("/siris/hub/v1/health/rested", json={"rating": 7}, headers=H).status_code == 422
        overview = client.get("/siris/hub/v1/health/overview", headers=H).json()
        assert overview["sleep_plan"]["target_h"] == 8
        off = client.put("/siris/hub/v1/health/sleep-plan", json={"on": False}, headers=H).json()
        assert off["plan"] is None
    finally:
        app.dependency_overrides.pop(get_siris, None)
