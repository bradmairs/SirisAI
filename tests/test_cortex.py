"""Unit-level tests for Cortex (milestone 33) -- exercised directly rather
than through POST /siris/chat, which is now a thin adapter over this (see
tests/test_planner.py, test_permissions.py, test_context_engine.py, etc.
for the endpoint-level coverage of the same flows through HTTP).
"""

import asyncio
from typing import Any

import pytest

from app.core.config import Settings
from app.core.siris import SirisAI
from app.cortex.orchestrator import Cortex
from app.llm.base import LLMResponse, ToolCall
from app.plugins.base import Tool, ToolPermission


class _FailingTool(Tool):
    name = "flaky_lookup"
    description = "Test tool that always raises."
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def run(self, **kwargs: Any) -> Any:
        raise RuntimeError("cloud API has no client-listing endpoint")


class _ConfirmRequiredTool(Tool):
    name = "dangerous_action"
    description = "Test tool requiring confirmation."
    permission = ToolPermission.CONFIRM_REQUIRED
    parameters = {"type": "object", "properties": {"target": {"type": "string"}}, "required": ["target"]}

    def run(self, target: str = "", **kwargs: Any) -> Any:
        return {"acted_on": target}


class _FixedLLMClient:
    def __init__(self, response: LLMResponse) -> None:
        self._response = response

    async def generate(
        self, messages: list[dict[str, Any]], *, tools: list[dict[str, Any]] | None = None, **kwargs: object
    ) -> LLMResponse:
        return self._response

    async def aclose(self) -> None:
        pass


class _SequenceLLMClient:
    def __init__(self, responses: list[LLMResponse]) -> None:
        self._responses = list(responses)

    async def generate(
        self, messages: list[dict[str, Any]], *, tools: list[dict[str, Any]] | None = None, **kwargs: object
    ) -> LLMResponse:
        return self._responses.pop(0)

    async def aclose(self) -> None:
        pass


class _FailingLLMClient:
    async def generate(
        self, messages: list[dict[str, Any]], *, tools: list[dict[str, Any]] | None = None, **kwargs: object
    ) -> LLMResponse:
        raise RuntimeError("backend unreachable")

    async def aclose(self) -> None:
        pass


