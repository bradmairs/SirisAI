"""A readiness score worked out without last night's sleep says so."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest

from app.cortex import instant
from app.health import gym_week, overview, sleep_tags
from tests.test_health_energy import ON, USER, _clean, _history, _siris  # noqa: F401 - _clean is used by name

DAY = ON.isoformat()


@pytest.fixture(autouse=True)
def _no_app_mornings(_clean: None) -> Any:  # noqa: F811
    siris = _siris()
    siris.state.delete(overview._app_key())  # noqa: SLF001
    yield
    siris.state.delete(overview._app_key())  # noqa: SLF001


def _ready(siris: Any, hour: int = 9) -> dict[str, Any]:
    return overview.build(siris, ON, datetime(ON.year, ON.month, ON.day, hour))["readiness"]


def test_a_night_without_the_watch() -> None:
    siris = _siris()
    _history(siris)
    r = _ready(siris, 9)   # nothing from last night: the day before's figures
    assert r["without_sleep"] == {"label": "Without last night's sleep", "waiting": True, "text":
                                  "Last night's sleep isn't in yet, so readiness is worked out without it. HRV and resting heart rate are from the day before."}
    late = _ready(siris, 15)
    assert late["locked"] and late["without_sleep"]["waiting"] is False and late["without_sleep"]["text"].startswith("No sleep was recorded last night")
    assert late["score"] == r["score"] and {k: v for k, v in late.items() if k != "without_sleep"} == siris.state.get(f"health_readiness:{USER}")[DAY]
    siris.health.record({"heart_rate_variability": 50, "resting_heart_rate": 55}, DAY, USER, source="health_auto_export")
    assert "day before" in _ready(siris, 16)["without_sleep"]["text"]   # kept as it was: still the day before's


def test_todays_own_figures_are_not_called_the_day_befores() -> None:
    siris = _siris()
    _history(siris)
    siris.health.record({"heart_rate_variability": 50}, DAY, USER, source="health_auto_export")
    assert _ready(siris)["without_sleep"]["text"].endswith("worked out without it. Resting heart rate is from the day before.")
    siris.health.record({"resting_heart_rate": 55}, DAY, USER, source="health_auto_export")
    assert _ready(siris)["without_sleep"]["text"].endswith("worked out without it.")


def test_it_goes_once_the_night_is_in() -> None:
    siris = _siris()
    _history(siris)
    assert _ready(siris, 15)["without_sleep"]
    siris.health.record({"sleep_hours": 7.5, "hrv_overnight": 70}, DAY, USER, source="health_auto_export")
    r = _ready(siris, 16)
    assert "without_sleep" not in r and any(c["key"] == "sleep_hours" for c in r["contributors"])
    assert overview.recent_readiness(siris, ON, 1) == [{"date": DAY, "score": r["score"], "band": r["band"]}]


@pytest.mark.parametrize(("parts", "labelled"), [
    ([{"key": "heart_rate_variability", "value": 50, "score": 60, "text": "HRV"}], True), ([{"key": "sleep_hours", "value": None, "score": 0, "text": "No sleep"}], True),
    ([{"key": "sleep_hours", "value": 7.5, "usual": 7.5, "score": 100, "text": "Slept"}], False), ([], False)])
def test_my_setstras_scores_too(parts: list[dict[str, Any]], labelled: bool) -> None:
    siris = _siris()
    _history(siris)
    sent = {"day": DAY, "score": 53, "band": "Steady", "advice": "Take it steady.", "parts": parts}
    assert overview.keep_app_mornings(siris, [sent], overview.sleep_debt.rule(siris).signature, "1", overview.APP_RULES)["used"]
    r = _ready(siris)
    assert r["source"] == "My SETSTRA" and r["score"] == 53 and ("without_sleep" in r) is labelled
    if labelled:   # the night reached here, but the app's score doesn't have it
        siris.health.record({"sleep_hours": 7.5}, DAY, USER, source="health_auto_export")
        assert _ready(siris)["without_sleep"]["text"] == "Readiness was worked out before last night's sleep came in."


def test_it_is_said_and_past_mornings_are_marked(monkeypatch: pytest.MonkeyPatch) -> None:
    siris = _siris()
    _history(siris)
    built = overview.build(siris, ON, datetime(ON.year, ON.month, ON.day, 15))
    assert "No sleep was recorded last night" in overview.text(built)
    said = instant._health(siris, None, False).say(built)  # noqa: SLF001
    assert said.startswith(f"Your readiness is {built['readiness']['score']}, ") and "No sleep was recorded last night" in said
    assert built["readiness_history"][-1]["without_sleep"] is True
    siris.health.record({"stressed": 1.0}, (ON - timedelta(days=1)).isoformat(), USER, source="sirisos")
    monkeypatch.setattr(overview, "today", lambda s: ON)
    monkeypatch.setattr(sleep_tags, "first_day", lambda s: ON - timedelta(days=10))
    row = next(e for e in sleep_tags.history(siris, ON - timedelta(days=1), 2) if e["date"] == (ON - timedelta(days=1)).isoformat())
    assert row["without_sleep"] is True and row["readiness"] == built["readiness"]["score"]


def test_the_lighter_workout_says_it(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.health import gym

    monkeypatch.setattr(gym, "latest", lambda s: {"next": {"day": "Push", "exercises": [{"name": "Press", "sets": 3, "reps": 8, "weight": 40}]}})
    low = {"score": 40, "band": "Recover"}
    assert "Readiness is 40 (recover), so" in gym_week.lighter_plan(None, low)["text"]  # type: ignore[arg-type, index]
    assert "(recover, without last night's sleep), so" in gym_week.lighter_plan(None, {**low, "without_sleep": {"text": ""}})["text"]  # type: ignore[arg-type, index]
