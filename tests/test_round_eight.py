"""4.93.0: missed weekly jobs, jobs named plainly, and more said without the model."""

import asyncio
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core import daily_jobs
from app.cortex import instant, quick
from app.cortex.orchestrator import Cortex
from app.cortex.quick import QuickPlan
from app.health import overview, sleep_tags
from app.planning import week
from app.plugins.builtin.health_data import HealthSleepTagTool
from app.plugins.builtin.home_assistant import HomeAssistantClearTodoListTool
from app.upkeep import plain
from app.voice.confirmations import describe_call
from tests.test_spoken import ZONE, _home

S: Any = SimpleNamespace()


def _due(job: daily_jobs.DailyJob, on: date, last: str | None, hour: int = 12) -> bool:
    return daily_jobs.due(S, job, datetime(on.year, on.month, on.day, hour, tzinfo=ZONE), {job.name: last} if last else {})


def test_a_weekly_or_monthly_job_missed_while_off_runs_when_its_back() -> None:
    weekly = daily_jobs.DailyJob("w", lambda s: 9, lambda s, n: 1, weekday=lambda s: 6)   # Sundays
    sunday = date(2026, 9, 27)
    ran = (sunday - timedelta(days=7)).isoformat()
    assert _due(weekly, sunday, ran) and _due(weekly, sunday, None) and not _due(weekly, sunday, ran, hour=8)
    assert [_due(weekly, sunday + timedelta(days=n), ran) for n in range(1, 7)] == [True, True, False, False, False, False]
    assert not _due(weekly, sunday + timedelta(days=1), sunday.isoformat())   # it ran on its day
    assert not _due(weekly, sunday + timedelta(days=1), None)                 # new: it waits for its day
    assert not _due(weekly, sunday + timedelta(days=2), (sunday + timedelta(days=1)).isoformat())   # caught up yesterday
    assert _due(weekly, sunday + timedelta(days=7), (sunday + timedelta(days=1)).isoformat())       # and still on its next day
    monthly = daily_jobs.DailyJob("m", lambda s: 9, lambda s, n: 1, monthday=2)
    assert [_due(monthly, date(2026, 10, d), "2026-09-02") for d in (1, 2, 3, 9, 10)] == [False, True, True, True, False]
    assert not _due(monthly, date(2026, 10, 3), "2026-10-02") and not _due(monthly, date(2026, 10, 3), None)
    daily = daily_jobs.DailyJob("d", lambda s: 9, lambda s, n: 1)
    assert _due(daily, sunday, None) and not _due(daily, sunday, sunday.isoformat())


def test_the_week_ahead_done_late_is_still_about_this_week(client: TestClient) -> None:
    siris, _ = _home()
    for day, monday in ((27, "2026-09-28"), (28, "2026-09-28"), (29, "2026-09-28")):
        week.weekly(siris, datetime(2026, 9, day, 18, tzinfo=ZONE))
        assert [i["key"] for i in siris.attention.list(limit=300) if i["source"] == "week"] == [f"week:{monday}"], day


def test_every_job_has_a_name_people_know() -> None:
    assert plain.job("travel") == "Finding trips in email" and plain.job("odd_thing") == "The odd thing job"
    assert set(plain.JOBS) >= {j.name for j in daily_jobs.JOBS if j.weekday(SimpleNamespace(settings=SimpleNamespace(goal_review_day=0, model_trial_day=0))) == 6} - {"audit_weekly"}  # type: ignore[arg-type]
    assert not [n for n in plain.JOBS.values() if n.endswith("s fail") or not n[0].isupper()]


def test_clearing_a_list_asks_first(client: TestClient) -> None:
    siris, ha = _home()
    siris.tools._tools.pop("home_assistant_clear_todo_list", None)  # noqa: SLF001
    siris.tools.register(HomeAssistantClearTodoListTool(ha))
    asked = asyncio.run(Cortex().process(siris, siris.conversation.create_conversation(), "clear the shopping list"))
    assert asked.pending_confirmation == ("home_assistant_clear_todo_list", {"list_name": "todo.shopping"})
    assert ha.items["todo.shopping"] == ["Milk", "Brown bread"] and siris.llm.asked == 0
    siris.run_tool("home_assistant_clear_todo_list", {"list_name": "todo.shopping"}, confirmed=True)
    assert ha.items["todo.shopping"] == []
    assert describe_call("home_assistant_clear_todo_list", {"list_name": "todo.shopping"}) == "tick off everything on the shopping list"
    assert quick.plan(siris, "clear the list of films") is None and quick.plan(siris, "clear my head") is None