class _RecordingLLMClient:
    """Records every messages list it's called with and returns queued
    responses in order -- for asserting exactly what history reached the
    model on a later call."""

    def __init__(self, responses: list[LLMResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[list[dict[str, Any]]] = []

    async def generate(
        self, messages: list[dict[str, Any]], *, tools: list[dict[str, Any]] | None = None, **kwargs: object
    ) -> LLMResponse:
        self.calls.append(messages)
        return self._responses.pop(0)

    async def aclose(self) -> None:
        pass


def _siris(llm: Any, settings: Settings | None = None) -> SirisAI:
    siris = SirisAI(settings=settings or Settings())
    siris.llm = llm
    return siris


def test_process_with_no_tool_call_returns_text_and_persists_turn() -> None:
    siris = _siris(_FixedLLMClient(LLMResponse(text="hi there")))
    conversation_id = siris.conversation.create_conversation()

    result = asyncio.run(Cortex().process(siris, conversation_id, "tell me a story", use_context=False, use_tools=False))

    assert result.response == "hi there"
    assert result.tool_call is None
    assert result.plan == []
    assert result.error is None

    history = siris.conversation.get_messages(conversation_id)
    assert [m["role"] for m in history] == ["user", "assistant"]
    assert history[-1]["content"] == "hi there"


def test_process_runs_a_tool_then_feeds_result_back_for_final_text() -> None:
    responses = _SequenceLLMClient(
        [
            LLMResponse(tool_calls=[ToolCall(name="echo", arguments={"message": "ping"})]),
            LLMResponse(text="Echoed ping for you."),
        ]
    )
    siris = _siris(responses)
    conversation_id = siris.conversation.create_conversation()

    result = asyncio.run(Cortex().process(siris, conversation_id, "please echo", use_context=False))

    assert result.tool_call is not None
    assert result.tool_call.name == "echo"
    assert result.response == "Echoed ping for you."

    history = siris.conversation.get_messages(conversation_id)
    assert [m["role"] for m in history] == ["user", "tool", "assistant"]


def test_follow_up_synthesis_call_includes_the_honesty_nudge() -> None:
    """Live-hit case (2026-09-06): asked "what routines AND goals do you
    have", the model called list_routines (its one tool budget for the
    turn) then confidently invented an answer about goals it never
    checked, rather than saying it hadn't looked. The follow-up call
    that produces the final answer needs to be told it's only seeing one
    tool's result, explicitly, or nothing stops that guess."""
    from app.cortex.orchestrator import _SYNTHESIS_HONESTY_NUDGE

    responses = _RecordingLLMClient(
        [
            LLMResponse(tool_calls=[ToolCall(name="echo", arguments={"message": "ping"})]),
            LLMResponse(text="Echoed ping for you."),
        ]
    )
    siris = _siris(responses)
    conversation_id = siris.conversation.create_conversation()

    asyncio.run(Cortex().process(siris, conversation_id, "please echo", use_context=False))

    follow_up_call_messages = responses.calls[1]
    assert follow_up_call_messages[-1] == {"role": "system", "content": _SYNTHESIS_HONESTY_NUDGE}


def test_follow_up_synthesis_call_after_a_tool_failure_includes_the_error_nudge() -> None:
    from app.cortex.guards import ERROR_NUDGE as _SYNTHESIS_HONESTY_NUDGE

    responses = _RecordingLLMClient(
        [
            LLMResponse(tool_calls=[ToolCall(name="flaky_lookup", arguments={})]),
            LLMResponse(text="I couldn't check that."),
        ]
    )
    siris = _siris(responses)
    siris.tools.register(_FailingTool())
    conversation_id = siris.conversation.create_conversation()

    asyncio.run(Cortex().process(siris, conversation_id, "who's connected?", use_context=False))

    follow_up_call_messages = responses.calls[1]
    assert follow_up_call_messages[-1] == {"role": "system", "content": _SYNTHESIS_HONESTY_NUDGE}


def test_process_tool_failure_is_explained_in_plain_language_not_raised() -> None:
    """Live-hit case (2026-09): unifi_list_clients always raises since the
    cloud API it talks to has no client-listing endpoint. That shouldn't
    surface as a raw "Tool 'X' failed." error to a plain-English-only
    chat UI -- it should get the same follow-up-synthesis treatment a
    successful result does."""
    responses = _SequenceLLMClient(
        [
            LLMResponse(tool_calls=[ToolCall(name="flaky_lookup", arguments={})]),
            LLMResponse(text="I couldn't check that -- that data isn't available right now."),
        ]
    )
    siris = _siris(responses)
    siris.tools.register(_FailingTool())
    conversation_id = siris.conversation.create_conversation()

    result = asyncio.run(Cortex().process(siris, conversation_id, "who's connected?", use_context=False))

    assert result.error is None
    assert result.response == "I couldn't check that -- that data isn't available right now."
    assert result.tool_call is None

    history = siris.conversation.get_messages(conversation_id)
    assert [m["role"] for m in history] == ["user", "tool", "assistant"]
    assert "cloud API has no client-listing endpoint" in history[1]["content"]


def test_process_tool_failure_still_answers_when_synthesis_produces_no_text() -> None:
    """4.48: an empty follow-up used to end the turn with error="Tool 'x' failed." and SirisOS showed nothing."""
    responses = _SequenceLLMClient(
        [
            LLMResponse(tool_calls=[ToolCall(name="flaky_lookup", arguments={})]),
            LLMResponse(text=None),
        ]
    )
    siris = _siris(responses)
    siris.tools.register(_FailingTool())
    conversation_id = siris.conversation.create_conversation()

    result = asyncio.run(Cortex().process(siris, conversation_id, "who's connected?", use_context=False))

    assert result.error is None
    assert result.response == "I couldn't get that: cloud API has no client-listing endpoint"


def test_process_with_use_planner_delegates_to_planner_and_returns_plan() -> None:
    responses = _SequenceLLMClient(
        [
            LLMResponse(tool_calls=[ToolCall(name="echo", arguments={"message": "one"})]),
            LLMResponse(text="Done."),
        ]
    )
    siris = _siris(responses)
    conversation_id = siris.conversation.create_conversation()

    result = asyncio.run(Cortex(max_plan_steps=5).process(siris, conversation_id, "do a thing", use_context=False, use_planner=True))

    assert [step.name for step in result.plan] == ["echo"]
    assert result.response == "Done."
    assert result.tool_call is None


def test_process_returns_error_result_when_llm_call_fails() -> None:
    siris = _siris(_FailingLLMClient())
    conversation_id = siris.conversation.create_conversation()

    result = asyncio.run(Cortex().process(siris, conversation_id, "tell me a story", use_context=False, use_tools=False))

    assert result.model_down and result.error.startswith("My model isn't answering right now")
    assert result.response is None


# -- Persona (a hardening pass, milestone 45)


def test_process_prepends_persona_when_configured() -> None:
    llm = _RecordingLLMClient([LLMResponse(text="hi there")])
    siris = _siris(llm, settings=Settings(persona="You are Jarvis: dry wit, always precise."))
    conversation_id = siris.conversation.create_conversation()

    asyncio.run(Cortex().process(siris, conversation_id, "tell me a story", use_context=False))

    sent = llm.calls[0]
    assert sent[0] == {"role": "system", "content": "You are Jarvis: dry wit, always precise."}
    assert sent[-1] == {"role": "user", "content": "tell me a story"}


def test_process_omits_persona_message_when_not_configured() -> None:
    llm = _RecordingLLMClient([LLMResponse(text="hi there")])
    siris = _siris(llm)  # default Settings() -- empty persona
    conversation_id = siris.conversation.create_conversation()

    asyncio.run(Cortex().process(siris, conversation_id, "tell me a story", use_context=False))

    assert all(m["role"] != "system" for m in llm.calls[0])


def test_process_puts_persona_before_context() -> None:
    llm = _RecordingLLMClient([LLMResponse(text="hi there")])
    siris = _siris(llm, settings=Settings(persona="You are Jarvis."))
    conversation_id = siris.conversation.create_conversation()

    asyncio.run(Cortex().process(siris, conversation_id, "tell me a story", use_context=True))

    system_messages = [m for m in llm.calls[0] if m["role"] == "system"]
    assert len(system_messages) == 2
    assert system_messages[0]["content"] == "You are Jarvis."
    assert system_messages[1]["content"].startswith("Context")


def test_confirm_prepends_persona_when_configured() -> None:
    llm = _RecordingLLMClient([LLMResponse(text="Confirmed and done.")])
    siris = _siris(llm, settings=Settings(persona="You are Jarvis."))
    conversation_id = siris.conversation.create_conversation()
    siris.conversation.add_message(conversation_id, role="user", content="do the risky thing")

    asyncio.run(Cortex().confirm(siris, conversation_id, "echo", {"message": "confirmed"}))

    follow_up_messages = llm.calls[0]
    assert follow_up_messages[0] == {"role": "system", "content": "You are Jarvis."}


def test_a_prior_turns_tool_call_is_replayed_as_real_history_on_the_next_turn() -> None:
    """The gap milestone 10 flagged and Cortex._load_messages now closes:
    a tool call from an earlier turn shows up on a later turn as the same
    assistant-tool_calls + tool-result pair the in-turn follow-up call
    already uses, not just whatever text the model said about it."""
    llm = _RecordingLLMClient(
        [
            LLMResponse(tool_calls=[ToolCall(name="echo", arguments={"message": "ping"})]),
            LLMResponse(text="Echoed ping for you."),
            LLMResponse(text="You asked me to echo 'ping' last turn."),
        ]
    )
    siris = _siris(llm)
    conversation_id = siris.conversation.create_conversation()

    asyncio.run(Cortex().process(siris, conversation_id, "please echo ping", use_context=False))
    result = asyncio.run(Cortex().process(siris, conversation_id, "what did you just do?", use_context=False))

    assert result.response == "You asked me to echo 'ping' last turn."
    second_turn_messages = llm.calls[-1]
    assert {"role": "user", "content": "please echo ping"} in second_turn_messages
    assert {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"function": {"name": "echo", "arguments": {"message": "ping"}}}],
    } in second_turn_messages
    assert {"role": "tool", "content": '{"echo": "ping"}'} in second_turn_messages
    assert {"role": "assistant", "content": "Echoed ping for you."} in second_turn_messages
    assert second_turn_messages[-1] == {"role": "user", "content": "what did you just do?"}


