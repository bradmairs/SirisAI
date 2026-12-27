"""4.48: found in a full test of SirisAI (2026-12-17) -- turns that ended with no answer, answers given over a
failed lookup, made-up tool names, a question that recorded a made-up decision, and integration bugs."""

import asyncio
from typing import Any

import pytest

from app.core.config import Settings
from app.core.siris import SirisAI
from app.cortex.guards import ERROR_NUDGE, is_question
from app.cortex.orchestrator import Cortex
from app.llm.base import LLMResponse, ToolCall
from app.plugins.base import Tool, ToolPermission


pytestmark = pytest.mark.usefixtures("client")   # creates the test database's tables


class _Recording:
    def __init__(self, responses: list[LLMResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[list[dict[str, Any]], list[dict[str, Any]] | None]] = []

    async def generate(self, messages: list[dict[str, Any]], *, tools: list[dict[str, Any]] | None = None, **kwargs: object) -> LLMResponse:
        self.calls.append((messages, tools))
        return self._responses.pop(0)

    async def aclose(self) -> None:
        pass


class _Lookup(Tool):
    name = "lookup_light"
    description = "Look up one light."
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {"entity_id": {"type": "string"}}, "required": []}

    def run(self, entity_id: str = "", **kwargs: Any) -> Any:
        if entity_id == "light.lounge":
            return {"entity_id": "light.lounge", "state": "on"}
        return {"error": f"There's no entity '{entity_id}'.", "found": False}


class _Decide(Tool):
    name = "brain_record_decision"
    description = "Record a decision."
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {"decision": {"type": "string"}}, "required": []}

    def __init__(self) -> None:
        self.ran = 0

    def run(self, **kwargs: Any) -> Any:
        self.ran += 1
        return {"recorded": True}


def _siris(llm: Any) -> SirisAI:
    siris = SirisAI(settings=Settings(default_use_planner=False))
    siris.llm = llm
    return siris


def test_a_lookup_that_found_nothing_offers_the_tools_again_and_can_try_another_way() -> None:
    llm = _Recording([
        LLMResponse(tool_calls=[ToolCall(name="lookup_light", arguments={"entity_id": "light.living_room"})]),
        LLMResponse(tool_calls=[ToolCall(name="lookup_light", arguments={"entity_id": "light.lounge"})]),
        LLMResponse(text="The lounge light is on."),
    ])
    siris = _siris(llm)
    siris.tools.register(_Lookup())
    cid = siris.conversation.create_conversation()

    result = asyncio.run(Cortex().process(siris, cid, "Is the lounge light on?", use_context=False, use_planner=False))

    assert result.response == "The lounge light is on."
    messages, tools = llm.calls[1]
    assert messages[-1] == {"role": "system", "content": ERROR_NUDGE}
    assert tools and any((t.get("function") or t).get("name") == "lookup_light" for t in tools)


def test_a_made_up_tool_is_answered_with_the_real_ones_and_the_turn_still_answers() -> None:
    llm = _Recording([
        LLMResponse(tool_calls=[ToolCall(name="calculate", arguments={"expression": "0.15*2480"})]),
        LLMResponse(text="15% of 2,480 is 372."),
    ])
    siris = _siris(llm)
    cid = siris.conversation.create_conversation()

    result = asyncio.run(Cortex().process(siris, cid, "What would 15 percent of last month's 2,480 be?", use_context=False, use_planner=False))

    assert result.error is None
    assert result.response == "15% of 2,480 is 372."
    tool_msg = llm.calls[1][0][-2]
    assert "no tool called 'calculate'" in tool_msg["content"]
    assert "tools_you_can_use" in tool_msg["content"]


def test_a_question_cannot_record_a_decision() -> None:
    decide = _Decide()
    llm = _Recording([
        LLMResponse(tool_calls=[ToolCall(name="brain_record_decision", arguments={"decision": "made up"})]),
        LLMResponse(text="I couldn't find a decision about that."),
    ])
    siris = _siris(llm)
    siris.tools.register(decide)
    cid = siris.conversation.create_conversation()

    result = asyncio.run(Cortex().process(siris, cid, "What did we decide about the vision model?", use_context=False, use_planner=False))

    assert decide.ran == 0
    assert result.response == "I couldn't find a decision about that."


