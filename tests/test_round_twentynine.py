"""NEXT_VERSION: "remind me to..." goes into Apple Reminders."""

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.core import guest, taint, undo
from app.core.user_context import set_turn_role
from app.cortex import clarify, dated, instant, quick, schedules
from app.cortex.clarify import Question
from app.cortex.later import Several
from app.plugins.builtin.reminders import ReminderToAppleTool
from app.reminders import apple, repeat
from tests import test_round_twentyeight as before
from tests.test_round_twenty import home as home  # noqa: F401 - the fixture
from tests.test_round_twentyeight import os_ as os_  # noqa: F401 - the fixture

ZONE = ZoneInfo("Australia/Melbourne")


@pytest.fixture
def there(os_: Any, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    """As in round twenty-eight, on today's date: a reminder is set by the real clock."""
    siris = os_.siris
    monkeypatch.setattr(before, "TODAY", datetime.now(ZONE).date())
    for module in (instant, before.tasks, before.agenda):
        monkeypatch.setattr(module, "_now", lambda s: datetime.now(ZONE))
    monkeypatch.setattr(siris.settings, "reminders_in_apple", True)
    for name in ("set_reminder", "list_reminders", "change_reminder"):
        monkeypatch.setattr(siris.tools.get(name), "_timezone", "Australia/Melbourne")
    monkeypatch.setitem(siris.tools._tools, "reminder_to_apple", ReminderToAppleTool(siris))  # noqa: SLF001
    for r in siris.reminders.list_pending():
        siris.reminders.cancel(r["id"])
    yield os_
    for r in siris.reminders.list_pending():
        siris.reminders.cancel(r["id"])


def day(n: int) -> str:
    return (datetime.now(ZONE).date() + timedelta(days=n)).isoformat()


def mine(os_: Any) -> list[str]:  # noqa: F811
    return [r["message"] for r in os_.siris.reminders.list_pending()]


def say(os_: Any, said: str, conversation: str | None = None) -> Any:  # noqa: F811
    siris = os_.siris
    taint.begin_turn("", said)
    if conversation:
        siris.conversation.add_message(conversation, role="user", content=said)
    plan = quick.plan(siris, said, conversation)
    if isinstance(plan, Question):
        return plan
    if plan is None:
        found = instant.match(siris, said, conversation)
        if found is None:
            return None
        text, ran = instant.answer(siris, found, lambda n, a: siris.run_tool(n, a))
        for name, arguments, output in ran if conversation else ():
            siris.conversation.add_message(conversation, role="tool", content=json.dumps(output), tool_name=name, tool_arguments=arguments)
        if found.offer:
            os_.offered, ask = found.offer()
            text = f"{text} {ask}".strip()
        return text
    out = []
    for step in plan.steps if isinstance(plan, Several) else [plan]:
        got = siris.run_tool(step.tool, step.arguments, conversation_id=conversation)
        if conversation:
            siris.conversation.add_message(conversation, role="tool", content=json.dumps(got), tool_name=step.tool, tool_arguments=step.arguments)
        out.append(quick.told(step.reply or got["message"], got))
    return " ".join(out)


# ---- where it goes ----

def test_a_reminder_is_on_the_list(there: Any) -> None:
    assert say(there, "remind me to call the bank tomorrow at 5pm") == "Okay, I'll remind you to call the bank tomorrow at 5:00 pm."
    assert say(there, "remind me tomorrow to ring Sam") == "Okay, I'll remind you to ring Sam tomorrow at 9:00 am."
    assert there.left() == [("Call the bank", day(1), "17:00"), ("Ring Sam", day(1), "09:00")] and mine(there) == []


def test_one_that_repeats_says_to_tick_it_off(there: Any) -> None:
    text = say(there, "remind me every Tuesday at 7pm to put the bins out")
    assert text.startswith("Okay, I'll remind you to put the bins out every Tuesday at 7:00 pm") and text.endswith(apple.TICK_IT)
    assert there.tasks[0]["repeat"] == "weekly" and date.fromisoformat(there.tasks[0]["due"]).weekday() == 1 and there.tasks[0]["time"] == "19:00"


def test_no_time_is_a_task_for_the_day(there: Any) -> None:
    assert say(there, "remind me to buy milk") == "\"Buy milk\" is on your list for today."
    assert say(there, "remind me next week to paint the fence").startswith("\"Paint the fence\" is on your list for")
    assert there.left()[0] == ("Buy milk", day(0), None) and there.left()[1][2] is None
    for said in ("remind me to lock up when I get home", "remind me to ring Jo before the meeting", "remind me to stretch every now and then"):
        say(there, said)
    assert len(there.tasks) == 2


@pytest.mark.parametrize("said", ["set a timer for 40 minutes", "wake me up at 6:30am", "remind me in 5 minutes to check the oven", "remind me every 2 hours to stretch"])
def test_what_stays_here(there: Any, said: str) -> None:
    text = say(there, said)
    assert there.tasks == [] and len(mine(there)) == 1
    assert (apple.WONT_REPEAT in text) == ("every 2 hours" in said)


@pytest.mark.parametrize(("words", "kept"), [("daily", "daily"), ("weekdays", "weekdays"), ("tuesday", "weekly"), ("every second friday", "fortnightly"), ("monthly on the 5th", "monthly"),
                                             ("monthly on the 31st", None), ("monday and thursday", None), ("weekends", None), ("every 3 days", None), ("yearly", None), ("every 2 hours", None)])
def test_which_repeats_fit(words: str, kept: str | None) -> None:
    assert apple.repeats(repeat.rule(words, datetime(2026, 12, 9, 10, 0, tzinfo=ZONE))) == kept


def test_nothing_is_lost_when_sirisos_is_away(there: Any) -> None:
    there.down = True
    assert say(there, "remind me to call the bank tomorrow at 5pm").endswith(apple.DIDNT_TAKE)
    there.down, there.old = False, True   # an older SirisOS refuses it
    assert say(there, "remind me to ring Sam tomorrow at 5pm").endswith(apple.DIDNT_TAKE)
    assert mine(there) == ["Call the bank", "Ring Sam"]


def test_only_yours_go_there(there: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    set_turn_role("child")
    try:
        assert not apple.on(there.siris) and apple.rows(there.siris) == []
    finally:
        set_turn_role("adult")
    monkeypatch.setattr(guest, "is_on", lambda s: True)
    there.siris.reminders.create("Feed the cat", datetime.now(UTC) + timedelta(days=1))
    there.has("Private thing", day(1), "09:00")
    assert [r["message"] for r in there.siris.run_tool("list_reminders", {})] == ["Feed the cat"]
    monkeypatch.setattr(guest, "is_on", lambda s: False)
    monkeypatch.setattr(there.siris.settings, "reminders_in_apple", False)
    say(there, "remind me to post the letter tomorrow at 5pm")
    assert len(there.tasks) == 1 and "Post the letter" in mine(there)


def test_one_already_on_the_list(there: Any) -> None:
    there.has("Call the bank", day(1))
    say(there, "remind me to call the bank tomorrow at 5pm")
    assert there.left() == [("Call the bank", day(1), "17:00")]   # the time is new, the task isn't
    say(there, "remind me to call the bank tomorrow at 5pm")
    say(there, "remind me to call the bank tomorrow at 8pm")
    assert there.left() == [("Call the bank", day(1), "17:00"), ("Call the bank", day(1), "20:00")]


def test_a_weekend_one_isnt_held_back_as_work(there: Any) -> None:
    ahead = next(n for n in range(1, 8) if date.fromisoformat(day(n)).weekday() == 5)
    for n in (ahead, ahead + 2):
        apple.put(there.siris, "Email the client", datetime.combine(date.fromisoformat(day(n)), datetime.min.time(), ZONE).replace(hour=9).astimezone(UTC))
    sent = [body for _, path, body in there.calls if path == "/api/v1/tasks"]
    assert [b.get("area") for b in sent] == ["personal", None]


# ---- afterwards ----

def test_making_it_another_time(there: Any) -> None:
    c = there.siris.conversation.create_conversation()
    say(there, "remind me to call the bank tomorrow at 5pm", c)
    assert say(there, "make that 6 instead", c) == "Okay, moved to tomorrow at 6:00 pm: Call the bank."
    assert say(there, "push it back an hour", c) == "Okay, moved to tomorrow at 7:00 pm: Call the bank."
    assert there.left() == [("Call the bank", day(1), "19:00")]
    say(there, "undo that", c)
    assert there.left() == [("Call the bank", day(1), "18:00")]


def test_ticking_off_the_one_just_set(there: Any) -> None:
    c = there.siris.conversation.create_conversation()
    say(there, "remind me to call the bank tomorrow at 5pm", c)
    assert say(there, "tick it off", c) == "Ticked off \"Call the bank\"." and there.tasks == []


def test_by_name(there: Any) -> None:
    there.has("Call the bank", day(1), "17:00")
    there.has("Call Sam", day(2), "09:00")
    assert say(there, "move the bank reminder to 6pm") == "Okay, moved to tomorrow at 6:00 pm: Call the bank."
    asked = say(there, "cancel the bank reminder")
    assert isinstance(asked, Question) and asked.text == f"{apple.CANT_DELETE} Shall I tick off \"Call the bank\" instead?"
    assert asked.options[0].tool == "task_done" and len(there.tasks) == 2   # nothing done yet


def test_cancel_that_asks_first(there: Any) -> None:
    c = there.siris.conversation.create_conversation()
    say(there, "remind me to call the bank tomorrow at 5pm", c)
    asked = say(there, "cancel that", c)
    assert isinstance(asked, Question) and there.left() == [("Call the bank", day(1), "17:00")]
    clarify.ask(there.siris, c, asked)
    options, _ = clarify.answered(there.siris, c, "yes")   # type: ignore[misc]
    there.siris.run_tool(options[0].tool, options[0].arguments)
    assert there.ticked == ["Call the bank"]


def test_undo_says_where(there: Any) -> None:
    c = there.siris.conversation.create_conversation()
    say(there, "remind me to call the bank tomorrow at 5pm", c)
    assert "Apple Reminders" in json.dumps(there.siris.state.get(undo.KEY)) and there.tasks
    assert undo.reverse("cancel_reminder", {}, {"cancelled": True, "id": 3, "was": {"message": "Stretch", "due_at": "2026-12-09T01:00:00"}}, None)[1][0]["arguments"]["here"] is True  # type: ignore[index]


def test_your_reminders_are_from_both(there: Any) -> None:
    there.siris.reminders.create("Water the plants", datetime.now(UTC) + timedelta(days=3))
    there.has("Call the bank", day(1), "17:00")
    there.has("Sort the shed", day(1))
    there.has("Late one", day(-1), "09:00")
    text = say(there, "what reminders do I have")
    assert text.startswith("2 reminders: Call the bank, tomorrow at 5 pm; Water the plants,")
    there.down = True
    assert say(there, "what reminders do I have").startswith("1 reminder: Water the plants")


def test_timers_dont_ask_sirisos(there: Any) -> None:
    say(there, "set a timer for 40 minutes")
    there.calls.clear()
    assert "left" in say(there, "how long is left on the timer") and there.calls == []


def test_the_tools_say_no(there: Any) -> None:
    i = there.has("Call the bank", day(1), "17:00")
    for tool, arguments in (("cancel_reminder", {"reminder_id": i}), ("change_reminder", {"reminder_id": i, "message": "Something else"}), ("change_reminder", {"reminder_id": i, "at": "2020-01-01T09:00"})):
        with pytest.raises(ValueError):
            there.siris.run_tool(tool, arguments)
    assert there.left() == [("Call the bank", day(1), "17:00")]
    assert guest.is_personal_tool("reminder_to_apple", "reminders")


# ---- the ones already set ----

def test_bringing_the_old_ones(there: Any) -> None:
    soon = datetime.now(UTC) + timedelta(days=2)
    make = there.siris.reminders.create
    make("Call the bank", soon)
    make("Put the bins out", soon, repeat.rule("weekly", soon.astimezone(ZONE)))
    make("Stretch", soon, repeat.rule("every 2 hours", soon.astimezone(ZONE)))
    make(dated.ALARMS[0], soon)
    make(f"{schedules.TELL}the weather", soon, repeat.rule("daily", soon.astimezone(ZONE)))
    text = say(there, "move my reminders to Apple Reminders")
    assert text.startswith("2 reminders can move: Call the bank") and "1 other would stay with me: Stretch." in text and text.endswith("Shall I move them to Apple Reminders?")
    assert there.tasks == [] and len(mine(there)) == 5   # nothing until the yes
    for step in there.offered:
        there.siris.run_tool(step.tool, step.arguments)
    assert [t["title"] for t in there.tasks] == ["Call the bank", "Put the bins out"] and there.tasks[1]["repeat"] == "weekly"
    assert sorted(mine(there)) == sorted(["Stretch", dated.ALARMS[0], f"{schedules.TELL}the weather"])


def test_an_old_one_isnt_ended_until_its_there(there: Any) -> None:
    r = there.siris.reminders.create("Call the bank", datetime.now(UTC) + timedelta(days=2))
    there.old = True
    with pytest.raises(ValueError, match="still with me"):
        there.siris.run_tool("reminder_to_apple", {"reminder_id": r["id"]})
    assert mine(there) == ["Call the bank"]
