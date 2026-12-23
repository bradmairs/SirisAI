"""Body measurements (NEXT_VERSION): from SirisOS, in answers and in the health overview."""

from datetime import date
from types import SimpleNamespace
from typing import Any
from unittest import mock

from app.cortex.orchestrator import PRIVATE_TOOLS
from app.health import body, gym

ON = date(2026, 12, 23)


def _summary(goals: dict[str, Any] | None = None, **parts: list[tuple[str, float]]) -> dict[str, Any]:
    return {"body": {"parts": {k: [{"date": d, "value": v} for d, v in points] for k, points in parts.items()}, "goals": goals or {}}}


WAIST = [("2026-10-01", 88.0), ("2026-11-20", 86.0), ("2026-12-10", 84.5), ("2026-12-20", 84.0)]
FULL = _summary({"waist": {"target": 80, "set": "2026-11-20"}, "left_arm": {"target": 37, "set": "2026-11-01"}}, waist=WAIST,
                left_arm=[("2026-11-01", 36), ("2026-12-20", 37)], right_arm=[("2026-11-01", 37), ("2026-12-20", 38.5)], body_fat=[("2026-12-20", 17.5)])


def _siris(summary: dict[str, Any] | None, weights: list[tuple[str, float]] = ()) -> Any:  # type: ignore[assignment]
    return SimpleNamespace(state=SimpleNamespace(get=lambda key: summary), health=SimpleNamespace(series=lambda metric, since: [w for w in weights if w[0] >= since]))


def test_each_measurement_has_its_change_and_goal() -> None:
    built = body.build(FULL, ON)
    waist = next(p for p in built["parts"] if p["part"] == "waist")
    assert (waist["value"], waist["date"]) == (84.0, "2026-12-20")
    assert waist["change"] == {"by": -2.0, "since": "2026-11-20"}   # against about a month before, not last week
    assert waist["goal"] == {"target": 80.0, "set": "2026-11-20", "to_go": -4.0, "reached": False}
    assert next(p for p in built["parts"] if p["part"] == "left_arm")["goal"]["reached"] is True   # a goal to grow
    assert built["sides"] == [{"part": "arm", "bigger": "right", "by": 1.5, "date": "2026-12-20"}]


def test_questions_about_one_or_all() -> None:
    built = body.build(FULL, ON)
    assert body.text(built, "waist") == "Waist 84 cm on 2026-12-20 (-2 since 2026-11-20), goal 80 cm (4 to go)."
    arms = body.text(built, "arms")
    assert "Left arm 37 cm" in arms and "Right arm 38.5 cm" in arms and "The right arm is 1.5 cm bigger" in arms and "Waist" not in arms
    assert body.text(built, "left arm").startswith("Left arm 37 cm on 2026-12-20 (+1 since 2026-11-01), goal 37 cm (reached).")
    assert body.text(built, "body_fat") == "Body fat 17.5 % on 2026-12-20."
    assert "No hips measurement yet" in body.text(built, "hips")
    assert "No body measurements yet" in body.text(body.build(None, ON))


def test_an_older_sirisos_still_works_and_nonsense_is_left_out() -> None:
    old = {"measurements": [{"date": "2026-12-01", "waist": 85, "weight": 82.0, "note": "am"}, {"date": "2026-12-20", "waist": 84, "arm": None, "chest": "x"},
                            {"date": "soon", "waist": 10}, None]}
    built = body.build(old, ON)
    assert [(p["part"], p["value"]) for p in built["parts"]] == [("weight", 82.0), ("waist", 84.0)]
    assert body.build({"body": {"parts": None, "goals": None}}, ON) is None
    assert body.build({"body": "x", "measurements": None}, ON) is None


def test_the_waist_is_read_with_the_weight() -> None:
    held = [("2026-11-19", 82.0), ("2026-11-21", 82.2), ("2026-12-19", 82.1), ("2026-12-21", 82.3)]
    [f] = body.findings(_siris(FULL, held), ON)
    assert f["good"] and "down 2 cm since 2026-11-20 while your weight has held steady" in f["text"]
    lost = [("2026-11-20", 84.0), ("2026-12-20", 82.0)]
    assert "with your weight down 2.0 kg" in body.findings(_siris(FULL, lost), ON)[0]["text"]
    assert body.findings(_siris(FULL), ON)[0]["text"] == "Your waist is down 2 cm since 2026-11-20."
    assert body.findings(_siris(FULL), date(2027, 6, 1)) == []   # measured long ago
    assert body.findings(_siris(_summary(waist=[("2026-11-20", 84.5), ("2026-12-20", 84)])), ON) == []   # half a centimetre is the tape
    assert body.findings(_siris(None), ON) == []


def test_the_overview_and_the_month_say_them_with_the_right_units() -> None:
    built = body.build(FULL, ON)
    assert body.overview_line(built, ON).startswith("Waist 84 cm")
    assert body.overview_line(built, date(2027, 6, 1)) is None and body.overview_line(None, ON) is None
    line = body.month_line({"measurements": [{"date": "2026-11-20", "weight": 82, "body_fat": 17.5, "left_arm": 37}]}, date(2026, 11, 1), date(2026, 11, 30))
    assert line == "- Measured body fat 17.5 %, left arm 37 cm"
    assert body.month_line(FULL, date(2026, 9, 1), date(2026, 9, 30)) is None


def test_chat_can_ask_and_its_kept_off_cloud_models(client: Any) -> None:
    from app.core.siris import get_siris
    from app.health import overview

    siris = get_siris()
    assert "health_measurements" in PRIVATE_TOOLS
    with mock.patch.object(gym, "latest", return_value=FULL), mock.patch.object(overview, "today", return_value=ON):
        out = siris.tools.get("health_measurements").run(part="waist")
        assert out["text"].startswith("Waist 84 cm") and out["insights"]
        built = overview.build(siris, on=ON)
    assert built["body"]["measured"] == "2026-12-20" and "Waist 84 cm" in overview.text(built)
    assert client.get("/siris/hub/v1/health/overview").status_code in (200, 401)
