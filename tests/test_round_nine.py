"""4.94.0: "when Sam gets home, turn on the light", what the house has been doing, and two questions at once."""

import asyncio
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.cortex import house_history, instant, later, quick, whenever
from app.cortex.orchestrator import Cortex
from app.cortex.clarify import Question
from app.cortex.quick import QuickPlan
from app.hub import homewatch
from app.plugins.builtin.home_assistant import HomeAssistantCreateAutomationTool, HomeHistoryTool
from app.plugins.builtin.later import CancelPlannedActionTool, DoLaterTool, PlannedActionsTool, WhenHappensTool
from tests.test_six_467 import _Fixed
from tests.test_spoken import _home

T0 = datetime(2026, 9, 27, 8, 0, tzinfo=UTC)   # 6 pm in Melbourne
MORE = {
    "person.sam": ("Sam", "not_home", {}), "person.jo": ("Jo Smith", "home", {}), "binary_sensor.front": ("Front Door", "off", {"device_class": "door"}),
    "sensor.wm_power": ("Washing Machine Power", "3", {"device_class": "power", "unit_of_measurement": "W"}),
    "sun.sun": ("Sun", "above_horizon", {"next_setting": (datetime.now(UTC) + timedelta(hours=3)).isoformat(), "next_rising": (datetime.now(UTC) + timedelta(hours=14)).isoformat()}),
}


def _between(points: list[Any], start: datetime, end: datetime | None) -> list[Any]:
    """As Home Assistant answers: what it already was at the start comes first."""
    before = [(start, p[1]) for p in points if p[0] < start][-1:]
    return before + [p for p in points if p[0] >= start and (end is None or p[0] <= end)]


def _house() -> tuple[Any, Any]:
    siris, ha = _home()
    for entity, (name, state, more) in MORE.items():
        ha.rows.append({"entity_id": entity, "state": state, "attributes": {"friendly_name": name, **more}, "last_changed": T0.isoformat()})
    ha.history = {}
    ha.get_history_many = lambda ids, start, end=None: {i: _between(ha.history.get(i, []), start, end) for i in ids}
    ha.render_template = lambda t: "not json"
    for tool in (WhenHappensTool(siris), DoLaterTool(siris), PlannedActionsTool(siris), CancelPlannedActionTool(siris), HomeAssistantCreateAutomationTool(ha), HomeHistoryTool(ha, siris.settings.timezone)):
        siris.tools._tools[tool.name] = tool  # noqa: SLF001
    siris.state.set(whenever.KEY, [])
    siris.state.set(house_history._ROOMS_KEY, {})  # noqa: SLF001
    return siris, ha


def _set(siris: Any, said: str, now: datetime = T0) -> dict[str, Any]:
    """Say it, and set it up at `now`."""
    found = quick.plan(siris, said)
    assert isinstance(found, QuickPlan) and found.tool == "when_happens", (said, found)
    a = dict(found.arguments)
    test = {k: a.get(v) for k, v in {"entities": "entities", "is": "to_state", "not": "not_state", "above": "above", "below": "below", "attribute": "attribute",
                                     "for": "minutes", "any": "any_of", "edge": "next_time"}.items()}
    return whenever.add(siris, test, a["when"], a.get("do") or [], a.get("tell") or "", a.get("what") or "", now=now)


def _told(siris: Any) -> dict[str, dict[str, Any]]:
    return {i["title"]: i for i in siris.attention.list(limit=300) if i["source"] == "later"}


# ---- when this happens ----

