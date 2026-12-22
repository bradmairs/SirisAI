"""Energy is My SETSTRA's charge (4.71, Brad 2026-12-22: "The charge in My SETSTRA and the Energy in SirisOS Health should match")."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.siris import SirisAI
from app.core.user_context import set_current_user_id
from app.db.models import HealthReading, HealthSample, HealthSleep, HealthWorkout
from app.db.session import SessionLocal
from app.health import battery, overview

USER = "app-charge-user"
H = {"X-Siris-User": USER}
CASES = json.loads((Path(__file__).parent / "data" / "charge_cases.json").read_text(encoding="utf-8"))["cases"]
ON = date(2026, 11, 20)


@pytest.fixture(autouse=True)
def _clean(client: TestClient):
    with SessionLocal() as session:
        for model in (HealthReading, HealthSample, HealthSleep, HealthWorkout):
            session.query(model).filter(model.user_id == USER).delete(synchronize_session=False)
        session.commit()
    s = SirisAI(settings=Settings())
    for key in (f"health_readiness:{USER}", f"health_intraday:{USER}", f"health_charge_app:{USER}", f"health_readiness_app:{USER}"):
        s.state.delete(key)
    set_current_user_id(USER)
    yield
    s.state.delete(f"health_charge_app:{USER}")
    set_current_user_id("default")


def _siris(tz: str = "UTC") -> SirisAI:
    return SirisAI(settings=Settings(timezone=tz))


def _energy(siris: SirisAI, now: datetime) -> dict[str, Any] | None:
    return overview.build(siris, now.date(), now)["energy"]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_energy_is_the_apps_charge_all_day(client: TestClient, case: dict[str, Any]) -> None:
    kept = client.put("/siris/hub/v1/health/charge/app", json=case["charge"], headers=H).json()
    assert kept == {"guest_mode": False, "kept": True, "day": case["charge"]["day"]}
    for at, value in case["now"].items():
        now = datetime.fromisoformat(at.replace("Z", "+00:00")).replace(tzinfo=None)
        e = _energy(_siris(), now)
        assert e is not None and (e["now"], e["start"], e["source"], e["estimated"]) == (value, case["charge"]["start"], "My SETSTRA", False), at
        assert e["timeline"][-1]["value"] == value


def test_the_apps_times_are_read_in_your_time_zone(client: TestClient) -> None:
    # woke at 6:30 in Sydney, which is still the day before in UTC
    client.put("/siris/hub/v1/health/charge/app", headers=H, json={
        "day": "2026-11-20", "start": 80, "woke": "2026-11-19T19:30:00Z", "workouts": [{"label": "Push", "at": "2026-11-19T20:00:00Z", "points": 24}]})
    e = _energy(_siris("Australia/Sydney"), datetime(2026, 11, 20, 10, 30))
    assert e is not None and (e["now"], e["wake"]) == (80 - 10 - 24, "06:30")
    assert e["workouts"] == [{"label": "Push", "time": "07:00", "points": 24}]
    assert e["spent"] == {"awake": 10, "activity": 24, "stress": 0} and e["band"] == "Steady"


def test_before_the_app_sends_today_the_same_rule_runs_here() -> None:
    siris = _siris()
    siris.health.record_days({ON.isoformat(): {"active_energy_kcal": 900.0, "resting_heart_rate": 60.0}}, USER, "sirisos")
    battery.keep_app_charge(siris, {"day": "2026-11-19", "start": 90, "woke": "2026-11-19T06:00:00Z", "workouts": []})
    now = datetime(2026, 11, 20, 11, 0)
    e = battery.today(siris, {"score": 80}, overview.days(siris, ON), ON, now)
    assert e is not None and (e["now"], e["start"], e["estimated"]) == (70, 80, True), "from 7, by the app's rule, not the active energy"
    # the run a watch sent, as the app works it out: 45 min at 157 bpm of 60 to 190
    siris.health.record_workouts({ON.isoformat(): [{"name": "Running", "start": "2026-11-20T07:30:00", "minutes": 45, "avg_hr": 157}]}, USER)
    e = battery.today(siris, {"score": 80}, overview.days(siris, ON), ON, now)
    assert e is not None and e["now"] == 70 - 29


def test_without_the_app_energy_is_worked_out_as_before() -> None:
    siris = _siris()
    siris.health.record_days({ON.isoformat(): {"active_energy_kcal": 300.0}}, USER, "sirisos")
    now = datetime(2026, 11, 20, 11, 0)
    data = overview.days(siris, ON)
    before = battery.today(siris, {"score": 80}, data, ON, now)
    assert before is not None and before["start"] == 85 and "source" not in before
    battery.keep_app_charge(siris, {"day": (ON - timedelta(days=8)).isoformat(), "start": 90, "woke": "2026-11-12T06:00:00Z", "workouts": []})
    assert battery.today(siris, {"score": 80}, data, ON, now) == before, "the app hasn't sent for over a week"


def test_an_earlier_day_never_replaces_a_later_one_and_bad_ones_are_refused(client: TestClient) -> None:
    siris = _siris()
    battery.keep_app_charge(siris, {"day": "2026-11-20", "start": 80, "woke": "2026-11-20T06:00:00Z", "workouts": []})
    late = {"day": "2026-11-19", "start": 60, "woke": "2026-11-19T06:00:00Z", "workouts": []}
    assert client.put("/siris/hub/v1/health/charge/app", json=late, headers=H).json()["kept"] is False
    for bad in ({**late, "start": 101}, {**late, "woke": "2026-11-19T06:00:00"}, {**late, "woke": "soon"}, {**late, "day": "today"}):
        assert client.put("/siris/hub/v1/health/charge/app", json=bad, headers=H).status_code == 422
