"""4.97.0: when the model is needed. What it reads, more than one call at once, and doing what it says it did."""

import asyncio
import json
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.core import tool_args
from app.cortex import guards, numbers, reading, talk
from app.cortex.orchestrator import Cortex, CortexResult, ToolCallOutcome
from app.llm.base import LLMResponse, ToolCall
from app.plugins.base import Tool, ToolPermission
from tests.test_six_467 import _siris
from tests.test_voice_converse import _converse, _ScriptedLLM
from tests.test_voice_converse import _siris as _voice

ZONE = ZoneInfo("Australia/Melbourne")
NOW = datetime(2026, 12, 27, 14, tzinfo=UTC)   # 1 am on Monday the 28th there


@pytest.fixture(autouse=True)
def _tables(client: TestClient) -> None:
    """The conversations need the database's tables, also when this file is run by itself."""


class _Model:
    """Says what it's told to, in order, and keeps what it was sent."""

    def __init__(self, *replies: LLMResponse) -> None:
        self.replies, self.sent, self.tools = list(replies), [], []

    async def generate(self, messages: list[dict[str, Any]], *, tools: Any = None, **kwargs: Any) -> LLMResponse:
        self.sent.append(messages)
        self.tools.append([t["function"]["name"] for t in tools or []])
        return self.replies.pop(0) if self.replies else LLMResponse(text="Fine.")


def _tool(name: str, found: Any = None, permission: ToolPermission = ToolPermission.READ, what: str = "zebra things") -> Tool:
    class One(Tool):
        parameters = {"type": "object", "properties": {"name": {"type": "string"}}, "required": []}

        def __init__(self) -> None:
            self.name, self.description, self.permission, self.ran = name, what, permission, []

        def run(self, **kwargs: Any) -> Any:
            self.ran.append(kwargs)
            return found if found is not None else {"ok": True}

    return One()


def _call(name: str, **arguments: Any) -> ToolCall:
    return ToolCall(name=name, arguments=arguments)


def _turn(siris: Any, prompt: str, *replies: LLMResponse, planner: bool = True) -> tuple[CortexResult, _Model, str]:
    model = _Model(*replies)
    siris.llm = model
    talk_id = siris.conversation.create_conversation()
    return asyncio.run(Cortex().process(siris, talk_id, prompt, use_planner=planner, use_context=False)), model, talk_id


# ---- what it reads ----

def test_times_are_the_houses_own_with_the_day() -> None:
    found = reading.readable({"finishes": "2026-12-27T20:00:00+00:00", "was": "2026-12-26T01:30:00Z", "due": "2026-12-30", "name": "2026-12-28 notes", "local": "2026-12-28T09:00"}, ZONE, NOW)
    assert found["finishes"] == "2026-12-28T07:00+11:00 (Monday 7:00 am, today)" and found["was"] == "2026-12-26T12:30+11:00 (Saturday 12:30 pm, 2 days ago)"
    assert found["due"] == "2026-12-30 (Wednesday, in 2 days)" and found["name"] == "2026-12-28 notes" and found["local"] == "2026-12-28T09:00"   # no zone: left alone
    many = reading.times(["2026-12-27T20:00:00+00:00"] * 80, ZONE, date(2026, 12, 28))
    assert many[0] == "2026-12-28T07:00+11:00"


def test_a_time_handed_back_is_a_time_again() -> None:
    assert tool_args.coerce({"at": "2026-12-28T07:00+11:00 (Monday 7:00 am, today)", "on": "2026-12-30 (Wednesday, in 2 days)", "say": "At 7 (maybe)"},
                            {"properties": {"at": {"type": "string"}, "on": {"type": "string"}, "say": {"type": "string"}}}) == {"at": "2026-12-28T07:00+11:00", "on": "2026-12-30", "say": "At 7 (maybe)"}