def test_confirm_runs_the_tool_and_persists_without_a_fresh_user_message() -> None:
    siris = _siris(_FixedLLMClient(LLMResponse(text="Confirmed and done.")))
    conversation_id = siris.conversation.create_conversation()
    siris.conversation.add_message(conversation_id, role="user", content="do the risky thing")

    result = asyncio.run(Cortex().confirm(siris, conversation_id, "echo", {"message": "confirmed"}))

    assert result.tool_call is not None
    assert result.tool_call.result == {"echo": "confirmed"}
    history = siris.conversation.get_messages(conversation_id)
    assert [m["role"] for m in history] == ["user", "tool", "assistant"]


def test_confirm_with_use_planner_continues_the_plan_after_the_confirmed_step() -> None:
    """A plan that stopped for confirmation, once confirmed with
    use_planner=True, keeps going instead of ending the turn after just
    the one step -- further tool calls run, and the final answer only
    comes back once the model is satisfied."""
    llm = _SequenceLLMClient(
        [
            LLMResponse(tool_calls=[ToolCall(name="echo", arguments={"message": "step 2"})]),
            LLMResponse(text="All done after confirming."),
        ]
    )
    siris = _siris(llm)
    siris.tools.register(_ConfirmRequiredTool())
    conversation_id = siris.conversation.create_conversation()
    siris.conversation.add_message(conversation_id, role="user", content="do the risky thing then echo")

    result = asyncio.run(
        Cortex().confirm(siris, conversation_id, "dangerous_action", {"target": "prod-server"}, use_planner=True)
    )

    assert [step.name for step in result.plan] == ["dangerous_action", "echo"]
    assert result.plan[0].result == {"acted_on": "prod-server"}
    assert result.plan[1].result == {"echo": "step 2"}
    assert result.response == "All done after confirming."
    assert result.pending_confirmation is None
    assert result.error is None

    history = siris.conversation.get_messages(conversation_id)
    assert [m["role"] for m in history] == ["user", "tool", "tool", "assistant"]


