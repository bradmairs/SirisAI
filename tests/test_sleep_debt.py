"""Sleep debt in readiness (4.60): the hours owed against 7.5 hours a night (unless changed) over the last 14 nights.
4.63: last night's sleep is scored against the same target, and any debt takes points off (3 for every 7 h owed, up to
15), shown as a part of its own; it can be turned off. The expected values
are shared with My SETSTRA's ReadinessTests.swift (`testSleepDebt...`), so both work out the same score. The scores moved by a point
when the HRV week came in and the weights changed (alcohol and the rest, 2026-12-26)."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.siris import SirisAI
from app.core.user_context import set_current_user_id
from app.health import overview, scores, sleep_debt

ON = date(2026, 12, 19)
USER = "sleep-debt"
EIGHT, OFF = scores.DebtRule(target_h=8.0), scores.DebtRule(in_readiness=False)


def days(sleep, today_sleep: float, nights: int = 30) -> scores.Days:
    out: scores.Days = {}
    for i in range(1, 31):
        m = {"hrv_overnight": 60.0 + 4 * (i % 5), "resting_heart_rate": 52.0 + (i % 4)}
        if i <= nights:
            m["sleep_hours"] = sleep(i)
        out[(ON - timedelta(days=i)).isoformat()] = m
    out[ON.isoformat()] = {"hrv_overnight": 62.0, "resting_heart_rate": 53.0, "sleep_hours": today_sleep}
    return out


def parts(r: dict) -> list[tuple[str, int]]:
    return [(c["key"], c["score"]) for c in r["contributors"]]


def test_a_fortnight_of_seven_hour_nights_owes_seven_hours() -> None:
    d = days(lambda i: 6.5 + 0.5 * (i % 3), 7.0)
    assert scores.sleep_debt(d, ON) == (7.0, 14)
    r = scores.readiness(d, ON)
    assert r["score"] == 57 and r["band"] == "Steady"
    assert parts(r) == [("heart_rate_variability", 37), ("hrv_trend", 48), ("resting_heart_rate", 67), ("sleep_debt", 80), ("sleep_hours", 83)]
    debt = next(c for c in r["contributors"] if c["key"] == "sleep_debt")
    assert debt["text"] == "Sleep debt: 7.0 h owed against 7.5 h a night over the last 14 nights" and debt["points"] == -3.0
    assert next(c for c in r["contributors"] if c["key"] == "sleep_hours")["text"] == "Slept 7.0 h of your 7.5 h target"
    assert (debt["value"], debt["baseline"], debt["label"], debt["unit"]) == (7.0, 7.5, "Sleep debt", "h")


def test_a_higher_target_owes_more() -> None:
    d = days(lambda i: 6.5 + 0.5 * (i % 3), 7.0)
    assert scores.sleep_debt(d, ON, EIGHT) == (14.0, 14)
    r = scores.readiness(d, ON, EIGHT)
    assert r["score"] == 49
    assert parts(r) == [("heart_rate_variability", 37), ("hrv_trend", 48), ("sleep_debt", 60), ("resting_heart_rate", 67), ("sleep_hours", 69)]
    assert next(c for c in r["contributors"] if c["key"] == "sleep_debt")["text"] == "Sleep debt: 14.0 h owed against 8 h a night over the last 14 nights"


def test_turned_off_it_is_left_out_of_readiness() -> None:
    d = days(lambda i: 5.5 + 0.25 * (i % 2), 6.0)
    assert scores.sleep_debt(d, ON, OFF) == (25.75, 14)
    r = scores.readiness(d, ON, OFF)
    assert r["score"] == 49
    assert parts(r) == [("heart_rate_variability", 37), ("hrv_trend", 48), ("sleep_hours", 50), ("resting_heart_rate", 67)]


def test_enough_sleep_leaves_it_out() -> None:
    d = days(lambda i: 8 + 0.25 * (i % 3), 8.2)
    assert scores.sleep_debt(d, ON) == (0.0, 14)
    r = scores.readiness(d, ON)
    assert r["score"] == 65
    assert parts(r) == [("heart_rate_variability", 37), ("hrv_trend", 48), ("resting_heart_rate", 67), ("sleep_hours", 100)]
    assert r["contributors"][-1]["text"] == "Slept 8.2 h, your 7.5 h target met"


def test_it_needs_seven_nights() -> None:
    d = days(lambda i: 5.0, 5.0, nights=5)
    assert scores.sleep_debt(d, ON) is None
    assert scores.readiness(d, ON)["score"] == 38


def test_heavy_debt_leads_the_summary() -> None:
    d = days(lambda i: 5.5 + 0.25 * (i % 2), 6.0)
    assert scores.sleep_debt(d, ON) == (25.75, 14)
    r = scores.readiness(d, ON)
    assert r["score"] == 38
    assert parts(r) == [("sleep_debt", 26), ("heart_rate_variability", 37), ("hrv_trend", 48), ("sleep_hours", 50), ("resting_heart_rate", 67)]
    assert r["summary"] == "Sleep debt: 25.8 h owed against 7.5 h a night over the last 14 nights"


def test_a_little_short_of_the_target_with_a_little_debt_is_not_full_marks() -> None:
    """Brad, 2026-12-21: 7.3 h against a 7.5 h target, about 5 h owed over two weeks, and sleep still scored 100."""
    d = days(lambda i: 7.5 - (5 / 14 if i < 14 else 0), 7.3)
    r = scores.readiness(d, ON)
    assert round(scores.sleep_debt(d, ON)[0], 1) == 4.8
    assert r["score"] == 61
    assert parts(r) == [("heart_rate_variability", 37), ("hrv_trend", 48), ("resting_heart_rate", 67), ("sleep_debt", 86), ("sleep_hours", 93)]
    assert next(c for c in r["contributors"] if c["key"] == "sleep_debt")["points"] == -2.1


def test_a_long_night_pays_some_back_and_it_never_goes_below_nothing() -> None:
    d = {(ON - timedelta(days=i)).isoformat(): {"sleep_hours": 5.0 if i % 2 else 10.0} for i in range(14)}
    assert scores.sleep_debt(d, ON) == (0.0, 14)
    d = {(ON - timedelta(days=i)).isoformat(): {"sleep_hours": 7.0 if i < 13 else 3.0} for i in range(14)}
    assert scores.sleep_debt(d, ON) == (pytest.approx(11.0), 14)
    assert scores.sleep_debt({**d, (ON - timedelta(days=14)).isoformat(): {"sleep_hours": 0.0}}, ON) == (pytest.approx(11.0), 14)


@pytest.fixture
def siris(client: TestClient):
    s = SirisAI(settings=Settings(timezone="UTC"))
    set_current_user_id(USER)
    yield s
    set_current_user_id("default")


def test_kept_mornings_are_scored_again_with_sleep_debt(siris: SirisAI) -> None:
    on = overview.today(siris)
    siris.health.record_days({(on - timedelta(days=i)).isoformat(): {"sleep_hours": 6.0, "resting_heart_rate": 55.0, "hrv_overnight": 60.0}
                              for i in range(1, 40)}, USER, "sirisos")
    yesterday = (on - timedelta(days=1)).isoformat()
    siris.state.set(f"health_readiness:{USER}", {yesterday: {"score": 70, "locked": True, "locked_at": "x", "rules": 2}})
    siris.state.set(f"health_readiness_rules:{USER}", 2)  # scored by 4.52's rules
    overview.rescore_once(siris)
    kept = siris.state.get(f"health_readiness:{USER}")[yesterday]
    assert kept["rules"] == overview.RULES >= 5
    # 1.5 h a night short of 7.5 h for 14 nights: 21 h owed.
    assert any(c["key"] == "sleep_debt" and c["value"] == 21.0 and c["score"] == 40 for c in kept["contributors"])


def test_changing_the_settings_scores_every_kept_morning_again(siris: SirisAI) -> None:
    siris.state.set(sleep_debt.KEY, {})  # the suite shares one database: start from the defaults, whatever ran before
    on = overview.today(siris)
    siris.health.record_days({(on - timedelta(days=i)).isoformat(): {"sleep_hours": 6.0, "resting_heart_rate": 55.0, "hrv_overnight": 60.0}
                              for i in range(0, 40)}, USER, "sirisos")
    siris.state.set(f"health_readiness_rules:{USER}", overview.RULES)
    days_kept = [(on - timedelta(days=i)).isoformat() for i in range(0, 3)]
    siris.state.set(f"health_readiness:{USER}", {d: {"score": 99, "locked": True, "locked_at": "x", "rules": overview.RULES} for d in days_kept})
    out = sleep_debt.save(siris, {"in_readiness": False})
    assert out["changed"] and out["rescored"] == 3 and out["in_readiness"] is False and out["updated_at"]
    kept = siris.state.get(f"health_readiness:{USER}")
    assert all(not any(c["key"] == "sleep_debt" for c in kept[d]["contributors"]) for d in days_kept), "this morning's too"
    off = kept[on.isoformat()]["score"]
    sleep_debt.save(siris, {"in_readiness": True, "target_h": 8.0})
    kept = siris.state.get(f"health_readiness:{USER}")
    debt = next(c for c in kept[on.isoformat()]["contributors"] if c["key"] == "sleep_debt")
    assert (debt["value"], debt["baseline"]) == (28.0, 8.0) and kept[on.isoformat()]["score"] < off


def test_the_newer_change_wins_whichever_app_made_it(siris: SirisAI) -> None:
    siris.state.set(sleep_debt.KEY, {})
    first = sleep_debt.save(siris, {"target_h": 8.0, "updated_at": "2026-12-20T09:00:00Z"})
    assert first["changed"] and first["updated_at"] == "2026-12-20T09:00:00Z"
    stale = sleep_debt.save(siris, {"target_h": 7.0, "in_readiness": False, "updated_at": "2026-12-20T08:00:00+00:00"})
    assert not stale["changed"] and (stale["target_h"], stale["in_readiness"]) == (8.0, True)
    newer = sleep_debt.save(siris, {"in_readiness": False, "updated_at": "2026-12-20T20:00:00+10:00"})  # 10:00 UTC
    assert newer["changed"] and (newer["target_h"], newer["in_readiness"], newer["updated_at"]) == (8.0, False, "2026-12-20T10:00:00Z")
    with pytest.raises(ValueError):
        sleep_debt.save(siris, {"target_h": 12})


def test_the_hub_route(siris: SirisAI, client: TestClient) -> None:
    siris.state.set(sleep_debt.KEY, {})
    got = client.get("/siris/hub/v1/health/sleep-debt").json()
    assert (got["target_h"], got["in_readiness"], got["updated_at"]) == (7.5, True, None)
    put = client.put("/siris/hub/v1/health/sleep-debt", json={"target_h": 7.0}).json()
    assert put["target_h"] == 7.0 and put["changed"] is True
    assert client.put("/siris/hub/v1/health/sleep-debt", json={"target_h": 5}).status_code == 422
    siris.state.set(sleep_debt.KEY, {})


def test_my_setstra_mornings_are_used_as_they_are(siris: SirisAI, client: TestClient) -> None:
    """4.63: My SETSTRA sends the mornings it worked out, and SirisOS shows those, so the two never differ."""
    siris.state.set(sleep_debt.KEY, {})
    on = overview.today(siris)
    day = (on - timedelta(days=1)).isoformat()
    morning = {"day": day, "score": 93, "band": "Primed", "advice": "A good day to push.", "early": False, "summary": "Slept 7.3 h",
               "parts": [{"key": "sleep_hours", "label": "Sleep", "unit": "h", "value": 7.3, "usual": 7.5, "score": 93, "text": "Slept 7.3 h"}],
               "flags": []}
    out = overview.keep_app_mornings(siris, [morning, {"day": "nonsense", "score": 50}], scores.DebtRule().signature, "0.83.0", overview.APP_RULES)
    assert out == {"kept": 1, "days": 1, "used": True}
    assert overview.morning_readiness(siris, on - timedelta(days=1), overview.days(siris, on))["score"] == 93
    assert {"date": day, "score": 93, "band": "Primed"} in overview.recent_readiness(siris, on, 3)
    # scored by other sleep debt settings: they wait until the app sends them again
    overview.keep_app_mornings(siris, [morning], scores.DebtRule(target_h=8.0).signature, rules=overview.APP_RULES)
    assert overview.app_morning(siris, on - timedelta(days=1)) is None
    siris.state.set(overview._app_key(), {})  # noqa: SLF001


def _usually_seven_three(siris: SirisAI) -> str:
    """Brad's own case: 7.3 h most nights against a 7.5 h target."""
    on = overview.today(siris)
    siris.state.set(sleep_debt.KEY, {})
    siris.state.set(overview._app_key(), {})  # noqa: SLF001
    days = {(on - timedelta(days=i)).isoformat(): {"sleep_hours": 7.3, "resting_heart_rate": 55.0, "hrv_overnight": 60.0} for i in range(40)}
    siris.health.record_days(days, USER, "sirisos")
    return on.isoformat()


