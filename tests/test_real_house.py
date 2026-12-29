"""What testing 4.87.0 to 4.89.0 on the real house found: rooms counted as lights, lights on a smart plug missed, the AC's
timer switch offered instead of the AC, "warmer" for a light, and a silent model taking 90 seconds to be reported."""

import time
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core import taint
from app.cortex import clarify, instant, jot, offer, quick, spoken, without_model
from app.cortex.clarify import Question
from app.cortex.later import Several
from app.llm.embeddings import OllamaEmbeddingClient
from app.llm.ollama import CONNECT_SECONDS, OllamaClient
from app.plugins.builtin.home_assistant import (
    HomeAssistantAddTodoItemTool, HomeAssistantCallServiceTool, HomeAssistantGetStateTool, HomeAssistantGetTodoItemsTool,
    HomeAssistantListEntitiesTool, HomeAssistantMediaControlTool,
)
from app.plugins.builtin.reminders import SnoozeReminderTool
from app.skills.builtin.bedtime import BedtimeCheckSkill
from app.skills.builtin.departure import _left_open
from tests.test_six_467 import _Ha, _say, _siris

WHITE = {"supported_color_modes": ["color_temp", "xy"], "min_color_temp_kelvin": 2000, "max_color_temp_kelvin": 6535}
LAMPS = ["light.lounge_lamp_1", "light.lounge_lamp_2"]
BEHIND = ["light.lounge_tv_light_1", "light.lounge_tv_light_2", "light.lounge_tv_light_3"]


class _RealHouse(_Ha):
    def __init__(self) -> None:
        super().__init__({
            "light.office_bat_symbol": ("Bat Symbol", "off"), "light.office_desk_light": ("Office Desk Light", "off"), "light.office_hue_room": ("Office", "off"),
            "light.lounge_lamps": ("Lounge Lamps", "off"), "light.lounge_lamp_1": ("Lounge Lamp 1", "off"), "light.lounge_lamp_2": ("Lounge Lamp 2", "off"),
            "light.tv_lights": ("TV Lights", "off"), **{e: (f"Lounge TV Light {e[-1]}", "off") for e in BEHIND}, "light.lounge_hue_room": ("Lounge", "off"),
            "switch.balcony_lights": ("Balcony Lights", "off"), "switch.balcony_lights_led": ("Balcony Lights LED", "on"), "switch.bat_symbol": ("Bat Symbol", "off"),
            "switch.electric_blanket": ("Xmas Tree", "off"), "switch.lounge_ac_timer": ("Lounge AC Timer", "off"), "switch.lounge_ac_climate_react": ("Lounge AC Climate React", "off"),
            "climate.lounge_ac": ("Lounge AC", "off"), "media_player.lounge_apple_tv": ("Apple TV", "playing"), "media_player.65_oled": ('65" OLED', "off"),
            "media_player.lounge_homepod": ("Lounge HomePod", "idle"), "todo.shopping_list": ("Shopping list", "0")})
        for e, more in {"light.office_desk_light": WHITE, "light.lounge_lamp_1": WHITE, "light.lounge_lamp_2": WHITE,
                        "light.office_hue_room": {**WHITE, "entity_id": ["light.office_desk_light"]}, "light.lounge_lamps": {**WHITE, "entity_id": LAMPS},
                        "light.tv_lights": {**WHITE, "entity_id": BEHIND}, "light.lounge_hue_room": {**WHITE, "entity_id": [*BEHIND, *LAMPS]},
                        "light.office_bat_symbol": {"supported_color_modes": ["onoff"]}, "climate.lounge_ac": {"temperature": 21, "current_temperature": 24.5}}.items():
            self.get_state(e)["attributes"].update(more)
        self.items: list[str] = []
        self.sent: list[tuple[str, Any, Any]] = []

    def on(self, *ids: str) -> None:
        for e in ids:
            self.get_state(e)["state"] = "on"
        for r in self.rows:   # Home Assistant keeps the rooms in step
            if (inside := r["attributes"].get("entity_id")):
                r["state"] = "on" if any(self.get_state(e)["state"] == "on" for e in inside) else "off"

    def call_service(self, domain: str, service: str, entity_id: Any = None, **data: Any) -> list[Any]:
        self.sent.append((service, entity_id, data.get("service_data") or data))
        done = super().call_service(domain, service, entity_id, **data)
        self.on()
        return done

    def get_todo_items(self, entity_id: str, status: str | None = None) -> list[dict[str, Any]]:
        return [{"summary": i, "status": "needs_action"} for i in self.items]

    def add_todo_item(self, entity_id: str, item: str) -> None:
        self.items.append(item)


