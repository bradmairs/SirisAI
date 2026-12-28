"""NEXT_VERSION: rooms in use, before the alarm, "if it gets below 15 tonight", bills paid, and what went to the model."""

import asyncio
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.cortex import anchored, clarify, later, owing, quick, whenever
from app.cortex.orchestrator import Cortex
from app.db.models import Bill
from app.learning import to_model
from app.plugins.builtin.later import WhenHappensTool
from tests.test_round_twelve import _Model
from tests.test_round_twenty import _state
from tests.test_round_twenty import home as home  # noqa: F401 - the fixture
from tests.test_round_twentythree import ask as ask  # noqa: F401 - the fixture


def _ago(minutes: float) -> str:
    return (datetime.now(UTC) - timedelta(minutes=minutes)).isoformat()


@pytest.fixture
def house(ask: Any, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    siris, rows = ask.siris, ask.siris.house.rows
    for e in [e for e in rows if e.startswith(("light.", "media_player.", "binary_sensor.", "climate."))]:
        del rows[e]
    for name in ("Kitchen", "Study", "Lounge", "Bedroom"):
        rows[f"light.{name.lower()}"] = _state(f"light.{name.lower()}", "on", f"{name} Light", supported_color_modes=["brightness"], brightness=128)
    rows["binary_sensor.kitchen_motion"] = _state("binary_sensor.kitchen_motion", "off", "Kitchen Motion", device_class="motion") | {"last_changed": _ago(40)}
    rows["binary_sensor.study_presence"] = _state("binary_sensor.study_presence", "on", "Study Presence", device_class="occupancy") | {"last_changed": _ago(90)}
    rows["binary_sensor.lounge_motion"] = _state("binary_sensor.lounge_motion", "off", "Lounge Motion", device_class="motion") | {"last_changed": _ago(6)}
    rows["switch.heater"] = _state("switch.heater", "off", "Space Heater")
    rows["sensor.study_temperature"] = _state("sensor.study_temperature", "20", "Study Temperature", device_class="temperature", unit_of_measurement="°C")
    rows["weather.home"] = _state("weather.home", "cloudy", "Home", temperature=18.0)
    at = datetime.now(UTC).isoformat()
    siris.state.set("home:rooms", {"at": at, "rooms": {"Kitchen": ["light.kitchen", "binary_sensor.kitchen_motion"], "Study": ["light.study", "binary_sensor.study_presence", "switch.heater", "sensor.study_temperature"],
                                                       "Lounge": ["light.lounge", "binary_sensor.lounge_motion"], "Bedroom": ["light.bedroom"]}})
    siris.state.set("home:floors", {"at": at, "floors": {"Upstairs": ["Study", "Bedroom"], "Downstairs": ["Kitchen", "Lounge"]}})
    ask.give("home_assistant_list_entities", [])
    ask.give("home_assistant_get_state", {})
    siris.tools._tools["when_happens"] = WhenHappensTool(siris)  # noqa: SLF001
    monkeypatch.setattr(whenever, "_client", lambda s: s._home_assistant_client)  # noqa: SLF001
    yield ask
    siris.state.set("home:rooms", None)
    siris.state.set("home:floors", None)


def _plan(h: Any, said: str) -> Any:
    return quick.plan(h.siris, said)


# ---- rooms ----

def test_only_empty_rooms_go_dark(house: Any) -> None:
    for said in ("turn off the lights in empty rooms", "turn off the lights I'm not using", "turn off all the lights where nobody is"):
        found = _plan(house, said)
        assert found.arguments["entity_id"] == "light.kitchen", said
        assert found.reply == "Done, the lights are off in the Kitchen. I left the Bedroom alone, since nothing there can tell if it's empty."
    house.siris.house.rows["light.kitchen"]["state"] = "off"
    assert _plan(house, "turn off the lights in empty rooms") is None
    assert house("turn off the lights in empty rooms") == "No lights are on in empty rooms. I can't tell about the Bedroom."


def test_who_is_where(house: Any) -> None:
    assert house("is anyone in the study?") == "Yes, there's someone in the study."
    assert house("is the kitchen empty?") == "Yes: the last movement in the kitchen was 40 minutes ago."
    assert house("is anyone in the lounge?") == "Maybe: the last movement in the lounge was 6 minutes ago."
    assert house("is anyone upstairs?") == "Yes, there's someone upstairs."
    assert house("is anyone in the bedroom?") == "I can't tell: there's no motion or presence sensor in the bedroom."
    assert house("which rooms are empty?") == "Kitchen: no movement for at least 15 minutes."
    assert house("is anyone in the shed?") is None and "sensor" not in str(house("is anyone home?"))


def test_music_counts_as_someone_there(house: Any) -> None:
    house.siris.house.rows["media_player.kitchen"] = _state("media_player.kitchen", "playing", "Kitchen Speaker")
    kept = house.siris.state.get("home:rooms")
    kept["rooms"]["Kitchen"].append("media_player.kitchen")
    house.siris.state.set("home:rooms", kept)
    assert _plan(house, "turn off the lights in empty rooms") is None


def test_no_sensors_is_said(house: Any) -> None:
    for e in [e for e in house.siris.house.rows if e.startswith("binary_sensor.")]:
        del house.siris.house.rows[e]
    assert _plan(house, "turn off the lights in empty rooms") is None
    assert str(house("turn off the lights in empty rooms")).startswith("I can't tell which rooms are empty.")


def test_a_floor_is_its_rooms(house: Any) -> None:
    found = _plan(house, "turn off everything upstairs")
    assert isinstance(found, later.Several) and set(found.steps[0].arguments["entity_id"]) == {"light.study", "light.bedroom"}
    assert house("what's on upstairs?") == "Upstairs: the Study Light and the Bedroom Light."
    assert house("what can you do in the study?").startswith("In the study, lights: Study Light; switches: Space Heater.")


def test_too_dark_with_lights_on_asks_where(house: Any) -> None:
    found = _plan(house, "it's too dark in here")
    assert isinstance(found, clarify.Question) and len(found.options) == 4 and found.options[0].arguments["service_data"]["brightness_pct"] == 75


# ---- before the alarm, after sunset ----

NOW = datetime(2026, 12, 8, 23, 0, tzinfo=UTC)   # 10 am in Melbourne


@pytest.fixture
def morning(house: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    from app.plugins.builtin.reminders import SetReminderTool

    siris = house.siris
    siris.tools._tools["set_reminder"] = SetReminderTool(siris.reminders, siris.settings.timezone)  # noqa: SLF001
    house.give("change_reminder", {})
    for r in siris.reminders.list_pending():
        siris.reminders.cancel(r["id"])
    row = siris.reminders.create("Alarm", datetime(2026, 12, 9, 19, 30, tzinfo=UTC))   # 6:30 am
    siris.house.rows["sun.sun"] = {"entity_id": "sun.sun", "state": "above_horizon", "attributes": {"next_setting": "2026-12-09T09:30:00+00:00", "next_rising": "2026-12-09T18:50:00+00:00"}}
    yield house
    siris.reminders.cancel(row["id"])


def _at(h: Any, said: str) -> Any:
    return anchored.plan(h.siris, said, lambda t: quick._single(h.siris, t), NOW)  # noqa: SLF001


def test_before_the_alarm(morning: Any) -> None:
    found = _at(morning, "turn on the space heater 30 minutes before I wake up")
    assert found.arguments["at"] == "2026-12-09T19:00:00+00:00" and found.reply == "Okay, I'll turn the Space Heater on tomorrow at 6:00 am, 30 minutes before your alarm."
    assert _at(morning, "when my alarm goes off, turn on the kitchen light").arguments["at"] == "2026-12-09T19:30:00+00:00"
    assert _at(morning, "turn off the kitchen light an hour after sunset").arguments["at"] == "2026-12-09T10:30:00+00:00"
    for said in ("turn off the kitchen light an hour before breakfast", "remind me an hour before my alarm", "turn on the kitchen light 30 minutes before my alarm every day", "turn on the banana 5 minutes before sunset"):
        assert _at(morning, said) is None, said


def test_the_alarm_moves(morning: Any) -> None:
    found = anchored.shift(morning.siris, "wake me up 30 minutes earlier tomorrow", NOW)
    assert found.arguments["at"].startswith("2026-12-10T06:00") and "your alarm's moved" in found.reply
    assert anchored.shift(morning.siris, "make my alarm half an hour later", NOW).arguments["at"].startswith("2026-12-10T07:00")
    assert anchored.shift(morning.siris, "wake me up 30 minutes earlier today", NOW) is None


def test_before_something_in_the_calendar(morning: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    events = [{"summary": "Standup", "start": "2026-12-10T09:00:00+11:00", "end": "2026-12-10T09:30:00+11:00", "location": None}]
    monkeypatch.setattr(morning.siris, "calendar", type("C", (), {"events_between": lambda self, a, b: events})(), raising=False)
    found = _at(morning, "wake me an hour before my first meeting tomorrow")
    assert found.arguments == {"message": "Time to wake up", "at": "2026-12-10T08:00"} and "an hour before Standup" in found.reply


def test_no_alarm_is_said(house: Any) -> None:
    for r in house.siris.reminders.list_pending():
        house.siris.reminders.cancel(r["id"])
    assert str(house("turn on the space heater 30 minutes before I wake up")).startswith("You haven't set an alarm with me")


# ---- when something happens ----

def _when(h: Any, said: str) -> Any:
    return whenever.plan(h.siris, said, lambda t: quick._single(h.siris, t))  # noqa: SLF001


def test_if_it_gets_cold_tonight(house: Any) -> None:
    found = _when(house, "turn the space heater on if it gets below 15 tonight").arguments
    assert found["entities"] == ["sensor.study_temperature"] and found["below"] == 15 and found["until"][11:16] == "06:00"
    outside = _when(house, "tell me if it drops below 5 outside").arguments
    assert outside["entities"] == ["weather.home"] and outside["attribute"] == "temperature" and outside["tell"] == "It is down to 5° outside"
    assert _when(house, "tell me when it gets below 5") is None   # where?


def test_rain_places_and_word_order(house: Any) -> None:
    assert _when(house, "tell me if it starts raining").arguments["to_state"][0] == "rainy"
    assert _when(house, "tell me when it stops raining").arguments["not_state"][0] == "rainy"
    left = _when(house, "tell me when Jo leaves work").arguments
    assert left["entities"] == ["person.jo"] and left["not_state"] == ["Work"] and left["when"] == "Jo leaves Work"
    assert _when(house, "remind me when Jo gets home to feed the cat").arguments["tell"] == "Reminder: feed the cat"
    house.siris.house.rows["sensor.washing_machine_power"] = _state("sensor.washing_machine_power", "300", "Washing Machine Power", device_class="power", unit_of_measurement="W")
    assert _when(house, "remind me to take the washing out when it finishes").arguments["when"] == "the washing machine finishes"


def test_it_stops_waiting_when_its_said(house: Any) -> None:
    siris, now = house.siris, datetime.now(UTC)
    test = {"entities": ["sensor.study_temperature"], "below": 15.0}
    entry = whenever.add(siris, test, "it's cold", [], "Cold", now=now, until=(now + timedelta(hours=2)).isoformat())
    kept = next(e for e in whenever.waiting(siris) if e["id"] == entry["id"])
    assert abs(datetime.fromisoformat(kept["until"]) - now - timedelta(hours=2)) < timedelta(seconds=1) and "up to" in entry["message"]
    whenever.check(siris, now + timedelta(hours=3))
    assert not any(e["id"] == entry["id"] for e in whenever.waiting(siris))
    with pytest.raises(ValueError, match="gone"):
        whenever.add(siris, test, "it's cold", [], "Cold", now=now, until=(now - timedelta(hours=1)).isoformat())


# ---- bills ----

@pytest.fixture
def bills(house: Any) -> Any:
    from sqlalchemy import delete

    from app.plugins.builtin.life import BillPaidTool, BillsUpcomingTool

    siris, today = house.siris, date.today()
    with siris.conversation._session_factory() as s:  # noqa: SLF001
        s.execute(delete(Bill))
        s.add(Bill(message_id="r25a", kind="bill_due", service="City Power", subject="Your bill", amount=212.4, currency="$", due_date=(today + timedelta(days=3)).isoformat()))
        s.add(Bill(message_id="r25b", kind="bill_due", service="Rates", subject="Rates", amount=None, currency="$", due_date=(today + timedelta(days=5)).isoformat()))
        s.commit()
    for tool in (BillPaidTool(siris), BillsUpcomingTool(siris)):
        siris.tools._tools[tool.name] = tool  # noqa: SLF001
    yield house
    with siris.conversation._session_factory() as s:  # noqa: SLF001
        s.execute(delete(Bill))
        s.commit()


def _say(siris: Any, said: str) -> str:
    siris.llm = _Model()
    result = asyncio.run(Cortex().process(siris, siris.conversation.create_conversation(), said, use_planner=True, use_context=False))
    assert not siris.llm.sent, said
    return str(result.response)


def test_paying_a_bill_is_kept(bills: Any) -> None:
    siris = bills.siris
    assert str(_say(siris, "did I pay the power bill?")).startswith("Not that you've told me: City Power, $212.40, due ")
    assert _say(siris, "I paid the power bill") == "Okay, City Power, $212.40 is marked as paid."
    assert _say(siris, "have I paid the electricity bill?") == "Yes, you've marked City Power, $212.40, as paid."
    assert _say(siris, "which bills have I paid?") == "City Power $212.40." and "Rates" in _say(siris, "which bills are unpaid?")
    assert _say(siris, "I haven't paid the power bill") == "Okay, City Power, $212.40 is back on the list."
    assert _say(siris, "pay the power bill").startswith("I can't pay bills. City Power is $212.40, due ")
    assert owing.command(siris, "I paid the gas bill") is None and owing.command(siris, "I paid the rent") is None


# ---- the shopping ----

def test_bought_things_are_ticked(house: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    house.give("home_assistant_complete_todo_item", {})
    monkeypatch.setattr("app.cortex.jot.the_list", lambda s, n: ("todo.shopping", "Shopping"))
    monkeypatch.setattr(type(house.siris._home_assistant_client), "get_todo_items", lambda self, e, status=None: [{"summary": x, "status": "needs_action"} for x in ("Milk", "Free range eggs", "Bread")])  # noqa: SLF001
    found = _plan(house, "I got the milk and eggs")
    assert [s.arguments["item"] for s in found.steps] == ["Milk", "Free range eggs"] and found.reply.endswith("1 left on the list.")
    assert len(_plan(house, "I bought everything on the list").steps) == 3
    for said in ("I got the milk and a car", "I bought a car", "I got home"):
        assert not isinstance(_plan(house, said), later.Several), said


# ---- what went to the model ----

def test_what_went_to_the_model(house: Any, client: TestClient) -> None:
    siris, now = house.siris, datetime.now(UTC)
    to_model.drop(siris)
    to_model.note(siris, "What should I cook?", "model", 6000, ["meal_context"], now)
    to_model.note(siris, "what should i cook", "planner", 8000, [], now)
    to_model.note(siris, "turn on the lamp", "quick", 100, [], now)
    to_model.note(siris, "x" * 200, "model", 9000, [], now)
    to_model.note(siris, "old one", "model", 9000, [], now - timedelta(days=40))
    rows = to_model.every(siris, now)
    assert [(r["said"], r["times"], r["ms"]) for r in rows] == [("what should i cook", 2, 14000)]
    assert house("what was slow this week?").startswith("2 questions in the last 7 days went to the model. The longest waits: \"what should i cook\" (7 seconds, 2 times).")
    assert to_model.drop(siris, "What should I cook?") and to_model.every(siris) == []


def test_the_page_lists_and_forgets(client: TestClient) -> None:
    from app.core.siris import get_siris

    siris = get_siris()
    to_model.drop(siris)
    to_model.note(siris, "tell me about owls", "model", 5000, [])
    assert client.get("/siris/upkeep/to-model").json()["items"][0]["said"] == "tell me about owls"
    assert client.request("DELETE", "/siris/upkeep/to-model", params={"said": "tell me about owls"}).json()["items"] == []
    assert client.request("DELETE", "/siris/upkeep/to-model", params={"said": "nothing"}).status_code == 404
    assert "tomodel-copy" in client.get("/checks").text


def test_a_real_turn_is_noted(house: Any) -> None:
    siris = house.siris
    to_model.drop(siris)
    siris.llm = _Model()
    asyncio.run(Cortex().process(siris, siris.conversation.create_conversation(), "why do cats purr", use_planner=False, use_context=False))
    assert [r["said"] for r in to_model.every(siris)] == ["why do cats purr"]


def test_guests_hear_none_of_it(house: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core import guest
    from app.core.siris import _categorize_tool
    from app.plugins.builtin.life import BillPaidTool

    assert guest.is_personal_tool("bill_paid", _categorize_tool(BillPaidTool(house.siris)))
    monkeypatch.setattr(guest, "is_on", lambda s: True)
    assert house("is anyone upstairs?") is None and house("which rooms are empty?") is None and house("what was slow this week?") is None