def test_confirm_with_use_planner_can_stop_on_another_confirmation_required() -> None:
    llm = _SequenceLLMClient([LLMResponse(tool_calls=[ToolCall(name="dangerous_action", arguments={"target": "db"})])])
    siris = _siris(llm)
    siris.tools.register(_ConfirmRequiredTool())
    conversation_id = siris.conversation.create_conversation()
    siris.conversation.add_message(conversation_id, role="user", content="do two risky things")

    result = asyncio.run(
        Cortex().confirm(siris, conversation_id, "dangerous_action", {"target": "web-server"}, use_planner=True)
    )

    # The first (already-confirmed) step shows up in `plan`; the second one
    # never ran -- it's surfaced as a fresh pending_confirmation instead.
    assert [step.name for step in result.plan] == ["dangerous_action"]
    assert result.plan[0].arguments == {"target": "web-server"}
    assert result.pending_confirmation == ("dangerous_action", {"target": "db"})
    assert result.response is None


def test_confirm_without_use_planner_does_not_continue_even_with_a_confirm_required_tool() -> None:
    """use_planner defaults to False -- confirming a tool that happens to
    have come from a plan, without opting in, behaves exactly like
    confirming any other single tool call: one follow-up call, done."""
    siris = _siris(_FixedLLMClient(LLMResponse(text="Confirmed and done.")))
    siris.tools.register(_ConfirmRequiredTool())
    conversation_id = siris.conversation.create_conversation()

    result = asyncio.run(Cortex().confirm(siris, conversation_id, "dangerous_action", {"target": "prod-server"}))

    assert result.plan == []
    assert result.tool_call is not None
    assert result.tool_call.name == "dangerous_action"
    assert result.response == "Confirmed and done."