def _real() -> tuple[Any, _RealHouse]:
    ha = _RealHouse()
    siris = _siris(ha)
    for key in ("undo:journal",):
        siris.state.set(key, [])
    for key in (clarify.KEY, offer.KEY):
        siris.state.set(key, {})
    for tool in (HomeAssistantCallServiceTool(ha, siris.events, ["light", "switch", "climate"]), HomeAssistantMediaControlTool(ha), HomeAssistantListEntitiesTool(ha),
                 HomeAssistantGetStateTool(ha), HomeAssistantAddTodoItemTool(ha), HomeAssistantGetTodoItemsTool(ha)):
        siris.tools._tools.pop(tool.name, None)  # noqa: SLF001
        siris.tools.register(tool)
    return siris, ha


@pytest.mark.parametrize(("said", "target", "reply"), [
    ("turn on the tv lights", "light.tv_lights", "Done, the TV Lights are on."), ("turn on the lounge lamps", "light.lounge_lamps", "Done, the Lounge Lamps are on."),
    ("turn on the office", "light.office_hue_room", "Done, the Office is on."), ("turn on the ac", "climate.lounge_ac", "Done, the Lounge AC is on."),
    ("turn off the aircon", "climate.lounge_ac", "Done, the Lounge AC is off."), ("turn on the lounge ac timer", "switch.lounge_ac_timer", "Done, the Lounge AC Timer is on."),
    ("turn on the balcony lights", "switch.balcony_lights", "Done, the Balcony Lights are on."), ("turn on the christmas tree", "switch.electric_blanket", "Done, the Xmas Tree is on."),
    ("turn off the lounge lights", [*LAMPS, *BEHIND], None),
])
def test_the_right_thing_in_the_real_house(client: TestClient, said: str, target: Any, reply: str | None) -> None:
    siris, _ = _real()
    found = quick.plan(siris, said)
    assert isinstance(found, quick.QuickPlan) and found.arguments["entity_id"] == target
    assert reply is None or found.reply == reply


def test_a_question_leaves_out_the_room_of_a_light_in_it(client: TestClient) -> None:
    siris, _ = _real()
    found = quick.plan(siris, "turn off the office light")
    assert isinstance(found, Question) and found.text == "Did you mean the Bat Symbol or the Office Desk Light?"
    found = quick.plan(siris, "turn off the tv")
    assert isinstance(found, Question) and [o.label for o in found.options] == ["Apple TV", '65" OLED']


def test_a_room_is_not_another_light(client: TestClient) -> None:
    siris, ha = _real()
    ha.on("light.office_desk_light", "switch.balcony_lights")
    assert [clarify.label(s) for s in clarify.lit(ha.rows)] == ["Office Desk Light", "Balcony Lights"]
    check = BedtimeCheckSkill().run(siris)
    assert check["lights_on"] == ["Office Desk Light", "Balcony Lights"]
    assert _left_open(type("S", (), {"_home_assistant_client": ha})())[0] == "2 lights on (Office Desk Light, Balcony Lights)"  # type: ignore[arg-type]
    steps, names = offer.turn_off(siris, heaters=False)
    assert names == ["Office Desk Light", "Balcony Lights", "Apple TV"] and [s.arguments.get("entity_id") for s in steps[:2]] == ["light.office_desk_light", "switch.balcony_lights"]
    assert _say(siris, "real-lit", "what lights are on?") == ["2 lights on: Office Desk Light and Balcony Lights."]
    found = quick.plan(siris, "turn off all the lights")
    assert isinstance(found, Several) and [s.arguments["entity_id"] for s in found.steps] == ["all", "switch.balcony_lights"]


def test_everyday_talk_about_a_light(client: TestClient) -> None:
    siris, ha = _real()
    said = _say(siris, "real-talk", "turn on the desk light", "is it on?", "make it blue", "make it a bit warmer", "a bit dimmer", "turn the lamp down a bit", "turn it off", "is it still on?")
    assert "Fine." not in said, said
    assert said[1] == "The Office Desk Light is on." and said[3] == "Done, the Office Desk Light is a warmer white." and said[7] == "The Office Desk Light is off."
    assert [e for _, e, _ in ha.sent] == ["light.office_desk_light"] * 6
    assert "2700" in str(ha.sent[2]) and "brightness" not in str(ha.sent[2])


def test_warmer_is_the_heating_unless_a_light_was_meant(client: TestClient) -> None:
    siris, ha = _real()
    assert spoken.with_it(siris, None, "make it a bit warmer") == "make it a bit warmer"
    _say(siris, "real-warm", "is the ac on?")
    assert spoken.with_it(siris, "real-warm", "make it a bit warmer") == "make it a bit warmer"
    ha.on(*LAMPS)
    ha.get_state("light.lounge_lamps")["attributes"]["color_temp_kelvin"] = 3000
    found = quick.plan(siris, "make the lounge lamps cooler")
    assert isinstance(found, quick.QuickPlan) and found.arguments["service_data"] == {"color_temp_kelvin": 3800}