@pytest.mark.parametrize(("said", "message"), [
    ("when Sam gets home, turn on the kitchen light", "Okay, I'll turn the Kitchen Light on when Sam gets home."),
    ("turn off the heater when the hallway gets to 21", "Okay, I'll turn the Hallway Heater off when the hallway gets up to 21°."),
    ("tell me when the washing machine finishes", "Okay, I'll tell you when the washing machine finishes."),
    ("remind me to hang the washing out when the washing machine is done", "Okay, I'll remind you to hang the washing out when the washing machine finishes."),
    ("let me know when the front door opens", "Okay, I'll tell you when the Front Door opens."),
    ("if the garage door is open for 10 minutes, tell me", "Okay, I'll tell you when the Garage Door has been open for 10 minutes."),
    ("tell me if the bedroom drops below 16", "Okay, I'll tell you when the bedroom gets down to 16°."),
    ("when everyone's out turn off the kitchen light", "Okay, I'll turn the Kitchen Light off when nobody's home."),
    ("tell me when somebody gets home", "Okay, I'll tell you when someone gets home."),
    ("turn the kitchen light on as soon as Jo leaves", "Okay, I'll turn the Kitchen Light on when Jo Smith leaves."),
])
def test_what_to_wait_for_is_said_back(client: TestClient, said: str, message: str) -> None:
    siris, _ = _house()
    assert _set(siris, said)["message"] == message


@pytest.mark.parametrize("said", [
    "unlock the front door when Sam gets home",      # it needs an OK at the time
    "tell me if the garage door is open",            # now, not next time
    "when is my dentist appointment", "when did you turn on", "tell me when Alex gets home", "when the moon turns blue, turn on the kitchen light",
    "when Sam gets home, order a pizza", "let me know when I get home",   # two people, and nothing says which is "I"
])
def test_what_isnt_understood_in_full_is_the_models(client: TestClient, said: str) -> None:
    siris, _ = _house()
    found = quick.plan(siris, said)
    assert not isinstance(found, QuickPlan) or found.tool != "when_happens"


def test_it_happens_once_the_next_time(client: TestClient) -> None:
    siris, ha = _house()
    _set(siris, "when Sam gets home, turn off the kitchen light")
    assert whenever.check(siris, T0 + timedelta(seconds=15)) == [] and ha.sent == []
    ha.get_state("person.sam")["state"] = "home"
    done = whenever.check(siris, T0 + timedelta(seconds=30))
    assert [d["ok"] for d in done] == [True] and ha.sent == [("light", "turn_off", "light.kitchen", {})] and whenever.waiting(siris) == []
    assert whenever.check(siris, T0 + timedelta(seconds=45)) == [] and len(ha.sent) == 1


def test_already_home_is_the_next_time_and_a_restart_isnt_it(client: TestClient) -> None:
    siris, ha = _house()
    jo = ha.get_state("person.jo")
    _set(siris, "when Jo gets home, turn off the kitchen light")
    for i, state in enumerate(("home", "unavailable", "unknown", "home"), 1):   # Home Assistant restarting
        jo["state"], jo["last_changed"] = state, (T0 + timedelta(minutes=i)).isoformat()
        assert whenever.check(siris, T0 + timedelta(minutes=i)) == [], state
    jo["state"] = "Work"
    assert whenever.check(siris, T0 + timedelta(minutes=5)) == []
    jo["state"] = "home"
    assert len(whenever.check(siris, T0 + timedelta(minutes=6))) == 1


def test_someone_getting_home_counts_with_others_home(client: TestClient) -> None:
    siris, ha = _house()   # Jo is home, Sam isn't
    _set(siris, "tell me when someone gets home")
    assert whenever.check(siris, T0 + timedelta(minutes=1)) == []
    ha.get_state("person.jo")["state"] = "unavailable"
    assert whenever.check(siris, T0 + timedelta(minutes=2)) == []
    ha.get_state("person.jo")["state"] = "home"
    assert whenever.check(siris, T0 + timedelta(minutes=3)) == []
    ha.get_state("person.jo")["state"], ha.get_state("person.sam")["state"] = "unknown", "home"
    assert len(whenever.check(siris, T0 + timedelta(minutes=4))) == 1 and whenever.waiting(siris) == []


