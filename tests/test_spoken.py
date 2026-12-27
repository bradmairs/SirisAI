"""NEXT_VERSION: the way people say things, understood without the model."""

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core import clock
from app.cortex import instant, jot, later, quick, spoken, sums
from app.cortex.clarify import Question
from app.cortex.orchestrator import Cortex
from app.plugins.builtin.home_assistant import (
    HomeAssistantAddTodoItemTool, HomeAssistantCallServiceTool, HomeAssistantCompleteTodoItemTool, HomeAssistantGetStateTool,
    HomeAssistantGetTodoItemsTool, HomeAssistantMediaControlTool, _entity_name_matches,
)
from tests.test_six_467 import _Fixed, _Ha, _say, _siris

ZONE = clock.get_zone("Australia/Melbourne")
NOW = datetime(2026, 9, 27, 14, 0, tzinfo=ZONE).astimezone(UTC)   # Sunday 2 pm


class _House(_Ha):
    def __init__(self) -> None:
        super().__init__({
            "light.lounge_lamp": ("Lounge Lamp", "on"), "light.lounge_strip": ("Lounge Strip", "on"), "light.kitchen": ("Kitchen Light", "on"),
            "light.bedroom": ("Bedroom Light", "off"), "fan.bedroom": ("Bedroom Fan", "off"), "media_player.tv": ("Lounge TV", "playing"),
            "media_player.kitchen": ("Kitchen Speaker", "idle"), "climate.hall": ("Hallway Heater", "heat"), "lock.front": ("Front Door", "locked"),
            "cover.lounge": ("Lounge Blinds", "open"), "cover.study": ("Study Blinds", "open"), "cover.garage": ("Garage Door", "closed"),
            "sensor.bedroom_temp": ("Bedroom Temperature", "19.5"), "todo.shopping": ("Shopping List", "2"), "todo.jobs": ("Jobs", "0")})
        for e, more in {"light.lounge_lamp": {"brightness": 204, "supported_color_modes": ["hs", "color_temp"]}, "light.lounge_strip": {"brightness": 204, "supported_color_modes": ["rgb"]},
                        "light.kitchen": {"brightness": 128, "supported_color_modes": ["brightness"]}, "media_player.tv": {"volume_level": 0.3},
                        "climate.hall": {"temperature": 20, "current_temperature": 18.5}, "cover.garage": {"device_class": "garage"},
                        "sensor.bedroom_temp": {"device_class": "temperature", "unit_of_measurement": "°C"}}.items():
            self.get_state(e)["attributes"].update(more)
        self.items = {"todo.shopping": ["Milk", "Brown bread"], "todo.jobs": []}
        self.sent: list[tuple[str, str, Any, Any]] = []

    def call_service(self, domain: str, service: str, entity_id: Any = None, **data: Any) -> list[Any]:
        self.sent.append((domain, service, entity_id, data))
        return super().call_service(domain, service, entity_id, **data)

    def get_todo_items(self, entity_id: str, status: str | None = None) -> list[dict[str, Any]]:
        return [{"summary": i, "status": "needs_action"} for i in self.items[entity_id]]

    def add_todo_item(self, entity_id: str, item: str) -> None:
        self.items[entity_id].append(item)

    def complete_todo_item(self, entity_id: str, item: str) -> None:
        self.items[entity_id].remove(item)


def _home(*free: str) -> tuple[Any, _House]:
    ha = _House()
    siris = _siris(ha)
    for key in (later.KEY, "undo:journal"):
        siris.state.set(key, [])
    siris.state.set("clarify:pending", {})
    for tool in (HomeAssistantCallServiceTool(ha, siris.events, list(free or ("light", "switch", "climate", "media_player", "fan", "cover"))), HomeAssistantMediaControlTool(ha),
                 HomeAssistantAddTodoItemTool(ha), HomeAssistantGetTodoItemsTool(ha), HomeAssistantCompleteTodoItemTool(ha), HomeAssistantGetStateTool(ha)):
        siris.tools._tools.pop(tool.name, None)  # noqa: SLF001
        siris.tools.register(tool)
    for r in siris.reminders.list_pending():
        siris.reminders.cancel(r["id"])
    return siris, ha


LOUNGE = ["light.lounge_lamp", "light.lounge_strip"]