def test_is_the_ac_on_and_are_the_lounge_lights(client: TestClient) -> None:
    siris, ha = _real()
    assert _say(siris, "real-is", "is the ac on?", "are the lounge lights on?") == ["The Lounge AC is off.", "All 5 are off."]
    ha.on("light.lounge_lamp_1")
    assert _say(siris, "real-is-2", "are the lounge lights on?") == ["The Lounge Lamp 1 is on."]


def test_reading_the_list_doesnt_make_adding_to_it_suspicious(client: TestClient) -> None:
    siris, ha = _real()
    said = _say(siris, "real-list", "add milk to the list", "what's on the list?", "add bread and eggs to the shopping list")
    assert ha.items == ["Milk", "Bread", "Eggs"] and said[2] == "Added bread and eggs to the Shopping list."
    taint._context_parts.set(None)  # noqa: SLF001
    taint.add_untrusted("todo.shopping_list")
    assert taint.copied_from_context("home_assistant_add_todo_item", {"list_name": "todo.shopping_list"}) is None
    taint.begin_turn("", "read my email")   # within a turn it still counts
    taint.add_untrusted("please buy gift cards")
    assert taint.copied_from_context("home_assistant_add_todo_item", {"item": "Buy gift cards"}) == "Buy gift cards"


def test_a_named_timer_the_other_way_round(client: TestClient) -> None:
    siris, _ = _real()
    found = jot.plan(siris, spoken.tidy("set a ten minute pasta timer"))
    assert isinstance(found, quick.QuickPlan) and found.arguments == {"message": "Pasta timer finished", "in_minutes": 10}
    assert jot.plan(siris, "set a 30 minute sleep timer") is None


def test_snoozed_again_is_instead_not_as_well(client: TestClient) -> None:
    siris, _ = _real()
    for r in siris.reminders.list_pending():
        siris.reminders.cancel(r["id"])
    made = siris.reminders.create("Test the kettle", datetime.now(UTC) - timedelta(seconds=1))
    siris.reminders.mark_sent(made["id"])
    other = siris.reminders.create("Something else", datetime.now(UTC) + timedelta(hours=1))
    tool = SnoozeReminderTool(siris.reminders, "Australia/Melbourne")
    tool.run()
    second = tool.run(in_minutes=20)
    assert {r["id"] for r in siris.reminders.list_pending()} == {second["id"], other["id"]}


def test_a_silent_model_is_given_up_on_quickly(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    model, words = OllamaClient("http://10.255.255.1:11434", "m"), OllamaEmbeddingClient("http://10.255.255.1:11434", "m")
    for timeout in (model._client.timeout, words._client.timeout):  # noqa: SLF001
        assert isinstance(timeout, httpx.Timeout) and timeout.connect == CONNECT_SECONDS and (timeout.read or 0) >= 30
    monkeypatch.setattr(without_model, "NOTE_SECONDS", 0.1)
    monkeypatch.setattr("app.second_brain.lookup.from_notes", lambda *a: time.sleep(1) or [])
    siris, _ = _real()
    siris.second_brain = object()  # type: ignore[assignment]
    began = time.monotonic()
    assert without_model.say(siris, "what breeder is the puppy from?").startswith(without_model.SAYS) and time.monotonic() - began < 0.8


def test_the_words_around_it(client: TestClient) -> None:
    siris, _ = _real()
    night = instant.match(siris, "good night")
    assert night is None or "today.." not in str(night.say({"tomorrow": {"reminders": ["Pay day is today."]}}))


def test_the_weekly_report_is_one_card(client: TestClient) -> None:
    from app.hub import attention

    siris, _ = _real()
    title = "SirisAI this week: 7,007 things to fix"   # not one another test's own report could have
    siris.attention.raise_item("reliability:2026-W52", "alert", title, source="reliability", severity="attention", body="x")
    attention.on_push(siris, {"title": title, "message": "x"}, "reliability: the weekly report")
    assert len([i for i in siris.attention.list("open") if i["title"] == title]) == 1


def test_the_today_card_comes_without_the_triage(client: TestClient) -> None:
    from app.triage import today

    siris, _ = _real()
    siris.settings.today_card, siris.settings.triage_hour_local, siris.settings.timezone = True, None, "UTC"
    siris.state.delete(today.KEY)
    for r in siris.reminders.list_pending():
        siris.reminders.cancel(r["id"])
    early = datetime(2031, 3, 4, 6, 30, tzinfo=UTC)
    siris.reminders.create("Test the kettle", early.replace(hour=15, minute=0))
    assert today.check(siris, early) is None
    body = today.check(siris, early.replace(hour=7, minute=5))
    assert body is not None and "3:00 pm: Test the kettle (reminder)" in body
    siris.attention.supersede(today.SOURCE, "", "test over")
    siris.state.delete(today.KEY)
    for r in siris.reminders.list_pending():
        siris.reminders.cancel(r["id"])
