"""4.119.0: keeping up with a conversation: "a bit brighter", "make that 30 minutes", "and eggs", "too loud"."""

import asyncio
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from app.core import taint, undo
from app.cortex import carry_on, followed, quick
from app.cortex.orchestrator import Cortex
from app.llm.base import LLMResponse
from app.plugins.base import Tool, ToolPermission
from tests.test_round_twenty import home as home  # noqa: F401 - the fixture


class _Model:
    asked = 0

    async def generate(self, messages: list[dict[str, Any]], *, tools: Any = None, **kwargs: Any) -> LLMResponse:
        type(self).asked += 1
        return LLMResponse(text="MODEL")

    async def aclose(self) -> None:
        pass


class _Lists(Tool):
    """A shopping list, as Home Assistant's tools give it."""

    description, permission = "", ToolPermission.SAFE_ACTION
    parameters: dict[str, Any] = {"type": "object", "properties": {"item": {"type": "string"}, "list_name": {"type": "string"}}, "required": []}

    def __init__(self, name: str, there: list[str]) -> None:
        self.name, self.there, self._client = name, there, self

    def get_todo_items(self, entity: str, status: str = "") -> list[dict[str, Any]]:
        return [{"summary": i} for i in self.there]

    def run(self, item: str = "", list_name: str = "", **_: Any) -> Any:
        if "add" in self.name:
            self.there.append(item)
            return {"added": item, "list": "todo.shopping_list"}
        self.there.remove(item)
        return {"completed": item, "list": "todo.shopping_list"}