# -- Performance hardening pass: a blocking tool call (or context build)
# inside Cortex must not block the event loop for any *other* concurrent
# Cortex call -- see the module docstring for why (this process is a
# single uvicorn worker/event loop).


class _SlowTool(Tool):
    name = "slow_tool"
    description = "Test tool that blocks synchronously, simulating a slow external HTTP call."
    permission = ToolPermission.SAFE_ACTION
    parameters = {"type": "object", "properties": {}, "required": []}

    def run(self, **kwargs: Any) -> Any:
        import time

        time.sleep(0.3)
        return {"done": True}


class _ToolThenTextLLMClient:
    """Stateless (reads only the `messages`/`tools` this specific call
    was given), so it's safe to share across two concurrent Cortex calls
    without their turns crossing: offered tools and no tool has run in
    this conversation yet -> call it; otherwise (the follow-up call,
    which Cortex._run_single_tool makes with no `tools` offered) ->
    produce final text."""

    async def generate(
        self, messages: list[dict[str, Any]], *, tools: list[dict[str, Any]] | None = None, **kwargs: object
    ) -> LLMResponse:
        if tools:
            return LLMResponse(tool_calls=[ToolCall(name="slow_tool", arguments={})])
        return LLMResponse(text="done")

    async def aclose(self) -> None:
        pass


def test_a_slow_tool_call_does_not_block_a_concurrent_chat_call(monkeypatch: pytest.MonkeyPatch) -> None:
    """The actual property this milestone's asyncio.to_thread() change
    exists for: two concurrent (non-planner) chat turns, each calling a
    tool that blocks synchronously, overlap instead of waiting behind one
    event loop. Each call waits until the other is running too, so this
    can't pass serialized, and a slow machine can't fail it."""
    import threading

    meet = threading.Barrier(2, timeout=20)
    met: list[int] = []

    def run(self: Any, **kwargs: Any) -> str:
        met.append(meet.wait())
        return "ok"

    monkeypatch.setattr(_SlowTool, "run", run)
    siris = _siris(_ToolThenTextLLMClient())
    if siris.tools.get("slow_tool") is None:
        siris.tools.register(_SlowTool())
    conversation_a = siris.conversation.create_conversation()
    conversation_b = siris.conversation.create_conversation()

    async def _run_both() -> list[Any]:
        return await asyncio.gather(
            Cortex().process(siris, conversation_a, "call the slow tool", use_context=False),
            Cortex().process(siris, conversation_b, "call the slow tool", use_context=False),
        )

    results = asyncio.run(_run_both())

    assert all(r.response == "done" for r in results)
    assert sorted(met) == [0, 1]  # both were in it at once


def test_a_slow_context_build_does_not_block_a_concurrent_chat_call() -> None:
    """Same property, for ContextEngine.build() (also run via
    asyncio.to_thread() -- see Cortex.process()) rather than a tool call."""
    import threading

    from app.context.engine import ContextEngine

    meet = threading.Barrier(2, timeout=20)
    met: list[int] = []

    class _SlowContextEngine(ContextEngine):
        def build(self, siris: Any, prompt: str) -> str | None:
            met.append(meet.wait())
            return "slow context"

    siris = _siris(_FixedLLMClient(LLMResponse(text="done")))
    siris.context = _SlowContextEngine()
    conversation_a = siris.conversation.create_conversation()
    conversation_b = siris.conversation.create_conversation()

    async def _run_both() -> None:
        await asyncio.gather(
            Cortex().process(siris, conversation_a, "tell me a story", use_context=True, use_tools=False),
            Cortex().process(siris, conversation_b, "tell me a story", use_context=True, use_tools=False),
        )

    asyncio.run(_run_both())
    assert sorted(met) == [0, 1]


