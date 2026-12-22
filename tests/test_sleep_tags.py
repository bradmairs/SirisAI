"""4.63: yesterday's tags (ticked from Apple Health where it knows, yours win) and what SirisAI learns from How rested."""

from datetime import date, timedelta

import pytest

from fastapi.testclient import TestClient

from app.core.siris import get_siris
from app.core.user_context import set_current_user_id
from app.health import auto_export, overview, rested_learning, sleep_factors, sleep_tags

H = {"X-Siris-User": "tags-user"}


def test_tags_are_ticked_from_apple_health_and_yours_win(client: TestClient) -> None:
    siris = get_siris()
    day = date.today() - timedelta(days=1)
    set_current_user_id("tags-user")
    try:
        siris.health.record({"caffeine_late_mg": 95.0, "water_ml": 2400.0, "alcohol_drinks": 0.0, "dietary_kcal_late": 120.0},
                            day.isoformat(), source="sirisos")
    finally:
        set_current_user_id("default")
    got = client.get(f"/siris/hub/v1/health/tags?date={day.isoformat()}", headers=H).json()
    tags = {t["key"]: t for t in got["tags"]}
    assert tags["late_caffeine"] == {"key": "late_caffeine", "label": "Late caffeine", "on": True, "source": "apple_health", "front": True, "auto": True}
    assert tags["enough_water"]["on"] and not tags["alcohol"]["on"] and tags["alcohol"]["source"] == "apple_health"
    assert not tags["late_meal"]["on"] and tags["late_screen"]["source"] is None
    put = client.put("/siris/hub/v1/health/tags", json={"date": day.isoformat(), "tags": {"late_caffeine": False, "late_screen": True}}, headers=H).json()
    tags = {t["key"]: t for t in put["tags"]}
    assert tags["late_caffeine"] == {"key": "late_caffeine", "label": "Late caffeine", "on": False, "source": "you", "front": True, "auto": True}
    assert tags["late_screen"]["on"] and tags["late_screen"]["source"] == "you"
    assert client.put("/siris/hub/v1/health/tags", json={"tags": {"nonsense": True}}, headers=H).status_code == 422


def test_a_tag_is_yours_then_apple_healths_for_sleep_factors() -> None:
    assert sleep_tags.value("late_caffeine", {"caffeine_late_mg": 80.0}, False) is True
    assert sleep_tags.value("late_caffeine", {"caffeine_late_mg": 80.0, "tag_late_caffeine": 0.0}, False) is False
    assert sleep_tags.value("late_workout", {}, True) is True and sleep_tags.value("late_workout", {}, False) is None
    assert sleep_tags.value("stressed", {}, False) is None


def test_it_learns_how_the_scores_line_up_with_how_rested_you_feel() -> None:
    on = date(2026, 12, 21)
    days, ready = {}, {}
    for i in range(20):
        d = (on - timedelta(days=i)).isoformat()
        rested = 5 if i % 4 == 0 else 4 if i % 4 == 1 else 2 if i % 4 == 2 else 1
        days[d] = {"rested": float(rested), "sleep_hours": 7.8 if rested >= 4 else 6.4}
        ready[d] = 80.0 if rested >= 4 else 60.0 + (i % 3)
    out = rested_learning.learn(days, ready, 7.5)
    assert out["mornings"] == 20 and out["rested_sleep_h"] == 7.8 and out["tired_sleep_h"] == 6.4
    assert out["rested_readiness"] == 80 and out["tired_readiness"] in (60, 61)
    assert out["readiness_match"] > 0.8 and out["sleep_match"] > 0.8
    assert out["suggested_target_h"] == 7.75
    assert "You felt rested after about 7 h 48 of sleep, and tired after 6 h 24." in out["text"]
    assert "7.75 h looks closer to what you need" in out["text"]
    few = rested_learning.learn({k: v for k, v in list(days.items())[:3]}, ready, 7.5)
    assert few["text"].endswith("5 more mornings to go.")