def test_a_door_that_opened_and_shut_between_two_looks(client: TestClient) -> None:
    siris, ha = _house()
    _set(siris, "tell me when the front door opens")
    door = ha.get_state("binary_sensor.front")
    door["last_changed"] = (T0 + timedelta(seconds=9)).isoformat()
    ha.history["binary_sensor.front"] = [(T0 + timedelta(seconds=5), "on"), (T0 + timedelta(seconds=9), "off")]
    assert len(whenever.check(siris, T0 + timedelta(seconds=15))) == 1 and "The Front Door has opened" in _told(siris)


def test_a_machine_has_to_have_been_running(client: TestClient) -> None:
    siris, ha = _house()
    power = ha.get_state("sensor.wm_power")
    _set(siris, "tell me when the washing machine finishes")
    steps = [("3", 0), ("450", 0), ("2", 0), ("300", 0), ("1", 0), ("1", 0), ("1", 1)]   # idle, on, a pause of a minute, on, done
    for i, (watts, fires) in enumerate(steps, 1):
        power["state"] = watts
        assert len(whenever.check(siris, T0 + timedelta(minutes=i))) == fires, (i, watts)


def test_open_for_a_while_counts_from_when_it_opened(client: TestClient) -> None:
    siris, ha = _house()
    garage = ha.get_state("cover.garage")
    garage.update(state="open", last_changed=(T0 - timedelta(minutes=6)).isoformat())
    _set(siris, "tell me if the garage door is open for 10 minutes")
    assert whenever.check(siris, T0 + timedelta(minutes=3)) == [] and len(whenever.check(siris, T0 + timedelta(minutes=4))) == 1


def test_a_number_already_there_is_said_and_nothing_is_set(client: TestClient) -> None:
    siris, _ = _house()
    out = _set(siris, "tell me when the bedroom goes below 22")
    assert out["set"] is False and "it's 19.5 now" in out["message"] and whenever.waiting(siris) == []


def test_what_happened_while_it_was_off_isnt_done_late(client: TestClient) -> None:
    siris, ha = _house()
    _set(siris, "when Sam gets home, turn off the kitchen light")
    _set(siris, "tell me when Sam gets home")
    ha.get_state("person.sam").update(state="home", last_changed=(T0 + timedelta(hours=1)).isoformat())
    done = whenever.check(siris, T0 + timedelta(hours=5))
    assert [d["ok"] for d in done] == [False, True] and ha.sent == []
    told = _told(siris)
    assert "so I left it" in told["I didn't turn the Kitchen Light off"]["body"] and told["Sam is home"]["body"] == "That was at 7:00 pm."


def test_after_a_week_it_stops_waiting_and_says_so(client: TestClient) -> None:
    siris, ha = _house()
    _set(siris, "when Sam gets home, turn off the kitchen light")
    assert whenever.check(siris, T0 + timedelta(days=7, minutes=1)) == [] and whenever.waiting(siris) == [] and ha.sent == []
    assert "I've stopped waiting to turn the Kitchen Light off when Sam gets home" in _told(siris)


def test_home_assistant_being_away_changes_nothing(client: TestClient) -> None:
    siris, ha = _house()
    _set(siris, "tell me when Sam gets home")
    good = ha.get_state_or_none
    ha.get_state_or_none = lambda e: (_ for _ in ()).throw(RuntimeError("down"))
    before = whenever.waiting(siris)
    assert whenever.check(siris, T0 + timedelta(minutes=1)) == [] and whenever.waiting(siris) == before
    ha.get_state_or_none = good


def test_its_listed_cancelled_and_undone_with_the_things_for_later(client: TestClient) -> None:
    siris, _ = _house()
    asyncio.run(Cortex().process(siris, siris.conversation.create_conversation(), "when Sam gets home turn off the kitchen light"))
    row = siris.run_tool("planned_actions", {})[0]
    assert row["what"] == "Turn the Kitchen Light off" and row["when"] == "when Sam gets home" and siris.llm.asked == 0
    assert "won't turn the Kitchen Light off when Sam gets home" in siris.run_tool("cancel_planned_action", {"which": "kitchen light"})["message"]
    assert whenever.waiting(siris) == [] and later.waiting(siris) == []


