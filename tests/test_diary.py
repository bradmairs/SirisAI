"""NEXT_VERSION: the calendar by saying so, calendars that can't be read, and small everyday answers."""

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import icalendar
import pytest
from fastapi.testclient import TestClient

from app.calendar.client import CalendarClient, CalendarSet, CantChange
from app.cortex import diary, instant, quick, spoken, sums
from app.cortex.clarify import Question, choose
from app.cortex.quick import QuickPlan
from app.plugins.builtin import calendar as tools
from app.voice.confirmations import describe_call
from tests.test_six_467 import _say
from tests.test_spoken import NOW, ZONE, _home

# NOW is Sunday 27 September 2026.


class _Event:
    def __init__(self, cal: "_Cal", summary: str, start: Any, end: Any, **more: Any) -> None:
        event = icalendar.Event()
        event.add("summary", summary)
        event.add("dtstart", start)
        event.add("dtend", end)
        for k, v in more.items():
            event.add(k, v)
        self.cal, self.icalendar_instance, self.saved = cal, icalendar.Calendar(), 0
        self.icalendar_instance.add_component(event)

    @property
    def vevent(self) -> Any:
        return self.icalendar_instance.walk("VEVENT")[0]

    def edit_icalendar_component(self) -> Any:
        from contextlib import nullcontext

        return nullcontext(self.vevent)

    def save(self) -> None:
        self.saved += 1

    def delete(self) -> None:
        self.cal.events.remove(self)


class _Cal:
    def __init__(self, name: str = "Home", takes: str = "VEVENT") -> None:
        self.name, self.takes, self.events = name, takes, []

    def get_supported_components(self) -> list[str]:
        return [self.takes]

    def add_event(self, summary: str, dtstart: Any, dtend: Any, **more: Any) -> None:
        assert self.takes == "VEVENT"
        self.events.append(_Event(self, summary, dtstart, dtend, **more))

    def search(self, start: datetime, end: datetime, **_: Any) -> list[_Event]:
        def at(v: Any) -> datetime:
            return v if isinstance(v, datetime) else datetime(v.year, v.month, v.day, tzinfo=ZONE)
        return [e for e in self.events if at(e.vevent.get("dtstart").dt) < end and at(e.vevent.get("dtend").dt) > start]


def _at(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=ZONE)  # type: ignore[misc]


def _calendar(*cals: _Cal, feeds: Any = None) -> CalendarSet:
    with patch("app.calendar.client.caldav.DAVClient") as dav:
        dav.return_value.principal.return_value.calendars.return_value = list(cals)
        return CalendarSet(CalendarClient("https://cal.example.com", "u", "p"), feeds, timezone="Australia/Melbourne")


def _diary(cal: _Cal | None = None, feeds: Any = None) -> tuple[Any, _Cal]:
    siris, _ = _home()
    cal = cal or _Cal()
    siris.calendar = _calendar(cal, feeds=feeds)
    for tool in (tools.CalendarUpcomingEventsTool, tools.CalendarCheckConflictsTool, tools.CalendarCreateEventTool, tools.CalendarFindEventTool,
                 tools.CalendarMoveEventTool, tools.CalendarRemoveEventTool):
        siris.tools._tools.pop(tool.name, None)  # noqa: SLF001
        siris.tools.register(tool(siris.calendar))
    return siris, cal


def _plan(siris: Any, said: str) -> Any:
    return diary.plan(siris, spoken.tidy(said), None, NOW)