# -- Automatic memory extraction (a hardening pass): SIRISAI_AUTO_MEMORY_EXTRACTION_ENABLED,
# defaulted to False for the whole test suite (see conftest.py) so every
# test above this line is unaffected -- these opt back in explicitly.


class _MainThenExtractionLLMClient:
    """Returns a fixed main-turn response for anything else, but
    recognizes _maybe_extract_memory()'s own system prompt and, on its
    first call, chooses to call `remember`; on the follow-up call (whose
    last message is the tool result), says there's nothing more to add.
    Stateless per exchange (keyed off message shape, not call count), so
    it's safe to reuse across multiple process()/confirm() calls."""

    def __init__(self, main_response: LLMResponse, memory_content: str = "User prefers dark roast coffee.") -> None:
        self._main_response = main_response
        self._memory_content = memory_content
        self.extraction_calls = 0

    async def generate(
        self, messages: list[dict[str, Any]], *, tools: list[dict[str, Any]] | None = None, **kwargs: object
    ) -> LLMResponse:
        if messages and messages[0].get("content", "").startswith("You just handled one exchange"):
            self.extraction_calls += 1
            if messages[-1].get("role") == "tool":
                return LLMResponse(text="Saved.")
            return LLMResponse(tool_calls=[ToolCall(name="remember", arguments={"content": self._memory_content})])
        return self._main_response

    async def aclose(self) -> None:
        pass


def test_process_runs_automatic_memory_extraction_after_a_real_response() -> None:
    settings = Settings(auto_memory_extraction_enabled=True)
    siris = _siris(_MainThenExtractionLLMClient(LLMResponse(text="Sure, here's the weather.")), settings=settings)
    conversation_id = siris.conversation.create_conversation()

    result = asyncio.run(Cortex().process(siris, conversation_id, "I prefer dark roast coffee.", use_context=False, use_tools=False))

    assert result.response == "Sure, here's the weather."
    assert any("dark roast coffee" in m["content"] for m in siris.memory.recall())


def test_automatic_memory_extraction_stays_off_by_default() -> None:
    siris = _siris(_MainThenExtractionLLMClient(LLMResponse(text="Sure.")))  # default Settings() -- disabled
    conversation_id = siris.conversation.create_conversation()
    before_ids = {m["id"] for m in siris.memory.recall()}

    asyncio.run(Cortex().process(siris, conversation_id, "tell me a story", use_context=False, use_tools=False))

    # The shared test database can already carry memories from earlier tests in
    # this run, so assert no new row was added rather than an empty store --
    # recall() itself bumps recall_count/last_recalled_at on existing rows, so
    # comparing ids (not full dicts) avoids a false positive from that.
    assert {m["id"] for m in siris.memory.recall()} == before_ids


def test_automatic_memory_extraction_never_touches_the_visible_transcript() -> None:
    settings = Settings(auto_memory_extraction_enabled=True)
    siris = _siris(_MainThenExtractionLLMClient(LLMResponse(text="Sure.")), settings=settings)
    conversation_id = siris.conversation.create_conversation()

    asyncio.run(Cortex().process(siris, conversation_id, "tell me a story", use_context=False, use_tools=False))

    transcript = siris.conversation.get_messages(conversation_id)
    assert [m["role"] for m in transcript] == ["user", "assistant"]  # no extraction tool-call rows mixed in