def test_the_tool_refuses_what_it_shouldnt_do(client: TestClient) -> None:
    siris, _ = _house()
    lock = {"tool": "home_assistant_call_service", "arguments": {"domain": "lock", "service": "unlock", "entity_id": "lock.front"}}
    for args, why in (({"do": [lock], "to_state": ["home"]}, "needs your OK"), ({"tell": "Hi"}, "what to wait for"), ({"to_state": ["home"]}, "what to do then"),
                      ({"entities": ["person.nobody"], "to_state": "home", "tell": "Hi"}, "nothing called person.nobody")):
        with pytest.raises(ValueError, match=why):
            siris.run_tool("when_happens", {"entities": ["person.sam"], "when": "Sam gets home", **args})


def test_when_i_get_home_is_the_person_sirisos_follows(client: TestClient) -> None:
    siris, ha = _house()
    siris.state.set(homewatch.ME_KEY, "person.sam")
    assert _set(siris, "when I get home turn on the kitchen light")["message"] == "Okay, I'll turn the Kitchen Light on when you get home."
    assert _set(siris, "remind me to check the mail when I leave")["message"] == "Okay, I'll remind you to check the mail when you leave."
    ha.history["person.sam"] = [(_ago(days=2), "home"), (_ago(hours=2), "not_home")]
    assert str(_ask(siris, "what time did I leave")).startswith("You left ")
    siris.state.set(homewatch.ME_KEY, None)
    siris._home_assistant_client = ha  # noqa: SLF001
    homewatch.whereabouts(siris, "person.nobody")
    assert siris.state.get(homewatch.ME_KEY) is None
    homewatch.whereabouts(siris, "person.jo")
    assert siris.state.get(homewatch.ME_KEY) == "person.jo"
    siris.state.set(homewatch.ME_KEY, None)


# ---- every time ----

@pytest.mark.parametrize(("said", "trigger", "condition"), [
    ("whenever Sam gets home, turn on the kitchen light", {"platform": "state", "entity_id": "person.sam", "to": "home", "not_from": ["unavailable", "unknown"]}, None),
    ("turn on the kitchen light every weekday at 6:30 am", {"platform": "time", "at": "06:30:00"}, ["mon", "tue", "wed", "thu", "fri"]),
    ("every night at 11 turn on the kitchen light", {"platform": "time", "at": "23:00:00"}, None),
    ("turn on the kitchen light at sunset every Friday", {"platform": "sun", "event": "sunset"}, ["fri"]),
])
def test_every_time_is_an_automation_and_is_asked_about(client: TestClient, said: str, trigger: dict, condition: list | None) -> None:
    siris, _ = _house()
    found = quick.plan(siris, said)
    assert isinstance(found, QuickPlan) and found.tool == "home_assistant_create_automation" and found.arguments["trigger"] == [trigger]
    assert found.arguments["action"] == [{"service": "light.turn_on", "target": {"entity_id": "light.kitchen"}}]
    assert (found.arguments.get("condition") or [{}])[0].get("weekday") == condition
    asked = asyncio.run(Cortex().process(siris, siris.conversation.create_conversation(), said))
    assert asked.pending_confirmation is not None and siris.llm.asked == 0


def test_every_day_at_seven_could_be_two_times(client: TestClient) -> None:
    siris, _ = _house()
    found = quick.plan(siris, "turn on the kitchen light every day at 7")   # asked, since NEXT_VERSION
    assert isinstance(found, Question) and [o.arguments["trigger"][0]["at"] for o in found.options] == ["07:00:00", "19:00:00"]
    assert quick.plan(siris, "every night at 11 open the garage door") is None


def test_at_sunset_is_the_next_one(client: TestClient) -> None:
    siris, _ = _house()
    found = quick.plan(siris, "turn on the kitchen light at sunset")
    assert isinstance(found, QuickPlan) and found.tool == "do_later" and found.arguments["at"] == MORE["sun.sun"][2]["next_setting"]
    assert str(found.reply).endswith("at sunset.")