@pytest.mark.parametrize(("said", "service", "target", "data"), [
    ("can you turn off the kitchen light", "turn_off", "light.kitchen", None), ("Kitchen light off.", "turn_off", "light.kitchen", None),
    ("could you please just turn the kitchen light off for me, thanks", "turn_off", "light.kitchen", None), ("kill the kitchen light", "turn_off", "light.kitchen", None),
    ("turn the bedroom light back on", "turn_on", "light.bedroom", None), ("turn the lights off in the kitchen", "turn_off", "light.kitchen", None),
    ("turn off the lights in the lounge", "turn_off", LOUNGE, None), ("turn off all the lights in the lounge", "turn_off", LOUNGE, None), ("lounge lights off", "turn_off", LOUNGE, None),
    ("all the lounge lights off", None, None, None),
    ("lounge lights to fifty percent", "turn_on", LOUNGE, {"brightness_pct": 50}), ("set the lounge lights to 40", "turn_on", LOUNGE, {"brightness_pct": 40}),
    ("set the kitchen light to full brightness", "turn_on", "light.kitchen", {"brightness_pct": 100}),
    ("dim the lounge lights", "turn_on", LOUNGE, {"brightness_pct": 30}), ("make the kitchen light brighter", "turn_on", "light.kitchen", {"brightness_pct": 75}),
    ("turn the lounge lights down a bit", "turn_on", LOUNGE, {"brightness_pct": 70}), ("turn the kitchen light up by 20%", "turn_on", "light.kitchen", {"brightness_pct": 70}),
    ("turn the lounge lights blue", "turn_on", LOUNGE, {"color_name": "blue"}), ("make the lounge lamp warm white", "turn_on", "light.lounge_lamp", {"color_temp_kelvin": 2700}),
    ("turn the kitchen light blue", None, None, None),   # it can't
    ("set the heater to twenty one degrees", "set_temperature", "climate.hall", {"temperature": 21.0}), ("set the hallway heater to 21", "set_temperature", "climate.hall", {"temperature": 21.0}),
    ("turn the heater up", "set_temperature", "climate.hall", {"temperature": 21.0}), ("turn the heater down two degrees", "set_temperature", "climate.hall", {"temperature": 18.0}),
    ("make it a bit warmer", "set_temperature", "climate.hall", {"temperature": 21.0}), ("make it cooler in here", "set_temperature", "climate.hall", {"temperature": 19.0}),
    ("open the lounge blinds", "open_cover", "cover.lounge", None), ("close the blinds", "close_cover", ["cover.lounge", "cover.study"], None),
    ("turn all the lights on", None, None, None), ("lights out", "turn_off", "all", None),
])
def test_said_the_way_people_say_it(client: TestClient, said: str, service: str | None, target: Any, data: Any) -> None:
    siris, _ = _home()
    found = quick.plan(siris, said)
    if service is None:
        assert found is None
        return
    assert isinstance(found, quick.QuickPlan) and found.tool == "home_assistant_call_service"
    assert (found.arguments["service"], found.arguments["entity_id"], found.arguments.get("service_data")) == (service, target, data)


@pytest.mark.parametrize(("said", "player", "action", "volume"), [
    ("volume up", "media_player.tv", "volume", 40), ("turn the tv down a bit", "media_player.tv", "volume", 25), ("turn it down on the tv", None, None, None),
    ("turn the volume down on the tv", "media_player.tv", "volume", 20), ("set the volume to 15", "media_player.tv", "volume", 15), ("pause", "media_player.tv", "pause", None),
    ("pause it", "media_player.tv", "pause", None), ("skip this song", "media_player.tv", "next", None), ("mute the tv", "media_player.tv", "mute", None),
    ("turn off the telly", "media_player.tv", "off", None),
])
def test_what_is_playing(client: TestClient, said: str, player: str | None, action: str | None, volume: int | None) -> None:
    siris, _ = _home()
    found = quick.plan(siris, said)
    if player is None:
        assert found is None
        return
    assert (found.arguments["player"], found.arguments["action"], found.arguments.get("volume_percent")) == (player, action, volume)


@pytest.mark.parametrize("said", [
    "turn it off", "turn them off", "turn that on", "dim it", "it's too cold in here", "turn everything off", "turn off all the lights except the kitchen", "turn off the other lights",
    "is it off", "day off", "what goes on", "I'm off", "the meeting is on", "turn up at the kitchen", "open the calendar", "open the lounge debate", "close the ticket", "lock it in",
    "put the kettle on", "turn the page", "make it a big one", "set the table", "bring the lounge lamp", "I want the kitchen light off when I leave", "don't turn off the kitchen light",
    "why is the kitchen light off", "should I turn the heater up", "turn the heater up to 60", "set the heater to 5", "play", "add it to the list", "add that to the shopping list",
    "remind me to stretch every day at 9", "remind me to call Jo on Friday at 3", "remind me to call Jo at 3 when I get home", "remind me about tomorrow", "remind me",
    "time 10 people", "how long left in the match", "put it on the list", "the lights are off", "the kitchen light is still on", "kitchen light was on", "put the bins out", "wake me up at 7",
])
def test_what_it_must_not_guess_at(client: TestClient, said: str) -> None:
    siris, ha = _home()
    assert quick.plan(siris, said) is None and ha.called == []


