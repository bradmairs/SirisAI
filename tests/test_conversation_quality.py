"""4.69: talking like a person. Small talk gets no tools, a reply that gave up is tried again without them, and a long
conversation or a big result is cut to what the model can read, never losing the question."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.context.engine import OPEN_QUESTION
from app.core.config import Settings
from app.core.siris import SirisAI
from app.cortex import talk
from app.cortex.orchestrator import Cortex
from app.llm.base import LLMResponse, ToolCall
from app.llm.ollama import OllamaClient
from app.llm.window import fit, tokens

EVALS = Path(__file__).parent.parent / "evals"


def _user(text: str) -> dict[str, Any]:
    return {"role": "user", "content": text}


@pytest.mark.parametrize("said", [
    "I've had a pretty rough day at work.", "Tell me a joke", "How are you?", "thanks", "That's funny", "What do you think about Hemingway?",
    "I'm exhausted", "Write me a short poem about rain clouds", "What's the difference between TCP and UDP?", "Hey Siris",
])
def test_small_talk_needs_no_tools(said: str) -> None:
    assert talk.chatting(said, [_user(said)])


@pytest.mark.parametrize("said", [
    "I'm freezing", "I'm tired, turn off the lights", "What do you think of my sleep?", "good morning", "Do you think it will rain?",
    "I'm worried about the server", "Remember that I like jazz", "Tell me a story about my last workout", "yes", "Which would you watch on Plex?",
])
def test_anything_it_may_look_up_or_do_keeps_its_tools(said: str) -> None:
    assert not talk.chatting(said, [_user(said)])


def test_no_eval_question_that_needs_a_tool_is_taken_for_small_talk() -> None:
    wrong = []
    for name in ("everyday", "tool_choice"):
        for line in (EVALS / f"{name}.jsonl").read_text().splitlines():
            case = json.loads(line)
            for said in case.get("ask") or [case.get("prompt")]:
                if case.get("expect") and talk.chatting(said, [_user(said)]):
                    wrong.append(said)
    assert wrong == []


def test_a_follow_up_on_its_own_words_is_talk_but_not_on_something_looked_up() -> None:
    own = [_user("Name three composers"), {"role": "assistant", "content": "Bach, Holst and Elgar."}]
    more = _user("Tell me more about the second one")
    assert talk.chatting(more["content"], [*own, more])
    looked = [own[0], {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "brain_search", "arguments": {}}}]},
              {"role": "tool", "content": "[]"}, own[1]]
    assert not talk.chatting(more["content"], [*looked, more])
    save = _user("Save that")
    assert not talk.chatting(save["content"], [*own, save])


def test_a_chat_under_way_carries_on() -> None:
    chat = [_user("I've had a rough day"), {"role": "assistant", "content": "What happened, sir?"}]
    for said, talking in (("My boss moved a deadline forward.", True), ("Yeah, it's a bit much", True), ("It's dark in here", False),
                          ("yes", False), ("I need to buy milk", False), ("Is my boss coming to the meeting?", False)):
        assert talk.chatting(said, [*chat, _user(said)]) is talking, said
    assert not talk.chatting("My boss moved a deadline forward.", [_user("My boss moved a deadline forward.")])   # out of the blue: worth keeping


def test_spotting_a_reply_that_gave_up_or_claims_a_lookup() -> None:
    assert talk.stuck("None of the provided functions can answer this.")
    assert talk.stuck("I can’t help with that, sir.")
    assert talk.stuck("Done, sir. I've searched online for stress relief techniques.")
    assert not talk.stuck("I've checked: the lights are off.", [{"role": "tool", "content": "off"}])
    assert not talk.stuck("Sorry to hear that, sir. What happened?")


class Model:
    def __init__(self, *replies: LLMResponse) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[list[dict[str, Any]], Any]] = []

    async def generate(self, messages: list[dict[str, Any]], *, tools: Any = None, **kwargs: Any) -> LLMResponse:
        self.calls.append((messages, tools))
        return self.replies.pop(0)


def _ask(model: Model, prompt: str, conversation: str, planner: bool = False) -> tuple[SirisAI, Any]:
    siris = SirisAI(settings=Settings(), llm=model)
    return siris, asyncio.run(Cortex().process(siris, conversation, prompt, use_planner=planner))


def test_small_talk_reaches_the_model_without_tools_and_a_request_with_them(client: TestClient) -> None:
    model = Model(LLMResponse(text="Sorry to hear it, sir."))
    _ask(model, "I've had a pretty rough day at work.", "talk-1", planner=True)
    assert model.calls[0][1] is None and model.calls[0][0][-2]["content"].endswith(talk.TALKING)
    model = Model(LLMResponse(text="You have none."))
    _ask(model, "What goals do I have?", "talk-2", planner=True)
    assert model.calls[0][1]


@pytest.mark.parametrize("planner", [False, True])
def test_a_reply_that_gave_up_is_asked_again_without_tools_and_thats_whats_kept(client: TestClient, planner: bool) -> None:
    model = Model(LLMResponse(text="None of the provided functions can answer that."), LLMResponse(text="Try a warm bath, sir."))
    siris, result = _ask(model, "Any tips for a sore neck?", f"talk-3-{planner}", planner)
    assert result.response == "Try a warm bath, sir."
    assert len(model.calls) == 2 and model.calls[1][1] is None
    assert model.calls[1][0][-1]["content"] == "Any tips for a sore neck?"
    kept = [m["content"] for m in siris.conversation.get_messages(f"talk-3-{planner}") if m["role"] == "assistant"]
    assert kept == ["Try a warm bath, sir."]


def test_an_answer_from_a_tool_isnt_asked_again(client: TestClient) -> None:
    model = Model(LLMResponse(text=None, tool_calls=[ToolCall(name="list_goals", arguments={})]), LLMResponse(text="I've checked: no goals."))
    _, result = _ask(model, "What goals do I have?", "talk-4")
    assert result.response.startswith("I've checked") and len(model.calls) == 2


def test_an_answer_to_todays_question_keeps_its_tools(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    model = Model(LLMResponse(text="Thanks, sir."))
    siris = SirisAI(settings=Settings(), llm=model)
    monkeypatch.setattr(siris.context, "build", lambda *_: f"{OPEN_QUESTION} “How was the site visit?”")
    asyncio.run(Cortex().process(siris, "talk-5", "It was long and stressful", use_planner=True))
    assert model.calls[0][1]


# -- the model's context -------------------------------------------------------------------------------------------------------

def _long() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = [{"role": "system", "content": "You are SirisAI."}]
    for i in range(10):
        out += [_user(f"question {i} " + "x" * 400), {"role": "assistant", "content": f"answer {i} " + "y" * 400}]
    return out


def test_what_fits_is_left_alone() -> None:
    messages = _long()
    assert fit(messages, None, 32000) is messages and fit(messages, None, None) is messages


def test_the_oldest_exchanges_go_first_and_whole() -> None:
    out = fit([*_long(), _user("and now?")], None, 2048)
    assert out[0]["content"] == "You are SirisAI." and out[-1]["content"] == "and now?"
    assert out[1]["role"] == "user" and out[-2]["content"].startswith("answer 9")
    assert sum(tokens(m["content"]) for m in out) < 2048 - 800


def test_a_huge_result_never_pushes_out_the_question() -> None:
    messages = [*_long(), _user("Is the garage open?"), {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "x", "arguments": {}}}]},
                {"role": "tool", "content": "garage: open " + "z" * 90000}]
    out = fit(messages, None, 4096)
    assert any(m["content"] == "Is the garage open?" for m in out)
    assert out[-1]["content"].startswith("garage: open") and "cut short" in out[-1]["content"]
    assert sum(tokens(m["content"]) for m in out) < 4096 - 700
    assert len(messages[-1]["content"]) > 90000   # what's kept in the conversation isn't touched


def test_the_client_fits_calls_to_the_servers_own_context() -> None:
    import httpx

    sent: list[dict[str, Any]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": "ok"}})

    ollama = OllamaClient("http://o", "llama3.1:8b", transport=httpx.MockTransport(answer))
    messages = [*_long(), _user("and now?")]
    asyncio.run(ollama.generate(messages))
    ollama.window = 2048
    asyncio.run(ollama.generate(messages))
    assert len(sent[0]["messages"]) == len(messages) > len(sent[1]["messages"])
    assert "options" not in sent[1]   # the server's own context isn't changed


def test_the_running_client_learns_the_servers_context(client: TestClient) -> None:
    from app.upkeep import model_server

    siris = SirisAI(settings=Settings(llm_provider="ollama"))
    siris.state.set(model_server.CTX_KEY, {"context": 16384})
    model_server._apply_context(siris)
    assert siris.llm._inner.window == 16384 and siris.llm._inner.num_ctx is None