# ---- what it's been doing ----

def _ask(siris: Any, text: str) -> str | None:
    found = instant.match(siris, text)
    assert found is not None, text
    return instant.answer(siris, found, siris.run_tool)[0]


def _ago(**d: float) -> datetime:
    return datetime.now(UTC) - timedelta(**d)


def test_when_it_last_happened_and_for_how_long(client: TestClient) -> None:
    siris, ha = _house()
    ha.history["binary_sensor.front"] = [(_ago(days=9), "off"), (_ago(days=3), "on"), (_ago(days=3, minutes=-5), "off"), (_ago(hours=30), "unavailable"), (_ago(hours=29), "off")]
    opened = _ago(days=3).astimezone(house_history.clock.get_zone(siris.settings.timezone))
    assert _ask(siris, "when did the front door last open?") == f"The Front Door last opened last {opened:%A} at {instant._clock(opened)}."  # noqa: SLF001
    ha.history["climate.hall"] = [(_ago(days=2), "off"), (_ago(hours=2, minutes=10), "heat")]
    assert str(_ask(siris, "how long has the heater been on")).startswith("The Hallway Heater has been on for 2 hours 10 min, since ")
    assert _ask(siris, "how long has the heater been off") == "The Hallway Heater is on at the moment."
    ha.history["person.sam"] = [(_ago(days=2), "home"), (_ago(minutes=45), "not_home")]
    assert str(_ask(siris, "how long has Sam been out")).startswith("Sam has been out for 45 minutes, since ")
    assert str(_ask(siris, "what time did Sam leave")).startswith("Sam left ") and "can't see Sam getting home" in str(_ask(siris, "what time did Sam get home"))
    ha.history["light.kitchen"] = [(_ago(days=9.9), "on")]
    assert _ask(siris, "how long has the kitchen light been on") == "The Kitchen Light has been on for at least 10 days."


def test_did_i_leave_it_on_offers_to_turn_it_off(client: TestClient) -> None:
    siris, ha = _house()
    ha.history["light.kitchen"] = [(_ago(days=1), "off"), (_ago(minutes=20), "on")]
    talk = siris.conversation.create_conversation()

    def say(text: str) -> str:
        return asyncio.run(Cortex().process(siris, talk, text)).response or ""

    first = say("did I leave the kitchen light on?")
    assert first.startswith("Yes, the Kitchen Light is on, since ") and first.endswith("Shall I turn it off?")
    assert say("yes please") == "Done, the Kitchen Light is off." and ha.get_state("light.kitchen")["state"] == "off" and siris.llm.asked == 0
    assert _ask(siris, "did I leave the kitchen light on") == "No, the Kitchen Light is off."


def test_how_cold_it_got_and_how_often_it_opened(client: TestClient) -> None:
    siris, ha = _house()
    start, _, _ = house_history._span(siris, "last night")  # noqa: SLF001
    ha.history["sensor.bedroom_temp"] = [(start + timedelta(hours=1), "18.4"), (start + timedelta(hours=9), "14.2"), (start + timedelta(hours=10), "unavailable"), (start + timedelta(hours=11), "16")]
    if datetime.now(UTC) > start + timedelta(hours=12):
        assert _ask(siris, "how cold did the bedroom get last night") == "The bedroom got down to 14.2°C last night, at 5 am."
    day, _, _ = house_history._span(siris, "yesterday")  # noqa: SLF001
    ha.history["binary_sensor.front"] = [(day, "off"), *((day + timedelta(hours=h, minutes=m), s) for h in (9, 15) for m, s in ((0, "on"), (2, "off")))]
    assert _ask(siris, "how many times did the front door open yesterday") == "The Front Door opened twice yesterday."
    assert _ask(siris, "how long was the front door open yesterday") == "The Front Door was open for 4 minutes yesterday."