def test_it_is_the_last_thing(client: TestClient) -> None:
    siris, ha = _home()
    c = "spoken-it"
    said = _say(siris, c, "turn off the kitchen light", "actually turn it back on", "dim it", "is the bedroom fan on?", "turn it on please", "turn off the lounge lamp and the bedroom fan", "turn them back on")
    assert "Fine." not in said   # none was the model's (it's asked once, to sum up a long conversation)
    assert [(s, e) for _, s, e, _ in ha.sent] == [
        ("turn_off", "light.kitchen"), ("turn_on", "light.kitchen"), ("turn_on", "light.kitchen"), ("turn_on", "fan.bedroom"),
        ("turn_off", "light.lounge_lamp"), ("turn_off", "fan.bedroom"), ("turn_on", "light.lounge_lamp"), ("turn_on", "fan.bedroom")]
    assert said[1] == "Done, the Kitchen Light is on." and said[3] == "The Bedroom Fan is off." and said[6] == "Done, the Lounge Lamp is on and the Bedroom Fan is on."


@pytest.mark.parametrize("said", ["put that on the shopping list", "make it a rule", "make them happy", "put it in my calendar", "turn it into a poem", "set it as my default", "it was a good day",
                                  "open it up to discussion", "lock that in"])
def test_it_is_left_alone_when_its_about_something_else(client: TestClient, said: str) -> None:
    siris, ha = _home()
    _say(siris, f"spoken-other-{said}", "turn off the lounge lamp")
    assert quick.plan(siris, said, f"spoken-other-{said}") is None


@pytest.mark.parametrize(("said", "service", "data"), [("make it brighter", "turn_on", {"brightness_pct": 55}), ("set it to 50%", "turn_on", {"brightness_pct": 50}), ("make it blue", "turn_on", {"color_name": "blue"}),
                                                       ("put it back on", "turn_on", None)])
def test_it_can_be_changed(client: TestClient, said: str, service: str, data: Any) -> None:
    siris, ha = _home()
    _say(siris, f"spoken-more-{said}", "turn off the lounge lamp")
    found = quick.plan(siris, said, f"spoken-more-{said}")
    assert (found.arguments["entity_id"], found.arguments["service"], found.arguments.get("service_data")) == ("light.lounge_lamp", service, data)


def test_it_is_nothing_in_another_conversation_or_later(client: TestClient) -> None:
    siris, _ = _home()
    _say(siris, "spoken-a", "turn off the kitchen light")
    assert quick.plan(siris, "turn it on", "spoken-b") is None
    assert spoken.last_things(siris, "spoken-a") == ["light.kitchen"]
    assert spoken.last_things(siris, "spoken-a", datetime.now(UTC) + timedelta(minutes=11)) == []


def test_short_words_are_words_not_letters() -> None:
    assert not _entity_name_matches(["it"], "light.kitchen kitchen light") and not _entity_name_matches(["ac"], "light.terrace terrace")
    assert _entity_name_matches(["bed"], "light.bedroom bedroom light") and _entity_name_matches(["tv"], "media_player.loungetv loungetv") and _entity_name_matches(["pc"], "switch.pc_2 pc 2")


def test_a_lock_still_needs_an_ok(client: TestClient) -> None:
    import asyncio

    siris, ha = _home("light")
    found = quick.plan(siris, "can you unlock the front door")
    assert found.arguments == {"domain": "lock", "service": "unlock", "entity_id": "lock.front"}
    result = asyncio.run(Cortex().process(siris, "spoken-lock", "can you unlock the front door"))
    assert result.pending_confirmation == ("home_assistant_call_service", found.arguments) and ha.called == [] and siris.llm.asked == 0
    assert quick.plan(siris, "unlock the front door and turn off the kitchen light") is None   # never as one of several
    assert quick.plan(siris, "unlock the front door in 10 minutes") is None