def test_a_long_list_keeps_what_was_asked_about() -> None:
    rows = [{"entity_id": f"sensor.thing_{i}", "name": f"Thing {i}", "state": "x" * 40} for i in range(400)]
    rows[391] = {"entity_id": "sensor.pool_pump", "name": "Pool Pump Power", "state": "640"}
    short = reading.shorten({"count": 400, "entities": rows}, "how much power is the pool pump using?")
    assert len(json.dumps(short)) <= reading.MOST_CHARS + 200 and rows[391] in short["entities"] and short["entities"][0] == rows[0] and short["count"] == 400
    assert "more of 400" in short["entities_left_out"] and len(rows) == 400
    assert reading.shorten(rows, "pool pump")["results"][-1] == rows[391] and reading.shorten({"a": 1}, "x") == {"a": 1}
    assert reading.shorten("x" * 20000, "x") == "x" * 20000   # text is the window's to cut


def test_earlier_results_read_the_same_way() -> None:
    siris = _siris()
    assert "+11:00 (" in reading.again(siris, json.dumps({"at": "2026-01-05T20:00:00+00:00"})) and reading.again(siris, '{"cut": "2026-01-05T20:00') == '{"cut": "2026-01-05T20:00'


# ---- calls ----

def test_two_calls_at_once_both_run() -> None:
    a, b, writes = _tool("zebra_weather", {"t": 9}), _tool("zebra_parcels", {"n": 2}), _tool("zebra_write", None, ToolPermission.SAFE_ACTION)
    siris = _siris(None, a, b, writes)
    result, model, _ = _turn(siris, "zebra weather and zebra parcels please", LLMResponse(tool_calls=[_call("zebra_weather"), _call("zebra_parcels"), _call("zebra_write")]),
                             LLMResponse(text="It's 9 and there are 2 parcels."))
    assert len(a.ran) == len(b.ran) == 1 and not writes.ran and len(model.sent) == 2 and [o.name for o in result.plan] == ["zebra_weather", "zebra_parcels"]


def test_the_same_lookup_again_ends_it() -> None:
    a = _tool("zebra_weather", {"t": 9})
    result, model, _ = _turn(_siris(None, a), "zebra weather", *[LLMResponse(tool_calls=[_call("zebra_weather")])] * 2, LLMResponse(text="It's 9 degrees."))
    assert len(a.ran) == 1 and result.response == "It's 9 degrees." and len(model.sent) == 3 and model.tools[-1] == []


def test_looking_again_after_a_change_is_fine() -> None:
    a, w = _tool("zebra_state", {"on": True}), _tool("zebra_switch", None, ToolPermission.SAFE_ACTION)
    _turn(_siris(None, a, w), "zebra switch", LLMResponse(tool_calls=[_call("zebra_state")]), LLMResponse(tool_calls=[_call("zebra_switch")]), LLMResponse(tool_calls=[_call("zebra_state")]), LLMResponse(text="Fine."))
    assert len(a.ran) == 2


def test_a_name_nearly_right() -> None:
    siris = _siris(None, _tool("zebra_get_events"), _tool("zebra_delete_event", None, ToolPermission.SAFE_ACTION))
    offered = siris.tools.specs()
    assert guards.real_name(siris, "zebra_get_event", offered) == "zebra_get_events" and guards.real_name(siris, "zebra_get_zebra_events", offered) == "zebra_get_events"
    assert guards.real_name(siris, "zebra_delete_evnt", offered) == "zebra_delete_evnt" and guards.real_name(siris, "calculate", offered) == "calculate"   # it changes something: not guessed


# ---- doing what it says ----

def test_said_done_but_wasnt_is_done_now() -> None:
    w = _tool("zebra_switch", None, ToolPermission.SAFE_ACTION)
    siris = _siris(None, w)
    result, model, talk_id = _turn(siris, "switch the zebra off", LLMResponse(text="I've switched the zebra off."), LLMResponse(tool_calls=[_call("zebra_switch")]), LLMResponse(text="The zebra is off now."))
    assert len(w.ran) == 1 and result.response == "The zebra is off now." and talk.NOW in model.sent[1][-1]["content"]
    said = [m["content"] for m in siris.conversation.get_messages(talk_id) if m["role"] == "assistant"]
    assert said == ["The zebra is off now."]   # the first answer isn't there to build on