def test_the_tool_adds_it_up_for_the_model(client: TestClient) -> None:
    siris, ha = _house()
    ha.history["light.kitchen"] = [(_ago(hours=20), "off"), (_ago(hours=3), "on"), (_ago(hours=2), "off"), (_ago(minutes=30), "on")]
    out = siris.run_tool("home_history", {"entity_id": "kitchen light"})
    assert out["states"]["on"]["times"] == 2 and out["states"]["on"]["minutes"] == 90 and out["now"] == "on"
    with pytest.raises(ValueError, match="no one thing called"):
        siris.run_tool("home_history", {"entity_id": "moon base"})
    with pytest.raises(ValueError, match="after the start"):
        siris.run_tool("home_history", {"entity_id": "light.kitchen", "start": "2026-01-02T00:00", "end": "2026-01-01T00:00"})


# ---- a room, locking up, two at once ----

def test_a_room_goes_by_home_assistants_own_rooms(client: TestClient) -> None:
    siris, ha = _house()
    assert _ask(siris, "what's on in the lounge") == "In the lounge: the Lounge Lamp, the Lounge Strip and the Lounge TV."
    ha.render_template = lambda t: '{"Snug": ["light.lounge_lamp", "cover.lounge"], "Kitchen": ["light.kitchen"]}'
    siris.state.set(house_history._ROOMS_KEY, {})  # noqa: SLF001
    assert _ask(siris, "what's on in the snug") == "In the snug: the Lounge Lamp."
    found = quick.plan(siris, "turn everything off in the snug")
    assert isinstance(found, later.Several) and [s.arguments["entity_id"] for s in found.steps] == ["light.lounge_lamp"] and found.reply == "Done, the Lounge Lamp is off."
    assert instant.match(siris, "what's on in the cellar") is None and quick.plan(siris, "turn everything off in the cellar") is None


def test_lock_up_names_what_it_will_lock(client: TestClient) -> None:
    siris, ha = _house()
    assert quick.plan(siris, "lock up") is None   # it's locked: app/cortex/instant.py says how things are
    ha.get_state("lock.front")["state"], ha.get_state("cover.garage")["state"] = "unlocked", "open"
    asked = asyncio.run(Cortex().process(siris, siris.conversation.create_conversation(), "lock up"))
    assert asked.pending_confirmation == ("home_assistant_call_service", {"domain": "lock", "service": "lock", "entity_id": "lock.front"})
    assert "Still open: Garage Door." in str(quick.plan(siris, "lock the house").reply)  # type: ignore[union-attr]


def test_two_questions_at_once(client: TestClient) -> None:
    siris, _ = _house()
    siris.tools._tools["weather_current"] = _Fixed("weather_current", {"temperature_c": 18.2, "conditions": "cloudy"})  # noqa: SLF001
    said = _ask(siris, "what's the weather and is the kitchen light on")
    assert said == "It's 18 °C outside and cloudy. The Kitchen Light is on."
    assert str(_ask(siris, "what's the time and the date")).count(".") >= 2
    assert instant.match(siris, "what's the weather and who won the football") is None


def test_tell_me_if_is_about_now(client: TestClient) -> None:
    siris, _ = _house()
    assert _ask(siris, "tell me if the garage door is open") == "The Garage Door is closed."


def test_what_can_you_do_lists_only_what_is_set_up(client: TestClient) -> None:
    siris, _ = _house()
    hers = siris.tools._tools  # noqa: SLF001
    said = str(_ask(siris, "what can you do?"))
    assert "**The house:**" in said and "**Doing something when something happens:**" in said
    for name in ("email_search", "email_list_unread"):
        hers.pop(name, None)
    assert "**Email:**" not in str(_ask(siris, "help"))


def test_the_span_of_a_day(client: TestClient) -> None:
    siris, _ = _house()
    start, end, _ = house_history._span(siris, "yesterday")  # noqa: SLF001
    assert end.date() - start.date() == timedelta(days=1) and start.hour == end.hour == 0 and isinstance(start.date(), date)
