"""4.90.0: moving a reminder, an alarm or a timer by saying so, and reminders every few days, months or years."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.cortex import change, jot, spoken
from app.cortex.clarify import Question, choose
from app.cortex.quick import QuickPlan
from app.reminders import repeat
from tests.test_six_467 import _say
from tests.test_spoken import NOW, ZONE, _home

# NOW is Sunday 27 September 2026.


def _fresh() -> Any:
    siris, _ = _home()
    with siris.reminders._session_factory() as session:  # noqa: SLF001
        session.execute(text("DELETE FROM reminders"))
        session.commit()
    return siris


def _due(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=ZONE).astimezone(UTC)  # type: ignore[misc]


def _told(siris: Any, said: str, conversation: str | None = None) -> Any:
    return change.plan(siris, spoken.tidy(said), conversation, NOW)


@pytest.mark.parametrize(("said", "at"), [
    ("move the bins reminder to Wednesday", "2026-09-30T19:00"), ("change the bins reminder to 8", "2026-09-29T20:00"), ("change the reminder to put the bins out to 6:30", "2026-09-29T18:30"),
    ("make the bins reminder 8am", "2026-09-29T08:00"), ("push the bins reminder back an hour", "2026-09-29T20:00"), ("push the bins reminder back a week", "2026-10-06T19:00"),
    ("bring the bins reminder forward by 2 hours", "2026-09-29T17:00"), ("move my bins reminder to friday at 5pm", "2026-10-02T17:00"), ("move the bins reminder to tomorrow morning", "2026-09-28T08:00"),
    ("change the bins reminder to eight", "2026-09-29T20:00"), ("make the bins reminder half an hour earlier", "2026-09-29T18:30"), ("move the bins reminder to the 5th", "2026-10-05T19:00"),
    ("delay the bins reminder by 2 hours", "2026-09-29T21:00"), ("set the bins reminder for 7 in the morning", "2026-09-29T07:00"),
])
def test_by_name(client: TestClient, said: str, at: str) -> None:
    siris = _fresh()
    siris.reminders.create("Put the bins out", _due(2026, 9, 29, 19))
    siris.reminders.create("Ring the bank", _due(2026, 9, 28, 9))
    found = _told(siris, said)
    assert isinstance(found, QuickPlan) and found.tool == "change_reminder" and found.arguments["at"][:16] == at, found


@pytest.mark.parametrize("said", ["make it 8", "move it to friday", "8 instead", "cancel that", "add 5 minutes", "move the couch to friday", "change the bins reminder", "push the bins reminder forward an hour",
                                  "make it warmer", "set the bins reminder to 8 if it rains", "move the dentist reminder to 8", "change the bins reminder to say recycling", "sorry", "no thanks"])
def test_the_rest_is_left_alone(client: TestClient, said: str) -> None:
    siris = _fresh()
    siris.reminders.create("Put the bins out", _due(2026, 9, 29, 19))
    assert _told(siris, said, "change-nothing-said") is None


def test_which_half_of_the_day(client: TestClient) -> None:
    siris = _fresh()
    kept = siris.reminders.create("Call Jo", _due(2026, 9, 29, 15))
    found = _told(siris, "move the call jo reminder to 9")
    assert isinstance(found, Question) and found.text == "Do you mean 9 am or 9 pm?"
    assert choose(found.options, "9pm").arguments["at"][:16] == "2026-09-29T21:00"  # type: ignore[union-attr]
    assert choose(found.options, "morning").arguments["at"][:16] == "2026-09-29T09:00"  # type: ignore[union-attr]
    siris.reminders.change(kept["id"], due_at_utc=_due(2026, 9, 29, 23))
    assert _told(siris, "move the call jo reminder to 1").arguments["at"][:16] == "2026-09-30T01:00"
    found = _told(siris, "move the call jo reminder to next friday")
    assert isinstance(found, Question) and "Friday 2 October" in found.text and "Friday 9 October" in found.text


def test_two_with_the_name(client: TestClient) -> None:
    siris = _fresh()
    for day in (29, 30):
        siris.reminders.create("Call mum" if day == 29 else "Call the bank", _due(2026, 9, day, 10))
    found = _told(siris, "move the call reminder to 11")
    assert isinstance(found, Question) and choose(found.options, "mum").arguments["at"][:16] == "2026-09-29T11:00"  # type: ignore[union-attr]


def test_a_conversation(client: TestClient) -> None:
    siris = _fresh()
    said = _say(siris, "change-1", "remind me tomorrow at 7pm to water the plants", "actually make that 8 instead", "push it back half an hour", "undo that")
    assert "moved to tomorrow at 8:00 pm: Water the plants" in said[1] and "8:30 pm" in said[2] and siris.llm.asked == 0
    rows = siris.reminders.list_pending()
    assert len(rows) == 1 and datetime.fromisoformat(rows[0]["due_at"]).replace(tzinfo=UTC).astimezone(ZONE).strftime("%H:%M") == "20:00"
    said = _say(siris, "change-2", "set a pasta timer for 10 minutes", "add 5 minutes", "make it 20 minutes", "cancel that", "undo that")
    assert "15 minutes left on the pasta timer" in said[1] and ("20 minutes left" in said[2] or "19 minutes" in said[2]) and said[3] == "Okay, cancelled: Pasta timer."
    assert siris.llm.asked == 0 and [r["message"] for r in siris.reminders.list_pending()] == ["Pasta timer finished", "Water the plants"]


def test_it_is_not_a_reminder_once_something_else_was_done(client: TestClient) -> None:
    siris = _fresh()
    kept = siris.reminders.create("Call Jo", datetime.now(UTC) + timedelta(days=1))
    add = siris.conversation.add_message
    _say(siris, "change-3", "remind me tomorrow at 7pm to water the plants", "turn on the kitchen light")
    assert change.plan(siris, "make it 8", "change-3") is None
    add("change-3", role="tool", content=f'{{"id": {kept["id"]}}}', tool_name="set_reminder", tool_arguments={})
    assert change.plan(siris, "make it 8", "change-3") is not None
    for _ in range(3):
        add("change-3", role="user", content="and how do you cook rice")
    assert change.plan(siris, "make it 8", "change-3") is None


def test_one_that_repeats(client: TestClient) -> None:
    siris = _fresh()
    store = siris.reminders
    first = datetime.now(ZONE).replace(hour=19, minute=0, second=0, microsecond=0) + timedelta(days=3)
    kept = store.create("Put the bins out", first.astimezone(UTC), repeat.rule("every second week", first))
    found = change.plan(siris, "move the bins reminder to 8")
    assert isinstance(found, Question) and found.text.startswith("Just this time, or every time? It's every second ")
    for said in ("just this time", "just this one", "this time", "once"):
        assert choose(found.options, said) is found.options[0], said
    for said in ("every time", "always", "all"):
        assert choose(found.options, said) is found.options[1], said

    siris.run_tool("change_reminder", found.options[1].arguments)
    rows = store.list_pending()
    assert len(rows) == 1 and rows[0]["id"] == kept["id"] and rows[0]["repeat"].endswith("/2@20:00")

    day_before = first.replace(hour=20) - timedelta(days=1)
    out = siris.run_tool("change_reminder", {"reminder_id": kept["id"], "at": day_before.isoformat(), "only_this_time": True})
    once, after = store.list_pending()
    assert "repeat" not in once and after["id"] == out["next_id"] and after["repeat"].endswith("/2@20:00")
    assert datetime.fromisoformat(after["due_at"]).replace(tzinfo=UTC).astimezone(ZONE).date() == (first + timedelta(days=14)).date()   # not the day after as well
    siris.run_tool("undo_last", {})
    rows = store.list_pending()
    assert len(rows) == 1 and rows[0]["repeats"] == f"every second {first:%A}"


def test_the_tool(client: TestClient) -> None:
    siris = _fresh()
    kept = siris.reminders.create("Gym", datetime.now(UTC) + timedelta(days=1), "weekly:0,3@18:00")
    run = lambda **a: siris.run_tool("change_reminder", {"reminder_id": kept["id"], **a})  # noqa: E731
    assert run(message="Go to the gym")["message"] == "Go to the gym"
    assert run(repeat="every 3 days")["repeats"] == "every 3 days" and "repeat" not in run(repeat="never")
    for bad in ({}, {"at": "2020-01-01T10:00"}, {"repeat": "every blue moon"}, {"repeat": "daily", "only_this_time": True}):
        with pytest.raises(ValueError):
            run(**bad)
    siris.reminders.cancel(kept["id"])
    with pytest.raises(ValueError, match="No pending"):
        run(at="19:00")


@pytest.mark.parametrize(("said", "at", "again"), [
    ("remind me every 3 days to water the plants", "2026-09-28T09:00", "every 3 days"), ("remind me every other day at 8am to stretch", "2026-09-28T08:00", "every second day"),
    ("remind me every 3 months to change the filter", "2026-12-27T09:00", "every 3 months on the 27th"), ("remind me every 6 months on the 1st to test the alarm", None, None),
    ("remind me every year on 5 march to pay the rego", "2027-03-05T09:00", "every year"),
])
def test_every_few(client: TestClient, said: str, at: str | None, again: str | None) -> None:
    found = jot.plan(_fresh(), spoken.tidy(said), NOW)
    if at is None:
        assert found is None or found.arguments["repeat"] == "every 6 months on the 1st"  # type: ignore[union-attr]
        return
    assert isinstance(found, QuickPlan) and found.arguments["at"] == at and found.arguments["repeat"].startswith(again[:12]), found  # type: ignore[index]
    kept = repeat.rule(found.arguments["repeat"], datetime.fromisoformat(at))
    assert repeat.words(kept) == found.arguments["repeat"]


def test_how_the_new_rules_run() -> None:
    def three(rule: str, start: datetime) -> list[str]:
        out = [start]
        for _ in range(3):
            out.append(repeat.following(rule, out[-1], ZONE, out[-1]))
        return [f"{d.astimezone(ZONE):%Y-%m-%d %H:%M}" for d in out[1:]]

    assert three("days:3@09:00", _due(2026, 10, 2, 9)) == ["2026-10-05 09:00", "2026-10-08 09:00", "2026-10-11 09:00"]   # over the clock change
    assert three("monthly:31/3@09:00", _due(2026, 8, 31, 9)) == ["2026-11-30 09:00", "2027-02-28 09:00", "2027-05-31 09:00"]
    assert three("monthly:5/12@09:00", _due(2027, 3, 5, 9)) == ["2028-03-05 09:00", "2029-03-05 09:00", "2030-03-05 09:00"]
    assert repeat.following("monthly:1/60@09:00", _due(2026, 3, 1, 9), ZONE, _due(2026, 3, 1, 9)).year == 2031
    for text_, words in {"every 2 years": "every 2 years", "yearly": "every year", "every 1 day": "every day", "every 10 days": "every 10 days"}.items():
        assert repeat.words(repeat.rule(text_, datetime(2026, 9, 27, 9))) == words
    for bad in ("every 0 days", "every 99 days", "every 3 days on the 5th"):
        with pytest.raises(ValueError):
            repeat.rule(bad, datetime(2026, 9, 27, 9))


def test_undoing_with_an_integration_that_is_gone_is_said_plainly(client: TestClient) -> None:
    siris = _fresh()
    siris.run_tool("home_assistant_call_service", {"domain": "light", "service": "turn_on", "entity_id": "light.kitchen"}, trigger="test")
    siris.tools._tools.pop("home_assistant_call_service")  # noqa: SLF001
    out = siris.run_tool("rollback_last_action", {"tool_name": "home_assistant_call_service"}, confirmed=True)
    assert out["rolled_back"] is False and "isn't set up" in out["reason"]


def test_one_moved_just_this_time_has_the_same_name(client: TestClient) -> None:
    siris = _fresh()
    said = _say(siris, "twice-1", "remind me every second Tuesday at 7pm to test the bins", "move the bins reminder to Wednesday", "just this time", "move the bins reminder to 8pm")
    day = " at 7:00 pm" if datetime.now(ZONE).weekday() == 2 else "Wednesday at 7:00 pm"   # asked on a Wednesday: today, or next week's with its date
    assert day in said[2] or "tomorrow at 7:00 pm" in said[2]
    assert said[3].startswith("Okay, moved to ") and "8:00 pm" in said[3] and siris.llm.asked == 0
    moved, rest = sorted(siris.reminders.list_pending(), key=lambda r: r["due_at"])
    assert datetime.fromisoformat(moved["due_at"]).replace(tzinfo=UTC).astimezone(ZONE).weekday() == 2
    assert not moved.get("repeat") and rest["repeat"].endswith("/2@19:00")   # the rest is as it was
    assert _say(siris, "twice-2", "push the bins reminder back an hour")[0].endswith("9:00 pm: Test the bins.")   # in another chat: the one coming up
    asked, done = _say(siris, "twice-3", "cancel the bins reminder", "the second one")
    assert asked.startswith("Which one: Test the bins ") and asked.endswith(", every second Tuesday?") and done == "Okay, cancelled: Test the bins."
    assert [r["id"] for r in siris.reminders.list_pending()] == [moved["id"]] and siris.llm.asked == 0
    siris.reminders.create("Test the bins", datetime.now(UTC) + timedelta(days=5))
    assert change.plan(siris, "cancel that", "twice-9") is None and isinstance(change.plan(siris, "push the bins reminder back an hour"), Question)


def test_a_quick_reply_is_not_corrected(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.cortex import numbers, orchestrator

    siris = _fresh()

    async def meddle(siris_: Any, result: Any, prompt: str) -> None:
        result.response = "corrected"

    async def rescue(*a: Any) -> str:
        return "rescued"

    monkeypatch.setattr(numbers, "check", meddle)
    monkeypatch.setattr(orchestrator.lookup, "rescue", rescue)
    said = _say(siris, "meddle-1", "set a pasta timer for 40 minutes", "add 5 minutes")
    assert said[1].startswith("Okay, 45 minutes left on the pasta timer")