def test_still_not_done_says_so() -> None:
    siris = _siris(None, _tool("zebra_switch", None, ToolPermission.SAFE_ACTION))
    result, _, talk_id = _turn(siris, "switch the zebra off", *[LLMResponse(text="Done! The zebra is now off.")] * 2)
    assert result.response == talk.NOT_DONE and [m["content"] for m in siris.conversation.get_messages(talk_id) if m["role"] == "assistant"] == [talk.NOT_DONE]
    result, _, _ = _turn(siris, "switch the zebra off", LLMResponse(text="I've switched it off."), LLMResponse(text="Which zebra do you mean?"))
    assert result.response == "Which zebra do you mean?"


def test_failed_but_said_done() -> None:
    w = _tool("zebra_switch", {"error": "The zebra is unplugged."}, ToolPermission.SAFE_ACTION)
    result, model, _ = _turn(_siris(None, w), "switch the zebra off", LLMResponse(tool_calls=[_call("zebra_switch")]), LLMResponse(text="I've switched it off."), LLMResponse(text="I've switched it off."))
    assert result.response == "I couldn't get that: The zebra is unplugged." and model.sent[-1][-1]["content"] == talk.FAILED


@pytest.mark.parametrize("planner", [True, False])
def test_let_me_check_is_followed_by_checking(planner: bool) -> None:
    a = _tool("zebra_weather", {"t": 9})
    result, _, _ = _turn(_siris(None, a), "what's the zebra weather?", LLMResponse(text="Let me check that for you."), LLMResponse(tool_calls=[_call("zebra_weather")]), LLMResponse(text="It's 9 degrees."), planner=planner)
    assert len(a.ran) == 1 and result.response == "It's 9 degrees."


def test_giving_up_tries_the_tools_it_wasnt_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    a = _tool("quokka_count", {"quokkas": 4}, what="count quokkas")
    siris = _siris(None, a)
    offered = [s for s in siris.tools.specs() if s["function"]["name"] != "quokka_count"][:3]
    monkeypatch.setattr(siris, "available_tool_specs", lambda *x: offered)
    result, model, _ = _turn(siris, "check how many quokkas there are", LLMResponse(text="None of the provided functions can answer that."),
                             LLMResponse(tool_calls=[_call("quokka_count")]), LLMResponse(text="There are 4 quokkas."))
    assert result.response == "There are 4 quokkas." and "quokka_count" in model.tools[1] and not set(model.tools[1]) & {s["function"]["name"] for s in offered}


def test_a_question_about_the_past_isnt_a_claim() -> None:
    a = _tool("zebra_history", {"off_at": "22:00"})
    result, model, _ = _turn(_siris(None, a), "when did the zebra lamp go off?", LLMResponse(tool_calls=[_call("zebra_history")]), LLMResponse(text="The zebra lamp was turned off at 10 pm."))
    assert result.response == "The zebra lamp was turned off at 10 pm." and len(model.sent) == 2


def test_health_isnt_sent_again_to_a_hosted_model(monkeypatch: pytest.MonkeyPatch) -> None:
    siris = _siris(None, _tool("health_overview", {"hr": 50}))
    monkeypatch.setattr(siris.settings, "llm_provider", "openai")
    model = _Model()
    siris.llm = object()
    cortex = Cortex()
    cortex._offered = ([{"role": "user", "content": "log my sleep"}], model, [])  # noqa: SLF001
    result = CortexResult(conversation_id="x", response="I've logged it.", tool_call=ToolCallOutcome("health_overview", {}, {"hr": 50}))
    assert asyncio.run(cortex._do_it_now(siris, "x", "log my sleep", result)) is False and not model.sent  # noqa: SLF001