def test_an_instruction_to_record_still_records() -> None:
    decide = _Decide()
    llm = _Recording([
        LLMResponse(tool_calls=[ToolCall(name="brain_record_decision", arguments={"decision": "qwen3.5:4b"})]),
        LLMResponse(text="Recorded."),
    ])
    siris = _siris(llm)
    siris.tools.register(decide)
    cid = siris.conversation.create_conversation()

    asyncio.run(Cortex().process(siris, cid, "Record that we chose qwen3.5:4b for vision", use_context=False, use_planner=False))

    assert decide.ran == 1


def test_project_status_is_a_recording_tool() -> None:
    from app.cortex.guards import RECORDING_TOOLS

    assert "brain_project_status" in RECORDING_TOOLS


def test_is_question() -> None:
    assert is_question("What did we decide about the Ollama vision model?")
    assert is_question("did I log my weight")
    assert is_question("Who's home")
    assert not is_question("Remember that Dom's birthday is 26 April")
    assert not is_question("Record that we chose qwen3.5:4b for vision")
    assert not is_question("")


def test_the_planner_refuses_a_made_up_tool_and_carries_on() -> None:
    llm = _Recording([
        LLMResponse(tool_calls=[ToolCall(name="calendar_get_calendar_events", arguments={})]),
        LLMResponse(text="I couldn't check your calendar."),
    ])
    siris = _siris(llm)
    cid = siris.conversation.create_conversation()

    result = asyncio.run(Cortex().process(siris, cid, "What's on my calendar this week?", use_context=False, use_planner=True))

    assert result.error is None
    assert result.response == "I couldn't check your calendar."


# --- Home Assistant -------------------------------------------------------------------------------------------

class _HA:
    def __init__(self, states: list[dict[str, Any]]) -> None:
        self._states = states

    def list_states(self, domain: str | None = None) -> list[dict[str, Any]]:
        return [s for s in self._states if not domain or s["entity_id"].startswith(domain + ".")]

    def get_state(self, entity_id: str) -> dict[str, Any]:
        for s in self._states:
            if s["entity_id"] == entity_id:
                return s
        raise RuntimeError("404")


def _state(eid: str, state: str, name: str | None = None) -> dict[str, Any]:
    return {"entity_id": eid, "state": state, "attributes": {"friendly_name": name or eid.split(".")[1].replace("_", " ").title()}}


def test_ha_no_such_light_lists_the_real_ones() -> None:
    from app.plugins.builtin import home_assistant as ha

    client = _HA([_state("light.lounge_lamp", "on"), _state("light.tv_lights", "on"), _state("light.office", "off")])
    out = ha._no_such_entity(client, "light.living_room", "light", "living_room")
    assert out["found"] is False
    names = {e["entity_id"]: e["state"] for e in out["entities_of_that_kind"]}
    assert names == {"light.lounge_lamp": "on", "light.tv_lights": "on", "light.office": "off"}


def test_ha_no_door_says_so_plainly() -> None:
    from app.plugins.builtin import home_assistant as ha

    client = _HA([_state("light.lounge_lamp", "on"), _state("sensor.cpu_temperature", "40")])
    out = ha._no_such_entity(client, "binary_sensor.front_door", "binary_sensor", "front_door")
    assert out["found"] is False
    assert not out.get("entities_of_that_kind")
    assert "don't guess" in out["hint"]


# --- Tautulli --------------------------------------------------------------------------------------------------

def test_tautulli_count_takes_strings_and_clamps() -> None:
    from app.plugins.builtin.tautulli import _count

    assert _count("5") == 5
    assert _count("lots") == 10
    assert _count(None) == 10
    assert _count(1000) == 100
    assert _count(0) == 1


# --- Gym ranges --------------------------------------------------------------------------------------------------

def test_gym_this_week_is_a_range_not_an_error() -> None:
    from app.plugins.builtin.health_data import _period

    siris = SirisAI(settings=Settings())
    since, until = _period(siris, "this week")
    assert since <= until
    assert _period(siris, "monday") is None


