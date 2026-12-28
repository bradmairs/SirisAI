"""Round forty-six: presents, the usual shopping, several reads at once, and a question kept with what came before it."""

from __future__ import annotations

import asyncio
import threading
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.core import health, patience, together
from app.core.user_context import set_current_user_id
from app.cortex import ask_again, instant, offer, presents, quick
from app.homelab import containers
from app.household import usuals
from app.llm.base import LLMResponse
from app.people import gifts, service

MELB = ZoneInfo("Australia/Melbourne")
NOW = datetime(2026, 12, 29, 3, 0, tzinfo=UTC)   # 2 pm in Melbourne


class House:
    """A house with one shopping list."""

    def __init__(self) -> None:
        self.items: list[dict[str, str]] = []
        self.away = False

    def list_states(self, domain: str | None = None) -> list[dict[str, Any]]:
        return [{"entity_id": "todo.shopping_list", "state": "unavailable" if self.away else str(sum(i["status"] != "completed" for i in self.items)), "attributes": {"friendly_name": "Shopping List"}}]

    def get_state(self, entity_id: str) -> dict[str, Any]:
        return self.list_states()[0]

    def get_todo_items(self, entity_id: str, status: str | None = "needs_action") -> list[dict[str, str]]:
        return [] if self.away else [dict(i) for i in self.items if status is None or i["status"] == status]

    def put(self, *names: str) -> None:
        self.items = [{"summary": n, "status": "needs_action"} for n in names]


