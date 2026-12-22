"""4.70: a message typed on a SirisOS card. The turn knows the card, and an answer to the day's question is saved as said."""
import asyncio
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.cortex import card_reply
from app.cortex.orchestrator import Cortex
from app.llm.base import LLMResponse, ToolCall
from app.plugins.builtin.second_brain import BrainLearnTool
from app.second_brain import asking
from tests.test_brain_asking import _asker, _cards
from tests.test_conversation_quality import Model
from tests.test_second_brain_jobs import DAY, FakeBrain

SUPER = {"title": "Finances", "kind": "fill_in", "detail": "Tell me where your super is, and how it's invested.", "worth": 5}


class Brain(FakeBrain):
    def learn(self, items: list[dict[str, Any]]) -> list[dict]:
        self.learned += items
        self.notes.update({i["title"]: i["content"] for i in items})
        return [{"title": i["title"], "action": "updated"} for i in items]


def _asked(*replies: LLMResponse, gap: dict[str, Any] = SUPER) -> tuple[Any, dict[str, Any], Model]:
    siris = _asker()
    siris.second_brain = Brain(gaps=[gap])
    siris.tools.register(BrainLearnTool(siris.second_brain))
    siris.llm = model = Model(*replies)
    asking.ask_today(siris, DAY)
    return siris, _cards(siris, asking.QUESTION)[0], model


def _say(siris: Any, said: str, card: dict[str, Any] | None, talk: str) -> Any:
    return asyncio.run(Cortex().process(siris, talk, said, card=card, use_planner=False))


def test_an_answer_on_the_card_is_saved_as_said_and_closes_it(client: TestClient) -> None:
    siris, card, model = _asked()
    result = _say(siris, "Hostplus, high growth", {"id": card["id"]}, "card-1")
    assert model.calls == [] and result.response == "Thanks. That's in Siris now, on Finances."
    saved = siris.second_brain.learned[0]
    assert saved["title"] == "Finances"
    assert saved["content"] == "Asked “Tell me where your super is, and how it's invested.”, Brad said: Hostplus, high growth"
    assert _cards(siris, asking.QUESTION) == [] and siris.attention.get(card["id"])["outcome"] == "Answered"
    assert asking.open_question(siris, DAY) is None
    assert asking.ask_today(siris, DAY.replace(month=12, day=1)) == {"asked": None}   # never asked again


@pytest.mark.parametrize("said", ["not sure", "What does high growth mean?", "I'll check tonight", "can you look in my email", "don't know"])
def test_what_isnt_an_answer_goes_to_the_model_with_the_card(client: TestClient, said: str) -> None:
    siris, card, model = _asked(LLMResponse(text="No worries."))
    assert _say(siris, said, {"id": card["id"], "title": "something else"}, f"card-2-{said}").response == "No worries."
    sent = "\n".join(m["content"] for m in model.calls[0][0] if m["role"] == "system")
    assert card_reply.REPLYING in sent and "Tell me where your super is" in sent and "something else" not in sent
    assert siris.second_brain.learned == [] and len(_cards(siris, asking.QUESTION)) == 1


def test_when_the_model_saves_the_answer_the_card_goes_too(client: TestClient) -> None:
    call = ToolCall(name="brain_learn", arguments={"title": "Finances", "content": "Super is with Hostplus, invested in high growth."})
    siris, card, _ = _asked(LLMResponse(text=None, tool_calls=[call]), LLMResponse(text="Saved."))
    _say(siris, "Please save that it's Hostplus, high growth", {"id": card["id"]}, "card-3")
    assert siris.second_brain.learned and _cards(siris, asking.QUESTION) == []


def test_a_save_that_fails_keeps_the_card(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    siris, card, model = _asked(LLMResponse(text="I couldn't save that."))
    monkeypatch.setattr(siris.second_brain, "learn", lambda items: (_ for _ in ()).throw(RuntimeError("locked")))
    assert _say(siris, "Hostplus", {"id": card["id"]}, "card-4").response == "I couldn't save that."
    assert len(model.calls) == 1 and len(_cards(siris, asking.QUESTION)) == 1


def test_a_sirisos_card_is_known_by_what_it_says_and_only_for_that_turn(client: TestClient) -> None:
    siris, _, model = _asked(LLMResponse(text="It's the archive's container."), LLMResponse(text="Hello."))
    _say(siris, "why?", {"title": "Engineering Archive is down", "body": "Timed out", "app": "Engineering Archive"}, "card-5")
    assert "Engineering Archive is down” Timed out" in "\n".join(m["content"] for m in model.calls[0][0] if m["role"] == "system")
    _say(siris, "Tell me a joke", None, "card-5")
    assert card_reply.REPLYING not in "\n".join(str(m["content"]) for m in model.calls[1][0])


def test_a_card_from_before_and_the_route(client: TestClient) -> None:
    assert asking.gap_of({"gap": "Health|fill_in|Tell me which GP|you go to."}) == {"title": "Health", "kind": "fill_in", "detail": "Tell me which GP|you go to."}
    assert asking.gap_of({}) is None
    from app.api.routes.siris import ChatRequest

    assert ChatRequest(prompt="x").card is None and ChatRequest(prompt="x", card={"id": 4}).card.id == 4