@pytest.mark.parametrize(("said", "title", "start", "end"), [
    ("add dentist to my calendar on friday at 3pm", "Dentist", "2026-10-02T15:00", "2026-10-02T16:00"),
    ("put lunch with Sam in the calendar tomorrow at 12", "Lunch with Sam", "2026-09-28T12:00", "2026-09-28T13:00"),
    ("put lunch with Sam tomorrow at 12:30 in my calendar please", "Lunch with Sam", "2026-09-28T12:30", "2026-09-28T13:30"),
    ("book in a haircut for saturday at 10am for 30 minutes", "Haircut", "2026-10-03T10:00", "2026-10-03T10:30"),
    ("add a meeting with the builder on wednesday from 2 to 4", "Meeting with the builder", "2026-09-30T14:00", "2026-09-30T16:00"),
    ("add gym to my calendar on monday 11 to 1pm", "Gym", "2026-09-28T11:00", "2026-09-28T13:00"),
    ("add site walk to my calendar on tuesday 9am to 11:30am", "Site walk", "2026-09-29T09:00", "2026-09-29T11:30"),
    ("add dentist to calendar friday 3pm", "Dentist", "2026-10-02T15:00", "2026-10-02T16:00"),
    ("add Dom's party to our calendar on saturday", "Dom's party", "2026-10-03", "2026-10-04"),
    ("create an event called school concert on 14 october at 6:30pm", "School concert", "2026-10-14T18:30", "2026-10-14T19:30"),
])
def test_adding(client: TestClient, said: str, title: str, start: str, end: str) -> None:
    found = _plan(_diary()[0], said)
    assert isinstance(found, QuickPlan) and found.tool == "calendar_create_event", found
    a = found.arguments
    assert (a["summary"], a["start"][:16], a["end"][:16]) == (title, start, end)


@pytest.mark.parametrize("said", [
    "book a table for friday at 7", "schedule the lights to go off at 7pm", "add milk to the list", "add dentist to my calendar", "add dentist to my calendar every friday at 3pm", "add lunch to my calendar tomorrow morning",
    "put the bins out on tuesday", "cancel my dentist appointment", "move the couch to friday", "cancel the pasta timer", "move the dentist reminder to 4", "cancel my Netflix subscription", "make it 4", "add a reminder to my calendar app",
    "what's on tomorrow", "remove haircut", "make an appointment with the doctor for monday at 9", "add dentist to my calendar on friday 9 to 5", "add travel to my calendar for 10 days"])
def test_the_rest_is_the_models(client: TestClient, said: str) -> None:
    assert _plan(_diary()[0], said) is None


def test_when_it_could_be_two(client: TestClient) -> None:
    siris, _ = _diary()
    found = _plan(siris, "add dinner to my calendar on friday at 7")
    assert isinstance(found, Question) and found.text == "Do you mean 7 am or 7 pm?"
    assert choose(found.options, "evening").arguments["start"][:16] == "2026-10-02T19:00"  # type: ignore[union-attr]
    found = _plan(siris, "add dentist to my calendar next friday at 3pm")
    assert isinstance(found, Question) and "2 October" in found.text and "9 October" in found.text


def test_moving_and_removing(client: TestClient) -> None:
    siris, cal = _diary()
    cal.add_event("Dentist - Dr Lee", _at(2026, 10, 2, 15), _at(2026, 10, 2, 15, 45))
    cal.add_event("Haircut", _at(2026, 10, 3, 10), _at(2026, 10, 3, 11))
    cal.add_event("Haircut", _at(2026, 11, 7, 10), _at(2026, 11, 7, 11))
    cal.add_event("Dom's birthday", date(2026, 10, 10), date(2026, 10, 11))
    for said, start, new in [("move my dentist appointment to 4pm", "2026-10-02T15:00", "2026-10-02T16:00"), ("move my dentist appointment to 4", "2026-10-02T15:00", "2026-10-02T16:00"),
                             ("reschedule the dentist to monday at 9am", "2026-10-02T15:00", "2026-09-28T09:00"), ("push the haircut back an hour", "2026-10-03T10:00", "2026-10-03T11:00"),
                             ("move the haircut on 7 november to 2pm", "2026-11-07T10:00", "2026-11-07T14:00"), ("bring my haircut forward by 30 minutes", "2026-10-03T10:00", "2026-10-03T09:30"),
                             ("move Dom's birthday to sunday", "2026-10-10", "2026-10-04")]:
        found = _plan(siris, said)
        assert isinstance(found, QuickPlan) and found.tool == "calendar_move_event", said
        assert (found.arguments["start"][:16], found.arguments["new_start"][:16]) == (start, new), said
    for said, start in [("cancel my haircut", "2026-10-03T10:00"), ("take the dentist off my calendar", "2026-10-02T15:00"), ("cancel my haircut on 7 november", "2026-11-07T10:00")]:
        found = _plan(siris, said)
        assert found.tool == "calendar_remove_event" and found.arguments["start"][:16] == start, said
    assert _plan(siris, "move Dom's birthday to 3pm") is None and _plan(siris, "cancel my swimming lesson") is None