# -- 4.72: a list that looks after itself ---------------------------------------------------------------------------


@pytest.fixture
def siris(client: TestClient, request: pytest.FixtureRequest):
    s = get_siris()
    set_current_user_id(f"tags-{request.node.name}"[:60])
    s.state.delete(sleep_tags._key())
    yield s
    set_current_user_id("default")


def _days(siris, n: int, metrics: dict[str, float], start: int = 1) -> None:
    today = overview.today(siris)
    siris.health.record_days({(today - timedelta(days=i)).isoformat(): dict(metrics) for i in range(start, start + n)}, source="sirisos")


def test_the_list_starts_with_what_apple_health_fills_in_and_shows_ten(siris) -> None:
    today = overview.today(siris)
    _days(siris, 10, {"daylight_minutes": 5.0, "active_energy_kcal": 600.0, "nap_hours": 0.0})
    page = sleep_tags.page(siris, today - timedelta(days=1))
    keys = [t["key"] for t in page["tags"]]
    assert set(sleep_tags.START) <= set(keys) and {"little_daylight", "hard_day"} <= set(keys)
    assert "mindful" not in keys and "low_mood" not in keys  # nothing sent for them, so they'd only be in the way
    assert sum(t["front"] for t in page["tags"]) == 10 and len(keys) == 12
    assert keys[0] in ("little_daylight", "hard_day")  # ticked most
    assert next(t for t in page["tags"] if t["key"] == "little_daylight") == {
        "key": "little_daylight", "label": "Little daylight", "on": True, "source": "apple_health", "front": True, "auto": True}
    assert page["suggest"] is None and page["removed"] == []


def test_what_you_never_tap_goes_and_one_is_offered_instead(siris) -> None:
    today = overview.today(siris)
    _days(siris, 30, {"rested": 4.0, "steps": 11000.0, "caffeine_late_mg": 90.0})
    siris.health.record({"tag_stressed": 1.0}, (today - timedelta(days=3)).isoformat(), source="sirisos")
    first = sleep_tags.the_list(siris)
    assert first["active"] and not first["removed"]  # nothing goes on the first look: each gets its 21 mornings
    siris.state.set(sleep_tags._key(), {**first, "reviewed": (today - timedelta(days=8)).isoformat(),
                                        "since": {k: (today - timedelta(days=29)).isoformat() for k in first["active"]}})
    page = sleep_tags.page(siris, today - timedelta(days=1))
    keys = [t["key"] for t in page["tags"]]
    assert {"stressed", "late_caffeine"} <= set(keys)  # tapped, and ticked by Apple Health
    assert "travel" not in keys and "travel" in {r["key"] for r in page["removed"]}
    assert len(keys) == sleep_tags.KEEP_AT_LEAST
    assert page["suggest"] == {"key": "steps_10k", "label": "10,000 steps", "auto": True}  # it fills itself in
    # Turned down: never offered again. The next one takes its place.
    sleep_tags.change_list(siris, "steps_10k", "decline")
    assert sleep_tags.page(siris, today)["suggest"]["key"] == "wind_down"
    # One that went can come back, with its 21 mornings again.
    sleep_tags.change_list(siris, "travel", "add")
    page = sleep_tags.page(siris, today)
    assert page["tags"][0]["key"] == "travel" and "travel" not in {r["key"] for r in page["removed"]}
    assert sleep_tags.the_list(siris)["since"]["travel"] == today.isoformat()
    with pytest.raises(ValueError):
        sleep_tags.change_list(siris, "nonsense", "add")


def test_weeks_away_do_not_count_against_a_tag(siris) -> None:
    today = overview.today(siris)
    _days(siris, 10, {"rested": 4.0})  # 10 mornings used, in 60 days
    first = sleep_tags.the_list(siris)
    siris.state.set(sleep_tags._key(), {**first, "reviewed": (today - timedelta(days=8)).isoformat(),
                                        "since": {k: (today - timedelta(days=60)).isoformat() for k in first["active"]}})
    assert not sleep_tags.the_list(siris)["removed"]


