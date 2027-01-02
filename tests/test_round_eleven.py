"""4.96.0: the room you're in, whole rooms of lights, "all but", and more everyday sentences without the model."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.routes.siris import ChatRequest, _resolve_conversation
from app.core import guest
from app.cortex import everyday, here, instant, jot, later, quick, recap, spoken
from app.cortex.clarify import Question
from app.cortex.orchestrator import Cortex
from app.cortex.quick import QuickPlan
from app.hub import compose
from app.hub import contract as c
from tests.test_round_nine import _house as _nine
from tests.test_six_467 import _Fixed

AREAS = {"Lounge": ["light.lounge_lamp", "light.lounge_strip", "media_player.tv"], "Kitchen": ["light.kitchen", "light.down1", "light.down2"],
         "Bedroom": ["light.bedroom", "fan.bedroom"], "Hallway": ["climate.hall"]}
FLOORS = {"Upstairs": ["Bedroom"], "Ground Floor": ["Lounge", "Kitchen", "Hallway"]}
KITCHEN, LOUNGE = ["light.kitchen", "light.down1", "light.down2"], ["light.lounge_lamp", "light.lounge_strip"]


class _Docker:
    rows = [{"names": ["plex"], "state": "running", "status": "Up 3 days (healthy)"}, {"names": ["home-assistant"], "state": "running", "status": "Up 2 hours (unhealthy)"},
            {"names": ["sonarr"], "state": "exited", "status": "Exited (1) 2 hours ago"}, {"names": ["home-page"], "state": "running", "status": "Up 1 hour"}]

    def list_containers(self, all_containers: bool = True) -> list[dict[str, Any]]:
        return self.rows


@pytest.fixture(autouse=True)
def _nowhere() -> Any:
    here.set_room(None)
    yield
    here.set_room(None)


def _house() -> tuple[Any, Any]:
    from app.plugins.builtin.docker import DockerListContainersTool

    siris, ha = _nine()
    for n in (1, 2):
        ha.rows.append({"entity_id": f"light.down{n}", "state": "off", "attributes": {"friendly_name": f"Downlight {n}"}})
    ha.rows.append({"entity_id": "sensor.dryer_power", "state": "640", "attributes": {"friendly_name": "Dryer Power", "device_class": "power", "unit_of_measurement": "W"}})
    ha.render_template = lambda t: json.dumps(FLOORS if "floors()" in t else AREAS)
    siris.state.set("home:floors", {})
    siris.state.set(quick.LEARNED_KEY, {})
    siris.tools._tools["docker_list_containers"] = DockerListContainersTool(_Docker())  # noqa: SLF001
    siris.tools._tools["docker_restart_container"] = _Fixed("docker_restart_container", {})  # noqa: SLF001
    for r in siris.reminders.list_pending():
        siris.reminders.cancel(r["id"])
    return siris, ha


def _plan(siris: Any, said: str, talk: str | None = None) -> QuickPlan:
    found = quick.plan(siris, said, talk)
    assert isinstance(found, QuickPlan), (said, found)
    return found


def _ids(found: QuickPlan) -> list[str]:
    ids = found.arguments["entity_id"]
    return ids if isinstance(ids, list) else [ids]


def _ask(siris: Any, text: str) -> str:
    found = instant.match(siris, text)
    assert found is not None, text
    return str(instant.answer(siris, found, siris.run_tool)[0])


def _give(siris: Any, name: str, found: Any) -> None:
    siris.tools._tools[name] = _Fixed(name, found)  # noqa: SLF001


# ---- rooms ----

@pytest.mark.parametrize(("said", "ids", "service", "reply"), [
    ("turn off the kitchen lights", KITCHEN, "turn_off", "Done, the kitchen lights are off."),
    ("kitchen lights on", KITCHEN, "turn_on", "Done, the kitchen lights are on."),
    ("turn on the lights in the kitchen", KITCHEN, "turn_on", "Done, the kitchen lights are on."),
    ("turn off the lights upstairs", ["light.bedroom"], "turn_off", "Done, the Bedroom Light is off."),
    ("turn on the lights downstairs", LOUNGE + KITCHEN, "turn_on", "Done, the lights downstairs are on."),
    ("turn off the lights in the kitchen and the lounge", KITCHEN + LOUNGE, "turn_off", "Done, the lights in the kitchen and the lounge are off."),
    ("turn on the kitchen light", ["light.kitchen"], "turn_on", "Done, the Kitchen Light is on."),
])
def test_a_rooms_lights_are_the_ones_in_it(client: TestClient, said: str, ids: list[str], service: str, reply: str) -> None:
    siris, _ = _house()
    found = _plan(siris, said)
    assert (sorted(_ids(found)), found.arguments["service"], found.reply) == (sorted(ids), service, reply)


def test_a_light_with_that_very_name_is_the_one_meant(client: TestClient) -> None:
    siris, ha = _house()
    ha.rows.append({"entity_id": "light.group", "state": "off", "attributes": {"friendly_name": "Kitchen Lights"}})
    found = _ids(_plan(siris, "turn on the kitchen lights"))
    assert "light.group" in found and "light.down1" not in found


def test_later_and_two_rooms_at_once(client: TestClient) -> None:
    siris, _ = _house()
    found = _plan(siris, "turn off the kitchen lights in 10 minutes")
    assert found.tool == "do_later" and found.arguments["arguments"]["entity_id"] == KITCHEN and found.arguments["what"] == "turn the kitchen lights off"
    both = quick.plan(siris, "turn off the kitchen lights and the lounge lights")
    assert isinstance(both, later.Several) and [sorted(_ids(s)) for s in both.steps] == [sorted(KITCHEN), sorted(LOUNGE)]


@pytest.mark.parametrize("said", ["turn off the lights", "lights off", "turn the lights off in here", "turn the lights off", "switch off the lights in this room"])
def test_the_lights_are_those_of_the_room_youre_in(client: TestClient, said: str) -> None:
    siris, _ = _house()
    here.set_room("Living_Room")
    assert here.room() == "living room"
    for room, ids in (("kitchen", KITCHEN), ("Lounge", LOUNGE)):
        here.set_room(room)
        found = _plan(siris, said)
        assert sorted(_ids(found)) == sorted(ids) and found.arguments["service"] == "turn_off", (room, said)


def test_with_no_room_it_asks_and_doesnt_learn_the_answer(client: TestClient) -> None:
    siris, ha = _house()
    found = quick.plan(siris, "turn off the lights")
    assert isinstance(found, Question) and found.text == "Which lights: the Lounge, the Kitchen, or all of them?" and [o.label for o in found.options] == ["Lounge lights", "Kitchen lights"] and not found.phrase
    assert found.options[1].arguments["entity_id"] == "light.kitchen"   # only what's lit
    for r in ha.rows:
        if r["entity_id"] in LOUNGE:
            r["state"] = "off"
    assert _ids(_plan(siris, "lights off")) == ["light.kitchen"]   # the only room lit
    for r in ha.rows:
        if r["entity_id"].startswith("light."):
            r["state"] = "off"
    assert _plan(siris, "lights off").reply == "The lights are already off."
    here.set_room("lounge")
    for _ in range(5):
        quick.learn(siris, "lamps please", "home_assistant_call_service", {"domain": "light", "service": "turn_on", "entity_id": "light.lounge_lamp"})
    here.set_room(None)
    for _ in range(5):
        quick.learn(siris, "lights on", "home_assistant_call_service", {"domain": "light", "service": "turn_on", "entity_id": "light.lounge_lamp"})
    assert not siris.state.get(quick.LEARNED_KEY)
    assert isinstance(quick.plan(siris, "lights on"), Question)


def test_dark_bright_and_in_here(client: TestClient) -> None:
    siris, ha = _house()
    here.set_room("bedroom")
    assert _plan(siris, "it's too dark in here").reply == "Done, the Bedroom Light is on."
    here.set_room("kitchen")
    assert _plan(siris, "brighter").arguments["service_data"]["brightness_pct"] > 50 and _plan(siris, "it's a bit too bright").arguments["service_data"]["brightness_pct"] < 50
    assert _ask(siris, "what's on in here?") == "In the kitchen: the Kitchen Light."
    assert here.fill("turn off the lights at 11pm") == "turn off the kitchen lights at 11pm"
    assert here.fill("turn off the lights when I leave") == "turn off the lights when I leave"   # the house's, not this room's
    here.set_room(None)
    assert _plan(siris, "it's too dark in the bedroom").reply == "Done, the Bedroom Light is on."
    which = quick.plan(siris, "brighter")   # 4.106.0: which one, instead of the model
    assert isinstance(which, Question) and len(which.options) == 3 and which.text.endswith("or all of them?") and quick.plan(siris, "it's dark outside") is None
    lounge = _plan(siris, "make the lounge brighter")
    assert sorted(_ids(lounge)) == LOUNGE


def test_the_room_comes_with_the_request(client: TestClient) -> None:
    siris, _ = _house()
    _resolve_conversation(siris, ChatRequest(prompt="lights off", room="kitchen"))
    assert here.room() == "kitchen"
    _resolve_conversation(siris, ChatRequest(prompt="lights off"))
    assert here.room() is None


# ---- all but ----

def test_all_the_lights_but_one(client: TestClient) -> None:
    siris, _ = _house()
    assert sorted(_ids(_plan(siris, "turn off all the lights except the lounge lamp"))) == ["light.kitchen", "light.lounge_strip"]
    assert _ids(_plan(siris, "all the lights off but the lounge")) == ["light.kitchen"]
    assert quick.plan(siris, "turn off all the lights except the flux capacitor") is None   # not known: not a guess
    assert _plan(siris, "turn off all the lights except the lounge and the kitchen").reply == "No other lights are on."


def test_everything_but_asks_first_and_leaves_it_out(client: TestClient) -> None:
    siris, _ = _house()
    found = instant.match(siris, "turn everything off except the heater and the kitchen light")
    assert found is not None and found.offer is not None
    steps, asks = found.offer()
    assert str(found.say()) == "Also on: Lounge Lamp, Lounge Strip and Lounge TV." and asks == "Shall I turn all 3 off?"
    assert "climate.hall" not in json.dumps([s.arguments for s in steps]) and "light.kitchen" not in json.dumps([s.arguments for s in steps])
    assert quick.plan(siris, "turn everything off except the heater") is None


def test_a_group_with_a_kept_light_in_it_is_left_alone(client: TestClient) -> None:
    siris, ha = _house()
    ha.rows.append({"entity_id": "light.everywhere", "state": "on", "attributes": {"friendly_name": "Everywhere", "entity_id": ["light.kitchen", *LOUNGE]}})
    assert "light.everywhere" not in _ids(_plan(siris, "turn off all the lights except the lounge lamp"))


# ---- commands ----

def test_a_timer_gets_more_time(client: TestClient) -> None:
    siris, _ = _house()
    siris.run_tool("set_reminder", {"message": "Pasta timer finished", "in_minutes": 10})
    found = _plan(siris, "add 5 minutes to the timer")
    assert found.tool == "change_reminder" and found.reply.startswith("Okay, 15 minutes left on the pasta timer")
    siris.run_tool(found.tool, found.arguments)
    row = siris.reminders.list_pending()[0]
    assert timedelta(minutes=14) < jot._due(row) - datetime.now(UTC) <= timedelta(minutes=15, seconds=1)  # noqa: SLF001
    assert _plan(siris, "take 2 minutes off the pasta timer").tool == "change_reminder"
    assert quick.plan(siris, "take 20 minutes off the timer") is None
    siris.run_tool("set_reminder", {"message": "Timer finished", "in_minutes": 3})
    assert isinstance(quick.plan(siris, "add a minute to the timer"), Question) and quick.plan(siris, "take a minute off the timer") is None   # which one?


def test_run_out_and_need_go_on_the_list(client: TestClient) -> None:
    siris, _ = _house()
    for said in ("we're out of olive oil", "we've run out of olive oil", "we need some more olive oil", "were out of olive oil", "I'm running low on olive oil"):
        assert _plan(siris, said).arguments == {"item": "Olive oil", "list_name": "todo.shopping"}, said
    for said in ("we need some help", "we're out of time", "we need more time", "I'm out of ideas", "we need some light in the kitchen"):
        assert quick.plan(siris, said) is None, said
    assert _ask(siris, "is milk on the shopping list?") == "Yes: Milk." and _ask(siris, "are eggs on the shopping list?").startswith("No, eggs aren't on")


def test_again_is_what_was_said_before(client: TestClient) -> None:
    siris, _ = _house()
    talk = siris.conversation.create_conversation()
    siris.conversation.add_message(talk, role="user", content="next song")
    siris.conversation.add_message(talk, role="tool", content="{}", tool_name="home_assistant_media_control", tool_arguments={"player": "media_player.tv", "action": "next"})
    siris.conversation.add_message(talk, role="assistant", content="Done.")
    siris.conversation.add_message(talk, role="user", content="again")
    assert _plan(siris, "again", talk).arguments == _plan(siris, "next song").arguments
    other = siris.conversation.create_conversation()
    siris.conversation.add_message(other, role="user", content="what's on tomorrow")
    siris.conversation.add_message(other, role="assistant", content="Nothing.")
    assert everyday.again(siris, "again", other) is None


def test_restart_names_the_container_and_still_asks(client: TestClient) -> None:
    siris, _ = _house()
    assert _plan(siris, "restart plex").arguments == {"container": "plex"} and _plan(siris, "restart home assistant").arguments == {"container": "home-assistant"}
    assert quick.plan(siris, "restart home") is None and quick.plan(siris, "restart the server") is None and quick.plan(siris, "restart the router") is None


def test_am_or_pm_is_asked(client: TestClient) -> None:
    siris, _ = _house()
    found = quick.plan(siris, "at 7 tomorrow turn on the kitchen light")
    assert isinstance(found, Question) and found.text == "7 in the morning or 7 in the evening?"
    assert [datetime.fromisoformat(o.arguments["at"]).astimezone(instant._now(siris).tzinfo).hour for o in found.options] == [7, 19]  # noqa: SLF001
    every = quick.plan(siris, "every weekday at 6:30 turn on the kitchen light")
    assert isinstance(every, Question) and [o.arguments["trigger"][0]["at"] for o in every.options] == ["06:30:00", "18:30:00"]
    assert isinstance(quick.plan(siris, "at 7pm tomorrow turn on the kitchen light"), QuickPlan)


def test_guest_mode_and_good_morning(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    siris, _ = _house()
    assert _plan(siris, "turn on guest mode").arguments == {"on": True} and _plan(siris, "guest mode off").arguments == {"on": False}
    _give(siris, "brief_me", {})
    now = instant._now(siris)  # noqa: SLF001
    monkeypatch.setattr(instant, "_now", lambda s: now.replace(hour=7))
    assert _plan(siris, "good morning").tool == "brief_me"
    monkeypatch.setattr(instant, "_now", lambda s: now.replace(hour=17))
    assert quick.plan(siris, "good morning") is None


# ---- where things are ----

def test_where_its_kept(client: TestClient) -> None:
    siris, _ = _house()
    found = _plan(siris, "remember my zither tuner is in the top drawer")
    assert found.arguments == {"content": "My zither tuner is in the top drawer"} and found.reply == "Okay, I'll remember your zither tuner is in the top drawer."
    siris.run_tool(found.tool, found.arguments)
    assert _ask(siris, "where's my zither tuner?") == "Your zither tuner is in the top drawer."
    assert _ask(siris, "where did I put the zither tuner?") == "Your zither tuner is in the top drawer."
    moved = _plan(siris, "I put my zither tuner under the stairs")
    assert moved.arguments == {"content": "My zither tuner is under the stairs"}
    assert _plan(siris, "remember that Jo's birthday is on 4 March").tool == "people_remember" and quick.plan(siris, "remember my appointment is at 3") is None
    assert (_ask(siris, "where's my quokka?") or "").startswith("I don't know where your quokka is. Tell me once")
    guest.set_mode(siris, True)
    try:
        assert instant.match(siris, "where's my zither tuner?") is None
    finally:
        guest.set_mode(siris, False)


# ---- questions ----

def test_the_servers(client: TestClient) -> None:
    siris, _ = _house()
    assert _ask(siris, "is plex running?") == "Yes, plex is running and has been up 3 days."
    assert _ask(siris, "is sonarr down?") == "Yes, sonarr is exited." and _ask(siris, "is sonarr running?") == "No, sonarr is exited."
    assert "health check is failing" in _ask(siris, "is home assistant working?")
    _give(siris, "system_info", {"disk": {"/": {"total_gb": 500.0, "used_gb": 400.0, "percent_used": 80.0}, "/tank": {"total_gb": 8000.0, "used_gb": 2000.0, "percent_used": 25.0}, "/gone": {"error": "x"}}})
    assert _ask(siris, "how much disk space is left?") == "100 GB free of 500 GB on / (80% used) and 6.0 TB free of 8.0 TB on /tank (25% used)."
    out = {"drops": 0, "minutes_down": 0, "down_now_since": None, "average_down_mbps": 91.5, "average_up_mbps": 18.0, "speed_tests": 7}
    _give(siris, "internet_outages", out)
    assert _ask(siris, "is the internet working?") == "Yes, and it hasn't dropped out in the last day." and _ask(siris, "is the internet down?").startswith("No, it hasn't")
    assert _ask(siris, "how fast is the internet?") == "It's averaged 91.5 Mbps down and 18 up over the last week (7 tests)."
    _give(siris, "internet_outages", {**out, "drops": 2, "minutes_down": 14})
    assert _ask(siris, "is the internet working?") == "It's working now. It dropped out twice in the last day, for 14 minutes in all."
    _give(siris, "server_backups_check", {"Photos": {"newest": "a", "hours_old": 9.0}, "Docs": {"newest": "b", "hours_old": 11.0}})
    assert _ask(siris, "did the backup run last night?") == "Yes, all 2 are up to date. The oldest is from 11 hours ago."
    _give(siris, "server_backups_check", {"Photos": {"newest": "a", "hours_old": 200.0}, "Docs": {"error": "unreachable"}})
    assert _ask(siris, "are the backups ok?") == "Not all of them: Photos is 8 days old and Docs couldn't be checked (unreachable)."


def test_machines(client: TestClient) -> None:
    siris, ha = _house()
    assert _ask(siris, "is the dryer done?") == "The dryer is still going."
    assert "can't see how long" in _ask(siris, "how long until the dryer finishes?")
    ha.rows.append({"entity_id": "sensor.dryer_remaining_time", "state": "25", "attributes": {"friendly_name": "Dryer Remaining Time", "unit_of_measurement": "min"}})
    assert _ask(siris, "how long is left on the dryer?") == "The dryer is still going, with 25 minutes left."
    next(r for r in ha.rows if r["entity_id"] == "sensor.dryer_power")["state"] = "0.4"
    assert _ask(siris, "is the dryer finished yet?").startswith("The dryer isn't running")
    assert _plan(siris, "when the dryer finishes tell me").tool == "when_happens"


def test_power(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    siris, _ = _house()
    monkeypatch.setattr(siris.settings, "energy_grid_entity_id", "sensor.grid")
    rows = [c.PowerSensor(entity_id="sensor.grid", name="Grid Power", watts=1450), c.PowerSensor(entity_id="sensor.d", name="Dryer Power", watts=640), c.PowerSensor(entity_id="sensor.tv", name="TV", watts=1)]
    use = c.EnergyUsage(configured=True, house_watts=1450, solar_watts=None, house_meter=None, power=rows, meters=[])
    monkeypatch.setattr(compose, "energy_usage", lambda s: use)
    assert _ask(siris, "how much power are we using?") == "The house is using 1.4 kW. The most is the Dryer (640 W)."
    monkeypatch.setattr(compose, "energy_usage", lambda s: use.model_copy(update={"house_watts": None}))
    assert _ask(siris, "what's using the most power?") == "I can't see the whole house, but the most is the Dryer (640 W)."


def test_days_birthdays_alarms_and_the_weather(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    siris, _ = _house()
    now = instant._now(siris).replace(year=2026, month=11, day=20)  # noqa: SLF001
    with monkeypatch.context() as m:
        for module in (everyday, instant):
            m.setattr(module, "_now", lambda s: now)
        assert _ask(siris, "what day is the 31st?") == "31 December is a Thursday." and _ask(siris, "what day is 3 March?") == "3 March is Wednesday 3 March 2027."
        assert _ask(siris, "what day is the 29th of February?") == "29 February 2028 is a Tuesday."
        _give(siris, "people_upcoming", [{"name": "Jo Smith", "days_to_birthday": 40}, {"name": "Sam", "days_to_birthday": 3}, {"name": "Al"}])
        assert _ask(siris, "whose birthday is next?") == "Sam's birthday is on Monday." and _ask(siris, "when's Jo's birthday?").endswith("30 December, in 40 days.")
    assert "phone's own alarms" in _ask(siris, "what time is my alarm?")
    siris.run_tool("set_reminder", {"message": "Alarm", "at": (instant._now(siris) + timedelta(days=1)).replace(hour=7, minute=0).strftime("%Y-%m-%dT%H:%M")})  # noqa: SLF001
    assert "7:00 am" in _ask(siris, "what time is my alarm?")
    _give(siris, "weather_current", {"temperature_c": 9.0, "conditions": "slight rain", "precipitation_mm": 0.2, "wind_speed_kmh": 12, "humidity_percent": 80})
    assert _ask(siris, "is it cold outside?") == "Yes: it's 9 °C and slight rain." and _ask(siris, "is it raining?") == "Yes, slight rain, and 9 °C."
    assert _ask(siris, "is it hot out?") == "Not really: it's 9 °C and slight rain." and _ask(siris, "is it windy?") == "Not really: the wind is 12 km/h."
    assert everyday.same("will it rain this afternoon") == "will it rain today" and everyday.same("remind me this afternoon") == "remind me this afternoon"


def test_cold_is_an_offer(client: TestClient) -> None:
    siris, ha = _house()
    found = instant.match(siris, "I'm cold")
    assert found is not None and found.offer is not None and found.say().startswith("The Hallway Heater is set to 20°")
    steps, asks = found.offer()
    assert asks == "Shall I turn it up to 21°?" and steps[0].arguments["service_data"] == {"temperature": 21}
    ha.rows.append({"entity_id": "climate.study", "state": "heat", "attributes": {"friendly_name": "Study", "temperature": 19}})
    assert instant.match(siris, "I'm cold") is None   # which one?


def test_home_again(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    siris, _ = _house()
    _give(siris, "attention_summary", {"count": 2, "text": "x"})
    monkeypatch.setattr(recap, "last_out", lambda s, now: None)
    assert _ask(siris, "I'm home") == 'Welcome home. 2 things need you: say "what needs my attention".'


@pytest.mark.parametrize(("typed", "meant"), [("whats on", "what's on"), ("its too dark", "it's too dark"), ("the dog lost its bone", "the dog lost its bone"), ("were out of milk", "we're out of milk"),
                                             ("were the lights on", "were the lights on"), ("im cold", "i'm cold"), ("i feel ill", "i feel ill")])
def test_apostrophes(typed: str, meant: str) -> None:
    assert spoken.apostrophes(typed) == meant


def _say(siris: Any, talk: str, text: str) -> Any:
    return asyncio.run(Cortex().process(siris, talk, text))


def test_a_whole_conversation(client: TestClient) -> None:
    siris, ha = _house()
    talk = siris.conversation.create_conversation()
    assert _say(siris, talk, "turn off the lights").response == "Which lights: the Lounge, the Kitchen, or all of them?"
    before = len(ha.called)
    _say(siris, talk, "all of them")
    assert len(ha.called) == before + 2
    assert _say(siris, talk, "turn everything off except the heater").response == "Also on: Lounge TV. Shall I turn it off?"   # the lights really went off
    _say(siris, talk, "yes")
    assert "climate.hall" not in json.dumps(ha.called[before:], default=str) and "media_player.tv" in json.dumps(ha.called[before:], default=str)