def test_a_change_of_rules_scores_this_morning_again_too(siris: SirisAI) -> None:
    """4.66.3: on the day 4.63's rules arrived, this morning kept 100 for 7.3 h of sleep until the next day."""
    today = _usually_seven_three(siris)
    old = {"date": today, "score": 91, "band": "Primed", "locked": True, "locked_at": "x", "rules": 6,
           "contributors": [{"key": "sleep_hours", "value": 7.3, "baseline": 7.3, "score": 100}]}
    siris.state.set(f"health_readiness:{USER}", {today: old})
    siris.state.set(f"health_readiness_rules:{USER}", 6)
    recent = overview.recent_readiness(siris, overview.today(siris), 1)  # whoever asks first
    kept = siris.state.get(f"health_readiness:{USER}")[today]
    part = next(c for c in kept["contributors"] if c["key"] == "sleep_hours")
    assert (part["score"], part["baseline"], kept["locked_at"]) == (93, 7.5, "x")
    assert any(c["key"] == "sleep_debt" for c in kept["contributors"]) and recent[0]["score"] == kept["score"]


def test_a_morning_the_app_scored_by_the_old_rule_waits_for_its_new_score(siris: SirisAI) -> None:
    today = _usually_seven_three(siris)
    part = {"key": "sleep_hours", "label": "Sleep", "unit": "h", "value": 7.3, "usual": 7.3, "score": 100, "text": ""}
    morning = {"day": today, "score": 97, "band": "Primed", "parts": [part]}
    overview.keep_app_mornings(siris, [morning], scores.DebtRule().signature, "0.84.1", overview.APP_RULES)
    on = overview.today(siris)
    ready = overview.morning_readiness(siris, on, overview.days(siris, on))
    assert next(c for c in ready["contributors"] if c["key"] == "sleep_hours")["score"] == 93
    overview.keep_app_mornings(siris, [{**morning, "score": 92, "parts": [{**part, "usual": 7.5, "score": 93}]}], scores.DebtRule().signature, "0.84.2", overview.APP_RULES)
    assert overview.morning_readiness(siris, on, overview.days(siris, on))["score"] == 92
    siris.state.set(overview._app_key(), {})  # noqa: SLF001


def test_the_sleep_score_and_the_week_go_by_the_target(siris: SirisAI) -> None:
    today = _usually_seven_three(siris)
    on = overview.today(siris)
    data = overview.days(siris, on)
    s = scores.sleep(data, {}, on)
    duration = next(p for p in s["parts"] if p["key"] == "duration")
    assert today and (duration["score"], duration["text"], s["need"]) == (93, "7.3 h of your 7.5 h target", 7.5)
    assert scores.sleep(data, {}, on, rule=EIGHT)["need"] == 8.0
    assert scores.sleep_week(data, {}, on, rule=EIGHT)["need"] == 8.0