# --- Answers -----------------------------------------------------------------------------------------------------

def test_ollama_reply_loses_a_leaked_role_name() -> None:
    from app.llm.ollama import _without_role

    assert _without_role("assistant\n\nThe weather is fine") == "The weather is fine"
    assert _without_role("assistants help") == "assistants help"


def test_tautulli_finds_dom_by_a_word_of_the_display_name() -> None:
    from app.tautulli.client import TautulliClient

    client = TautulliClient.__new__(TautulliClient)
    client._call = lambda cmd, **kw: [  # type: ignore[method-assign]
        {"user_id": 7, "username": "dominique814", "friendly_name": "Dom"},
        {"user_id": 8, "username": "bradm", "friendly_name": "Brad"},
    ]
    assert client.find_user_ids_loosely("Dom") == [7]
    assert client.find_user_ids_loosely("Do") == []


def test_home_assistants_calendar_gives_way_to_the_users_own() -> None:
    from app.plugins.selector import ToolSelector

    def spec(name: str, description: str) -> dict[str, Any]:
        return {"type": "function", "function": {"name": name, "description": description, "parameters": {}}}

    specs = [spec("home_assistant_get_calendar_events", "Home Assistant calendar events"),
             spec("calendar_upcoming_events", "The user's upcoming calendar events")]
    specs += [spec(f"filler_{i}", f"Unrelated tool number {i}") for i in range(30)]
    names = [s["function"]["name"] for s in ToolSelector(5).select("Do I have anything on my calendar tomorrow?", specs)]
    assert "calendar_upcoming_events" in names and "home_assistant_get_calendar_events" not in names
    names = [s["function"]["name"] for s in ToolSelector(5).select("What's on the Home Assistant calendar for radarr?", specs)]
    assert "home_assistant_get_calendar_events" in names


def test_the_evening_brief_looks_at_tomorrow(monkeypatch: Any) -> None:
    from app.hub import compose
    from app.hub import contract as c
    from app.voice import morning

    siris = SirisAI(settings=Settings())
    brief = type("B", (), {"weather": c.Weather(now=None, today=c.ForecastDay(date="2026-12-17", conditions="Sunny", high_c=32)),
                           "calendar": [], "attention": c.AttentionCounts()})()
    monkeypatch.setattr(compose, "brief", lambda s: brief)
    monkeypatch.setattr(compose, "forecast", lambda s, days=7: c.Forecast(days=[
        c.ForecastDay(date="2026-12-17", conditions="Sunny", high_c=32), c.ForecastDay(date="2026-12-18", conditions="Overcast", high_c=19, rain_chance_percent=60)]))
    monkeypatch.setattr("app.health.overview.build", lambda s: {"readiness": {"score": 75, "band": "Primed", "advice": "A good day to push."}})
    evening = morning.text(siris, evening=True)
    assert "Tomorrow: overcast, up to 19 degrees, with a 60 percent chance of rain." in evening
    assert "push" not in evening and "Today:" not in evening
    assert "Today: sunny" in morning.text(siris)


def test_an_empty_result_reads_as_none_found() -> None:
    from app.cortex.guards import for_model

    assert "found nothing" in for_model([])
    assert for_model([1]) == "[1]"


def test_the_forecast_for_one_day() -> None:
    from app.plugins.builtin.weather import WeatherForecastTool

    class Client:
        def forecast(self, days: int = 3, timezone: str = "auto") -> list[dict[str, Any]]:
            return [{"day": "today", "date": "2026-12-17", "weekday": "Thursday", "high_c": 31.6},
                    {"day": "tomorrow", "date": "2026-12-18", "weekday": "Friday", "high_c": 18.6},
                    {"date": "2026-12-19", "weekday": "Saturday", "high_c": 19.5}][:days]

    tool = WeatherForecastTool(Client())  # type: ignore[arg-type]
    assert tool.run(day="tomorrow")["high_c"] == 18.6
    assert tool.run(day="Saturday")["high_c"] == 19.5
    assert len(tool.run()) == 3
