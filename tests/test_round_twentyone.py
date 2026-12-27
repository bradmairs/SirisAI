"""NEXT_VERSION: your day in one answer, timers on hold, a TV skipped along, and the everyday things that still went to the model."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.conversation.service import ConversationStore
from app.core import guest, undo
from app.cortex import comforts, day, here, instant, jot, later, quick, whenever
from app.cortex.clarify import Question
from app.cortex.quick import QuickPlan
from app.db.models import Message, Reminder
from app.docker.client import DockerClient
from app.plugins.base import Tool, ToolPermission
from app.plugins.builtin import home_assistant as ha_tools
from app.plugins.builtin.days import DAY_TOOLS, DockerUsageTool, day_plan
from app.plugins.builtin.energy import EnergyStatusTool, ScheduleForCheapEnergyTool
from app.reminders import paused
from app.sirisos.client import SirisOSError
from tests.test_round_twenty import _ask, _say, _state
from tests.test_round_twenty import home as home  # noqa: F401 - the fixture

ZONE = ZoneInfo("Australia/Melbourne")
LOCAL = datetime(2026, 12, 9, 7, 30, tzinfo=ZONE)   # a Wednesday morning
NOW = LOCAL.astimezone(UTC)


class _Gives(Tool):
    """A tool with a set answer, or a set failure."""

    permission = ToolPermission.READ
    parameters: dict[str, Any] = {"type": "object", "properties": {}, "required": []}
    description = "x"

    def __init__(self, name: str, answer: Any) -> None:
        self.name, self.answer, self.asked = name, answer, []   # type: ignore[misc]

    def run(self, **kwargs: Any) -> Any:
        self.asked.append(kwargs)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def _clear(siris: Any) -> None:
    for r in siris.reminders.list_pending():
        siris.reminders.cancel(r["id"])
    siris.state.set(paused.KEY, [])


@pytest.fixture
def house(home: Any, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    client = home._home_assistant_client  # noqa: SLF001
    rooms = {"Kitchen": ["light.kitchen", "media_player.kitchen"], "Lounge Room": ["light.lamp", "media_player.tv", "climate.lounge"], "Bedroom": ["light.bed"]}

    def template(text: str) -> str:
        if "area_name(a)]]" in text:
            return json.dumps([["kitchen", "Kitchen"], ["lounge_room", "Lounge Room"], ["bedroom", "Bedroom"]])
        return json.dumps({} if "floor" in text else rooms)

    monkeypatch.setattr(home.settings, "timezone", "Australia/Melbourne")
    monkeypatch.setattr(client, "render_template", template)
    monkeypatch.setattr(day, "_now", lambda s: LOCAL)
    monkeypatch.setattr(comforts, "_now", lambda s: LOCAL)
    for row in (_state("light.bed", "off", "Bedroom Lamp", brightness=None), _state("media_player.kitchen", "idle", "Kitchen Speaker", volume_level=0.4)):
        home.house.rows[row["entity_id"]] = row
    from app.cortex import house_history

    home.state.set(house_history._ROOMS_KEY, {})  # noqa: SLF001
    home.state.set(here._FLOORS_KEY, {})  # noqa: SLF001
    for tool in DAY_TOOLS:
        home.tools._tools[tool.name] = tool(home)  # noqa: SLF001
    for name in ("calendar_upcoming_events", "sirisos_facts", "bills_upcoming", "weather_forecast", "meal_plan", "documents_search", "parcel_list"):
        home.tools._tools.pop(name, None)  # noqa: SLF001
    _clear(home)
    yield home
    _clear(home)
    home.state.set(house_history._ROOMS_KEY, {})  # noqa: SLF001
    home.state.set(here._FLOORS_KEY, {})  # noqa: SLF001


def _give(siris: Any, name: str, answer: Any) -> _Gives:
    siris.tools._tools[name] = tool = _Gives(name, answer)  # noqa: SLF001
    return tool


def _event(title: str, start: datetime, hours: float = 1) -> dict[str, Any]:
    return {"summary": title, "start": start.isoformat(), "end": (start + timedelta(hours=hours)).isoformat(), "location": None}


# ---- your day ----

def _full(siris: Any) -> None:
    _give(siris, "calendar_upcoming_events", [
        _event("Early call", LOCAL - timedelta(hours=1), .5), _event("Site visit", LOCAL.replace(hour=14, minute=0), 2), _event("Standup", (LOCAL + timedelta(days=1)).replace(hour=9, minute=0)),
        {"summary": "Leave", "start": "2026-12-08", "end": "2026-12-10"}])
    _give(siris, "sirisos_facts", {"topic": "tasks", "today": [{"title": "Call the plumber", "due": "2026-12-09", "time": None}, {"title": "NBN form", "due": "2026-12-09", "time": "16:30"}],
                                   "overdue": [{"title": "Post the form", "due": "2026-12-07"}], "week": [{"title": "Book the car in", "due": "2026-12-10"}, {"title": "Paint", "due": "2026-12-12"}]})
    _give(siris, "bills_upcoming", [{"label": "Netflix renews Wed 9 Dec for $18.99", "due_date": "2026-12-09"}, {"label": "Power", "due_date": "2026-12-20"}])
    _give(siris, "weather_forecast", [{"date": "2026-12-09", "conditions": "Sunny", "low_c": 12, "high_c": 27.4, "rain_chance_percent": 5}, {"date": "2026-12-10", "conditions": "Rain", "low_c": 11, "high_c": 18, "rain_chance_percent": 80}])
    siris.reminders.create("Take the bins out", LOCAL.replace(hour=19))
    siris.reminders.create("Pasta timer finished", LOCAL + timedelta(minutes=9))


def test_your_day_is_everything_together(house: Any) -> None:
    _full(house)
    found = day_plan(house, LOCAL.date(), NOW)
    assert day.spoken(house, found) == ("Today: Leave (all day) and Site visit at 2 pm. To do: call the plumber and NBN form at 4:30 pm. Overdue: post the form. "
                                        "Reminder: Take the bins out at 7:30 pm. Netflix renews Wed 9 Dec for $18.99. 27° and sunny.")
    found = day_plan(house, LOCAL.date() + timedelta(days=1), NOW)
    assert day.spoken(house, found) == "Tomorrow: Standup at 9 am. To do: book the car in. 18° and rain, 80% chance of rain."


def test_what_could_not_be_checked_is_said(house: Any) -> None:
    _full(house)
    _give(house, "calendar_upcoming_events", RuntimeError("down"))
    found = day_plan(house, LOCAL.date(), NOW)
    assert found["couldnt_check"] == ["your calendar"] and day.spoken(house, found).endswith("I couldn't check your calendar.")
    _give(house, "sirisos_facts", SirisOSError("SirisOS: HTTP 422: topic must be one of"))   # older than 12.95: not a fault
    found = day_plan(house, LOCAL.date(), NOW)
    assert found["couldnt_check"] == ["your calendar"] and "tasks" not in found
    _give(house, "sirisos_facts", SirisOSError("SirisOS: HTTP 500"))
    assert day_plan(house, LOCAL.date(), NOW)["couldnt_check"] == ["your calendar", "your tasks"]


def test_an_empty_day_says_what_it_looked_at(house: Any) -> None:
    _give(house, "calendar_upcoming_events", [])
    assert day.spoken(house, day_plan(house, LOCAL.date(), NOW)) == "Nothing on today, by your calendar and your reminders."
    assert day.spoken(house, {"date": "2026-12-10", "events": [], "couldnt_check": ["your tasks"]}) == "I couldn't check your tasks."


@pytest.mark.parametrize(("said", "which"), [
    ("what do I need to do today?", "today"), ("what do I have to do tomorrow", "tomorrow"), ("what's my plan for tomorrow?", "tomorrow"), ("summarise my day", "today"), ("how's my day looking", "today"),
    ("what's on my plate today", "today"), ("what tasks do I have today", "today"), ("run me through my day tomorrow", "tomorrow"), ("what have I got to do this afternoon", "today")])
def test_ways_to_ask_for_your_day(house: Any, said: str, which: str) -> None:
    found = instant.match(house, said)
    assert found is not None and found.calls == [("day_plan", {"day": which})]


@pytest.mark.parametrize("said", ["what do I need to get from the shops", "what do I do", "what do I need for lasagne", "what's the plan"])
def test_not_your_day(house: Any, said: str) -> None:
    found = instant.match(house, said)
    assert found is None or ("day_plan", {"day": "today"}) not in found.calls


def test_first_thing_and_coming_up(house: Any) -> None:
    _full(house)
    assert _ask(house, "what time do I start tomorrow?") == "Your first thing tomorrow is Standup at 9 am."
    assert _ask(house, "what's coming up?") == "Coming up: Leave today, Early call today at 6:30 am, Site visit today at 2 pm and Standup tomorrow at 9 am."
    _give(house, "calendar_upcoming_events", [])
    assert _ask(house, "what time do I start tomorrow?") == "Nothing with a time in your calendar tomorrow."


def test_the_next_bill(house: Any) -> None:
    _full(house)
    assert _ask(house, "when is my next bill due?") == "Netflix renews Wed 9 Dec for $18.99."
    _give(house, "bills_upcoming", [])
    assert _ask(house, "when's the next bill?") == "No bills coming up that I know of."


def test_dinner_from_either_plan_and_none(house: Any) -> None:
    _give(house, "meal_plan", {"plan": [{"day": "Wednesday", "meal": "tacos"}], "saved": "2026-12-07"})
    _give(house, "sirisos_facts", {"recent": [{"date": "2026-12-08", "title": "Pizza"}], "coming": [{"date": "2026-12-10", "title": "Curry"}]})
    assert _ask(house, "what's for dinner?") == "Tacos, by your meal plan."
    assert _ask(house, "what's for dinner tomorrow?") == "Curry, by your meal plan."
    _give(house, "meal_plan", {"plan": [], "saved": None})
    assert _ask(house, "what are we having tonight") == "Nothing's planned for dinner tonight. Ask \"what can I cook?\" for an idea."


def test_what_went_off_and_what_you_asked(house: Any) -> None:
    now = datetime.now(UTC)
    with house.reminders._session_factory() as session:  # noqa: SLF001
        session.query(Reminder).filter(Reminder.status == "sent").delete()
        session.commit()
    assert _ask(house, "what did you remind me about today?") == "No reminders went off today."
    row = house.reminders.create("Take the bins out", now + timedelta(minutes=5))
    house.reminders.mark_sent(row["id"])
    assert (_ask(house, "what did you remind me about today?") or "").startswith("Today: Take the bins out at ")
    store: ConversationStore = house.conversation
    c, before = store.create_conversation(), now - timedelta(days=30)
    for text, where in (("What's the weather?", c), ("turn on the lamp", c), ("what day is it", "self-test-x")):
        with store._session_factory() as session:  # noqa: SLF001
            session.add(Message(conversation_id=where, role="user", content=text, created_at=before.replace(tzinfo=None)))
            session.commit()
    rows = store.asked_between(before - timedelta(minutes=1), before + timedelta(minutes=1))
    assert [r["content"] for r in rows] == ["What's the weather?", "turn on the lamp"]
    said = instant.match(house, "what did I ask you yesterday?")
    assert said is not None and said.calls == [("asked_lately", {"day": "yesterday"})]
    assert said.say({"asked": [{"text": "What's the weather?"}, {"text": "turn on the lamp"}]}) == "Yesterday you asked: What's the weather; turn on the lamp."


def test_the_last_workout(house: Any) -> None:
    _give(house, "gym_sessions", {"sessions": [{"date": "2026-12-07", "title": "Push day", "minutes": 52, "exercises": [{"name": "Bench Press"}, {"name": "Overhead Press"}]}]})
    for said in ("when did I last work out?", "what was my last workout", "how long since I last trained"):
        assert _ask(house, said) == "Last Monday: Push day, 52 minutes, with bench press and overhead press."
    _give(house, "gym_sessions", {"sessions": [], "text": "none"})
    assert _ask(house, "when did I last work out?") == "No gym workouts in the last 30 days that I can see."


def test_a_visitor_hears_none_of_it(house: Any) -> None:
    _full(house)
    guest.set_mode(house, True)
    try:
        for said in ("what do I need to do today?", "what did I ask you yesterday?", "what did you remind me about today?", "what's coming up?", "when is my next bill?"):
            assert _ask(house, said) is None, said
        assert quick.plan(house, "cancel all my timers") is None
    finally:
        guest.set_mode(house, False)


# ---- timers ----

def test_a_timer_waits_and_carries_on(house: Any) -> None:
    house.reminders.create("Pasta timer finished", datetime.now(UTC) + timedelta(minutes=9))
    c = house.conversation.create_conversation()
    assert _say(house, "pause the pasta timer", c).response == "Paused the pasta timer with 9 minutes left."
    assert not house.reminders.list_pending()   # it can't go off
    assert _ask(house, "how long is left on my timer?") == "The pasta timer is paused with 9 minutes left."
    assert _say(house, "resume the timer", c).response == "The pasta timer is going again, with 9 minutes left."
    [row] = house.reminders.list_pending()
    assert row["message"] == "Pasta timer finished" and timedelta(minutes=8, seconds=50) < jot._due(row) - datetime.now(UTC) <= timedelta(minutes=9, seconds=1)  # noqa: SLF001
    assert _ask(house, "resume the timer") == "No timer is paused."


def test_two_timers_are_asked_about(house: Any) -> None:
    for name in ("Pasta", "Egg"):
        house.reminders.create(f"{name} timer finished", datetime.now(UTC) + timedelta(minutes=9))
    found = quick.plan(house, "pause the timer")
    assert isinstance(found, Question) and [o.label for o in found.options] == ["pasta timer", "egg timer"]
    assert _say(house, "pause the egg timer").response.startswith("Paused the egg timer")
    assert _ask(house, "how long is left on my timers?") == "9 minutes left on the pasta timer. The egg timer is paused with 9 minutes left."
    c = house.conversation.create_conversation()
    assert _say(house, "cancel all my timers", c).response == "Okay, all 2 timers are cancelled: pasta timer and egg timer."
    assert not house.reminders.list_pending() and not paused.every(house)
    assert _ask(house, "pause the timer") == "There's no timer running."


def test_reminders_are_left_alone(house: Any) -> None:
    house.reminders.create("Call the bank", datetime.now(UTC) + timedelta(hours=3))
    house.reminders.create("Timer finished", datetime.now(UTC) + timedelta(minutes=9))
    assert _say(house, "cancel all the timers").response == "Okay, the timer is cancelled."
    assert [r["message"] for r in house.reminders.list_pending()] == ["Call the bank"]
    house.reminders.create("Timer finished", datetime.now(UTC) + timedelta(minutes=9))
    assert "Call the bank" in (told := _ask(house, "what reminders do I have?") or "") and told.startswith("1 reminder: ") and told.endswith("9 minutes left.")


def test_undoing_a_pause_and_a_cancel(house: Any) -> None:
    house.reminders.create("Pasta timer finished", datetime.now(UTC) + timedelta(minutes=9))
    out = house.run_tool("timer_control", {"action": "pause"})
    _, steps = undo.reverse("timer_control", {"action": "pause"}, out, None) or ("", [])
    assert steps == [{"tool": "timer_control", "arguments": {"action": "resume", "reminder_id": out["paused"]}}]
    house.run_tool(steps[0]["tool"], steps[0]["arguments"])
    out = house.run_tool("timer_control", {"action": "cancel_all"})
    _, steps = undo.reverse("timer_control", {"action": "cancel_all"}, out, None) or ("", [])
    house.run_tool(steps[0]["tool"], steps[0]["arguments"])
    assert [r["message"] for r in house.reminders.list_pending()] == ["Pasta timer finished"]
    with pytest.raises(ValueError, match="no paused timer"):
        house.run_tool("timer_control", {"action": "resume"})


def test_nothing_to_snooze(house: Any) -> None:
    with house.reminders._session_factory() as session:  # noqa: SLF001
        session.query(Reminder).filter(Reminder.status == "sent").delete()
        session.commit()
    assert _ask(house, "snooze that for an hour") == "Nothing has gone off in the last six hours, so there's nothing to snooze."
    row = house.reminders.create("Take the bins out", datetime.now(UTC) + timedelta(minutes=5))
    house.reminders.mark_sent(row["id"])
    assert quick.plan(house, "snooze that for an hour").tool == "snooze_reminder"


def test_goodnight_leaves_timers_out(house: Any) -> None:
    house.reminders.create("Pasta timer finished", datetime.now(UTC) + timedelta(minutes=9))
    house.reminders.create("Take the bins out", datetime.now(UTC) + timedelta(minutes=12))
    from app.skills.builtin import bedtime

    ahead = bedtime.BedtimeCheckSkill._tomorrow(house)  # noqa: SLF001
    assert ahead["reminders"] == ["Take the bins out"]


# ---- a TV and the sound ----

def _playing(siris: Any, **more: Any) -> dict[str, Any]:
    tv = siris.house.rows["media_player.tv"]
    tv["attributes"].update({"supported_features": 2 | 1, "media_position": 600, "media_position_updated_at": (datetime.now(UTC) - timedelta(seconds=60)).isoformat(), "media_duration": 3000, "media_title": "Heat", **more})
    return tv


@pytest.mark.parametrize(("said", "to", "reply"), [
    ("skip forward 30 seconds", 690, "Done, on 30 seconds on the Lounge TV."), ("go back 10 seconds", 650, "Done, back 10 seconds on the Lounge TV."), ("rewind a minute", 600, "Done, back 1 minute on the Lounge TV."),
    ("fast forward 5 minutes", 960, "Done, on 5 minutes on the Lounge TV."), ("skip ahead two minutes", 780, "Done, on 2 minutes on the Lounge TV."), ("go back an hour", 0, "Done, back 1 hour on the Lounge TV."),
    ("skip forward 1 hour", 2999, "Done, on 1 hour on the Lounge TV.")])
def test_skipping_along(house: Any, said: str, to: int, reply: str) -> None:
    _playing(house)
    assert _say(house, said).response == reply
    [(service, body)] = house.house.sent
    assert service == "media_player/media_seek" and body["seek_position"] == pytest.approx(to, abs=3)


def test_a_tv_that_cannot_be_moved(house: Any) -> None:
    assert _ask(house, "skip forward 30 seconds") == "The Lounge TV doesn't let me move forward or back in what it's playing."
    tool = ha_tools.HomeAssistantMediaControlTool(house._home_assistant_client)  # noqa: SLF001
    with pytest.raises(ValueError, match="isn't playing anything that says"):
        tool.run(player="media_player.tv", action="seek", seconds=30)
    _playing(house, supported_features=1)
    with pytest.raises(ValueError, match="can't be moved"):
        tool.run(player="media_player.tv", action="seek", seconds=30)
    with pytest.raises(ValueError, match="seek needs seconds"):
        tool.run(player="media_player.tv", action="seek")
    house.house.rows["media_player.tv"]["state"] = "off"
    assert _ask(house, "skip forward 30 seconds") == "Nothing's playing."


def test_how_long_the_film_has_left(house: Any) -> None:
    _playing(house)
    assert _ask(house, "how long until the movie finishes?") == "39 minutes left of Heat, so it finishes around 8:08 am."
    house.house.rows["media_player.tv"]["state"] = "paused"
    assert _ask(house, "how much of the movie is left?") == "40 minutes left of Heat (it's paused)."


def test_too_loud_too_quiet_and_nothing_playing(house: Any) -> None:
    assert quick.plan(house, "it's too loud").arguments["volume_percent"] == 20
    assert quick.plan(house, "the tv is too quiet").arguments["volume_percent"] == 40
    assert _ask(house, "pause the music in the kitchen") == "Nothing's playing on the Kitchen Speaker."
    house.house.rows["media_player.tv"]["state"] = "off"
    assert _ask(house, "pause the music") == "Nothing's playing."
    assert quick.plan(house, "skip this episode") is None or quick.plan(house, "skip this episode").arguments["action"] == "next"


# ---- lights ----

def test_too_bright_is_the_lights_that_are_on(house: Any) -> None:
    c = house.conversation.create_conversation()
    assert _say(house, "it's too bright", c).response == "Which one: the Lounge Lamp, the Kitchen Light, or all of them?"
    _say(house, "all of them", c)
    assert {b["entity_id"]: b["brightness_pct"] for _, b in house.house.sent} == {"light.lamp": 48, "light.kitchen": 30}
    token = here._room.set("kitchen")  # noqa: SLF001
    try:
        plan = quick.plan(house, "make it a bit brighter in here")
        assert plan.arguments["entity_id"] == "light.kitchen" and plan.arguments["service_data"] == {"brightness_pct": 70}
    finally:
        here._room.reset(token)  # noqa: SLF001
    assert _ask(house, "make it brighter in the bedroom") == "No lights are on in the bedroom."


def test_the_lights_blue_are_the_ones_that_can(house: Any) -> None:
    plan = quick.plan(house, "switch the lights to blue")
    assert plan.arguments["entity_id"] == "light.lamp"


def test_a_room_with_nothing_to_warm_it(house: Any) -> None:
    assert _ask(house, "make the bedroom warmer") == "There's no heating or cooling I can control in the bedroom."
    house.house.rows["climate.lounge"]["state"] = "off"
    found = instant.match(house, "make the lounge warmer")
    assert found is not None and found.offer is not None and found.say() == "The Lounge Heater is off and it's 18° there."
    assert found.offer()[1] == "Shall I turn it on to heat?"


# ---- the vacuum, machines and heaters ----

def test_vacuum_one_room_when_it_can(house: Any) -> None:
    robot = house.house.rows["vacuum.robo"]["attributes"]
    robot["supported_features"] = 1 | comforts.CLEAN_AREA
    assert _say(house, "vacuum the kitchen and the lounge").response == "Okay, the vacuum is off to clean the kitchen and lounge room."
    assert house.house.sent == [("vacuum/clean_area", {"entity_id": "vacuum.robo", "cleaning_area_id": ["kitchen", "lounge_room"]})]
    robot["supported_features"] = 1
    found = instant.match(house, "vacuum the kitchen")
    assert found is not None and "can't send the vacuum to one room" in found.say() and found.offer()[1] == "Shall I start it on the whole place?"
    assert quick.plan(house, "clean the car") is None and _ask(house, "clean the car") is None


def test_a_machine_with_only_a_running_light(house: Any) -> None:
    states = [_state("binary_sensor.dryer_running", "on", "Dryer Running", device_class="running")]
    test, words = whenever._done_test("the dryer finishes", states) or ({}, "")  # noqa: SLF001
    assert test == {"entities": ["binary_sensor.dryer_running"], "is": ["off"], "edge": True} and words == "the dryer finishes"


def test_which_heater(house: Any) -> None:
    for name in ("Space", "Panel"):
        house.house.rows[f"switch.{name.lower()}_heater"] = _state(f"switch.{name.lower()}_heater", "on", f"{name} Heater")
    house.house.rows["climate.lounge"]["state"] = "off"
    found = quick.plan(house, "turn off the heater")
    assert isinstance(found, Question) and [o.label for o in found.options] == ["Panel Heater", "Space Heater"]
    house.house.rows["switch.panel_heater"]["state"] = "off"
    assert quick.plan(house, "turn off the heater").arguments["entity_id"] == "switch.space_heater"


def test_leave_it_on_for_a_while(house: Any) -> None:
    found = quick.plan(house, "leave the kitchen light on for 10 minutes")
    assert isinstance(found, later.Several) and [s.tool for s in found.steps] == ["home_assistant_call_service", "do_later"]
    assert found.steps[1].arguments["arguments"]["service"] == "turn_off"


# ---- cheap power and the server ----

def test_cheap_power(house: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    for tool in (EnergyStatusTool(house), ScheduleForCheapEnergyTool(house)):
        house.tools._tools[tool.name] = tool  # noqa: SLF001
    house.house.rows["switch.dishwasher"] = _state("switch.dishwasher", "off", "Dishwasher")
    monkeypatch.setattr(house.settings, "energy_cheap_windows", "")
    assert (_ask(house, "is power cheap right now?") or "").startswith("I don't know when your power is cheap.")
    assert (_ask(house, "run the dishwasher when power is cheap") or "").startswith("I don't know when your power is cheap.")
    monkeypatch.setattr(house.settings, "energy_cheap_windows", "00:00-23:59")
    plan = quick.plan(house, "run the dishwasher when power is cheap")
    assert plan.tool == "schedule_for_cheap_energy" and plan.arguments["arguments"]["entity_id"] == "switch.dishwasher" and plan.arguments["deadline_hours"] == 24
    assert plan.reply == "Okay, I'll turn the Dishwasher on when power is cheap, and within a day at the latest."
    found = instant.match(house, "when is power cheapest?")
    assert found.say({"configured": True, "cheap_now": False, "reasons": [], "next_cheap_window": "2026-12-09T23:00:00+11:00"}).startswith("Not now. It's next cheap from 11 pm")
    assert found.say({"configured": True, "cheap_now": True, "reasons": ["inside the cheap window 23:00-06:00"]}) == "Yes, it's cheap now: inside the cheap window 23:00-06:00."


def test_which_container_uses_the_most(house: Any) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/containers/json":
            return httpx.Response(200, json=[{"Id": "a" * 64, "Names": ["/plex"], "State": "running"}, {"Id": "b" * 64, "Names": ["/ollama"], "State": "running"}, {"Id": "c" * 64, "Names": ["/gone"], "State": "running"}])
        if "gone" in request.url.path:
            return httpx.Response(404, json={})
        big = "ollama" in request.url.path
        return httpx.Response(200, json={"cpu_stats": {"cpu_usage": {"total_usage": 150 if big else 101}, "system_cpu_usage": 2000, "online_cpus": 4}, "precpu_stats": {"cpu_usage": {"total_usage": 100}, "system_cpu_usage": 1000},
                                         "memory_stats": {"usage": (9 if big else 1) * 1024**3, "stats": {"inactive_file": 1024**3 // 2}}})

    house.tools._tools["docker_usage"] = DockerUsageTool(DockerClient("http://d", transport=httpx.MockTransport(answer)))  # noqa: SLF001
    assert _ask(house, "which container uses the most memory?") == "ollama (8.5 GB) is using the most, then plex (512 MB)."
    assert _ask(house, "is anything using a lot of cpu?") == "ollama (20% of a core) is using the most, then plex (0.4% of a core)."


def test_a_container_that_says_nothing_about_itself() -> None:
    blank = {"cpu_stats": {"cpu_usage": {"total_usage": None}, "system_cpu_usage": None}, "precpu_stats": None, "memory_stats": {"usage": None, "stats": None}}
    client = DockerClient("http://d", transport=httpx.MockTransport(lambda r: httpx.Response(200, json=[{"Id": "a" * 64, "Names": ["/x"], "State": "running"}] if r.url.path == "/containers/json" else blank)))
    assert client.usage() == [{"name": "x", "cpu_percent": 0.0, "memory_mb": 0}]


# ---- straight answers ----

@pytest.mark.parametrize(("said", "part"), [
    ("call Jo", "I can send a message (\"tell Jo I'm on my way\")"), ("call the plumber", "I can't make phone calls."), ("call an ambulance", "000 in Australia"), ("ring triple zero", "000 in Australia"),
    ("turn the subtitles on", "remote"), ("be quiet", "Okay."), ("where is my drill?", "Tell me once, like \"the drill is in the top drawer\""), ("do you know where my keys are?", "I don't know where your keys are."),
    ("should I water the garden?", "80% chance of rain tomorrow")])
def test_straight_answers(house: Any, said: str, part: str) -> None:
    _full(house)
    assert part in (_ask(house, said) or ""), _ask(house, said)


@pytest.mark.parametrize("said", ["call me later", "call it a day", "where is my phone", "where's the nearest bakery", "where is my wife", "give me a minute", "ring the doorbell", "ring me when it's done"])
def test_not_for_these(house: Any, said: str) -> None:
    text = _ask(house, said) or ""
    assert "I can't make phone calls" not in text and "I don't know where your" not in text


def test_something_half_remembered_is_for_the_model(house: Any) -> None:
    row = house.memory.remember("I keep the drill with the camping gear")
    try:
        assert "I don't know" not in (_ask(house, "where is my drill?") or "")
    finally:
        house.memory.delete(row["id"] if isinstance(row, dict) else row.id)


def test_speech_has_no_commas() -> None:
    assert jot.items("milk eggs and bread") == ["milk", "eggs", "bread"]
    assert jot.items("bananas milk ice cream") == ["bananas milk ice cream"]   # not every word is known: left as said
    assert jot.items("butter chicken") == ["butter chicken"] and jot.items("garlic bread and milk chocolate") == ["garlic bread", "milk chocolate"]
    assert jot.items("salt and pepper") == ["salt and pepper"] and jot.items("bread milk garlic bread") == ["bread", "milk", "garlic bread"]


@pytest.mark.parametrize(("said", "plain"), [
    ("do you know where my keys are", "where are my keys"), ("did I miss anything", "what did i miss"),
    ("any problems at home", "any problems"), ("has anything been delivered", "have any parcels arrived today"), ("what's in the inbox", "what's in my inbox")])
def test_the_same_question(said: str, plain: str) -> None:
    from app.cortex import everyday

    assert everyday.same(said) == plain


def test_an_event_without_the_word_calendar(house: Any) -> None:
    from app.cortex import diary

    house.tools._tools["calendar_create_event"] = _Gives("calendar_create_event", {})  # noqa: SLF001
    plan = diary._add(house, "add lunch with Jo on friday at 12", NOW)  # noqa: SLF001
    assert isinstance(plan, QuickPlan) and plan.arguments["summary"] == "Lunch with Jo" and plan.arguments["start"].startswith("2026-12-11T12:00")
    assert diary._add(house, "add milk on friday at 12", NOW) is None and diary._add(house, "add dinner rolls to the shopping list", NOW) is None  # noqa: SLF001


def test_tell_everyone_to(house: Any) -> None:
    house.tools._tools["announce"] = _Gives("announce", {})  # noqa: SLF001
    house.house.rows["assist_satellite.kitchen"] = _state("assist_satellite.kitchen", "idle", "Kitchen")
    assert quick.plan(house, "tell everyone to come downstairs").arguments == {"message": "Come downstairs."}
