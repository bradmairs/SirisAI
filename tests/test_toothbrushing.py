"""NEXT_VERSION: brushing at night with an electric toothbrush, from Apple Health, for SirisOS's year goal."""

from datetime import date, timedelta

from fastapi.testclient import TestClient

from app.health import auto_export

STEPS = {"name": "step_count", "units": "count", "data": [{"date": "2027-01-05 10:00:00 +1100", "qty": 400}, {"date": "2027-01-06 11:00:00 +1100", "qty": 400}]}


def _nights(*brushes: str, name: str = "toothbrushing", rest: dict = STEPS) -> list[str]:
    body = {"data": {"metrics": [rest, {"name": name, "units": "min", "data": [{"date": f"{b}:00 +1100", "qty": 2} for b in brushes]}]}}
    return sorted(d for d, m in auto_export.parse(body)["metrics"].items() if m.get("brushed_night"))


def test_an_evening_brush_counts_for_that_night() -> None:
    assert _nights("2027-01-05 17:00", "2027-01-06 22:00") == ["2027-01-05", "2027-01-06"]


def test_a_brush_after_midnight_is_the_night_before() -> None:
    assert _nights("2027-01-06 01:00") == ["2027-01-05"]
    assert _nights("2027-01-06 00:00") == ["2027-01-05"]   # alone at midnight, it mustn't look like a daily total
    assert _nights("2027-01-01 00:00") == ["2026-12-31"]


def test_a_morning_or_afternoon_brush_doesnt_count() -> None:
    assert _nights("2027-01-05 04:00", "2027-01-05 07:00", "2027-01-05 16:00") == []


def test_twice_in_a_night_is_one_night() -> None:
    body = {"data": {"metrics": [STEPS, {"name": "toothbrushing", "units": "min", "data": [
        {"date": "2027-01-05 20:00:00 +1100", "qty": 2}, {"date": "2027-01-05 22:00:00 +1100", "qty": 2}]}]}}
    parsed = auto_export.parse(body)
    assert parsed["metrics"]["2027-01-05"]["brushed_night"] == 1 and parsed["ignored"] == []


def test_grouped_by_day_it_counts_for_its_own_day() -> None:
    daily = {"name": "step_count", "units": "count", "data": [{"date": "2027-01-05 00:00:00 +1100", "qty": 9000}]}
    assert _nights("2027-01-05 00:00", rest=daily) == ["2027-01-05"]


def test_it_is_kept_and_handed_to_sirisos(client: TestClient) -> None:
    h = {"X-Siris-User": "brush-user"}
    day = (date.today() - timedelta(days=2)).isoformat()
    body = {"data": {"metrics": [{"name": "step_count", "units": "count", "data": [{"date": f"{day} 10:00:00 +1100", "qty": 500}]},
                                 {"name": "toothbrushing", "units": "min", "data": [{"date": f"{day} 21:00:00 +1100", "qty": 2}]}]}}
    assert client.post("/siris/health/metrics", json=body, headers=h).status_code == 200
    # The day sent again without it (a sync of part of the day) doesn't take it away.
    body["data"]["metrics"].pop()
    client.post("/siris/health/metrics", json=body, headers=h)
    days = {d["date"]: d["metrics"] for d in client.get("/siris/hub/v1/health/days?days=5", headers=h).json()["days"]}
    assert days[day]["brushed_night"] == 1
