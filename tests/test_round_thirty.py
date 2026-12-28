"""NEXT_VERSION: SirisAI deletes a task or reminder when you ask it to."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.core import guest
from app.cortex import clarify, quick
from app.cortex.clarify import Question
from app.plugins.base import ConfirmationRequired
from tests.test_round_twenty import home as home  # noqa: F401 - the fixture
from tests.test_round_twentyeight import os_ as os_  # noqa: F401 - the fixture
from tests.test_round_twentynine import day, mine, say
from tests.test_round_twentynine import there as there  # noqa: F401 - the fixture

ASKED = "chat: quick command (no model needed)"


@pytest.mark.parametrize("said", ["delete the bank task", "delete the call the bank task", "remove call the bank from my to-do list", "take call the bank off my task list", "get rid of the bank task",
                                  "cancel the bank reminder", "delete the reminder to call the bank", "delete call the bank from my reminders", "scrap the bank task"])
def test_by_name(there: Any, said: str) -> None:  # noqa: F811
    there.has("Call the bank", day(1), "17:00")
    there.has("Ring Sam", day(1))
    assert say(there, said) == "Deleted \"Call the bank\". Say \"undo that\" to put it back."
    assert [t["title"] for t in there.tasks] == ["Ring Sam"] and there.ticked == []


def test_it(there: Any) -> None:  # noqa: F811
    for first in ("remind me to call the bank tomorrow at 5pm", "add a task to call the bank"):
        for then in ("cancel that", "delete it"):
            c = there.siris.conversation.create_conversation()
            say(there, first, c)
            assert len(there.tasks) == 1 and say(there, then, c).startswith("Deleted \"Call the bank\"") and there.tasks == []


def test_one_that_repeats_is_asked_about(there: Any) -> None:  # noqa: F811
    there.has("Put the bins out", day(1), "19:00", "weekly")
    c = there.siris.conversation.create_conversation()
    for answer, left in (("just this time", 1), ("for good", 0)):
        asked = say(there, "cancel the bins reminder", c)
        assert isinstance(asked, Question) and "delete it for good?" in asked.text and len(there.tasks) == 1
        clarify.ask(there.siris, c, asked)
        options, _ = clarify.answered(there.siris, c, answer)   # type: ignore[misc]
        there.siris.run_tool(options[0].tool, options[0].arguments, trigger="chat: you said which one you meant")
        assert len(there.tasks) == left


def test_which_one(there: Any) -> None:  # noqa: F811
    there.has("Call the bank", day(1))
    there.has("Call the bank manager", day(2))
    there.has("Email the bank manager", day(2))
    asked = say(there, "delete the bank manager task")
    assert isinstance(asked, Question) and len(asked.options) == 2 and len(there.tasks) == 3
    assert say(there, "delete the dentist task") is None or len(there.tasks) == 3


@pytest.mark.parametrize("said", ["delete all my tasks", "delete my reminders", "clear my to-do list", "delete every task", "remove all the overdue tasks"])
def test_never_several(there: Any, said: str) -> None:  # noqa: F811
    there.has("Call the bank", day(-1))
    there.has("Ring Sam", day(0))
    assert "one at a time" in str(say(there, said)) and len(there.tasks) == 2


def test_only_when_you_ask(there: Any) -> None:  # noqa: F811
    i = there.has("Call the bank", day(1))
    for trigger in (None, "chat: model chose this tool while answering", "planner: step 2", "later: you asked me to tidy", "routine: nightly", "reminder: something to tell you"):
        with pytest.raises(ConfirmationRequired):
            there.siris.run_tool("task_delete", {"task": "Call the bank", "id": i}, trigger=trigger)
    assert len(there.tasks) == 1
    there.siris.run_tool("task_delete", {"task": "Call the bank", "id": i}, confirmed=True, trigger="chat: user explicitly confirmed a previously-proposed action")
    assert there.tasks == [] and guest.is_personal_tool("task_delete", "reminders")


def test_undo_both_ways(there: Any) -> None:  # noqa: F811
    siris = there.siris
    there.has("Pay the rent", day(-1), "09:00", "monthly")
    siris.run_tool("task_delete", {"task": "Pay the rent"}, trigger=ASKED)
    say(there, "undo that")
    assert there.left() == [("Pay the rent", day(-1), "09:00")] and there.tasks[0]["repeat"] == "monthly"   # as it was, though the day has gone
    say(there, "remind me to call the bank tomorrow at 5pm")
    say(there, "undo that")
    assert [t["title"] for t in there.tasks] == ["Pay the rent"]   # one it had just added
    say(there, "add a task to buy stamps")
    say(there, "undo that")
    assert [t["title"] for t in there.tasks] == ["Pay the rent"]


def test_undo_never_deletes_what_was_yours(there: Any) -> None:  # noqa: F811
    there.has("Call the bank", day(1))
    say(there, "remind me to call the bank tomorrow at 5pm")   # already there: it only gave it a time
    say(there, "undo that")
    assert [t["title"] for t in there.tasks] == ["Call the bank"]
    there.noted.add(there.has("Ring Sam", day(1)))
    assert say(there, "delete the Sam task") == "Deleted \"Ring Sam\". Undo on SirisOS's Changes page brings it back."
    say(there, "undo that")
    assert len(there.tasks) == 1   # its notes would be lost, so SirisOS puts it back, not this


def test_other_things_are_left_alone(there: Any) -> None:  # noqa: F811
    r = there.siris.reminders.create("Water the plants", datetime.now(UTC) + timedelta(days=1), None)
    there.has("Water the plants", day(2))
    assert say(there, "cancel the plants reminder").startswith("Okay, cancelled") and r["message"] not in mine(there) and len(there.tasks) == 1
    for said in ("cancel my dentist appointment", "delete the last email", "cancel the timer", "remove the kitchen light"):
        plan = quick.plan(there.siris, said)
        assert getattr(plan, "tool", None) != "task_delete"
    assert len(there.tasks) == 1


def test_an_older_sirisos(there: Any) -> None:  # noqa: F811
    there.has("Call the bank", day(1))
    there.old = True
    with pytest.raises(Exception, match="next update"):
        there.siris.run_tool("task_delete", {"task": "Call the bank"}, trigger=ASKED)
    assert len(there.tasks) == 1


def test_again_after_an_undo(there: Any) -> None:  # noqa: F811
    c = there.siris.conversation.create_conversation()
    say(there, "remind me to call the bank tomorrow at 5pm", c)
    for said in ("cancel that", "delete the bank reminder"):
        say(there, said, c)
        assert there.tasks == [], said
        say(there, "undo that", c)   # it's back, with a new id
        assert there.left() == [("Call the bank", day(1), "17:00")], said