def test_the_calendar_itself(client: TestClient) -> None:
    lists, cal = _Cal("Reminders", "VTODO"), _Cal()
    own = _calendar(lists, cal)
    own.create_event("Dentist", _at(2026, 10, 2, 15), _at(2026, 10, 2, 15, 45), location="Main St")   # not in the reminders list, which iCloud gives first
    cal.add_event("Weekly", _at(2026, 10, 2, 9), _at(2026, 10, 2, 10), rrule={"freq": "weekly"})
    cal.add_event("Team", _at(2026, 10, 2, 11), _at(2026, 10, 2, 12), attendee="mailto:sam@example.com")
    move, remove = tools.CalendarMoveEventTool(own), tools.CalendarRemoveEventTool(own)
    out = move.run(summary="Dentist", start=_at(2026, 10, 2, 15).isoformat(), new_start=_at(2026, 10, 5, 9).isoformat())
    event = cal.events[0]
    assert out["moved"] and out["message"] == "Okay, Dentist is now on Monday 5 October at 9:00 am." and event.saved == 1
    assert event.vevent.get("dtend").dt == _at(2026, 10, 5, 9, 45) and str(event.vevent.get("location")) == "Main St"   # as long, in the same place
    for title, hour, why in (("Weekly", 9, "repeats"), ("Team", 11, "invited")):
        for out in (move.run(summary=title, start=_at(2026, 10, 2, hour).isoformat(), new_start=_at(2026, 10, 3, 9).isoformat()), remove.run(summary=title, start=_at(2026, 10, 2, hour).isoformat())):
            assert why in out["message"] and not out.get("moved") and not out.get("removed")
    assert "couldn't find" in remove.run(summary="Gone", start=_at(2026, 10, 2, 9).isoformat())["message"] and len(cal.events) == 3
    assert remove.run(summary="Dentist", start=_at(2026, 10, 5, 9).isoformat())["removed"] and len(cal.events) == 2
    with pytest.raises(CantChange, match="read only"):
        CalendarSet(None, [], timezone="Australia/Melbourne").delete_event("x", _at(2026, 10, 2, 9))
    create = tools.CalendarCreateEventTool(own)
    arguments = {"summary": "Away", "start": "2026-10-03", "end": "2026-10-04"}
    assert create.verify(arguments, create.run(**arguments)).verified and cal.events[-1].vevent.get("dtstart").dt == date(2026, 10, 3)


