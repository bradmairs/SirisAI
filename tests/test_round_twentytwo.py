"""NEXT_VERSION: done means done. What a device really did, planned things that keep trying, and Home Assistant being away."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from app.core import followup, outcome, passing
from app.cortex import away, instant, later, plans, whenever, worked
from app.cortex.orchestrator import Cortex
from app.energy import service as energy
from app.home_assistant import came_true
from app.home_assistant.client import HomeAssistantClient
from app.household import missed
from app.plugins.base import Tool, ToolPermission, ToolVerification
from app.plugins.builtin.follow_through import FOLLOW_THROUGH_TOOLS
from tests.test_round_twenty import _ask, _say, _state
from tests.test_round_twenty import home as home  # noqa: F401 - the fixture

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


class _Real:
    """The stand-in house, with devices that ignore you and a Home Assistant that can go away."""

    def __init__(self, house: Any) -> None:
        self.house, self.deaf, self.mode = house, set(), "RUNNING"   # type: ignore[var-annotated]
        self.gets = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if self.mode == "gone":
            raise httpx.ConnectError("[Errno 113] No route to host", request=request)
        if self.mode == "lost" and request.method == "POST":
            raise httpx.ReadTimeout("timed out", request=request)
        if path == "/api/config":
            return httpx.Response(200, json={"state": self.mode})
        if path.startswith("/api/history"):
            return httpx.Response(200, json=[])
        if self.mode == "STARTING" and path.startswith("/api/services/") and request.method == "POST":
            return httpx.Response(400, text="Service not found")
        self.gets += request.method == "GET"
        before = {e: dict(self.house.rows[e]) for e in self.deaf}
        out: httpx.Response = self.house(request)
        if request.method == "POST":
            import json

            body = json.loads(request.content)
            to = body.get("entity_id") or []
            for e in [to] if isinstance(to, str) else to:
                row = self.house.rows.get(e)
                if row is not None and "brightness_pct" in body:
                    row["attributes"] = {**row["attributes"], "brightness": round(body["brightness_pct"] * 2.55)}
                if row is not None and "temperature" in body:
                    row["attributes"] = {**row["attributes"], "temperature": body["temperature"]}
            self.house.rows.update(before)
        return out


@pytest.fixture
def real(home: Any, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    world = _Real(home.house)
    client = home._home_assistant_client  # noqa: SLF001
    monkeypatch.setattr(client, "_client", httpx.Client(base_url="http://ha", transport=httpx.MockTransport(world)))
    monkeypatch.setattr("app.plugins.builtin.home_assistant._VERIFY_POLL_SECONDS", 0)
    monkeypatch.setattr(home.settings, "timezone", "Australia/Melbourne")
    for tool in FOLLOW_THROUGH_TOOLS:
        home.tools._tools[tool.name] = tool(home)  # noqa: SLF001
    pushed: list[str] = []

    class Notify(Tool):
        name = "notify"
        description = "x"
        permission = ToolPermission.SAFE_ACTION
        parameters = {"type": "object", "properties": {}, "required": []}

        def run(self, **kwargs: Any) -> Any:
            pushed.append(kwargs["message"])
            return {"ok": True}

    home.tools._tools["notify"] = Notify()  # noqa: SLF001
    keys = (later.KEY, whenever.KEY, away.KEY, missed.KEY, followup.TOLD_KEY)
    for k in keys:
        home.state.set(k, None)
    followup.clear()
    home.world, home.pushed = world, pushed
    yield home
    followup.clear()
    for k in keys:
        home.state.set(k, None)
    del home.world, home.pushed


def _feed(siris: Any, source: str) -> list[str]:
    return [i["title"] for i in siris.attention.list() if i["source"] == source]


# ---- what each command should lead to ----

@pytest.mark.parametrize(("entity", "service", "data", "state", "more", "how"), [
    ("light.a", "turn_on", {}, "on", {}, "so"), ("light.a", "turn_off", {}, "on", {}, "not"), ("light.a", "turn_off", {}, "unavailable", {}, "gone"),
    ("climate.a", "turn_on", {}, "heat", {}, "so"), ("climate.a", "turn_on", {}, "off", {}, "not"), ("climate.a", "turn_off", {}, "off", {}, "so"),
    ("media_player.a", "turn_on", {}, "playing", {}, "so"), ("media_player.a", "turn_on", {}, "off", {}, "moving"), ("media_player.a", "turn_off", {}, "standby", {}, "so"),
    ("media_player.a", "turn_off", {}, "unavailable", {}, "so"), ("media_player.a", "volume_set", {"volume_level": .3}, "playing", {"volume_level": .8}, "moving"),
    ("light.a", "turn_on", {"brightness_pct": 30}, "on", {"brightness": 204}, "not"), ("light.a", "turn_on", {"brightness_pct": 30}, "on", {"brightness": 77}, "so"),
    ("light.a", "turn_on", {"brightness_pct": 30}, "on", {"brightness": 204, "members": ["light.b"]}, "so"),
    ("climate.a", "set_temperature", {"temperature": 21}, "heat", {"temperature": 19}, "moving"), ("climate.a", "set_temperature", {"temperature": 21.4}, "heat", {"temperature": 21.5}, "so"),
    ("climate.a", "set_temperature", {"temperature": 21}, "off", {"temperature": None}, "so"), ("climate.a", "set_hvac_mode", {"hvac_mode": "cool"}, "heat", {}, "moving"),
    ("fan.a", "set_percentage", {"percentage": 40}, "on", {"percentage": 33, "percentage_step": 33.3}, "so"), ("fan.a", "set_percentage", {"percentage": 90}, "on", {"percentage": 33}, "not"),
    ("fan.a", "set_percentage", {"percentage": 0}, "off", {}, "so"),
    ("cover.a", "close_cover", {}, "closing", {}, "moving"), ("cover.a", "close_cover", {}, "open", {}, "not"), ("cover.a", "open_cover", {}, "open", {}, "so"),
    ("lock.a", "lock", {}, "jammed", {}, "not"), ("lock.a", "lock", {}, "locking", {}, "moving"), ("alarm_control_panel.a", "alarm_arm_away", {}, "arming", {}, "moving"),
    ("alarm_control_panel.a", "alarm_arm_away", {}, "armed_away", {}, "so"), ("light.a", "turn_on", {}, None, {}, "gone"),
])
def test_what_counts_as_done(entity: str, service: str, data: dict[str, Any], state: str | None, more: dict[str, Any], how: str) -> None:
    row = None if state is None else _state(entity, state, "Thing", **{k: v for k, v in more.items() if k != "members"})
    if row and "members" in more:
        row["attributes"]["entity_id"] = more["members"]
    assert came_true.look(entity, service, data, row)[0] == how


def test_what_cant_be_checked_or_sent_twice() -> None:
    assert not came_true.checkable("scene", "turn_on") and not came_true.checkable("light", "turn_on", {"transition": 600}) and not came_true.checkable("light", "toggle")
    assert came_true.repeatable("light", "turn_off") and not came_true.repeatable("light", "turn_on", {"brightness_step_pct": 10})
    for domain, service in (("cover", "close_cover"), ("lock", "lock"), ("alarm_control_panel", "alarm_arm_away"), ("light", "toggle"), ("media_player", "media_play")):
        assert not came_true.repeatable(domain, service)


def test_several_in_words() -> None:
    assert came_true.together(["the Lamp isn't responding", "the Strip isn't responding", "the Hall is still on"]) == "the Lamp and the Strip aren't responding, and the Hall is still on"


# ---- what's said ----

def test_done_is_only_said_when_it_is(real: Any) -> None:
    assert _say(real, "turn off the kitchen light").response == "Done, the Kitchen Light is off."
    real.world.deaf = {"light.lamp"}
    said = _say(real, "turn off the lounge lamp").response
    assert said == "The Lounge Lamp is still on. I'll try once more in a moment, and tell you if it still doesn't work."
    assert "Done" not in said and "Heads up" not in said


def test_a_device_that_isnt_there_isnt_waited_for(real: Any) -> None:
    real.house.rows["light.kitchen"]["state"] = "unavailable"
    check = real.tools.get("home_assistant_call_service").verify({"domain": "light", "service": "turn_off", "entity_id": "light.kitchen"}, [])
    assert check.detail == "The Kitchen Light isn't responding." and check.missed == ("light.kitchen",)
    before = real.world.gets
    real.tools.get("home_assistant_call_service").verify({"domain": "light", "service": "turn_off", "entity_id": "light.kitchen"}, [])
    assert real.world.gets == before + 1


def test_ten_lights_take_no_longer_than_one(real: Any) -> None:
    ids = [f"light.x{i}" for i in range(10)]
    for e in ids:
        real.house.rows[e] = _state(e, "on", e[6:].upper())
    before = real.world.gets
    check = real.tools.get("home_assistant_call_service").verify({"domain": "light", "service": "turn_off", "entity_id": ids}, [])
    assert not check.verified and len(check.missed) == 10 and real.world.gets - before == 4
    assert check.detail == "The X0 is still on, and the X1 is still on, and the X2 is still on, and the X3 is still on, and 6 more didn't change."


def test_all_the_lights_except_the_one_that_didnt(real: Any) -> None:
    real.world.deaf = {"light.lamp"}
    check = real.tools.get("home_assistant_call_service").verify({"domain": "light", "service": "turn_off", "entity_id": "all"}, [])
    assert set(check.missed) == {"light.lamp", "light.kitchen"}   # nothing was sent: both are still on
    assert outcome.instead("Done, all the lights are off.", ToolVerification(False, "The Lounge Lamp is still on.", ("light.lamp",))) == "Done, except the Lounge Lamp is still on."


def test_a_heater_that_comes_on_isnt_a_failure(real: Any) -> None:
    real.house.rows["climate.lounge"]["state"] = "heat"
    check = real.tools.get("home_assistant_call_service").verify({"domain": "climate", "service": "turn_on", "entity_id": "climate.lounge"}, [])
    assert check.verified


def test_an_old_failure_isnt_brought_up_again(real: Any) -> None:
    talk = real.conversation.create_conversation()
    real.world.deaf = {"light.lamp"}
    _say(real, "turn off the lounge lamp", talk)
    assert _say(real, "turn off the kitchen light", talk).response == "Done, the Kitchen Light is off."
    outcome.begin()
    assert Cortex._failed_checks(["home_assistant_call_service"]) == []


def test_two_at_once_with_one_that_didnt(real: Any) -> None:
    real.world.deaf = {"light.lamp"}
    said = _say(real, "turn off the kitchen light and turn off the lounge lamp").response
    assert said == "Done, the Kitchen Light is off. The Lounge Lamp is still on. I'll try once more in a moment, and tell you if it still doesn't work."


def test_did_it_work(real: Any) -> None:
    talk = real.conversation.create_conversation()
    _say(real, "turn off the kitchen light", talk)
    assert _say(real, "did that work?", talk).response == "Yes: the Kitchen Light is off."
    real.house.rows["light.kitchen"]["state"] = "on"
    assert _say(real, "did it turn off", talk).response == "Not yet: the Kitchen Light is still on."
    assert worked.question(real, real.conversation.create_conversation(), "did that work") is None


# ---- once more, then you're told ----

def _missed_lamp(siris: Any) -> float:
    siris.world.deaf = {"light.lamp"}
    siris.run_tool("home_assistant_call_service", {"domain": "light", "service": "turn_off", "entity_id": ["light.lamp", "light.kitchen"]}, trigger="chat")
    (item,) = followup.pending()
    assert item["missed"] == ("light.lamp",)
    siris.house.sent.clear()
    return float(item["since"])


def test_its_sent_again_only_to_the_one_that_missed_it(real: Any) -> None:
    t0 = _missed_lamp(real)
    real.world.deaf = set()
    assert followup.check(real, t0 + 31) == []
    assert real.house.sent == [("light/turn_off", {"entity_id": "light.lamp"})]
    assert followup.check(real, t0 + 125) == [] and followup.pending() == [] and real.pushed == []
    assert missed.report(real)[0]["second_go"] == 1


def test_you_are_told_once_when_it_never_does(real: Any) -> None:
    t0 = _missed_lamp(real)
    followup.check(real, t0 + 31)
    assert len(followup.check(real, t0 + 125)) == 1
    assert real.pushed == ["The Lounge Lamp is still on. I tried twice."]
    t0 = _missed_lamp(real)   # tonight's again: it's in the feed, without another push
    followup.check(real, t0 + 31)
    assert len(followup.check(real, t0 + 125)) == 1 and len(real.pushed) == 1


def test_an_aircon_that_reports_back_slowly(real: Any) -> None:
    real.world.deaf = {"climate.lounge"}
    assert _say(real, "set the lounge heater to 22").response == "Done, the Lounge Heater is set to 22°."   # not a failure yet
    (item,) = followup.pending()
    real.house.sent.clear()
    followup.check(real, item["since"] + 31)
    assert real.house.sent == [("climate/set_temperature", {"entity_id": "climate.lounge", "temperature": 22})]
    followup.check(real, item["since"] + 125)
    assert real.pushed == ["The Lounge Heater is still set to 19°, not 22°. I tried twice."]


def test_a_heater_still_on_is_always_told(real: Any) -> None:
    real.world.deaf = {"climate.lounge"}
    for n in (1, 2):
        real.run_tool("home_assistant_call_service", OFF, trigger="later: x")
        (item,) = followup.pending()
        followup.check(real, item["since"] + 31)
        followup.check(real, item["since"] + 125)
        assert len(real.pushed) == n


def test_something_newer_ends_it(real: Any) -> None:
    t0 = _missed_lamp(real)
    real.run_tool("home_assistant_call_service", {"domain": "light", "service": "turn_on", "entity_id": "light.lamp"}, trigger="chat")
    assert followup.pending() == [] and followup.check(real, t0 + 31) == []


def test_someone_at_the_switch_is_left_alone(real: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    t0 = _missed_lamp(real)
    at = datetime.now(UTC)
    real.house.rows["light.lamp"]["last_changed"] = (at + timedelta(seconds=20)).isoformat()
    monkeypatch.setattr(HomeAssistantClient, "get_history_many", lambda *a, **k: {"light.lamp": [(at + timedelta(seconds=10), "off")]})
    assert followup.check(real, t0 + 31) == [] and real.house.sent == [] and followup.pending() == []


def test_one_back_from_the_dead_is_asked_again(real: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    t0 = _missed_lamp(real)
    at = datetime.now(UTC)
    real.house.rows["light.lamp"]["last_changed"] = (at + timedelta(seconds=20)).isoformat()
    monkeypatch.setattr(HomeAssistantClient, "get_history_many", lambda *a, **k: {"light.lamp": [(at, "unavailable")]})
    followup.check(real, t0 + 31)
    assert real.house.sent == [("light/turn_off", {"entity_id": "light.lamp"})]


def test_a_garage_door_is_never_sent_twice(real: Any) -> None:
    real.house.rows["cover.garage"] = _state("cover.garage", "open", "Garage Door", device_class="garage")
    real.run_tool("home_assistant_call_service", {"domain": "cover", "service": "close_cover", "entity_id": "cover.garage"}, confirmed=True, trigger="chat")
    (item,) = followup.pending()
    real.house.sent.clear()
    followup.check(real, item["since"] + 31)
    assert real.house.sent == []
    followup.check(real, item["since"] + 125)
    assert real.pushed == ["The Garage Door is still open."]


def test_the_check_waits_for_home_assistant(real: Any) -> None:
    t0 = _missed_lamp(real)
    real.world.mode = "gone"
    followup.check(real, t0 + 31)
    assert len(followup.pending()) == 1
    real.world.mode, real.world.deaf = "RUNNING", set()
    followup.check(real, t0 + 95)
    assert real.house.sent == [("light/turn_off", {"entity_id": "light.lamp"})]


# ---- things left for later keep trying ----

OFF = {"domain": "climate", "service": "turn_off", "entity_id": "climate.lounge"}
ON = {"domain": "light", "service": "turn_on", "entity_id": "light.hall"}


def test_the_heater_still_goes_off_after_a_restart(real: Any) -> None:
    later.add(real, "home_assistant_call_service", OFF, NOW, "turn the heater off", now=NOW - timedelta(hours=1))
    real.world.mode = "gone"
    assert later.run(real, NOW) == [] and later.waiting(real)[0]["tries"] == 1
    assert plans.everything(real)[0]["when"] == "as soon as it can be done"
    assert later.run(real, NOW + timedelta(seconds=10)) == [] and later.waiting(real)[0]["tries"] == 1   # not every tick
    real.world.mode = "STARTING"
    assert later.run(real, NOW + timedelta(minutes=1)) == []
    real.world.mode = "RUNNING"
    assert later.run(real, NOW + timedelta(minutes=26))[0]["ok"] and real.house.rows["climate.lounge"]["state"] == "off" and later.waiting(real) == []
    assert "Done late: turn the heater off" in _feed(real, "later") and real.pushed == []


def test_turning_something_on_isnt_done_hours_late(real: Any) -> None:
    later.add(real, "home_assistant_call_service", ON, NOW, "turn the hall light on", now=NOW - timedelta(hours=1))
    real.world.mode = "gone"
    later.run(real, NOW)
    later.run(real, NOW + timedelta(minutes=9))
    assert later.run(real, NOW + timedelta(minutes=11))[0]["ok"] is False
    assert real.pushed == ["I didn't turn the hall light on. Home Assistant isn't answering: it may be off or restarting."]


def test_a_failure_that_wont_pass_is_told_at_once(real: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    later.add(real, "home_assistant_call_service", ON, NOW, "turn the hall light on", now=NOW - timedelta(hours=1))
    monkeypatch.setattr(HomeAssistantClient, "call_service", lambda *a, **k: (_ for _ in ()).throw(ValueError("no such thing")))
    assert later.run(real, NOW)[0]["ok"] is False and later.waiting(real) == []


def test_which_failures_pass(real: Any) -> None:
    ask = httpx.Request("POST", "http://ha/x")
    call = "home_assistant_call_service"
    assert passing.passes(real, httpx.ConnectError("x"), "docker_restart_container", {})
    assert passing.passes(real, httpx.ReadTimeout("x"), call, OFF) and not passing.passes(real, httpx.ReadTimeout("x"), call, {"domain": "light", "service": "toggle"})
    assert not passing.passes(real, httpx.ReadTimeout("x"), call, {"domain": "cover", "service": "close_cover"})
    wrong = httpx.HTTPStatusError("x", request=ask, response=httpx.Response(400, request=ask))
    assert not passing.passes(real, wrong, call, OFF)
    real.world.mode = "STARTING"
    assert passing.passes(real, wrong, call, OFF)


def test_when_something_happens_it_keeps_trying_too(real: Any) -> None:
    entry = {"id": 7, "steps": [{"tool": "home_assistant_call_service", "arguments": ON}], "do": "turn the hall light on", "what": "turn the hall light on when Jo gets home", "tell": ""}
    real.world.mode = "gone"
    whenever._happened(real, entry, NOW, NOW)  # noqa: SLF001
    assert real.pushed == [] and later.waiting(real)[0]["what"] == entry["what"]
    real.world.mode = "RUNNING"
    assert later.run(real, NOW + timedelta(minutes=1))[0]["ok"]


def test_cheap_power_jobs_wait_for_the_next_look(real: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    for j in real.deferred_jobs.list("waiting"):
        real.deferred_jobs.cancel(j["id"])
    job = real.deferred_jobs.add("home_assistant_call_service", ON, "turn the dishwasher on", True, None)
    monkeypatch.setattr(energy, "status", lambda *a, **k: {"cheap_now": True, "reasons": ["now"]})
    real.world.mode = "gone"
    assert energy.run_due(real, NOW)[0]["status"] == "waiting"
    real.world.mode = "RUNNING"
    assert energy.run_due(real, NOW)[0] == {"id": job["id"], "status": "done", "why": "now"}


# ---- Home Assistant away while you ask ----

def test_its_said_at_once_and_done_when_its_back(real: Any) -> None:
    talk = real.conversation.create_conversation()
    real.world.mode = "gone"
    assert _say(real, "turn off the kitchen light", talk).response == "Home Assistant isn't answering, so I can't do that now. It may be restarting. Shall I do it when it's back?"
    assert _say(real, "yes please", talk).response == "Okay, I'll do it as soon as Home Assistant is back, if that's within half an hour, and tell you."
    assert plans.everything(real)[0]["when"] == "once Home Assistant is back" and away.check(real) == []
    real.world.mode = "STARTING"
    assert away.check(real) == []
    real.world.mode = "RUNNING"
    assert away.check(real)[0]["ok"] and real.house.rows["light.kitchen"]["state"] == "off" and away.waiting(real) == []
    assert real.pushed == ["Home Assistant is back. Done, the Kitchen Light is off."]


def test_after_half_an_hour_its_left(real: Any) -> None:
    away.add(real, "turn off the kitchen light", NOW)
    real.world.mode = "gone"
    away.check(real, NOW + timedelta(minutes=31))
    assert away.waiting(real) == [] and real.pushed[0].startswith("I didn't turn off the kitchen light. Home Assistant was away")


def test_a_device_slower_to_come_back_is_waited_for(real: Any) -> None:
    away.add(real, "turn off the kitchen light", NOW)
    real.house.rows["light.kitchen"]["state"] = "unavailable"
    away.check(real, NOW + timedelta(minutes=1))
    assert len(away.waiting(real)) == 1
    real.house.rows["light.kitchen"]["state"] = "on"
    assert away.check(real, NOW + timedelta(minutes=2))[0]["ok"]


def test_it_can_be_cancelled(real: Any) -> None:
    away.add(real, "turn off the kitchen light")
    assert later.cancel(real, "kitchen")[0]["what"] == "turn off the kitchen light" and away.waiting(real) == []


def test_only_the_house_is_answered_like_that(real: Any) -> None:
    gone = httpx.ConnectError("x", request=httpx.Request("GET", "http://ha/api/states"))
    assert away.answer(real, "c", "is the kitchen light on?", gone) == "I can't tell: Home Assistant isn't answering. It may be restarting, so try again in a few minutes."
    for said in ("what's the weather?", "set a timer for 10 minutes", "turn off the lights when I leave", "remind me to turn off the oven", "what should I cook?", "is plex running?"):
        assert away.answer(real, "c", said, gone) is None
    assert away.answer(real, "c", "turn off the lamp", httpx.ConnectError("x", request=httpx.Request("GET", "http://elsewhere/api"))) is None
    assert "Shall I" not in away.answer(real, "c", "unlock the front door", gone) if away.answer(real, "c", "unlock the front door", gone) else True


# ---- which devices keep missing ----

def test_which_devices_keep_missing(real: Any) -> None:
    assert _ask(real, "which lights keep failing?") == "I can't tell yet: I've only just started counting. Ask me again in a few days."
    asked = {"domain": "light", "service": "turn_off", "entity_id": ["light.lamp", "light.kitchen"]}
    now = datetime.now(UTC)
    for i in range(4):
        missed.note(real, asked, [], ToolVerification(False, "x", ("light.lamp",) if i else ()), now)
    missed.second_go(real, ("light.lamp",), now)
    assert _ask(real, "which lights keep failing?") == "In the last four weeks: The Lounge Lamp missed 3 of 4. The second go worked once."
    assert _ask(real, "how reliable is the lounge lamp?") == "The Lounge Lamp missed 3 of 4. The second go worked once."
    assert _ask(real, "is the kitchen light reliable?") == "The Kitchen Light hasn't missed anything I've asked it in the last four weeks."
    assert [r["name"] for r in missed.weekly(real, now)] == ["Lounge Lamp"] and _feed(real, "missed") == ["The Lounge Lamp keeps missing what it's asked"]
    missed.note(real, asked, [], ToolVerification(True, "x"), now + timedelta(days=40))
    assert missed.report(real, now=now + timedelta(days=40)) == []


def test_what_isnt_responding(real: Any) -> None:
    assert _ask(real, "what isn't responding?") == "Everything in Home Assistant is responding."
    for e in ("light.lamp", "climate.lounge"):
        real.house.rows[e]["state"] = "unavailable"
    assert _ask(real, "is the lounge lamp responding?") == "No, the Lounge Lamp isn't responding." and _ask(real, "is the kitchen light offline?") == "No, the Kitchen Light is responding."
    assert _ask(real, "which devices are offline?") == "The Lounge Heater and the Lounge Lamp aren't responding."


def test_left_on_without_any_history(real: Any) -> None:
    from app.cortex import house_history

    found = house_history._left(real, house_history._LEFT.match("did I leave the kitchen light on"))  # type: ignore[arg-type]  # noqa: SLF001
    assert found is not None and found.optional and found.say(None) == "Yes, the Kitchen Light is on."


def test_the_count_comes_from_every_command(real: Any) -> None:
    real.world.deaf = {"light.lamp"}
    _say(real, "turn off the lounge lamp")
    assert missed.report(real)[0]["missed"] == 1 and missed.report(real)[0]["asked"] == 1


def test_none_of_it_runs_away_with_other_questions(real: Any) -> None:
    for said in ("is the lamp nice?", "how reliable is the news?", "did it rain?"):
        found = instant.match(real, said)
        assert found is None or found.calls != [("device_reliability", {})]
    assert asyncio.run(Cortex().process(real, real.conversation.create_conversation(), "what's on in the lounge?")).response