def test_automatic_memory_extraction_failure_does_not_affect_the_turns_own_response() -> None:
    class _RaisingOnExtractionClient:
        async def generate(
            self, messages: list[dict[str, Any]], *, tools: list[dict[str, Any]] | None = None, **kwargs: object
        ) -> LLMResponse:
            if messages and messages[0].get("content", "").startswith("You just handled one exchange"):
                raise RuntimeError("extraction backend unreachable")
            return LLMResponse(text="Sure.")

        async def aclose(self) -> None:
            pass

    settings = Settings(auto_memory_extraction_enabled=True)
    siris = _siris(_RaisingOnExtractionClient(), settings=settings)
    conversation_id = siris.conversation.create_conversation()

    result = asyncio.run(Cortex().process(siris, conversation_id, "tell me a story", use_context=False, use_tools=False))

    assert result.response == "Sure."  # the turn's own answer is unaffected by extraction blowing up
    assert result.error is None


def test_automatic_memory_extraction_is_skipped_when_the_turn_itself_errored() -> None:
    settings = Settings(auto_memory_extraction_enabled=True)
    siris = _siris(_FailingLLMClient(), settings=settings)
    conversation_id = siris.conversation.create_conversation()
    before_ids = {m["id"] for m in siris.memory.recall()}

    result = asyncio.run(Cortex().process(siris, conversation_id, "tell me a story", use_context=False, use_tools=False))

    assert result.error is not None
    # Shared test database again -- compare ids, not full rows: assert no new
    # memory was added, not that the store is empty (see comment above).
    assert {m["id"] for m in siris.memory.recall()} == before_ids


def test_automatic_memory_extraction_records_its_own_honest_audit_trigger() -> None:
    settings = Settings(auto_memory_extraction_enabled=True)
    siris = _siris(_MainThenExtractionLLMClient(LLMResponse(text="Sure.")), settings=settings)
    conversation_id = siris.conversation.create_conversation()

    asyncio.run(Cortex().process(siris, conversation_id, "I use a Synology NAS.", use_context=False, use_tools=False))

    entries = siris.audit.find_recent("remember", limit=5)
    assert entries
    assert "automatic memory extraction" in entries[0]["trigger"]
    assert "planner: step" not in entries[0]["trigger"]


def test_confirm_does_not_run_automatic_memory_extraction() -> None:
    settings = Settings(auto_memory_extraction_enabled=True)
    siris = _siris(_MainThenExtractionLLMClient(LLMResponse(text="Confirmed and done.")), settings=settings)
    siris.tools.register(_ConfirmRequiredTool())
    conversation_id = siris.conversation.create_conversation()
    before_ids = {m["id"] for m in siris.memory.recall()}

    result = asyncio.run(Cortex().confirm(siris, conversation_id, "dangerous_action", {"target": "the-thing"}))

    assert result.tool_call is not None
    # A confirmation isn't the user stating a fact, so extraction is skipped
    # (it used to run and re-save whatever the action touched).
    assert {m["id"] for m in siris.memory.recall()} == before_ids


def test_automatic_memory_extraction_uses_the_fast_model_role_when_configured() -> None:
    from app.llm.router import ModelRouter

    main = _MainThenExtractionLLMClient(LLMResponse(text="Sure."))
    fast = _MainThenExtractionLLMClient(LLMResponse(text="(fast client should not answer the main turn)"))
    settings = Settings(auto_memory_extraction_enabled=True)
    siris = _siris(main, settings=settings)
    siris.model_router = ModelRouter(fast=fast, policy="off", fast_max_prompt_chars=120)
    conversation_id = siris.conversation.create_conversation()

    result = asyncio.run(Cortex().process(siris, conversation_id, "I use a Synology NAS.", use_context=False, use_tools=False))

    assert result.response == "Sure."  # the main turn still used the general client, unaffected
    assert fast.extraction_calls > 0  # but extraction itself ran on the fast client
    assert any("dark roast coffee" in m["content"] for m in siris.memory.recall())