def test_a_conversation(client: TestClient) -> None:
    siris, cal = _diary()
    tomorrow = (datetime.now(ZONE) + timedelta(days=1)).date()
    cal.add_event("Site walk", datetime(tomorrow.year, tomorrow.month, tomorrow.day, 15, 30, tzinfo=ZONE), datetime(tomorrow.year, tomorrow.month, tomorrow.day, 16, tzinfo=ZONE))
    said = _say(siris, "diary-1", "add dentist to my calendar tomorrow at 3pm", "when's my dentist appointment", "am I free tomorrow at 3pm", "say that again")
    assert said[0] == "Okay, Dentist is in your calendar tomorrow at 3:00 pm. That's at the same time as Site walk."
    assert said[1] == "Dentist is tomorrow at 3 pm." and said[2] == "No. Tomorrow at 3 pm: Dentist, 3 pm to 4 pm; Site walk, 3:30 pm to 4 pm." and said[3] == said[2]
    assert siris.llm.asked == 0 and len(cal.events) == 2

    found = quick.plan(siris, "make that 5 instead", None)
    assert found is None   # not without a conversation it was said in
    _say(siris, "diary-2", "add physio to my calendar tomorrow at 4pm")
    found = quick.plan(siris, "make that 5 instead", "diary-2")
    assert isinstance(found, QuickPlan) and found.arguments["summary"] == "Physio" and "T17:00" in found.arguments["new_start"]
    from app.cortex.orchestrator import Cortex
    import asyncio

    asked = asyncio.run(Cortex().process(siris, "diary-2", "make that 5 instead", use_planner=False))
    assert asked.pending_confirmation is not None and asked.pending_confirmation[0] == "calendar_move_event" and len(cal.events) == 3   # it waits for an OK
    assert describe_call(*asked.pending_confirmation).startswith(f"move Physio from {tomorrow:%A} {tomorrow.day}") and "at 5:00 pm" in describe_call(*asked.pending_confirmation)
    siris.run_tool("undo_last", {}, confirmed=True)
    assert len(cal.events) == 2


def test_a_calendar_that_cannot_be_read_is_said(client: TestClient) -> None:
    class Dead:
        name = "Google Calendar"

        def events_between(self, start: datetime, end: datetime) -> Any:
            raise OSError("down")

    siris, _ = _diary(feeds=[Dead()])
    said = _say(siris, "diary-3", "what's on tomorrow", "am I free tonight" if datetime.now(ZONE).hour < 22 else "am I free tomorrow")
    assert all("I couldn't read Google Calendar, so there may be more." in s for s in said), said
    siris.calendar = _diary()[0].calendar
    assert "couldn't" not in instant._unread(siris)  # noqa: SLF001
    assert instant._unread(SimpleNamespace(calendar=None)) == ""  # type: ignore[arg-type]  # noqa: SLF001


@pytest.mark.parametrize(("said", "answer"), [
    ("what day is christmas", "Christmas is Friday 25 December."), ("when is anzac day", "Anzac day is Sunday 25 April 2027."), ("how many weeks until october", "4 days"), ("what's tomorrow's date", "Tomorrow is Monday 28 September."),
    ("is 2028 a leap year", "Yes, 2028 is a leap year."), ("what's the square root of 144", "The square root of 144 is 12."), ("12 squared", "12 squared is 144."),
    ("split $86.40 between 3", "$28.80 each."), ("what's a 10% tip on $45", "$4.50, so $49.50 in all."), ("whats 12 times 13", "12 times 13 is 156."),
    ("when is the electricity bill due", None), ("what day is bin day", None), ("when is 31 february", None), ("square root of -4", None), ("split the bill", None),
])
def test_small_answers(said: str, answer: str | None) -> None:
    found = sums.answer(spoken.tidy(said), date(2026, 9, 27))
    assert found is None if answer is None else answer in (found or "") , found


def test_chance_and_the_clock() -> None:
    assert {sums.chance("flip a coin") for _ in range(60)} == {"Heads.", "Tails."}
    assert {sums.chance("pick a number between 1 and 3") for _ in range(80)} == {"1.", "2.", "3."}
    assert "and" in (sums.chance("roll 2 dice") or "") and sums.chance("flip the pancakes") is None
    now = datetime(2026, 9, 27, 15, 40, tzinfo=ZONE)
    assert sums.clock_left("how long until 5pm", now) == "1 hour and 20 minutes." and sums.clock_left("how long until midnight", now) == "8 hours and 20 minutes."
    assert sums.clock_left("how long until 13pm", now) is None and sums.clock_left("how long until dinner", now) is None
