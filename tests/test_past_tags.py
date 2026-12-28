"""Looking back at sleep tags and changing them, and every figure that reads them following the change."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest

from app.core.user_context import set_current_user_id
from app.cortex import instant, jot, tagged
from app.health import insights, logged, overview, report, sleep_factors, sleep_tags, tag_lessons

USER = "past-tags"
H = {"X-Siris-User": USER}


@pytest.fixture
def siris(client: Any) -> Any:
    from app.core import guest
    from app.core.siris import get_siris

    s = get_siris()
    guest.set_mode(s, False)
    set_current_user_id(USER)

    def clear() -> None:
        s.health.delete("2000-01-01", "2100-01-01")
        for key in (sleep_tags.STATE, "health_readiness", "health_tag_lessons_told"):
            s.state.set(f"{key}:{USER}", None)

    clear()
    yield s
    set_current_user_id(USER)
    clear()
    set_current_user_id("default")


def back(siris: Any, n: int) -> date:
    return overview.today(siris) - timedelta(days=n)


def night(siris: Any, evening: date, hours: float, rested: float | None = None) -> None:
    morning = (evening + timedelta(days=1)).isoformat()
    siris.health.record({"sleep_hours": hours, **({"rested": rested} if rested is not None else {})}, morning, source="sirisos")


def test_earlier_evenings_are_listed_with_the_night_that_followed(client: Any, siris: Any) -> None:
    night(siris, back(siris, 5), 6.5, 2)
    client.put("/siris/hub/v1/health/tags", json={"date": back(siris, 5).isoformat(), "tags": {"alcohol": True, "stressed": False}}, headers=H)
    got = client.get("/siris/hub/v1/health/tags/history?days=7", headers=H).json()
    assert [e["date"] for e in got["evenings"]] == [back(siris, n).isoformat() for n in range(1, 8)]
    row = got["evenings"][4]
    assert [t["key"] for t in row["tags"]] == ["alcohol"] and row["yours"] and row["sleep_h"] == 6.5 and row["rested"] == 2
    assert not got["evenings"][0]["yours"] and got["first"] == back(siris, 365).isoformat()


def test_the_list_and_the_evening_itself_agree(siris: Any) -> None:
    for n in range(1, 50):
        siris.health.record({"steps": 4000.0 + 300 * (n % 30), "active_energy_kcal": 300.0 + 20 * (n % 11), "water_ml": 1500.0 + 100 * (n % 9)}, back(siris, n).isoformat(), source="sirisos")
        night(siris, back(siris, n), 6 + n % 4 / 2)
    rows = {r["date"]: {t["key"] for t in r["tags"]} for r in sleep_tags.history(siris, back(siris, 1), 20)}
    for n in range(1, 21):
        assert rows[back(siris, n).isoformat()] == {t["key"] for t in sleep_tags.for_day(siris, back(siris, n)) if t["on"]}, n


def test_how_far_back_and_not_ahead(client: Any, siris: Any) -> None:
    for n, code in ((365, 200), (366, 422), (-1, 422), (0, 200)):
        assert client.put("/siris/hub/v1/health/tags", json={"date": back(siris, n).isoformat(), "tags": {"nap": True}}, headers=H).status_code == code, n
    assert client.get("/siris/hub/v1/health/tags/history?until=2001-01-01", headers=H).json()["evenings"] == []
    assert client.get("/siris/hub/v1/health/tags/history?until=2026-02-31", headers=H).status_code == 422


def test_a_later_edit_moves_that_mornings_readiness_and_my_setstras(siris: Any) -> None:
    evening, morning = back(siris, 40), back(siris, 39).isoformat()
    siris.state.set(f"health_readiness_rules:{USER}", overview.RULES)
    siris.state.set(f"health_readiness:{USER}", {morning: {"date": morning, "score": 80, "base": 80.0, "drop": 0.0, "band": "Primed", "contributors": [], "advice": ""}})

    def score() -> int:
        return next(r["score"] for r in overview.recent_readiness(siris, overview.today(siris), 60) if r["date"] == morning)

    assert score() == 80
    sleep_tags.save(siris, evening, {"alcohol": True})
    assert score() == 74 and next(d for d in logged.wire(siris, overview.today(siris)) if d["day"] == morning)["drinks"] == logged.TAG_DRINKS
    sleep_tags.save(siris, evening, {"alcohol": False})
    assert score() == 80
    sleep_tags.save(siris, evening, {"alcohol": True})
    sleep_tags.save(siris, evening, {"alcohol": None})
    assert score() == 80 and morning not in logged.by_day(siris, back(siris, 45), back(siris, 1))


def test_a_logged_drink_turned_off_and_taken_back(siris: Any) -> None:
    """Off beats what was logged; taking that back lets the logged drinks count again."""
    evening = back(siris, 3)
    siris.health.record({"alcohol_drinks": 3.0}, evening.isoformat(), source="shortcut")
    morning = back(siris, 2)
    assert logged.by_day(siris, morning, morning)[morning.isoformat()].drinks == 3
    sleep_tags.save(siris, evening, {"alcohol": False})
    assert logged.by_day(siris, morning, morning) == {}
    sleep_tags.save(siris, evening, {"alcohol": None})
    assert logged.by_day(siris, morning, morning)[morning.isoformat()].drinks == 3
    tag = next(t for t in sleep_tags.for_day(siris, evening) if t["key"] == "alcohol")
    assert tag["on"] and tag["source"] == "apple_health"


def test_sleep_factors_and_what_a_tag_taught_follow_edits(siris: Any) -> None:
    for n in range(1, 31):
        night(siris, back(siris, n), (5.5 if n % 5 == 0 else 7.5) + (n % 3) / 20, 4)
    for n in range(1, 31):
        sleep_tags.save(siris, back(siris, n), {"stressed": False})
    assert not [f for f in sleep_factors.find(siris)["factors"] if f["tag"] == "stressed"]
    for n in range(5, 31, 5):
        sleep_tags.save(siris, back(siris, n), {"stressed": True})
    found = next(f for f in sleep_factors.find(siris)["factors"] if f["tag"] == "stressed")
    assert found["costs"] and found["evenings"] == 6
    assert tag_lessons.one(siris, "stressed")["clear"] and len(tag_lessons.evenings(siris, "stressed")["evenings"]) == 6


def test_the_insights_read_the_tags_too(siris: Any) -> None:
    for n in range(1, 11):
        night(siris, back(siris, n), 7)
    siris.health.record({"alcohol_drinks": 2.0}, back(siris, 4).isoformat(), source="shortcut")
    sleep_tags.save(siris, back(siris, 3), {"alcohol": True, "late_workout": True})
    sleep_tags.save(siris, back(siris, 4), {"alcohol": False})
    nights = insights._nightly(siris, overview.today(siris), 10)  # noqa: SLF001
    assert {"alcohol", "late_workout"} <= nights[back(siris, 3).isoformat()]["factors"]
    assert "alcohol" not in nights[back(siris, 4).isoformat()]["factors"]


def test_the_kept_insights_are_worked_out_again(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    class Now:   # the thread's work, done on the spot
        def __init__(self, target: Any, args: tuple[Any, ...] = (), **kwargs: Any) -> None:
            self.start = lambda: target(*args)

    def compute(s: Any) -> list[Any]:
        calls.append("worked out")
        if len(calls) == 1:
            sleep_tags._worked_out_again(s)  # noqa: SLF001 - another tap meanwhile
        return []

    monkeypatch.setattr(sleep_tags.threading, "Thread", Now)
    monkeypatch.setattr(insights, "compute", compute)
    sleep_tags.save(siris, back(siris, 9), {"alcohol": True})   # not the owner: the kept ones aren't theirs
    set_current_user_id("default")
    try:
        sleep_tags.save(siris, back(siris, 9), {"nap": True})   # the insights don't read this one
        assert calls == []
        sleep_tags.save(siris, back(siris, 9), {"alcohol": True})
        assert calls == ["worked out"] * 2   # once more for the tap that came while it worked
        assert not sleep_tags._again.locked()  # noqa: SLF001
    finally:
        sleep_tags.save(siris, back(siris, 9), {"nap": None, "alcohol": None})


def test_drinks_a_week_in_the_report() -> None:
    days = {"2026-12-01": {"alcohol_drinks": 3.0, "tag_alcohol": 0.0}, "2026-12-02": {"tag_alcohol": 1.0}, "2026-12-03": {"water_ml": 900.0}}
    assert report._avg(days, "alcohol_week") == (pytest.approx(2 / 3 * 7), 3)  # noqa: SLF001


def test_off_counts_as_looked_at_and_taken_back_doesnt(siris: Any) -> None:
    kept = {"active": ["stressed", "travel"], "since": {"stressed": "2020-01-01", "travel": "2020-01-01"}, "known": []}
    on = back(siris, 6)

    def travel() -> bool | None:
        day = on.isoformat()
        return sleep_tags.left_alone(kept, "travel", day, siris.health.days(day, day).get(day) or {}, False)

    assert travel() is None
    sleep_tags.save(siris, on, {"stressed": True})
    sleep_tags.save(siris, on, {"stressed": False})
    assert travel() is False
    sleep_tags.save(siris, on, {"stressed": None})
    assert travel() is None


def test_an_old_sleepbuds_evening_keeps_its_meaning(siris: Any) -> None:
    on = back(siris, 30)
    siris.health.record({"tag_sleepbuds": 1.0}, on.isoformat(), source="sirisos")

    def buds() -> dict[str, Any]:
        return next(t for t in sleep_tags.for_day(siris, on) if t["key"] == "no_sleepbuds")

    assert not buds()["on"] and buds()["source"] == "you"   # wearing them
    assert "no_sleepbuds" not in {t["key"] for t in sleep_tags.history(siris, on, 1)[0]["tags"]}
    sleep_tags.save(siris, on, {"alcohol": True})   # another tag that night
    assert not buds()["on"]
    sleep_tags.save(siris, on, {"no_sleepbuds": True})
    assert buds()["on"]
    sleep_tags.save(siris, on, {"no_sleepbuds": None})   # both names go
    assert buds()["source"] is None


def test_a_tag_off_the_list_still_shows_on_the_evening_that_had_it(siris: Any) -> None:
    on = back(siris, 20)
    sleep_tags.save(siris, on, {"worked_late": True})
    kept = sleep_tags.the_list(siris)
    siris.state.set(sleep_tags._key(), {**kept, "active": [k for k in kept["active"] if k != "worked_late"]})  # noqa: SLF001
    assert next(t for t in sleep_tags.for_day(siris, on) if t["key"] == "worked_late")["on"]
    assert "worked_late" not in {t["key"] for t in sleep_tags.for_day(siris, back(siris, 19))}


def test_saying_it(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    today = date(2026, 12, 30)   # a Wednesday
    assert tagged.evening("last Saturday", today) == date(2026, 12, 26)
    assert tagged.evening("Wednesday", today) == date(2026, 12, 23)
    assert tagged.evening("5 December", today) == date(2026, 12, 5)
    assert tagged.evening("the 5th of January", today) == date(2026, 1, 5)
    assert tagged.evening("the night before last", today) == date(2026, 12, 28)
    monkeypatch.setattr(overview, "today", lambda _s: today)
    plan = jot._tag_earlier(siris, "tag Saturday night as alcohol")  # noqa: SLF001
    assert plan is not None and plan.arguments == {"tag": "alcohol", "date": "2026-12-26"}
    off = jot._tag_earlier(siris, "take alcohol off Saturday night")  # noqa: SLF001
    assert off is not None and off.arguments["on"] is False
    for text in ("tag Saturday night as nonsense", "take the bins off Saturday", "mark 5 as done", "add milk to Friday"):
        assert jot._tag_earlier(siris, text) is None, text  # noqa: SLF001


def test_asking_what_an_evening_had(siris: Any) -> None:
    on = back(siris, 1)
    night(siris, on, 6.5)
    sleep_tags.save(siris, on, {"alcohol": True})
    found = instant._find(siris, "what tags did I have last night", tagged.SHAPES)  # noqa: SLF001
    assert found is not None
    name, arguments = found.calls[0]
    assert found.say(siris.tools.get(name).run(**arguments)) == "Last night: Alcohol. You slept 6 hours 30 minutes."
