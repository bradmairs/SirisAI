"""4.63: yesterday's tags (ticked from Apple Health where it knows, yours win) and what SirisAI learns from How rested."""

from datetime import date, timedelta

from fastapi.testclient import TestClient

from app.core.siris import get_siris
from app.core.user_context import set_current_user_id
from app.health import rested_learning, sleep_tags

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
    assert tags["late_caffeine"] == {"key": "late_caffeine", "label": "Late caffeine", "on": True, "source": "apple_health"}
    assert tags["enough_water"]["on"] and not tags["alcohol"]["on"] and tags["alcohol"]["source"] == "apple_health"
    assert not tags["late_meal"]["on"] and tags["late_screen"]["source"] is None
    put = client.put("/siris/hub/v1/health/tags", json={"date": day.isoformat(), "tags": {"late_caffeine": False, "late_screen": True}}, headers=H).json()
    tags = {t["key"]: t for t in put["tags"]}
    assert tags["late_caffeine"] == {"key": "late_caffeine", "label": "Late caffeine", "on": False, "source": "you"}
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