def test_turn_it_up_is_whatever_is_playing(client: TestClient) -> None:
    siris, ha = _home()
    found = quick.plan(siris, "turn it up")
    assert isinstance(found, QuickPlan) and found.arguments == {"player": "media_player.tv", "action": "volume", "volume_percent": 40}
    assert quick.plan(siris, "turn it down a bit").arguments["volume_percent"] == 25  # type: ignore[union-attr]
    assert quick.plan(siris, "turn it off") is None   # nothing says what "it" is
    ha.get_state("media_player.tv")["state"] = "off"
    assert quick.plan(siris, "turn it up") is None


def test_where_someone_is_and_when_the_sun_sets(client: TestClient) -> None:
    siris, _ = _home()

    def said(text: str, found: Any) -> str:
        m = next((shape.match(text), build) for name, shape, build in instant._SHAPES if name in ("sun", "home") and shape.match(text))  # noqa: SLF001
        return m[1](siris, m[0]).say(found)

    people = [{"entity_id": "person.sam", "name": "Sam", "state": "home"}, {"entity_id": "person.jo", "name": "Jo", "state": "Work"}, {"entity_id": "person.al", "name": "Al", "state": "not_home"}]
    assert [said(t, people) for t in ("where is sam", "where's jo", "where is al", "is sam home")] == ["Sam is home.", "Jo is at Work.", "Al is out.", "Yes, Sam is home."]
    now = instant._now(siris)  # noqa: SLF001
    sun = {"attributes": {"next_setting": (now + timedelta(minutes=95)).isoformat(), "next_rising": (now + timedelta(minutes=30)).isoformat()}}
    assert said("what time is sunset", sun).endswith("in 1 h 35 min.") and said("when does it get dark", sun).startswith("Sunset is at")
    assert said("how long until sunrise", sun).startswith("Sunrise is at") and "in 30 minutes" in said("how long until sunrise", sun)


@pytest.mark.parametrize(("said", "tag", "today"), [
    ("tag last night as busy mind", "busy_mind", False), ("I had a blocked nose last night", "blocked_nose", False), ("I took melatonin last night", "sleep_aid", False),
    ("tag today as sore", "sore", True), ("add late meal to last night", "late_meal", False), ("I was woken by the dog last night", "disturbed", False),
    ("I had pizza last night", None, False), ("I was at Sam's last night", None, False), ("add milk to the shopping list", "", False)])
def test_tagging_a_night_by_saying_so(client: TestClient, said: str, tag: str | None, today: bool) -> None:
    siris, _ = _home()
    siris.tools._tools.setdefault("health_sleep_tag", HealthSleepTagTool(siris))  # noqa: SLF001
    found = quick.plan(siris, said)
    if not tag:
        assert not isinstance(found, QuickPlan) or found.tool != "health_sleep_tag"
        return
    assert isinstance(found, QuickPlan) and found.arguments == {"tag": tag, **({"today": True} if today else {})}


def test_the_tag_is_kept_on_the_evening(client: TestClient) -> None:
    siris, _ = _home()
    siris.state.delete(sleep_tags._key())  # noqa: SLF001
    siris.tools._tools.setdefault("health_sleep_tag", HealthSleepTagTool(siris))  # noqa: SLF001
    out = siris.run_tool("health_sleep_tag", {"tag": "racing mind"})
    yesterday = overview.today(siris) - timedelta(days=1)
    assert out == {"tag": "Busy mind", "on": True, "evening": yesterday.isoformat(), "night": f"{yesterday:%A} {yesterday.day} {yesterday:%B}"}
    kept = next(t for t in sleep_tags.for_day(siris, yesterday) if t["key"] == "busy_mind")
    assert kept["on"] and kept["source"] == "you"
    siris.run_tool("health_sleep_tag", {"tag": "busy mind", "on": False})
    assert not next(t for t in sleep_tags.for_day(siris, yesterday) if t["key"] == "busy_mind")["on"]
    with pytest.raises(ValueError, match="no tag called pizza"):
        siris.run_tool("health_sleep_tag", {"tag": "pizza"})