@pytest.mark.parametrize(("said", "claim"), [("I've added milk.", True), ("Done.", True), ("The lamp is now off.", True), ("I haven't turned it off.", False), ("Would you like it turned off?", False),
                                             ("Okay, I'll remember that.", True), ("Which lamp?", False)])
def test_claims(said: str, claim: bool) -> None:
    assert talk.claims(said) is claim


@pytest.mark.parametrize(("said", "promise"), [("Let me look that up.", True), ("One moment.", True), ("It's 9. Let me know if you want more.", False), ("I'll check if you tell me the city.", False),
                                               ("Do you want me to check?", False), ("I'll look into it. " + "x" * 300, False)])
def test_promises(said: str, promise: bool) -> None:
    assert talk.promises(said) is promise


# ---- times in the answer ----

def test_a_time_that_isnt_in_the_data() -> None:
    data = [{"finishes": "2026-12-27T20:00:00+00:00"}]
    assert numbers.wrong_times("It finishes at 8 pm.", data, ZONE, now=NOW) == ["8 pm"] and numbers.wrong_times("It finishes at 7 am.", data, ZONE, now=NOW) == []
    assert numbers.wrong_times("At 7:00 in the morning.", data, ZONE, now=NOW) == [] and numbers.wrong_times("By 5 pm, as you said.", data, ZONE, "will it be done by 5pm?", NOW) == []
    assert numbers.wrong_times("It's 1:02 am.", data, ZONE, now=NOW) == [] and numbers.wrong_times("At 8 pm.", [{"n": 4}], ZONE, now=NOW) == []
    assert numbers.wrong_times("Dinner is 18:30.", [{"at": "6:30 pm"}], ZONE, now=NOW) == [] and numbers.wrong_times("At 9 am.", [{"start": "2026-12-28T09:00"}], ZONE, now=NOW) == []


def test_it_is_put_right(monkeypatch: pytest.MonkeyPatch) -> None:
    class Clock(datetime):   # a time close to now is let through, so at 8 pm in Melbourne this failed
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return NOW.astimezone(tz)

    monkeypatch.setattr(numbers, "datetime", Clock)
    a = _tool("zebra_finish", {"finishes": "2026-12-27T20:00:00+00:00"})
    siris = _siris(None, a)
    siris.settings.check_numbers = True
    result, model, _ = _turn(siris, "when does the zebra finish?", LLMResponse(tool_calls=[_call("zebra_finish")]), LLMResponse(text="It finishes at 8 pm."), LLMResponse(text="It finishes at 7:00 am."))
    assert result.response == "It finishes at 7:00 am." and result.number_check == {"unsupported": [], "times": ["8 pm"], "corrected": True}
    assert "7:00 am" in model.sent[1][-1]["content"] or "7:00 am" in model.sent[1][-2]["content"]   # and it was told so in the first place


def test_out_loud_only_the_checked_answer_is_said(client: TestClient) -> None:
    w = _tool("zebra_switch", None, ToolPermission.SAFE_ACTION)
    siris = _voice(_ScriptedLLM(["I've switched ", "the zebra off."], _call("zebra_switch"), ["The zebra is off now."]))
    siris.tools.register(w)
    events = _converse(client, siris, text="switch the zebra off")
    assert [e["text"] for e in events if e["type"] == "sentence"] == ["The zebra is off now."] and events[-1]["response"] == "The zebra is off now." and len(w.ran) == 1
    siris = _voice(_ScriptedLLM(["I've switched it off."], ["I've switched it off."]))
    siris.tools.register(_tool("zebra_switch", None, ToolPermission.SAFE_ACTION))
    events = _converse(client, siris, text="switch the zebra off")
    assert " ".join(e["text"] for e in events if e["type"] == "sentence") == talk.NOT_DONE