@pytest.fixture
def siris(client: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    from app.core import guest
    from app.core.siris import get_siris

    s = get_siris()
    monkeypatch.setattr(s.settings, "timezone", "Australia/Melbourne")
    monkeypatch.setattr(presents, "_now", lambda _s: NOW.astimezone(MELB))
    monkeypatch.setattr(usuals, "_now", lambda: NOW)
    guest.set_mode(s, False)

    def clear() -> None:   # the other files share this database
        for key in (ask_again.KEY, offer.KEY, gifts.KEY, usuals.SEEN_KEY, usuals.BOUGHT_KEY, "lists:own", "lists:open"):
            s.state.set(key, None)

    clear()
    yield s
    clear()
    set_current_user_id("default")


@pytest.fixture
def house(siris: Any, monkeypatch: pytest.MonkeyPatch) -> House:
    from app.cortex import clarify
    from app.plugins.builtin.home_assistant import HomeAssistantAddTodoItemTool

    h = House()
    monkeypatch.setattr(siris, "_home_assistant_client", h, raising=False)
    monkeypatch.setattr(clarify, "states", lambda _s: h.list_states())
    monkeypatch.setitem(siris.tools._tools, "home_assistant_add_todo_item", HomeAssistantAddTodoItemTool(h))  # type: ignore[arg-type]  # noqa: SLF001
    return h


def _say(siris: Any, words: str) -> str:
    """What's said without the model."""
    planned = quick.plan(siris, words, None)
    if planned is not None:
        steps = planned.steps if hasattr(planned, "steps") else [planned]
        out = [siris.run_tool(s.tool, s.arguments) for s in steps]
        return steps[0].reply or out[0]["message"]
    found = instant.match(siris, words, None)
    assert found is not None, words
    said, _ = instant.answer(siris, found, siris.run_tool)
    assert said is not None, words
    return said


# ---- presents ----

def test_ideas_are_kept_and_used_up(siris: Any) -> None:
    assert _say(siris, "gift idea for Jo: a cookbook") == "Noted, an idea for Jo: a cookbook."
    assert _say(siris, "add a pasta maker to Jo's gift list") == "Noted, an idea for Jo: a pasta maker."
    assert _say(siris, "gift idea for my mum: a cookbook") == "Noted, an idea for Mum: a cookbook."
    assert _say(siris, "what can I get Jo for their birthday?") == "Your ideas for Jo: a cookbook and a pasta maker."
    assert _say(siris, "I gave Jo the cookbook for Christmas") == "Noted: you gave Jo the cookbook for Christmas."
    assert _say(siris, "gift ideas for Jo") == "Your ideas for Jo: a pasta maker. You've given them the cookbook."
    assert _say(siris, "I got Jo a scarf for their birthday last year").startswith("Noted")
    assert _say(siris, "what did I give Jo last year?") == "You gave Jo a scarf for their birthday in 2025."
    assert "a scarf" not in _say(siris, "what did I get Jo for Christmas?")
    assert _say(siris, "remove the pasta maker from Jo's gift ideas") == "Gone: a pasta maker, for Jo."


@pytest.mark.parametrize("words", ["I gave the dog a bath", "what should I get Jo for dinner?", "Jo would like a coffee", "Sam would love a holiday", "what can I give you", "I got Jo a taxi", "what do we get for dinner"])
def test_what_isnt_a_present(siris: Any, words: str) -> None:
    gifts.add(siris, "Jo", "a cookbook")
    planned, found = quick.plan(siris, words, None), instant.match(siris, words, None)
    assert getattr(planned, "tool", None) != "people_gifts" and "people_gifts" not in [c[0] for c in getattr(found, "calls", [])]


def test_nobody_is_told_what_theyre_getting(siris: Any) -> None:
    from app.core import guest

    _say(siris, "gift idea for Jo: a cookbook")
    set_current_user_id("jo")
    assert gifts.of(siris, "Jo") == {"name": "Jo", "ideas": [], "given": []}
    set_current_user_id("default")
    guest.set_mode(siris, True)
    try:
        assert {"people_gifts", "shopping_usuals"} <= siris._guest_hidden_tools()  # noqa: SLF001
        assert quick.plan(siris, "gift idea for Jo: socks", None) is None
        for words in ("gift ideas for Jo", "what am I running low on?"):
            found = instant.match(siris, words, None)
            assert found is None or not found.calls
    finally:
        guest.set_mode(siris, False)


def test_a_list_of_your_own_with_that_name_stays(siris: Any) -> None:
    siris.run_tool("my_lists", {"action": "make", "name": "Jo's gift list", "items": ["socks"]})
    planned = quick.plan(siris, "add a hat to Jo's gift list", None)
    assert planned.tool == "my_lists"


def test_ideas_come_up_before_the_birthday(siris: Any) -> None:
    gifts.add(siris, "Zed", "a cookbook")
    assert service.gift_ideas(siris, "Zed")[0] == "a cookbook"


# ---- the usual shopping ----

def _shop(siris: Any, house: House, name: str, *days_ago: int) -> None:
    for d in days_ago:
        at = NOW - timedelta(days=d)
        house.put(name, "Always there")
        usuals.watch(siris, at - timedelta(hours=1))
        house.items[0]["status"] = "completed"
        assert name in usuals.watch(siris, at)


def test_it_learns_how_often_and_offers_whats_due(siris: Any, house: House) -> None:
    house.put("Always there")
    assert usuals.watch(siris, NOW - timedelta(days=60)) == []
    _shop(siris, house, "Milk", 22, 15, 8)
    _shop(siris, house, "2 x Bananas", 11, 6, 1)
    assert _say(siris, "what am I running low on?") == "Going by what you usually buy, probably milk (every 7 days, last 8 days ago)."
    assert _say(siris, "what do I usually buy?") == "Bananas every 5 days and milk every 7 days."
    assert _say(siris, "how often do I buy bananas?") == "Bananas: every 5 days, last yesterday."
    assert _say(siris, "when did I last buy milk?") == "Milk: last 8 days ago, and usually every 7 days."

    found = instant.match(siris, "what am I running low on?", None)
    steps, question = found.offer()
    assert question == "Shall I add it to the Shopping List?" and [s.arguments for s in steps] == [{"item": "Milk", "list_name": "todo.shopping_list"}]
    assert quick.plan(siris, "add the usual to the shopping list", None).arguments["item"] == "Milk"
    house.put("Milk", "Always there")
    usuals.watch(siris, NOW)
    assert usuals.report(siris, now=NOW)["due"] == []
    assert "haven't added anything" in _say(siris, "add the usual")


def test_what_isnt_bought(siris: Any, house: House) -> None:
    house.put("Milk", "Eggs", "Bread")
    house.items.append({"summary": "Old tick", "status": "completed"})
    assert usuals.watch(siris, NOW) == []                       # what was ticked before it began looking
    house.away = True
    assert usuals.watch(siris, NOW + timedelta(hours=1)) == []   # the list is away, not empty
    house.away = False
    house.put("Milk 2L", "Eggs", "Bread")
    assert usuals.watch(siris, NOW + timedelta(hours=2)) == []   # reworded
    house.put("Milk 2L", "Eggs", "Bread", "Oops")
    usuals.watch(siris, NOW + timedelta(hours=3))
    house.put("Milk 2L", "Eggs")
    assert usuals.watch(siris, NOW + timedelta(hours=3, minutes=10)) == ["Bread"]   # "Oops" went on and straight off again
    assert usuals.report(siris, now=NOW)["usual"] == []
    assert "still learning" in _say(siris, "what am I running low on?")


@pytest.mark.parametrize(("one", "same"), [("2 x Bananas", "banana"), ("a dozen eggs", "Eggs"), ("Tomatoes", "tomato"), ("500 g mince", "Mince"), ("Milk (2L)", "milk"), ("a loaf of bread", "bread"), ("Peaches", "peach")])
def test_one_thing_by_several_names(one: str, same: str) -> None:
    assert usuals.key(one) == usuals.key(same) != ""


def test_a_list_that_cant_be_read_is_not_a_shop(siris: Any, house: House, monkeypatch: pytest.MonkeyPatch) -> None:
    house.put("Milk")
    usuals.watch(siris, NOW)
    monkeypatch.setattr(house, "get_todo_items", lambda *a, **k: [])   # it answers with nothing, but counts one
    assert usuals.watch(siris, NOW + timedelta(hours=1)) == [] and usuals.report(siris)["known"] == 0


# ---- together ----

def test_reads_together_keep_their_order_and_the_turn() -> None:
    def read(n: int) -> int:
        time.sleep(.02 * (3 - n))
        if n == 1:
            raise ValueError("no")
        assert patience._silent.get() is not None
        return n

    with patience.turn():
        got = together.each(range(3), read)
    assert got[0] == 0 and got[2] == 2 and isinstance(got[1], ValueError) and together.each([], read) == []


def test_every_container_is_asked_about_at_once(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    at_once, most, lock, asked = [0], [0], threading.Lock(), []

    class Docker:
        def list_containers(self, all_containers: bool = False) -> list[dict[str, Any]]:
            return [{"id": n, "names": [n]} for n in ("one", "two", "three", "local", "broken")]

        def inspect_container(self, c: str) -> dict[str, Any]:
            if c == "broken":
                raise RuntimeError("gone")
            return {"Id": c, "Image": f"sha-{c}", "Config": {"Image": "x/same:latest" if c in ("one", "two") else f"x/{c}:latest"}}

        def inspect_image(self, i: str) -> dict[str, Any]:
            return {"RepoDigests": [] if i == "sha-local" else [f"x@sha256:{'old' if i == 'sha-one' else 'new'}"]}

        def remote_digest(self, ref: str) -> str:
            with lock:
                at_once[0] += 1
                most[0] = max(most[0], at_once[0])
                asked.append(ref)
            time.sleep(.05)
            with lock:
                at_once[0] -= 1
            if ref == "x/three:latest":
                raise RuntimeError("registry down")
            return "sha256:new"

    monkeypatch.setattr(containers, "_client", lambda _s: Docker())
    monkeypatch.setattr(containers, "_skip_reason", lambda *a: None)
    found = containers.check(siris, raise_feed=False)
    assert [u["container"] for u in found["updates"]] == ["one"] and found["up_to_date"] == ["two"]
    assert found["skipped"] == {"three": "couldn't check: registry down", "local": "built locally", "broken": "couldn't check: gone"}
    assert sorted(asked) == ["x/same:latest", "x/three:latest"] and most[0] == 2


def test_services_that_hang_cost_one_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    def get(url: str, **_: Any) -> None:
        time.sleep(.1)
        raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(health, "_integration_targets", lambda _s: [(f"s{i}", f"http://s{i}") for i in range(8)])
    monkeypatch.setattr(health.httpx, "get", get)
    began = time.monotonic()
    rows = health.check_integrations(SimpleNamespace(docker_base_url="", brain_path=""), timeout=1)  # type: ignore[arg-type]
    assert [r["name"] for r in rows] == [f"s{i}" for i in range(8)] and not any(r["ok"] for r in rows) and time.monotonic() - began < .5


# ---- answered when the model is back ----

def test_a_question_that_leans_keeps_what_came_before(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    talk = siris.conversation.create_conversation()
    siris.conversation.add_message(talk, role="user", content="Tell me about the Eiffel Tower")
    siris.conversation.add_message(talk, role="assistant", content="It's an iron tower in Paris.")
    siris.conversation.add_message(talk, role="user", content="how many stairs does it have?")
    ask_again.add(siris, "how many stairs does it have?", talk)
    heard: list[str] = []

    async def back(messages: list[dict[str, Any]], *a: Any, **k: Any) -> LLMResponse:
        heard.append(" ".join(str(m["content"]) for m in messages))
        return LLMResponse(text="1,665 stairs.")

    pushed: list[str] = []
    monkeypatch.setattr(siris.llm, "generate", back)
    monkeypatch.setattr("app.core.scheduler.run_on_main_loop", lambda work: asyncio.run(work))
    run = siris.run_tool
    monkeypatch.setattr(siris, "run_tool", lambda name, args=None, **k: pushed.append(str(args)) if name == "notify" else run(name, args or {}, **k))
    done = ask_again.check(siris)
    assert [d["answer"] for d in done] == ["1,665 stairs."] and any("iron tower in Paris" in h for h in heard)
    assert "1,665" not in str(pushed)   # what came before may have been private


def test_two_people_can_ask_the_same_thing(siris: Any) -> None:
    ask_again.add(siris, "why is the sky blue at noon?")
    set_current_user_id("jo")
    ask_again.add(siris, "Why is the sky blue at noon?")
    ask_again.add(siris, "why is the sky blue at noon?")
    assert [e["user"] for e in ask_again.waiting(siris)] == ["default", "jo"] and ask_again.waiting(siris)[0]["after"] == []


def test_yes_out_loud_to_the_offer(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.voice.turn import VoiceTurn

    async def down(*a: Any, **k: Any) -> LLMResponse:
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(siris.llm, "generate", down)
    for name in ("generate_stream", "stream"):
        if hasattr(siris.llm, name):
            monkeypatch.setattr(siris.llm, name, down)
    talk = siris.conversation.create_conversation()

    async def say(words: str) -> dict[str, Any]:
        return [e async for e in VoiceTurn(siris, talk, words, synthesize=False).run()][-1]

    asked = asyncio.run(say("who painted the ceiling of the Sistine Chapel?"))
    assert asked["response"].endswith("Shall I answer it when it's back?") and asked["expects_reply"] is True and asked["ends_conversation"] is False
    said = asyncio.run(say("yes"))
    assert "I'll answer that when my model is back" in said["response"] and len(ask_again.waiting(siris)) == 1


def test_the_page_offers_yes_and_no(client: Any) -> None:
    page = client.get("/").text
    assert "yesOrNo()" in page and '["Yes", "yes"], ["No", "no"]' in page