def test_a_group_can_be_undone(client: TestClient) -> None:
    siris, ha = _home()
    said = _say(siris, "spoken-undo", "turn off the bedroom light", "turn off the lounge lights", "undo that")
    assert said[-1] == "Undone: turned off Lounge Lamp, Lounge Strip."
    assert [(s, e, d) for _, s, e, d in ha.sent[-2:]] == [("turn_on", "light.lounge_lamp", {"brightness": 204}), ("turn_on", "light.lounge_strip", {"brightness": 204})]
    ha.sent.clear()
    assert _say(siris, "spoken-undo2", "all lights off", "undo that")[-1] == "Undone: turned off all the lights."
    assert {e for _, s, e, _ in ha.sent if s == "turn_on"} == {"light.lounge_lamp", "light.lounge_strip", "light.kitchen"}   # the bedroom was off already


@pytest.mark.parametrize(("said", "arguments", "reply"), [
    ("set a ten minute timer", {"message": "Timer finished", "in_minutes": 10.0}, "Okay, 10 minutes, until 2:10 pm."),
    ("set a timer for an hour and a half", {"message": "Timer finished", "in_minutes": 90.0}, "Okay, 1 hour and 30 minutes, until 3:30 pm."),
    ("timer 90 seconds", {"message": "Timer finished", "in_minutes": 1.5}, "Okay, 1 minute and 30 seconds, until 2:01 pm."),
    ("set a pasta timer for 8 minutes", {"message": "Pasta timer finished", "in_minutes": 8.0}, "Okay, 8 minutes for pasta, until 2:08 pm."),
    ("set a timer for 1 hour and 15 minutes for the roast", {"message": "Roast timer finished", "in_minutes": 75.0}, "Okay, 1 hour and 15 minutes for roast, until 3:15 pm."),
    ("remind me to call my mum at 5", {"message": "Call my mum", "at": "2026-09-27T17:00"}, "Okay, I'll remind you to call your mum at 5:00 pm."),
    ("remind me in twenty minutes to check the oven", {"message": "Check the oven", "in_minutes": 20.0}, "Okay, I'll remind you to check the oven at 2:20 pm."),
    ("remind me to take the bins out tomorrow at 7am", {"message": "Take the bins out", "at": "2026-09-28T07:00"}, "Okay, I'll remind you to take the bins out tomorrow at 7:00 am."),
    ("remind me at 6:30 pm about the parcel", {"message": "The parcel", "at": "2026-09-27T18:30"}, "Okay, I'll remind you about the parcel at 6:30 pm."),
])
def test_timers_and_reminders(client: TestClient, said: str, arguments: dict[str, Any], reply: str) -> None:
    siris, _ = _home()
    found = jot.plan(siris, spoken.tidy(said), NOW)
    assert (found.tool, found.arguments, found.reply) == ("set_reminder", arguments, reply)


def test_a_timer_from_start_to_finish(client: TestClient) -> None:
    siris, _ = _home()
    said = _say(siris, "spoken-timer", "how long left on the timer?", "set a 10 minute timer", "how long left?", "cancel the timer", "cancel the timer")
    assert said[0] == "There's no timer running." and said[1].startswith("Okay, 10 minutes, until ") and said[2] == "10 minutes left."
    assert said[3:] == ["Okay, the timer's cancelled.", "There's no timer running."] and siris.llm.asked == 0
    _say(siris, "spoken-timer", "set a pasta timer for 8 minutes", "set a timer for 20 minutes")
    assert _say(siris, "spoken-timer", "how long left on the pasta?") == ["8 minutes left on the pasta timer."]
    assert isinstance(quick.plan(siris, "cancel the timer"), Question)
    _say(siris, "spoken-timer", "cancel the pasta timer")
    assert [r["message"] for r in siris.reminders.list_pending()] == ["Timer finished"]


def test_the_shopping_list(client: TestClient) -> None:
    siris, ha = _home()
    said = _say(siris, "spoken-shop", "add eggs, salt and pepper and some butter to the shopping list", "what's on the shopping list?", "take the milk off the shopping list", "what's on my jobs list",
                "add tea to the list")
    assert said[0] == "Added eggs, salt and pepper and butter to the Shopping List."
    assert ha.items["todo.shopping"] == ["Brown bread", "Eggs", "Salt and pepper", "Butter"]
    assert said[1] == "5 on Shopping List: Milk, Brown bread, Eggs, Salt and pepper and Butter." and said[2] == "Ticked Milk off the Shopping List." and said[3] == "Nothing on Jobs."
    assert said[4] == "Fine."   # two lists: the model asks which


