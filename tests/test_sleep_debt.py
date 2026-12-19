"""Sleep debt in readiness (4.53): the average a night short of 8 hours over the last 14 nights. Only significant debt
(0.75 h a night or more) counts, as a factor of its own. The expected values are shared with My SETSTRA's
ReadinessTests.swift (`testSleepDebt...`), so both work out the same score."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.siris import SirisAI
from app.core.user_context import set_current_user_id
from app.health import overview, scores

ON = date(2026, 12, 19)
USER = "sleep-debt"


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


def test_a_fortnight_of_seven_hour_nights_counts_against_readiness() -> None:
    d = days(lambda i: 6.5 + 0.5 * (i % 3), 7.0)
    assert scores.sleep_debt(d, ON) == (1.0, 14)
    r = scores.readiness(d, ON)
    assert r["score"] == 65 and r["band"] == "Steady"
    assert parts(r) == [("heart_rate_variability", 37), ("sleep_debt", 60), ("resting_heart_rate", 67), ("sleep_hours", 100)]
    debt = next(c for c in r["contributors"] if c["key"] == "sleep_debt")
    assert debt["text"] == "Sleep debt: 1.0 h a night short of 8 h over the last 14 nights"
    assert (debt["value"], debt["baseline"], debt["label"], debt["unit"]) == (1.0, 8.0, "Sleep debt", "h")


def test_enough_sleep_leaves_it_out() -> None:
    d = days(lambda i: 8 + 0.25 * (i % 3), 8.2)
    assert scores.sleep_debt(d, ON) == (0.0, 14)
    r = scores.readiness(d, ON)
    assert r["score"] == 66
    assert parts(r) == [("heart_rate_variability", 37), ("resting_heart_rate", 67), ("sleep_hours", 98)]


def test_it_needs_seven_nights() -> None:
    d = days(lambda i: 5.0, 5.0, nights=5)
    assert scores.sleep_debt(d, ON) is None
    assert scores.readiness(d, ON)["score"] == 41


def test_heavy_debt_leads_the_summary() -> None:
    d = days(lambda i: 5.5 + 0.25 * (i % 2), 6.0)
    debt, nights = scores.sleep_debt(d, ON)
    assert round(debt, 4) == 2.3393 and nights == 14
    r = scores.readiness(d, ON)
    assert r["score"] == 46
    assert parts(r) == [("sleep_debt", 6), ("heart_rate_variability", 37), ("sleep_hours", 64), ("resting_heart_rate", 67)]
    assert r["summary"] == "Sleep debt: 2.3 h a night short of 8 h over the last 14 nights"


def test_a_long_night_pays_some_back_and_it_never_goes_below_nothing() -> None:
    d = {(ON - timedelta(days=i)).isoformat(): {"sleep_hours": 6.0 if i % 2 else 10.0} for i in range(14)}
    assert scores.sleep_debt(d, ON) == (0.0, 14)
    d = {(ON - timedelta(days=i)).isoformat(): {"sleep_hours": 7.0 if i < 13 else 3.0} for i in range(14)}
    assert scores.sleep_debt(d, ON) == (pytest.approx(18 / 14), 14)
    assert scores.sleep_debt({**d, (ON - timedelta(days=14)).isoformat(): {"sleep_hours": 0.0}}, ON) == (pytest.approx(18 / 14), 14)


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
    assert kept["rules"] == overview.RULES >= 3
    assert any(c["key"] == "sleep_debt" and c["score"] == 20 for c in kept["contributors"])  # 2 h a night short
