"""NEXT_VERSION: everything planned in one list, what happened while you were out, "and yesterday?", a command and a question together."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core import guest
from app.core.siris import get_siris
from app.cortex import instant, later, mixed, plans, quick, recap, whenever
from app.cortex.clarify import Question
from app.cortex.orchestrator import Cortex
from app.cortex.quick import QuickPlan
from app.hub import homewatch
from app.main import app
from app.plugins.builtin.home_assistant import HomeAssistantDeleteAutomationTool
from app.plugins.builtin.later import HomeRecapTool
from tests.test_round_nine import _house as _nine
from tests.test_six_467 import _Fixed

NIGHTLY = "Turn the Lounge Lamp and Lounge Strip off every day at 11:00 pm"


def _house() -> tuple[Any, Any]:
    siris, ha = _nine()
    ha.rows.append({"entity_id": "automation.lounge", "state": "on", "attributes": {"id": "17", "friendly_name": NIGHTLY, "last_triggered": "2026-09-26T13:00:00+00:00"}})
    ha.deleted = []

    def delete(automation_id: str) -> dict[str, Any]:
        ha.deleted.append(automation_id)
        ha.rows[:] = [r for r in ha.rows if r["attributes"].get("id") != automation_id]
        return {"deleted": True, "automation_id": automation_id}

    ha.delete_automation = delete
    for tool in (HomeAssistantDeleteAutomationTool(ha), HomeRecapTool(siris)):
        siris.tools._tools[tool.name] = tool  # noqa: SLF001
    siris.state.set(plans.KEY, [{"id": "17", "what": NIGHTLY, "at": "2026-09-01T00:00:00+00:00"}])
    siris.state.set(f"{plans.KEY}:broken", [])
    siris.state.set(later.KEY, [])
    siris.state.set(homewatch.ME_KEY, "person.sam")
    return siris, ha


def _do(siris: Any, said: str) -> Any:
    found = quick.plan(siris, said)
    assert isinstance(found, QuickPlan), said
    return siris.run_tool(found.tool, found.arguments)


def _ask(siris: Any, text: str, talk: str | None = None) -> str | None:
    found = instant.match(siris, text, talk)
    assert found is not None, text
    return instant.answer(siris, found, siris.run_tool)[0]


def _ago(**d: float) -> datetime:
    return datetime.now(UTC) - timedelta(**d)


def _say(siris: Any, talk: str, text: str) -> Any:
    return asyncio.run(Cortex().process(siris, talk, text))


# ---- the list ----

def test_the_three_kinds_are_in_one_list(client: TestClient) -> None:
    siris, _ = _house()
    _do(siris, "turn the heater off in 30 minutes")
    _do(siris, "when Jo leaves turn off the kitchen light")
    rows = plans.everything(siris)
    assert [(r["kind"], r["what"]) for r in rows] == [("once", "Turn the Hallway Heater off"), ("when", "Turn the Kitchen Light off"), ("every", NIGHTLY)]
    said = str(_ask(siris, "what's planned?"))
    assert said.startswith("I'll turn the Hallway Heater off ") and "waiting to turn the Kitchen Light off when Jo Smith leaves" in said and "Home Assistant is set to turn the Lounge Lamp" in said
    assert {r["kind"] for r in siris.run_tool("planned_actions", {})} == {"once", "when", "every"}


def test_nothing_planned_says_what_you_could_say(client: TestClient) -> None:
    siris, ha = _house()
    ha.delete_automation("17")
    assert str(_ask(siris, "what's planned")).startswith("Nothing's planned.")


def test_automations_from_before_are_found_in_the_log(client: TestClient) -> None:
    siris, ha = _house()
    siris.state.set(plans.KEY, [])
    ha.create_automation = lambda alias, *a, **k: {"automation_id": "99001"}
    ha.rows.append({"entity_id": "automation.new", "state": "on", "attributes": {"id": "99001", "friendly_name": "Porch light at dusk"}})
    ha.rows.append({"entity_id": "automation.mine", "state": "on", "attributes": {"id": "5", "friendly_name": "One Sam made"}})
    siris.run_tool("home_assistant_create_automation", {"alias": "Porch light at dusk", "trigger": [{"platform": "sun", "event": "sunset"}],
                                                        "action": [{"service": "light.turn_on", "target": {"entity_id": "light.kitchen"}}]}, confirmed=True)
    whats = [e["what"] for e in plans.every(siris)]
    assert "Porch light at dusk" in whats and "One Sam made" not in whats
    siris.run_tool("home_assistant_delete_automation", {"automation_id": "99001"}, confirmed=True)
    assert "Porch light at dusk" not in [e["what"] for e in plans.every(siris)] and "99001" not in [e["id"] for e in siris.state.get(plans.KEY)]


@pytest.mark.parametrize("said", ["stop turning off the lounge lights every night", "stop turning off the lounge lights", "delete the automation that turns off the lounge lamp",
                                  "cancel turning the lounge lamp off every night"])
def test_stopping_something_that_happens_every_night_asks_first(client: TestClient, said: str) -> None:
    siris, ha = _house()
    asked = _say(siris, siris.conversation.create_conversation(), said)
    assert asked.pending_confirmation == ("home_assistant_delete_automation", {"automation_id": "17", "name": NIGHTLY}) and siris.llm.asked == 0 and ha.deleted == []


@pytest.mark.parametrize("said", ["cancel the heater timer", "don't turn the heater off", "cancel turning off the heater", "never mind the heater timer"])
def test_cancelling_something_waiting(client: TestClient, said: str) -> None:
    siris, _ = _house()
    _do(siris, "turn the heater off in 30 minutes")
    result = _say(siris, siris.conversation.create_conversation(), said)
    assert later.waiting(siris) == [] and "won't turn the Hallway Heater off" in result.response and siris.llm.asked == 0


@pytest.mark.parametrize("said", ["stop the music", "cancel my dentist appointment", "delete the email from Jo", "don't turn it off", "stop playing the lounge lamp", "remove the lights"])
def test_other_stopping_isnt_about_the_list(client: TestClient, said: str) -> None:
    siris, _ = _house()
    _do(siris, "turn the heater off in 30 minutes")
    found = plans.plan(siris, said)
    assert found is None


def test_two_that_fit_are_asked_about(client: TestClient) -> None:
    siris, _ = _house()
    _do(siris, "turn the heater off in 30 minutes")
    _do(siris, "turn the heater off when the hallway gets to 23")
    found = quick.plan(siris, "cancel turning the heater off")
    assert isinstance(found, Question) and "Which one: turn the Hallway Heater off " in found.text
    talk = siris.conversation.create_conversation()
    _say(siris, talk, "cancel turning the heater off")
    _say(siris, talk, "both")
    assert later.waiting(siris) == [] and whenever.waiting(siris) == []


def test_one_that_stopped_working_is_said_once_its_sure(client: TestClient) -> None:
    siris, ha = _house()
    row = next(r for r in ha.rows if r["entity_id"] == "automation.lounge")
    row["state"] = "unavailable"
    assert plans.check(siris) == [] and plans.check(siris) == [NIGHTLY]   # not while Home Assistant's starting up
    assert any(i["source"] == "standing" for i in siris.attention.list(limit=300))
    assert "isn't working" in str(_ask(siris, "what's planned"))
    good = ha.list_states
    ha.list_states = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down"))
    with pytest.raises(RuntimeError):
        plans.check(siris)
    assert any(i["source"] == "standing" for i in siris.attention.list(limit=300))
    ha.list_states = good
    row["state"] = "on"
    plans.check(siris)
    assert not any(i["source"] == "standing" for i in siris.attention.list(limit=300))


def test_sirisos_lists_pauses_and_removes(client: TestClient) -> None:
    siris, ha = _house()
    _do(siris, "turn the heater off in 30 minutes")
    app.dependency_overrides[get_siris] = lambda: siris
    try:
        rows = client.get("/siris/hub/v1/planned").json()["planned"]
        once = next(r["id"] for r in rows if r["kind"] == "once")
        assert [r["kind"] for r in client.delete(f"/siris/hub/v1/planned/{once}").json()["planned"]] == ["every"]
        assert client.delete(f"/siris/hub/v1/planned/{once}").status_code == 404
        client.put("/siris/hub/v1/planned/every:17", json={"on": False})
        assert ha.sent[-1][:3] == ("automation", "turn_off", "automation.lounge")
        assert client.put("/siris/hub/v1/planned/once:1", json={"on": False}).status_code == 404
        guest.set_mode(siris, True, 1)
        assert client.get("/siris/hub/v1/planned").json() == {"guest_mode": True, "planned": None}
        assert client.delete("/siris/hub/v1/planned/every:17").status_code == 403 and ha.deleted == []
        guest.set_mode(siris, False)
        assert client.delete("/siris/hub/v1/planned/every:17").json()["planned"] == [] and ha.deleted == ["17"]
    finally:
        guest.set_mode(siris, False)
        app.dependency_overrides.clear()


# ---- what happened ----

def _busy(ha: Any) -> None:
    ha.history.update({
        "person.sam": [(_ago(hours=30), "home"), (_ago(hours=8), "not_home"), (_ago(hours=5), "Work"), (_ago(hours=2), "home")],
        "person.jo": [(_ago(hours=30), "not_home"), (_ago(hours=4), "home")],
        "binary_sensor.front": [(_ago(hours=30), "off"), (_ago(hours=4), "on"), (_ago(hours=4, minutes=-1), "off"), (_ago(hours=3), "on"), (_ago(hours=2, minutes=30), "off"), (_ago(hours=1), "on"), (_ago(minutes=50), "off")],
        "binary_sensor.doorbell": [(_ago(hours=30), "off"), (_ago(hours=6), "on"), (_ago(hours=6, minutes=-0.2), "off")]})
    ha.rows.append({"entity_id": "binary_sensor.doorbell", "state": "off", "attributes": {"friendly_name": "Doorbell"}})


def test_what_happened_while_i_was_out(client: TestClient) -> None:
    siris, ha = _house()
    _busy(ha)
    ha.get_state("cover.garage")["state"] = "open"
    said = str(_ask(siris, "what happened while I was out?"))
    assert said.startswith("While you were out") and "Jo Smith got home at" in said and "Sam" not in said
    assert "the doorbell rang at" in said and "the Front Door opened twice, last at" in said and "(open for 31 minutes)" in said and "Open now: Garage Door." in said


def test_still_out_is_since_you_left_and_a_walk_to_the_bin_isnt_out(client: TestClient) -> None:
    siris, ha = _house()
    ha.history["person.sam"] = [(_ago(hours=30), "home"), (_ago(hours=3), "not_home")]
    assert str(_ask(siris, "what's happened since I left")).startswith("Since you left at ")
    ha.history["person.sam"] = [(_ago(hours=30), "home"), (_ago(hours=20), "not_home"), (_ago(hours=18), "home"), (_ago(minutes=20), "not_home"), (_ago(minutes=17), "home")]
    out = recap.last_out(siris, datetime.now(UTC))
    assert out is not None and timedelta(minutes=119) < out[1] - out[0] < timedelta(minutes=121)
    siris.state.set(homewatch.ME_KEY, None)   # nobody picked, and two people
    assert instant.match(siris, "what happened while I was out") is None


def test_the_recap_for_the_model(client: TestClient) -> None:
    siris, ha = _house()
    _busy(ha)
    out = siris.run_tool("home_recap", {})
    assert out["doors"][0]["times"] == 2 and len(out["bell"]) == 1 and out["from"].endswith(("+10:00", "+11:00"))
    with pytest.raises(ValueError, match="after the start"):
        siris.run_tool("home_recap", {"start": "2026-01-02T00:00", "end": "2026-01-01T00:00"})


# ---- leaning on what was said ----

def _heard(siris: Any, *said: str) -> str:
    talk = siris.conversation.create_conversation()
    for s in said:
        siris.conversation.add_message(talk, role="user", content=s)
    return talk


@pytest.mark.parametrize(("before", "then", "answer"), [
    (["is the kitchen light on?"], "and the bedroom light?", "The Bedroom Light is off."),
    (["is the kitchen light on?", "what about the bedroom light?"], "and the lounge lamp?", "The Lounge Lamp is on."),
    (["is the garage door open"], "how about the front door", "The Front Door is closed."),
])
def test_and_the_other_one(client: TestClient, before: list[str], then: str, answer: str) -> None:
    siris, _ = _house()
    assert _ask(siris, then, _heard(siris, *before, then)) == answer


def test_and_yesterday(client: TestClient) -> None:
    siris, _ = _house()
    talk = _heard(siris, "how many times did the front door open today", "and yesterday?")
    asked, there = instant.match(siris, "and yesterday?", talk), instant.match(siris, "how many times did the front door open yesterday")
    assert asked is not None and there is not None and asked.calls[0][1]["start"] == there.calls[0][1]["start"]
    assert instant.match(siris, "and yesterday?", _heard(siris, "tell me a joke", "and yesterday?")) is None


@pytest.mark.parametrize(("before", "then", "target"), [
    ("turn off the kitchen light", "and the lounge lamp", "light.lounge_lamp"), ("can you turn the kitchen light off please", "the lounge strip too", "light.lounge_strip"),
    ("dim the kitchen light to 20%", "same for the lounge lamp", "light.lounge_lamp"),
])
def test_and_that_one_too(client: TestClient, before: str, then: str, target: str) -> None:
    siris, _ = _house()
    found = quick.plan(siris, then, _heard(siris, before, then))
    first = quick.plan(siris, before)
    assert isinstance(found, QuickPlan) and isinstance(first, QuickPlan) and found.arguments["entity_id"] == target
    assert (found.arguments["service"], found.arguments.get("service_data")) == (first.arguments["service"], first.arguments.get("service_data"))


@pytest.mark.parametrize(("before", "then"), [("is the kitchen light on", "and the lounge lamp"), ("turn off the kitchen light", "and the lounge lamp?"), ("turn off the kitchen light at 11", "and the lounge lamp"),
                                              ("turn off the kitchen light", "and thanks"), ("turn off the kitchen light", "and tell me a joke")])
def test_what_isnt_a_second_command(client: TestClient, before: str, then: str) -> None:
    siris, _ = _house()
    assert quick.plan(siris, then, _heard(siris, before, then)) is None


# ---- a command and a question ----

def test_a_command_and_a_question_together(client: TestClient) -> None:
    siris, ha = _house()
    siris.tools._tools["weather_current"] = _Fixed("weather_current", {"temperature_c": 18.2, "conditions": "cloudy"})  # noqa: SLF001
    result = _say(siris, siris.conversation.create_conversation(), "Turn off the kitchen light and what's the weather?")
    assert result.response == "Done, the Kitchen Light is off. It's 18 °C outside and cloudy." and ha.get_state("light.kitchen")["state"] == "off" and siris.llm.asked == 0
    result = _say(siris, siris.conversation.create_conversation(), "What's the weather? Turn off the lounge lamp and the lounge strip.")
    assert "Lounge Lamp" in result.response and result.response.endswith("cloudy.") and ha.get_state("light.lounge_strip")["state"] == "off"


@pytest.mark.parametrize("said", ["unlock the front door and what's the time", "turn off the kitchen light and who won the footy", "remind me to ask mum and tell dad what's up",
                                  "is the kitchen light on and is the tv on", "turn off the kitchen light and turn off the tv"])
def test_what_isnt_both_is_left(client: TestClient, said: str) -> None:
    siris, ha = _house()
    assert mixed.plan(siris, said) is None and ha.sent == []


def test_a_question_that_cant_be_answered_doesnt_lose_the_command(client: TestClient) -> None:
    siris, ha = _house()
    siris.tools._tools["weather_current"] = _Fixed("weather_current", RuntimeError("down"))  # noqa: SLF001
    text = _say(siris, siris.conversation.create_conversation(), "turn off the kitchen light and what's the weather").response
    assert text.startswith("Done, the Kitchen Light is off.") and "couldn't find out" in text and ha.get_state("light.kitchen")["state"] == "off"
