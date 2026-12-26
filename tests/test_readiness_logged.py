"""Alcohol, how rested you feel, symptoms, recent training, the HRV week and broken sleep in readiness. The cases in
tests/data/readiness_cases.json are the same file as in My SETSTRA's tests (`ReadinessCasesTests`), so both give the
same score: change the rule in both or neither."""

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.siris import SirisAI
from app.core.user_context import set_current_user_id
from app.health import auto_export, battery, logged, overview, scores, sleep_tags

SHARED = json.loads((Path(__file__).parent / "data" / "readiness_cases.json").read_text())
CASES, USUAL = SHARED["cases"], SHARED["usual"]
ON = date(2026, 12, 26)


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_shared_cases(case) -> None:
    days = {d: {m: v for m, v in {**figures, **case["changes"].get(d, {})}.items() if v is not None} for d, figures in USUAL.items()}
    r = logged.apply(scores.readiness(days, date.fromisoformat(SHARED["on"])), logged.Logged(**case["logged"]))
    want = case["expect"]
    assert (r["score"], r["band"], r["base"], r["drop"]) == (want["score"], want["band"], want["base"], want["drop"])
    assert [[p["key"], p["score"], p["text"]] for p in r["contributors"]] == want["parts"]


def score(name: str) -> int:
    return next(c["expect"]["score"] for c in CASES if c["name"] == name)


def test_the_cases_say_what_was_asked_for() -> None:
    usual = score("a usual morning")
    assert usual - 5 < score("one drink") < usual and usual - 11 <= score("three drinks that don't show in the night") <= usual - 6
    assert score("drinks and tired is one bad night") > usual - 14 - 10  # not both in full
    assert score("in between says nothing") == usual < score("rested") <= usual + 5
    assert score("a fever") == 40 and score("a cold") == 60 and score("a cap never lifts a low score") < 60
    for worse in ("three hard days", "a broken night", "a week of low HRV"):
        assert usual - 8 <= score(worse) < usual


@pytest.mark.parametrize(("text", "cap"), [
    ("Fever since lunch", 40), ("fever over 39", 40), ("chest pain on the stairs", 40), ("Not feeling well, chills", 40),
    ("bad head cold", 60), ("sore throat", 60), ("no fever but a cough", 60), ("feel sick", 60),
    ("no fever", None), ("the fever's gone", None), ("cough is gone", None), ("sore knee", None), ("cold hands", None), ("headache since lunch", None)])
def test_which_symptoms_hold_it_down(text, cap) -> None:
    assert logged.symptom_cap(text) == cap


@pytest.fixture
def siris(client: TestClient, monkeypatch):
    s = SirisAI(settings=Settings(timezone="UTC"))
    set_current_user_id("readiness-logged")
    s.health.delete("2026-01-01", "2027-12-31")
    for key in ("health_readiness", "health_readiness_rules", overview.APP_KEY, "health_charge_app"):
        s.state.set(f"{key}:readiness-logged", None)
    monkeypatch.setattr(overview, "today", lambda _: ON)
    yield s
    set_current_user_id("default")


def nights(siris) -> None:
    siris.health.record_days({d: {k: v for k, v in m.items() if k != "training_load"} for d, m in USUAL.items()}, source="sirisos")


def ready(siris, on=ON):
    return overview.morning_readiness(siris, on, overview.days(siris, on), datetime(2026, 12, 26, 11))


def test_logging_after_the_morning_is_kept_changes_it_and_taking_it_back_changes_it_back(siris) -> None:
    nights(siris)
    before = ready(siris)
    assert before["locked"] and "alcohol" not in [c["key"] for c in before["contributors"]]
    eve = (ON - timedelta(days=1)).isoformat()
    siris.health.record({"alcohol_drinks": 3.0}, eve, source="manual")
    after = ready(siris)
    assert after["score"] < before["score"] and "alcohol" in [c["key"] for c in after["contributors"]]
    assert overview.recent_readiness(siris, ON, 1)[0]["score"] == after["score"]  # the history says the same
    siris.health.record({"alcohol_drinks": 0.0}, eve, source="manual")
    assert ready(siris) == before
    note = siris.health.add_note("symptom", "fever", ON.isoformat())
    assert ready(siris)["score"] == 40
    assert siris.health.delete_note(note["id"]) and ready(siris) == before


def test_a_fever_lifts_over_two_days(siris) -> None:
    siris.health.add_note("symptom", "fever", (ON - timedelta(days=2)).isoformat())
    siris.health.add_note("feeling", "fever", ON.isoformat())  # not a symptom: left alone
    got = logged.by_day(siris, ON - timedelta(days=3), ON + timedelta(days=1))
    assert {d: v.cap for d, v in got.items()} == {"2026-12-24": 40, "2026-12-25": 40, "2026-12-26": 60}