@pytest.fixture
def chat(home: Any, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    siris = home if hasattr(home, "tools") else home.siris
    monkeypatch.setattr(siris, "llm", _Model())
    _Model.asked = 0
    siris.state.set(undo.KEY, [])
    siris.state.set(carry_on.KEY, None)
    for r in siris.reminders.list_pending():
        siris.reminders.cancel(r["id"])
    there: list[str] = []
    for name in ("home_assistant_add_todo_item", "home_assistant_complete_todo_item"):
        monkeypatch.setitem(siris.tools._tools, name, _Lists(name, there))  # noqa: SLF001
    conversation = siris.conversation.create_conversation()

    def say(*said: str) -> list[str]:
        out = []
        for text in said:
            result = asyncio.run(Cortex().process(siris, conversation, text, use_planner=False))
            out.append(result.response or ("ASKS" if result.pending_confirmation else str(result.error)))
        return out

    say.siris, say.list, say.conversation = siris, there, conversation   # type: ignore[attr-defined]
    monkeypatch.setattr("app.cortex.jot.the_list", lambda s, name: ("todo.shopping_list", "Shopping List") if (name or "shopping").startswith("shop") else None)
    taint.begin_turn("", "")
    return say


def calls(chat: Any, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    """What it did, without a house to do it to."""
    ran: list[tuple[str, dict[str, Any]]] = []
    real = chat.siris.run_tool

    def run(name: str, arguments: dict[str, Any], **more: Any) -> Any:
        if name in ("home_assistant_call_service", "home_assistant_media_control"):
            ran.append((name, arguments))
            return {"ok": True}
        return real(name, arguments, **more)

    monkeypatch.setattr(chat.siris, "run_tool", run)
    return ran


def test_a_light_little_by_little(chat: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    ran = calls(chat, monkeypatch)
    said = chat("turn on the lounge lamp", "too bright", "less", "too much", "40%", "off", "back on", "thanks", "dimmer")
    assert "MODEL" not in said, said
    assert len({str(a["entity_id"]) for _, a in ran}) == 1, ran
    data = [a.get("service_data") or a["service"] for _, a in ran]
    assert data[0] == "turn_on" and data[1] == data[2] and data[3]["brightness_pct"] > data[2]["brightness_pct"]   # too much of less is more
    assert data[4] == {"brightness_pct": 40} and data[5:7] == ["turn_off", "turn_on"] and len(data) == 8


def test_a_list_goes_on(chat: Any) -> None:
    said = chat("add milk to the shopping list", "and eggs", "and also bread and butter", "take off the eggs", "undo that")
    assert said == ["Added milk to the Shopping List.", "Added eggs to the Shopping List.", "Added bread and butter to the Shopping List.", "Ticked Eggs off the Shopping List.", "Undone: ticked off Eggs."]
    assert sorted(chat.list) == ["Bread", "Butter", "Eggs", "Milk"] and _Model.asked == 0


def test_a_timer_isnt_the_music(chat: Any) -> None:
    said = chat("set a timer for 5 minutes", "actually 10", "how long left?", "add 5 minutes", "stop it")
    assert said[1].startswith("Okay, 10 minutes left") and said[3].startswith("Okay, 15 minutes left") and said[4] == "Okay, cancelled: Timer."
    assert chat.siris.reminders.list_pending() == [] and _Model.asked == 0


def test_a_plan_changes_its_mind(chat: Any) -> None:
    from app.cortex import plans

    said = chat("turn off the lounge lamp in 20 minutes", "make that 30 minutes")
    waiting = plans.everything(chat.siris)
    assert said[1].startswith(("Okay, I'll turn the Lounge Lamp off at", "Okay, I'll turn the Lounge Lamp off tomorrow at")) and len(waiting) == 1   # the first one's gone
    assert chat("actually don't")[0].startswith("Okay, I won't") and plans.everything(chat.siris) == [] and _Model.asked == 0


def test_sums_go_on(chat: Any) -> None:
    assert chat("what's 15% of 80?", "plus 20", "times 2", "take off 10%")[1:] == ["12 plus 20 is 32.", "32 times 2 is 64.", "64 minus 10% is 57.6."]


@pytest.mark.parametrize("said", ["more", "40", "off", "and eggs", "for 20 minutes", "plus 20", "restart it", "both", "too loud", "make that 30 minutes", "which ones", "what time", "remind me the day before"])
def test_with_nothing_to_lean_on_its_the_models(chat: Any, said: str) -> None:
    assert carry_on.whole(chat.siris, chat.conversation, said) is None
    chat("what's 15% of 80?")
    assert carry_on.whole(chat.siris, chat.conversation, said) is None or said == "plus 20"


def test_too_loud_isnt_about_a_lamp(chat: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    calls(chat, monkeypatch)
    chat("turn on the lounge lamp")
    assert carry_on.whole(chat.siris, chat.conversation, "too loud") is None and carry_on.whole(chat.siris, chat.conversation, "faster") is None
    assert carry_on.whole(chat.siris, chat.conversation, "too bright") == "make the Lounge Lamp a bit dimmer"


def test_after_ten_minutes_its_a_new_conversation(chat: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    calls(chat, monkeypatch)
    chat("turn on the lounge lamp")
    assert followed.earlier(chat.siris, chat.conversation, "off") and not followed.earlier(chat.siris, chat.conversation, "off", now=datetime.now(UTC) + timedelta(minutes=11))


def test_yes_to_what_it_said_you_could_say(chat: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(carry_on, "_knows", lambda s, words, c=None: True)

    def after(answer: str, text: str) -> Any:
        c = chat.siris.conversation.create_conversation()
        chat.siris.conversation.add_message(c, role="user", content="any problems?")
        chat.siris.conversation.add_message(c, role="assistant", content=answer)
        return carry_on.whole(chat.siris, c, text)

    offered = "pihole has stopped. Say \"restart pihole\" and I'll try that."
    assert after(offered, "do it") == after(offered, "restart it") == "restart pihole"
    assert after("Okay. When you say \"movie time\" I'll know what you mean.", "yes") is None   # not an offer
    assert after("Say \"one thing\", or say \"another\".", "yes") is None and after("Say \"restart pihole\". Shall I?", "yes") is None


def test_days() -> None:
    today = date(2026, 12, 9)   # a Wednesday
    assert carry_on.named_days("what's on the day after tomorrow", today) == "what's on Friday" and carry_on.named_days("weather the day after tomorrow", today) == "weather on Friday"
    assert [carry_on.next_day(w, today) for w in ("what's on today", "what's on tomorrow", "what's on Sunday", "what's on")] == ["tomorrow", "friday", "monday", None]


def test_undo_never_reaches_past_the_last_thing(chat: Any) -> None:
    siris = chat.siris
    siris.state.set(undo.KEY, [])
    undo.record(siris, "home_assistant_add_todo_item", {"item": "Milk"}, {"list": "todo.shopping_list"}, None, "chat: x")
    undo.record(siris, "docker_restart_container", {"name": "plex"}, {"ok": True}, None, "chat: x")
    chat.list.append("Milk")
    said = undo.undo_last(siris)["message"]
    assert said == "I can't undo that one: I restarted plex. Before that I added Milk to the list: say \"undo that\" again for that one." and chat.list == ["Milk"]
    assert undo.undo_last(siris)["message"] == "Undone: added Milk to the list." and chat.list == []
    undo.record(siris, "docker_restart_container", {"name": "plex"}, {"ok": True}, None, "routine: nightly")   # not something you asked for
    assert undo.last(siris) is None


def test_the_volume_goes_back() -> None:
    prior = {"entity_id": "media_player.a", "state": "playing", "attributes": {"friendly_name": "Speaker", "volume_level": .3}}
    tool = "home_assistant_media_control"
    for action, back in (("volume", {"action": "volume", "volume_percent": 30}), ("pause", {"action": "play"}), ("mute", {"action": "unmute"}), ("off", {"action": "on"})):
        found = undo.reverse(tool, {"player": "media_player.a", "action": action}, {}, prior)
        assert found is not None and found[1] == [{"tool": tool, "arguments": {"player": "media_player.a", **back}}]
    assert undo.reverse(tool, {"player": "media_player.a", "action": "next"}, {}, prior) is None