@pytest.mark.parametrize(("asked", "expect"), [
    ("what's 15% of 80", "15% of 80 is 12."), ("what's 12 times 9?", "12 times 9 is 108."), ("what is 1,250 plus 380", "1,250 plus 380 is 1,630."), ("what's 20% off $89.95", "20% off $89.95 is $71.96."), ("$200 plus 10%", "$200 plus 10% is $220.00."),
    ("what's 100 divided by 7", "100 divided by 7 is 14.29."), ("(3 + 4) * 2", "(3 + 4) * 2 is 14."), ("5 miles in km", "5 miles is 8.05 km."), ("convert 1 inch to cm", "1 inch is 2.54 cm."), ("how many ml in a cup", "1 cup is 250 ml."),
    ("180 celsius in fahrenheit", "180 °C is 356 °F."), ("how many days until christmas", "5 days: Friday 25 December."), ("how long until 14 March", "84 days (12 weeks): Sunday 14 March 2027."),
    ("how many days until friday", "5 days: Friday 25 December."),
    ("2026-2027", None), ("what's 1 in 5", None), ("what's 5 divided by 0", None), ("what's 24/7", None), ("what's 3/12/2026", None), ("what's 5 apples plus 3", None), ("what's 9 to the power of 99", None), ("5 kg in miles", None),
    ("how long until dinner", None), ("how many days until 31 february", None), ("what's on at 7", None), ("what's 2 ** 999", None), ("a cup in a hand", None),
])
def test_sums(asked: str, expect: str | None) -> None:
    assert sums.answer(spoken.tidy(asked), date(2026, 12, 20)) == expect


@pytest.mark.parametrize(("asked", "expect"), [
    ("what's the heater set to", "The Hallway Heater is set to 20°, and it's 18.5° there now."), ("how warm is it inside?", "It's 18.5 °C at the Hallway Heater."),
    ("what's the temperature in the bedroom", "It's 19.5 °C in the bedroom."), ("are the lounge lights on", "The Lounge Lamp is on and the Lounge Strip is on."), ("thanks mate", "You're welcome."), ("never mind", "Okay."),
])
def test_more_questions(client: TestClient, asked: str, expect: str) -> None:
    siris, _ = _home()
    assert _say(siris, f"spoken-{asked[:20]}", asked) == [expect] and siris.llm.asked == 0


@pytest.mark.parametrize("asked", ["what's the temperature in Paris", "what's the temperature of the server", "how warm is it in the garage", "thanks for the list, now add milk", "when's the next train"])
def test_questions_left_to_the_model(client: TestClient, asked: str) -> None:
    siris, _ = _home()
    assert instant.match(siris, asked) is None


def test_steps_today(client: TestClient) -> None:
    siris = _siris(None, _Fixed("health_overview", {"steps_today": 8123}))
    assert _say(siris, "spoken-steps", "how many steps have I done today?") == ["8,123 steps so far today."]
    siris = _siris(None, _Fixed("health_overview", {"steps_today": None}))
    assert _say(siris, "spoken-steps2", "how many steps have I done today?") == ["Fine."]   # not exported yet: the model says so


def test_whats_next(client: TestClient) -> None:
    today = datetime.now(ZONE)
    rows = [{"summary": "Holiday", "start": today.date().isoformat()}, {"summary": "Dentist", "start": (today + timedelta(days=1)).replace(hour=14, minute=30).isoformat()},
            {"summary": "Earlier", "start": (today - timedelta(hours=1)).isoformat()}]
    siris = _siris(None, _Fixed("calendar_upcoming_events", rows))
    assert _say(siris, "spoken-next", "when's my next appointment?") == ["Dentist, tomorrow at 2:30 pm."]


@pytest.mark.parametrize(("high", "low", "rain", "expect"), [(15, 8, 10, "Yes: a high of 15 °C and a low of 8 today."), (27, 11, 0, "Maybe for later: a high of 27 °C and a low of 11 today."),
                                                              (30, 19, 80, "Yes: a high of 30 °C and a low of 19, 80% chance of rain today."), (30, 19, 0, "Probably not: a high of 30 °C and a low of 19 today.")])
def test_a_jacket(client: TestClient, high: int, low: int, rain: int, expect: str) -> None:
    day = datetime.now(ZONE).date().isoformat()
    siris = _siris(None, _Fixed("weather_forecast", [{"date": day, "high_c": high, "low_c": low, "rain_chance_percent": rain}]))
    assert _say(siris, f"spoken-jacket-{high}-{low}-{rain}", "do I need a jacket?") == [expect]
