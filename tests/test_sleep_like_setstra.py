"""Sleep worked out and scored as My SETSTRA does (4.52), so SirisOS and the app show the same hours, sleep score and
readiness. The expected values are SETSTRA's own (SleepScoreTests.swift)."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.siris import SirisAI
from app.core.user_context import set_current_user_id
from app.db.models import HealthReading, HealthSample
from app.db.session import SessionLocal
from app.health import auto_export, overview, scores

USER = "sleep-like-setstra"


@pytest.fixture
def siris(client: TestClient):
    with SessionLocal() as session:
        for model in (HealthReading, HealthSample):
            session.query(model).filter(model.user_id == USER).delete(synchronize_session=False)
        session.commit()
    s = SirisAI(settings=Settings(timezone="UTC"))
    set_current_user_id(USER)
    yield s
    set_current_user_id("default")

Z = " +1100"


def seg(start: str, end: str, value: str) -> dict[str, str]:
    return {"startDate": start + Z, "endDate": end + Z, "value": value}


def night(data: list[dict[str, str]]) -> dict[str, dict]:
    return auto_export.parse({"data": {"metrics": [{"name": "sleep_analysis", "units": "hr", "data": data}]}})


def test_a_night_with_stages_scores_as_setstra_scores_it() -> None:
    p = night([seg("2026-12-01 23:00:00", "2026-12-02 01:00:00", "Core"), seg("2026-12-02 01:00:00", "2026-12-02 02:00:00", "Deep"),
               seg("2026-12-02 02:00:00", "2026-12-02 02:30:00", "Awake"), seg("2026-12-02 02:30:00", "2026-12-02 04:00:00", "REM"),
               seg("2026-12-02 04:00:00", "2026-12-02 06:30:00", "Core")])
    m = p["metrics"]["2026-12-02"]
    assert (m["sleep_hours"], m["sleep_awake_h"], m["sleep_deep_h"], m["sleep_rem_h"]) == (7.0, 0.5, 1.0, 1.5)
    s = scores.sleep_score({"hours": 7.0, "awake": 0.5, "deep": 1.0, "rem": 1.5, "core": 4.5, "start": "2026-12-01 23:00:00" + Z}, 7.5, [])
    assert [x["key"] for x in s["parts"]] == ["stages", "duration", "efficiency"]
    assert (s["score"], s["band"]) == (85, "Good")


def test_a_short_late_night_scores_poorly_for_its_bedtime() -> None:
    usual = [300.0] * 10  # 11pm
    s = scores.sleep_score({"hours": 4.8, "awake": 0.2, "start": "2026-12-12 02:00:00" + Z}, 7.8, usual)
    assert s["band"] == "Poor" and s["parts"][0]["key"] == "timing" and "regular bedtime" in s["advice"]


def test_the_iphone_and_the_watch_recording_the_same_night_count_it_once() -> None:
    """Before 4.52 every piece was added up: the iPhone's plain Asleep on top of the Watch's stages came out 14 hours."""
    p = night([seg("2026-12-01 23:00:00", "2026-12-02 06:00:00", "Asleep"),  # the iPhone
               seg("2026-12-01 23:00:00", "2026-12-02 02:00:00", "Core"), seg("2026-12-02 02:00:00", "2026-12-02 06:00:00", "Deep"),
               seg("2026-12-01 22:00:00", "2026-12-02 06:30:00", "In Bed"),
               seg("2026-12-02 14:00:00", "2026-12-02 14:30:00", "Asleep")])  # a nap isn't the night
    m = p["metrics"]["2026-12-02"]
    assert m["sleep_hours"] == 7.0 and m["sleep_awake_h"] == 0
    # In bed and awake don't move when you fell asleep.
    assert p["sleep"]["2026-12-02"] == {"start": "2026-12-01 23:00:00" + Z, "end": "2026-12-02 06:00:00" + Z}


def test_the_history_is_scored_again_by_the_new_rules_this_morning_included(siris: SirisAI) -> None:
    user = USER
    on = overview.today(siris)
    days = {(on - timedelta(days=i)).isoformat(): {"sleep_hours": 7.5, "resting_heart_rate": 55.0, "hrv_overnight": 60.0}
            for i in range(1, 40)}
    siris.health.record_days(days, user, "sirisos")
    yesterday, today = (on - timedelta(days=1)).isoformat(), on.isoformat()
    siris.state.set(f"health_readiness:{user}", {yesterday: {"score": 12, "locked": True, "locked_at": "x"},
                                                 today: {"score": 13, "locked": True, "locked_at": "y"}})
    siris.state.set(f"health_readiness_rules:{user}", None)
    overview.rescore_once(siris)
    kept = siris.state.get(f"health_readiness:{user}")
    assert kept[yesterday]["score"] != 12 and kept[yesterday]["locked_at"] == "x" and kept[yesterday]["rules"] == overview.RULES
    assert kept[today]["score"] == 13  # nothing on file for today yet, so nothing to score it from
    first = kept[yesterday]["score"]
    # A night sent again (shorter, counted once now) moves that morning's score with it.
    before = siris.health.days(yesterday, yesterday)
    siris.health.record_days({yesterday: {"sleep_hours": 4.0}}, user, "sirisos")
    assert overview.rescore_changed(siris, before, siris.health.days(yesterday, yesterday)) == 1
    assert siris.state.get(f"health_readiness:{user}")[yesterday]["score"] < first


def test_old_scores_are_not_kept_once_the_rules_are_current(siris: SirisAI) -> None:
    user = USER
    siris.state.set(f"health_readiness_rules:{user}", overview.RULES)
    old = (overview.today(siris) - timedelta(days=3)).isoformat()
    siris.state.set(f"health_readiness:{user}", {old: {"score": 99}})
    overview.rescore_once(siris)
    assert siris.state.get(f"health_readiness:{user}")[old]["score"] == 99