def test_extraction_pre_check_only_fires_for_statements_about_the_user() -> None:
    from app.cortex.orchestrator import _worth_extracting

    assert _worth_extracting("I prefer dark roast coffee.")
    assert _worth_extracting("Remember that my NAS is a Synology DS920.")
    assert _worth_extracting("My favourite colour is teal")
    assert not _worth_extracting("What's my favourite coffee?")
    assert not _worth_extracting("I'm heading to bed?")
    assert not _worth_extracting("Turn on the office light")
    assert not _worth_extracting("Good morning!")
    assert not _worth_extracting("(user confirmed: home_assistant_call_service)")


# -- Push notification when a chat turn needs confirmation (a hardening
# pass, 2026-09-27): the user may not be watching the app right when the
# model picks a CONFIRM_REQUIRED tool. Shares app/notify/confirmation.py
# with RoutineRunner (see tests/test_notify_confirmation.py for that
# module's own behavior); these check Cortex actually calls it.


def test_process_notifies_when_a_tool_call_needs_confirmation(monkeypatch: Any) -> None:
    calls = []
    monkeypatch.setattr(
        "app.cortex.orchestrator.notify_confirmation_needed",
        lambda siris, context, name, arguments: calls.append((context, name, arguments)),
    )
    siris = _siris(_FixedLLMClient(LLMResponse(tool_calls=[ToolCall(name="dangerous_action", arguments={"target": "prod"})])))
    siris.tools.register(_ConfirmRequiredTool())
    conversation_id = siris.conversation.create_conversation()

    result = asyncio.run(Cortex().process(siris, conversation_id, "do the dangerous thing", use_context=False))

    assert result.pending_confirmation == ("dangerous_action", {"target": "prod"})
    assert calls == [("SirisAI", "dangerous_action", {"target": "prod"})]


def test_process_does_not_notify_when_nothing_needs_confirming(monkeypatch: Any) -> None:
    calls = []
    monkeypatch.setattr("app.cortex.orchestrator.notify_confirmation_needed", lambda *a, **k: calls.append(a))
    siris = _siris(_FixedLLMClient(LLMResponse(text="all good")))
    conversation_id = siris.conversation.create_conversation()

    asyncio.run(Cortex().process(siris, conversation_id, "tell me a story", use_context=False, use_tools=False))

    assert calls == []


def test_confirm_continuation_notifies_on_a_second_pending_confirmation(monkeypatch: Any) -> None:
    """use_planner=true confirming one step can immediately hit another
    CONFIRM_REQUIRED tool (PlanResult.pending_confirmation) -- that also
    deserves a push, not just the very first one in a turn."""
    calls = []
    monkeypatch.setattr(
        "app.cortex.orchestrator.notify_confirmation_needed",
        lambda siris, context, name, arguments: calls.append((name, arguments)),
    )
    siris = _siris(
        _SequenceLLMClient([LLMResponse(tool_calls=[ToolCall(name="dangerous_action", arguments={"target": "second"})])])
    )
    siris.tools.register(_ConfirmRequiredTool())
    conversation_id = siris.conversation.create_conversation()

    result = asyncio.run(
        Cortex().confirm(siris, conversation_id, "dangerous_action", {"target": "first"}, use_planner=True)
    )

    assert result.pending_confirmation == ("dangerous_action", {"target": "second"})
    assert calls == [("dangerous_action", {"target": "second"})]


def test_a_failing_notification_does_not_break_the_turn(monkeypatch: Any) -> None:
    monkeypatch.setattr(
        "app.cortex.orchestrator.notify_confirmation_needed",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("ntfy down")),
    )
    siris = _siris(_FixedLLMClient(LLMResponse(tool_calls=[ToolCall(name="dangerous_action", arguments={"target": "x"})])))
    siris.tools.register(_ConfirmRequiredTool())
    conversation_id = siris.conversation.create_conversation()

    result = asyncio.run(Cortex().process(siris, conversation_id, "do it", use_context=False))

    assert result.pending_confirmation == ("dangerous_action", {"target": "x"})
    assert result.error is None
