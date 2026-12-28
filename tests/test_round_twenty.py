"""4.105.0: phones, the trip home, the vacuum, fans, the alarm, what's open, and more to do with lights, without the model."""

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core import guest, undo, user_context
from app.core.siris import get_siris
from app.cortex import devices, house_history, instant, later, phones, quick
from app.cortex.clarify import Question
from app.cortex.orchestrator import Cortex
from app.cortex.quick import QuickPlan
from app.home_assistant.client import HomeAssistantClient
from app.household import getting_there
from app.household import phones as household_phones
from app.hub import homewatch
from app.meetings import leave
from app.plugins.base import ToolPermission
from app.plugins.builtin import home_assistant as ha_tools
from app.plugins.builtin.done_log import DidItTool
from app.plugins.builtin.later import CancelPlannedActionTool, DoLaterTool
from app.plugins.builtin.phones import PhoneBatteryTool, PhoneMessageTool, PhoneRingTool, TripTimeTool
from app.plugins.builtin.undo import UndoHistoryTool, UndoLastTool
from app.voice.confirmations import describe_call
from tests.test_round_twelve import _Model

NOW = datetime(2026, 12, 9, 8, 20, tzinfo=UTC)
WHITE = {"supported_color_modes": ["color_temp"], "min_color_temp_kelvin": 2200, "max_color_temp_kelvin": 6500}


def _state(entity_id: str, state: str, name: str, **more: Any) -> dict[str, Any]:
    return {"entity_id": entity_id, "state": state, "attributes": {"friendly_name": name, **more}, "last_changed": NOW.isoformat(), "last_updated": NOW.isoformat()}