def test_a_drink_after_midnight_is_the_evening_befores(siris) -> None:
    body = {"data": {"metrics": [{"name": "number_of_alcoholic_beverages", "units": "count", "data": [
        {"date": "2026-12-25 20:00:00 +1100", "qty": 2}, {"date": "2026-12-26 00:40:00 +1100", "qty": 1}, {"date": "2026-12-26 19:00:00 +1100", "qty": 1}]}]}}
    siris.health.store_parsed(auto_export.parse(body), "health_auto_export")
    got = logged.by_day(siris, ON, ON + timedelta(days=1))
    assert got["2026-12-26"].drinks == 3 and got["2026-12-27"].drinks == 1


def test_a_drink_logged_here_adds_to_apple_healths(siris) -> None:
    siris.health.record({"alcohol_drinks": 1.0}, "2026-12-25", source="health_auto_export")
    siris.health.record({"alcohol_drinks": 2.0}, "2026-12-25", source="manual")  # what the log tool keeps: 1 + 1
    assert siris.health.days("2026-12-25")["2026-12-25"]["alcohol_drinks"] == 2
    assert logged.by_day(siris, ON, ON)["2026-12-26"].drinks == 2


def app_day(**extra) -> dict:
    return {"day": ON.isoformat(), "score": 82, "band": "Primed", "advice": "", "parts": [
        {"key": "sleep_hours", "label": "Sleep", "unit": "h", "value": 7.5, "usual": 7.5, "score": 100, "text": "Slept"}], "summary": "Slept", **extra}


def test_the_alcohol_tag_counts_as_two_drinks_unless_you_said_how_many(siris) -> None:
    eve = "2026-12-25"
    siris.health.record({sleep_tags.metric("alcohol"): 1.0}, eve, source="sirisos")
    assert logged.by_day(siris, ON, ON)["2026-12-26"] == logged.Logged(drinks=2.0, tagged=True)
    siris.health.record({"alcohol_drinks": 4.0}, eve, source="manual")
    assert logged.by_day(siris, ON, ON)["2026-12-26"] == logged.Logged(drinks=4.0)
    siris.health.record({sleep_tags.metric("alcohol"): 0.0}, eve, source="sirisos")  # you say there was none: yours wins
    assert logged.by_day(siris, ON, ON) == {}


def test_my_setstras_morning_gets_the_same_put_on_top(siris) -> None:
    nights(siris)
    siris.health.record({"alcohol_drinks": 3.0}, "2026-12-25", source="manual")
    sig = overview.sleep_debt.rule(siris).signature
    overview.keep_app_mornings(siris, [app_day(base=81.6, drop=2.0)], sig, "1", 7)
    got = ready(siris)
    assert got["source"] == "My SETSTRA" and got["score"] == round(81.6 - 8)
    # An app from before this rule sent it: worked out here until it's updated.
    assert overview.keep_app_mornings(siris, [app_day()], sig, "0.98.0", 6)["used"] is False
    assert ready(siris).get("source") is None


def test_the_charge_starts_from_the_readiness_shown(siris) -> None:
    nights(siris)
    battery.keep_app_charge(siris, {"day": ON.isoformat(), "start": 82, "woke": "2026-12-25T20:00:00Z", "workouts": []})
    overview.keep_app_mornings(siris, [app_day(base=81.6, drop=2.0)], overview.sleep_debt.rule(siris).signature, "1", 7)
    siris.health.record({"alcohol_drinks": 3.0}, "2026-12-25", source="manual")
    r = ready(siris)
    assert battery.today(siris, r, overview.days(siris, ON), ON, datetime(2026, 12, 26, 11))["start"] == r["score"]


def test_training_is_by_effort_and_one_workout_from_two_apps_counts_once() -> None:
    run = {"name": "Outdoor Run", "start": "2026-12-25 07:00:00 +1100", "minutes": 50, "avg_hr": 160}
    twin = {"name": "Running", "start": "2026-12-25 07:02:00 +1100", "minutes": 48}
    lift = {"name": "Traditional Strength Training", "start": "2026-12-25 18:00:00 +1100", "minutes": 60, "avg_hr": 85}
    assert battery.training_load([run, twin], 52, 186) == battery.training_load([run], 52, 186) == 34
    assert battery.training_load([lift], 52, 186) == 24  # not the 19 its heart rate says


def test_the_routes(client: TestClient, siris) -> None:
    head = {"X-Siris-User": "readiness-logged"}
    siris.health.record({"alcohol_drinks": 2.0, "rested": 4.0}, "2026-12-25", source="manual")
    note = siris.health.add_note("symptom", "chills all night", "2026-12-25")
    got = client.get("/siris/hub/v1/health/readiness/logged", headers=head).json()
    assert got["days"] == [{"day": "2026-12-25", "drinks": None, "rested": 4, "cap": 40, "tagged": False}, {"day": "2026-12-26", "drinks": 2.0, "rested": None, "cap": 40, "tagged": False}]
    assert "chills" not in json.dumps(got)
    assert client.delete(f"/siris/hub/v1/health/notes/{note['id']}", headers=head).json()["removed"] == note["id"]
    assert client.delete(f"/siris/hub/v1/health/notes/{note['id']}", headers=head).status_code == 404