def test_the_list_over_the_hub(client: TestClient) -> None:
    h = {"X-Siris-User": "tags-hub-list"}
    got = client.put("/siris/hub/v1/health/tags/list", json={"key": "worked_late", "action": "add"}, headers=h).json()
    assert got["tags"][0]["key"] == "worked_late" and got["tags"][0]["front"]
    assert client.put("/siris/hub/v1/health/tags/list", json={"key": "nonsense", "action": "add"}, headers=h).status_code == 422
    assert client.put("/siris/hub/v1/health/tags/list", json={"key": "nap", "action": "eat"}, headers=h).status_code == 422
    # Someone else's list is their own.
    assert "worked_late" not in {t["key"] for t in client.get("/siris/hub/v1/health/tags", headers={"X-Siris-User": "tags-hub-other"}).json()["tags"]}


def _sleep(*spans: tuple[str, str]) -> dict[str, dict]:
    data = [{"startDate": f"{a}:00 +1100", "endDate": f"{b}:00 +1100", "value": "Asleep"} for a, b in spans]
    return auto_export.parse({"data": {"metrics": [{"name": "sleep_analysis", "units": "hr", "data": data}]}})["metrics"]


def test_a_nap_comes_from_apple_health_and_is_not_added_to_the_night() -> None:
    night = ("2026-12-01 23:00", "2026-12-02 06:00")
    with_nap = _sleep(night, ("2026-12-02 14:00", "2026-12-02 14:30"))["2026-12-02"]
    assert with_nap["nap_hours"] == 0.5 and with_nap["sleep_hours"] == 7.0
    assert sleep_tags.value("nap", with_nap, False) is True
    without = _sleep(night)["2026-12-02"]
    assert without["nap_hours"] == 0 and sleep_tags.value("nap", without, False) is False
    # Back to sleep at 5am, or five minutes on the couch, isn't a nap.
    assert _sleep(("2026-12-01 21:30", "2026-12-02 02:30"), ("2026-12-02 05:00", "2026-12-02 06:30"))["2026-12-02"]["nap_hours"] == 0
    assert _sleep(night, ("2026-12-02 14:00", "2026-12-02 14:05"))["2026-12-02"]["nap_hours"] == 0
    # Summarised a sleep at a time, as Health Auto Export can send it.
    data = [{"date": "2026-12-02 00:00:00 +1100", "sleepStart": "2026-12-01 23:00:00 +1100", "sleepEnd": "2026-12-02 06:00:00 +1100", "totalSleep": 6.8},
            {"date": "2026-12-02 00:00:00 +1100", "sleepStart": "2026-12-02 13:00:00 +1100", "sleepEnd": "2026-12-02 14:00:00 +1100", "totalSleep": 0.8}]
    m = auto_export.parse({"data": {"metrics": [{"name": "sleep_analysis", "units": "hr", "data": data}]}})["metrics"]["2026-12-02"]
    assert m["nap_hours"] == 0.8 and m["sleep_hours"] == 6.8


def test_evenings_without_a_late_workout_are_known_so_late_workouts_are_weighed(siris) -> None:
    """Since 4.63 an evening with no workout counted as not known, so there was nothing to compare late workouts with."""
    today = overview.today(siris)
    _days(siris, 24, {"active_energy_kcal": 500.0, "sleep_hours": 7.5}, start=0)
    late = {(today - timedelta(days=i)).isoformat() for i in range(2, 12)}
    siris.health.record_workouts({d: [{"start": f"{d}T19:30:00", "name": "Run", "minutes": 30}] for d in late}, source="sirisos")
    assert "a late workout" in {f["factor"] for f in sleep_factors.find(siris, today)["factors"]}