class _House:
    """Home Assistant itself, over HTTP."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []
        self.waze: dict[bool, float] = {}
        rows = [
            _state("person.alex", "home", "Alex Example", latitude=-37.80, longitude=145.00, device_trackers=["device_tracker.pixel", "device_tracker.alex_tablet"]),
            _state("person.jo", "not_home", "Jo", latitude=-37.80, longitude=145.20, device_trackers=[]),
            _state("person.lee", "Work", "Lee", latitude=-37.80, longitude=145.10),
            _state("person.max", "unknown", "Max"),
            _state("zone.home", "1", "Home", latitude=-37.80, longitude=145.00, radius=100), _state("zone.office", "0", "Work", latitude=-37.80, longitude=145.10, radius=100),
            _state("sensor.pixel_battery_level", "64", "Pixel Battery Level", device_class="battery"), _state("sensor.pixel_battery_state", "discharging", "Pixel Battery State"),
            _state("light.lamp", "on", "Lounge Lamp", brightness=204, supported_features=40, color_mode="hs", hs_color=[240, 100], **{**WHITE, "supported_color_modes": ["color_temp", "hs"]}),
            _state("light.kitchen", "on", "Kitchen Light", brightness=128, supported_features=32, color_mode="color_temp", color_temp_kelvin=2700, **WHITE),
            _state("light.hall", "off", "Hallway Light", supported_color_modes=["onoff"], supported_features=0),
            _state("vacuum.robo", "cleaning", "Dusty", battery_level=80), _state("fan.bedroom", "on", "Bedroom Fan", percentage=50, percentage_step=10),
            _state("alarm_control_panel.home", "disarmed", "House Alarm"), _state("climate.lounge", "heat", "Lounge Heater", temperature=19, current_temperature=18, hvac_modes=["off", "heat"]),
            _state("media_player.tv", "playing", "Lounge TV", device_class="tv", source_list=["HDMI 1", "HDMI 2", "Netflix"], volume_level=0.3),
            _state("binary_sensor.back", "on", "Back Door", device_class="door"), _state("binary_sensor.study", "off", "Study Window", device_class="window"),
            _state("binary_sensor.bath", "on", "Bathroom Window", device_class="window")]
        self.rows = {r["entity_id"]: r for r in rows}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/states":
            return httpx.Response(200, json=list(self.rows.values()))
        if path.startswith("/api/states/"):
            row = self.rows.get(path.rsplit("/", 1)[-1])
            return httpx.Response(200 if row else 404, json=row or {})
        if path == "/api/services":
            return httpx.Response(200, json=[{"domain": "notify", "services": {s: {} for s in ("notify", "mobile_app_pixel", "mobile_app_alex_tablet", "mobile_app_jo_s_iphone", "mobile_app_jos_ipad")}}])
        if path == "/api/template":
            return httpx.Response(200, text="{}")
        body = json.loads(request.content)
        if path.endswith("get_travel_times"):
            self.sent.append((path, body))
            return httpx.Response(200, json={"service_response": {"routes": [{"duration": self.waze[body["realtime"]]}]}})
        self.sent.append((path.removeprefix("/api/services/"), body))
        for entity in [body.get("entity_id")] if isinstance(body.get("entity_id"), str) else body.get("entity_id") or []:
            if path.endswith(("turn_on", "turn_off")) and "flash" not in body:
                self.rows[entity]["state"] = path.rsplit("_", 1)[-1]
        return httpx.Response(200, json=[])


@pytest.fixture
def home(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> Any:
    siris = get_siris()
    kept, before = dict(siris.tools._tools), siris._home_assistant_client  # noqa: SLF001
    house = _House()
    ha = HomeAssistantClient("http://ha", "t", transport=httpx.MockTransport(house))
    siris._home_assistant_client = ha  # noqa: SLF001
    for tool in (PhoneRingTool(siris), PhoneMessageTool(siris), PhoneBatteryTool(siris), TripTimeTool(siris), UndoLastTool(siris), UndoHistoryTool(siris), DidItTool(siris), DoLaterTool(siris),
                 CancelPlannedActionTool(siris), ha_tools.HomeAssistantResolveEntityTool(ha), ha_tools.HomeAssistantGetStateTool(ha), ha_tools.HomeAssistantMediaControlTool(ha),
                 ha_tools.HomeAssistantCallServiceTool(ha, siris.events, ["*"])):
        siris.tools._tools[tool.name] = tool  # noqa: SLF001
    siris.state.set(homewatch.ME_KEY, "person.alex")
    siris.state.set(undo.KEY, [])
    guest.set_mode(siris, False)
    monkeypatch.setattr(household_phones, "RING_AGAIN", ())
    monkeypatch.setattr(phones, "_now", lambda s: NOW)
    siris.house, llm = house, siris.llm
    yield siris
    siris.tools._tools.clear()  # noqa: SLF001
    siris.tools._tools.update(kept)  # noqa: SLF001
    siris._home_assistant_client = before  # noqa: SLF001
    siris.state.set(homewatch.ME_KEY, None)
    siris.state.set(undo.KEY, [])
    siris.llm = llm
    del siris.house


def _ask(siris: Any, said: str) -> str | None:
    found = instant.match(siris, said)
    return instant.answer(siris, found, lambda n, a: siris.run_tool(n, a))[0] if found else None


def _say(siris: Any, said: str, c: str | None = None) -> Any:
    siris.llm = _Model()
    result = asyncio.run(Cortex().process(siris, c or siris.conversation.create_conversation(), said, use_planner=True, use_context=False))
    assert not siris.llm.sent, said
    return result


def _data(plan: Any) -> tuple[Any, Any, Any]:
    assert isinstance(plan, QuickPlan), plan
    return plan.arguments.get("service"), plan.arguments.get("entity_id"), plan.arguments.get("service_data")


# ---- phones ----

@pytest.mark.parametrize("said", ["find my phone", "where's my phone?", "I've lost my phone", "ring my phone please", "can you call my phone"])
def test_ringing_your_phone_even_on_silent(home: Any, said: str) -> None:
    assert _say(home, said).response == "Ringing your phone."
    [(service, body)] = home.house.sent
    assert service == "notify/mobile_app_pixel"   # the phone, not the tablet, though both are yours
    assert body["data"]["push"]["sound"]["critical"] == 1 and body["data"]["channel"] == "alarm_stream"


def test_someone_elses_phone_is_found_by_its_name(home: Any) -> None:
    plan = quick.plan(home, "ring Jo's phone")
    assert (plan.tool, plan.arguments, plan.reply) == ("phone_ring", {"who": "Jo"}, "Ringing Jo's phone.")
    assert household_phones.phone(home, "Jo").slug == "jo_s_iphone"
    assert quick.plan(home, "ring Lee's phone") is None
    with pytest.raises(ValueError, match="I can't reach Lee's phone"):
        home.run_tool("phone_ring", {"who": "Lee"})


def test_it_rings_more_than_once(home: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    started = []

    class _Timer:
        def __init__(self, seconds: float, what: Any) -> None:
            self.what = what
            started.append(seconds)

        def start(self) -> None:
            self.what()

    monkeypatch.setattr(household_phones, "RING_AGAIN", (4.0, 8.0))
    monkeypatch.setattr(household_phones.threading, "Timer", _Timer)
    home.run_tool("phone_ring", {})
    assert started == [4.0, 8.0] and len(home.house.sent) == 3


def test_a_message_is_read_back_before_it_is_sent(home: Any) -> None:
    c = home.conversation.create_conversation()
    result = _say(home, "tell Jo I'm running late", c)
    assert result.pending_confirmation and result.pending_confirmation[0] == "phone_message" and not home.house.sent
    assert describe_call("phone_message", {"who": "Jo", "message": "I'm running late"}) == "send Jo this: \"I'm running late\""
    assert home.tools.get("phone_message").permission is ToolPermission.CONFIRM_REQUIRED
    home.run_tool("phone_message", {"who": "Jo", "message": "I'm running late"}, confirmed=True)
    assert home.house.sent == [("notify/mobile_app_jo_s_iphone", {"title": "From Alex Example", "message": "I'm running late"})]


@pytest.mark.parametrize(("said", "message"), [
    ("text Jo dinner's ready", "Dinner's ready"), ("let Jo know I'm on my way", "I'm on my way"), ("ask Jo to get milk", "Can you get milk?"), ("tell Jo not to wait", None),
    ("tell Jo to not wait up", "Please don't wait up"), ("ask Jo if she wants pizza", "Do you want pizza?"), ("ask Jo if they can pick up the kids", "Can you pick up the kids?"),
    ("send a message to Jo saying call me", "Call me"), ("send Jo a message saying happy birthday", "Happy birthday"), ("remind Jo to feed the cat", "Don't forget to feed the cat"),
    ("tell Jo I'll be there in 10 minutes", "I'll be there in 10 minutes"), ("tell Jo that dinner is at 7", "Dinner is at 7")])
def test_what_the_message_says(home: Any, said: str, message: str | None) -> None:
    plan = quick.plan(home, said)
    assert plan.tool == "phone_message" and plan.arguments["who"] == "Jo"
    if message:
        assert plan.arguments["message"] == message


@pytest.mark.parametrize("said", ["tell Jo when I get home", "tell me about Jo", "tell Jo about the party", "ask Jo what time dinner is", "text Pat I'm late", "tell Jo dinner's ready in 10 minutes", "tell me I'm late",
                                  "text Lee I'm late"])
def test_what_isnt_a_message_to_send_now(home: Any, said: str) -> None:
    plan = quick.plan(home, said)
    assert plan is None or plan.tool != "phone_message"


def test_battery(home: Any) -> None:
    assert _ask(home, "what's the battery on my phone?") == "Your phone is at 64%, and not charging."
    home.house.rows["sensor.pixel_battery_state"]["state"] = "charging"
    assert _ask(home, "is my phone charging") == "Your phone is at 64% and charging."
    assert (_ask(home, "how much battery does Jo's phone have") or "").startswith("Jo's phone doesn't share its battery")


def test_not_knowing_who_you_are_is_said(home: Any) -> None:
    home.state.set(homewatch.ME_KEY, None)
    for said in ("find my phone", "what's the battery on my phone", "how long to get to work"):
        assert quick.plan(home, said) is None and _ask(home, said) == phones.WHO_ARE_YOU


def test_my_phone_is_the_phone_of_whoever_is_asking(home: Any) -> None:
    token = user_context._current_user_id.set("jo")  # noqa: SLF001
    try:
        assert household_phones.phone(home).slug == "jo_s_iphone"
        user_context.set_current_user_id("someone")
        assert household_phones.person(home) is None   # never the owner's by default
    finally:
        user_context._current_user_id.reset(token)  # noqa: SLF001


def test_a_guest_gets_none_of_it(home: Any) -> None:
    guest.set_mode(home, True)
    try:
        assert {"phone_ring", "phone_message", "phone_battery", "trip_time"} <= home._guest_hidden_tools()  # noqa: SLF001
        assert quick.plan(home, "tell Jo I'm late") is None and _ask(home, "when will Jo be home") is None
    finally:
        guest.set_mode(home, False)


# ---- getting there ----

def test_a_rough_guess_says_it_is_one(home: Any) -> None:
    said = _ask(home, "how long to get to work?")
    assert said == "Roughly 16 minutes to Work by car, going by the distance (8.8 km). I can't see the traffic: for that, set \"When to leave\" to waze in SirisAI's settings."
    assert _ask(home, "how far is it to work") == "You're about 8.8 km from Work in a straight line. Roughly 16 minutes by car."
    assert _ask(home, "how long to get home") == "You're home already."
    assert _ask(home, "how far is Sydney from Melbourne") is None and _ask(home, "how long to boil an egg") is None and not home.house.sent


def test_waze_says_the_traffic(home: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(home.settings, "leave_by", "waze")
    home.house.waze = {True: 34.2, False: 21.0}
    assert _ask(home, "how's the traffic?") == "34 minutes to Work, so you'd be there about 8:54 am. The traffic's heavier than usual: it's normally 21."
    home.house.waze = {True: 22, False: 21}
    assert _ask(home, "how's my commute") == "22 minutes to Work, so you'd be there about 8:42 am. The traffic's fine."


def test_waze_is_only_given_saved_places(home: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(home.settings, "leave_by", "waze")
    home.house.waze = {True: 15, False: 15}
    assert _ask(home, "when will Jo be home?") == "Jo is about 18 km from home. If they left now it's roughly 21 minutes, so about 8:41 am." and not home.house.sent
    assert _ask(home, "when will Lee be home") == "Lee is at Work, 8.8 km from home. If they left now it's 15 minutes, so about 8:35 am."
    assert all(body["origin"] == "-37.80000,145.10000" for _, body in home.house.sent)
    monkeypatch.setattr(leave, "drive", lambda *a, **k: 1 / 0)
    assert "roughly 16 minutes" in str(_ask(home, "when will Lee be home"))


def test_when_it_cant_tell(home: Any) -> None:
    assert _ask(home, "when is Alex home") == "Alex Example is home already."
    assert _ask(home, "when will Max be home") == "I can't tell where Max is: their phone isn't sharing its location with Home Assistant."
    with pytest.raises(ValueError, match="home, Work"):
        home.run_tool("trip_time", {"to": "the moon"})


def test_distance() -> None:
    assert round(getting_there.km((-37.8136, 144.9631), (-33.8688, 151.2093))) == 713
    assert getting_there.guess(0) == 1 and getting_there.guess(8.8) < getting_there.guess(40) < getting_there.guess(200)


# ---- the vacuum, fans, the alarm, a TV, heating ----

@pytest.mark.parametrize(("said", "service"), [("start the vacuum", "start"), ("vacuum the house", "start"), ("send the vacuum home", "return_to_base"), ("pause the vacuum", "pause"),
                                               ("stop the vacuum", "stop"), ("find the vacuum", "locate"), ("dock the robot", "return_to_base")])
def test_the_vacuum(home: Any, said: str, service: str) -> None:
    assert _data(quick.plan(home, said)) == (service, "vacuum.robo", None)


def test_is_the_vacuum_done(home: Any) -> None:
    assert _ask(home, "is the vacuum done?") == "The vacuum is cleaning now, at 80% battery."
    home.house.rows["vacuum.robo"]["state"] = "error"
    assert _ask(home, "where's the vacuum") == "The vacuum is stuck, or something's wrong with it, at 80% battery."


@pytest.mark.parametrize(("said", "pct"), [("set the fan to 30%", 30), ("put the bedroom fan on low", 33), ("fan on high", 100), ("turn the fan up", 70), ("turn down the bedroom fan a bit", 30)])
def test_fans(home: Any, said: str, pct: int) -> None:
    plan = quick.plan(home, said)
    assert _data(plan) == ("set_percentage", "fan.bedroom", {"percentage": pct}) and plan.reply == f"Done, the Bedroom Fan is at {pct}%."


def test_the_alarm_is_never_set_to_away_by_guessing(home: Any) -> None:
    asked = quick.plan(home, "arm the alarm")
    assert isinstance(asked, Question) and [o.arguments["service"] for o in asked.options] == ["alarm_arm_away", "alarm_arm_home"]
    assert _data(quick.plan(home, "arm the alarm for the night"))[0] == "alarm_arm_night"
    for clock in ("set the alarm", "turn on the alarm", "set the alarm for 7 am", "disarm the alarm"):
        plan = quick.plan(home, clock)
        assert not isinstance(plan, QuickPlan) or plan.arguments.get("domain") != "alarm_control_panel", clock
    assert _ask(home, "is the alarm on?") == "The alarm is off."
    home.house.rows["alarm_control_panel.home"]["state"] = "armed_night"
    assert _ask(home, "is the house alarm set") == "The alarm is on, set to night." and quick.plan(home, "arm the alarm") is None


def test_the_tv(home: Any) -> None:
    assert _data(quick.plan(home, "switch the tv to HDMI 2")) == ("select_source", "media_player.tv", {"source": "HDMI 2"})
    assert _data(quick.plan(home, "put Netflix on the tv")) == ("select_source", "media_player.tv", {"source": "Netflix"})
    assert quick.plan(home, "switch the tv to Disney") is None
    assert quick.plan(home, "mute the tv").arguments == {"player": "media_player.tv", "action": "mute"}


def test_heating_by_room_and_for_a_while(home: Any) -> None:
    assert _data(quick.plan(home, "heat the lounge to 21")) == ("set_temperature", "climate.lounge", {"temperature": 21.0})
    plan = quick.plan(home, "heat the lounge to 21 for an hour")
    assert isinstance(plan, later.Several) and plan.steps[1].arguments["arguments"]["service_data"] == {"temperature": 19}   # back to how it was
    assert _data(quick.plan(home, "turn the heating off")) == ("turn_off", "climate.lounge", None)
    assert quick.plan(home, "turn the heating off in an hour").tool == "do_later"


def test_what_is_open(home: Any) -> None:
    assert _ask(home, "are any windows open?") == "Open: Bathroom Window."
    assert _ask(home, "which doors are open") == "Open: Back Door."
    assert _ask(home, "what's open") == "Open: Back Door and Bathroom Window."
    home.house.rows["binary_sensor.bath"]["state"] = "off"
    home.house.rows["binary_sensor.study"]["state"] = "unavailable"
    assert _ask(home, "are any windows open") == "None of the windows with a sensor are open. I can't tell about Study Window."


# ---- lights ----

def test_moods(home: Any) -> None:
    assert _data(quick.plan(home, "make the lounge lamp cosy")) == ("turn_on", "light.lamp", {"brightness_pct": 35, "color_temp_kelvin": 2400})
    assert _data(quick.plan(home, "make the hallway light bright")) == ("turn_on", "light.hall", {"brightness_pct": 100})
    assert quick.plan(home, "make the bed cosy") is None and quick.plan(home, "make it cosy") is None


def test_what_a_light_cannot_do_is_said(home: Any) -> None:
    assert _data(quick.plan(home, "turn the lounge lamp red"))[2] == {"color_name": "red"}
    assert quick.plan(home, "turn the kitchen light red") is None and _ask(home, "turn the kitchen light red") == "The Kitchen Light can only do white."
    assert _ask(home, "make the hallway light blue") == "The Hallway Light can't change colour."
    assert _ask(home, "fade the hallway light on over 5 minutes") == "The Hallway Light can't fade by itself: Home Assistant says it only changes straight away."


def test_fading(home: Any) -> None:
    plan = quick.plan(home, "fade the lounge lamp off over 10 minutes")
    assert _data(plan) == ("turn_off", "light.lamp", {"transition": 600}) and plan.reply == "Okay, fading the Lounge Lamp out over 10 minutes."
    assert _data(quick.plan(home, "slowly dim the kitchen light to 10%")) == ("turn_on", "light.kitchen", {"brightness_pct": 10, "transition": 10})
    assert _data(quick.plan(home, "brighten the kitchen light over half an hour"))[2] == {"brightness_pct": 100, "transition": 1800}
    assert (_data(quick.plan(home, "dim the kitchen light"))[2] or {}).keys() == {"brightness_pct"}
    with pytest.raises(NotImplementedError):   # it's still on for ten minutes: that isn't a failure
        home.tools.get("home_assistant_call_service").verify(plan.arguments, None)


def test_flashing_and_asking(home: Any) -> None:
    assert _data(quick.plan(home, "flash the lounge lamp")) == ("turn_on", "light.lamp", {"flash": "long"})
    assert _ask(home, "what colour is the lounge lamp?") == "The Lounge Lamp is blue."
    assert _ask(home, "what colour is the kitchen light") == "The Kitchen Light is a warm white."
    assert _ask(home, "how bright is the lounge lamp") == "The Lounge Lamp is at 80%." and _ask(home, "how bright is the hallway light") == "The Hallway Light is off."
    assert devices.colour_name({"attributes": {"color_mode": "hs", "hs_color": [350, 90]}}) == "red"


def test_putting_the_lights_back_as_they_were_colour_and_all(home: Any) -> None:
    c = home.conversation.create_conversation()
    assert _say(home, "make the lounge lamp warm white", c).response == "Done, the Lounge Lamp is warm white."
    assert (_ask(home, "what did you do to the lounge lamp") or "").startswith("I turned on Lounge Lamp just now.")
    home.run_tool("did_it", {"what": "took the bins out"})   # something else since
    assert quick.plan(home, "undo the lounge lamp").arguments == {"which": "lounge lamp"} and quick.plan(home, "undo the zebra") is None
    assert (_ask(home, "what did you do to the lounge lamp") or "").endswith("Say \"undo the lounge lamp\" to put it back.")
    _say(home, "put the lights back how they were", c)
    service, body = home.house.sent[-1]
    assert service == "light/turn_on" and body["hs_color"] == [240, 100] and body["brightness"] == 204
    assert _ask(home, "what did you do to the lounge lamp") is None   # nothing left to put back: the model can look further


# ---- small things ----

def test_small_things(home: Any) -> None:
    assert quick.plan(home, "set a time for 10 minutes").arguments == {"message": "Timer finished", "in_minutes": 10.0}   # it put the only scene on
    assert quick.plan(home, "I took the bins out").arguments == {"what": "took the bins out"} and quick.plan(home, "I just vacuumed").arguments == {"what": "vacuumed"}
    noted = quick.plan(home, "take a note: the fence quote was 400")
    assert (noted.tool, noted.arguments) == ("remember", {"content": "The fence quote was 400"})
    assert quick.plan(home, "take a note: the alarm code is 1234") is None
    assert house_history._ROOM_OFF.match("turn off everything downstairs").group("room4") == "downstairs"  # noqa: SLF001


def test_notes_are_read_back(home: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(home, "second_brain", None, raising=False)
    monkeypatch.setattr(home.memory, "list_all", lambda **k: [{"id": 2, "content": "The zebra fence quote was 400"}, {"id": 1, "content": "Tea is upstairs"}])
    assert _ask(home, "read my notes about the zebra fence") == "You told me: The zebra fence quote was 400."
    assert _ask(home, "what's my latest note") == "Your last one: The zebra fence quote was 400." and _ask(home, "read my notes about giraffes") is None
