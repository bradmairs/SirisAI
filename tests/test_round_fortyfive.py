"""Round forty-five: every service waited for once, a question kept for when the model is back, and due dates that change."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.core import patience
from app.cortex import ask_again, away, due, instant, offer, without_model
from app.cortex.orchestrator import Cortex
from app.llm.base import LLMResponse
from app.llm.ollama import OllamaClient
from app.radarr.client import RadarrClient
from app.sonarr.client import SonarrClient

MELB = ZoneInfo("Australia/Melbourne")


@pytest.fixture
def siris(client: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    from app.core import guest
    from app.core.siris import get_siris

    s = get_siris()
    monkeypatch.setattr(s.settings, "timezone", "Australia/Melbourne")
    monkeypatch.setattr(due, "_now", lambda _s: datetime(2026, 12, 29, 14, 0, tzinfo=MELB))
    guest.set_mode(s, False)
    for key in (ask_again.KEY, offer.KEY, "jokes:told"):
        s.state.set(key, None)
    return s


def _hung(waited: list[tuple[str, float]]) -> httpx.MockTransport:
    def answer(request: httpx.Request) -> httpx.Response:
        waited.append((request.url.path, request.extensions["timeout"]["read"]))
        raise httpx.ReadTimeout("timed out", request=request)

    return httpx.MockTransport(answer)


# ---- services that hang ----

def test_each_service_is_waited_for_once_and_known_by_name() -> None:
    waited: list[tuple[str, float]] = []
    films = RadarrClient("http://films:7878", "k", transport=_hung(waited))
    with patience.turn():
        for _ in range(3):
            with pytest.raises(httpx.ReadTimeout):
                films._client.get("/api/v3/movie")  # noqa: SLF001
        assert waited == [("/api/v3/movie", 7.0)] and patience.names() == ["Radarr"]
    with pytest.raises(httpx.ReadTimeout):   # a job in the background has the time it always had
        films._client.get("/api/v3/movie")  # noqa: SLF001
    assert waited[-1] == ("/api/v3/movie", 10.0) and patience.names() == []


def test_a_slow_search_does_not_count() -> None:
    waited: list[tuple[str, float]] = []
    films = RadarrClient("http://films:7878", "k", transport=_hung(waited))
    with patience.turn():
        with pytest.raises(httpx.ReadTimeout):
            films._client.get("/api/v3/movie/lookup")  # noqa: SLF001
        assert waited == [("/api/v3/movie/lookup", 10.0)] and patience.names() == []


@pytest.mark.parametrize(("host", "then"), [("nas", 2.5), ("localhost", 7.0)])
def test_another_service_on_the_same_machine_gets_less(host: str, then: float) -> None:
    waited: list[tuple[str, float]] = []
    films, shows = RadarrClient(f"http://{host}:7878", "k", transport=_hung(waited)), SonarrClient(f"http://{host}:8989", "k", transport=_hung(waited))
    with patience.turn():
        for c in (films, shows):
            with pytest.raises(httpx.ReadTimeout):
                c._client.get("/api/v3/queue")  # noqa: SLF001
        assert [w for _, w in waited] == [7.0, then]
        assert away.who_is_silent(None) == "Radarr and Sonarr"   # type: ignore[arg-type]
    assert away.cannot_tell("Radarr and Sonarr").startswith("I can't tell: Radarr and Sonarr aren't answering.")


def test_email_is_waited_for_once(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.email import client as module

    tried: list[float] = []

    def imap(host: str, port: int, timeout: float) -> Any:
        tried.append(timeout)
        raise TimeoutError("timed out")

    monkeypatch.setattr(module.imaplib, "IMAP4_SSL", imap)
    mail = module.EmailClient("imap.example.com", "me", "secret")
    with patience.turn():
        for _ in range(2):
            with pytest.raises(TimeoutError):
                mail._imap()  # noqa: SLF001
        assert tried == [10.0] and patience.names() == ["your email"]
    with pytest.raises(TimeoutError):
        mail._imap()  # noqa: SLF001
    assert tried == [10.0, 20.0]


def test_one_that_cannot_be_asked_does_not_hide_the_rest(siris: Any) -> None:
    import re

    def cameras(_s: Any, _m: Any) -> Any:
        raise httpx.ReadTimeout("timed out", request=httpx.Request("GET", "http://cameras/api/config"))

    shape, other = re.compile("^is anyone there$"), instant.Instant([], lambda: "Yes.")
    assert instant._find(siris, "is anyone there", [("a", shape, cameras), ("b", shape, lambda _s, _m: other)]) is other  # noqa: SLF001
    with pytest.raises(httpx.ReadTimeout):
        instant._find(siris, "is anyone there", [("a", shape, cameras)])  # noqa: SLF001


# ---- the model ----

def test_a_stuck_model_is_not_given_a_minute_every_time(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.llm import ollama

    clock, waited, well = [1000.0], [], [False]
    monkeypatch.setattr(ollama.time, "monotonic", lambda: clock[0])

    def answer(request: httpx.Request) -> httpx.Response:
        waited.append(request.extensions["timeout"]["read"])
        if not well[0]:
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(200, json={"message": {"content": "Hi."}})

    llm = OllamaClient("http://ai", "m", timeout=90.0, transport=httpx.MockTransport(answer))

    async def ask() -> Any:
        return await llm.generate([{"role": "user", "content": "hi"}])

    async def go() -> None:
        for _ in range(2):
            with pytest.raises(httpx.ReadTimeout):
                await ask()
        clock[0] += 301   # five minutes from the first, not from the last: a big model may need the time to load
        with pytest.raises(httpx.ReadTimeout):
            await ask()
        well[0] = True
        assert (await ask()).text == "Hi."
        await ask()

    asyncio.run(go())
    assert waited == [90.0, 20.0, 90.0, 20.0, 90.0]


class _Model:
    def __init__(self) -> None:
        self.well, self.asked = False, []

    async def generate(self, messages: list[dict[str, Any]], **_k: Any) -> LLMResponse:
        if not self.well:
            raise httpx.ConnectError("refused")
        self.asked.append(str(messages[-1]["content"]))
        return LLMResponse(text="Ready." if "ready" in self.asked[-1] else "About 330 metres.", tool_calls=[])

    async def stream_generate(self, messages: list[dict[str, Any]], **k: Any) -> Any:
        from app.llm.base import LLMChunk

        yield LLMChunk(response=await self.generate(messages, **k))


def _ask(siris: Any, conversation: str, text: str) -> Any:
    return asyncio.run(Cortex().process(siris, conversation, text, use_planner=False))


@pytest.fixture
def down(siris: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    model = _Model()
    monkeypatch.setattr(siris, "llm", model)
    monkeypatch.setattr(siris.model_router, "pick", lambda llm, *a, **k: ("general", model))
    return model


def test_a_question_is_kept_and_answered_when_the_model_is_back(siris: Any, down: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr("app.cortex.whenever._say", lambda _s, _k, title, body="", severity="": sent.append((title, body)))
    conversation = siris.conversation.create_conversation()
    first = _ask(siris, conversation, "how tall is the tower in Paris, roughly?")
    assert first.model_down and first.error is None and first.response.endswith("Shall I answer it when it's back?")
    assert "I'll answer that when my model is back" in _ask(siris, conversation, "yes").response
    from app.cortex import plans

    assert any("once my model is back" == r["when"] for r in plans.everything(siris))
    assert ask_again.check(siris) == [] and len(ask_again.waiting(siris)) == 1   # still away
    down.well = True
    done = ask_again.check(siris)
    assert [d["answer"] for d in done] == ["About 330 metres."] and ask_again.waiting(siris) == []
    assert sent == [("You asked: how tall is the tower in Paris, roughly?", "About 330 metres.")]
    assert siris.conversation.get_messages(conversation)[-1]["content"].endswith("About 330 metres.")


def test_a_private_answer_is_not_put_in_the_push(siris: Any, down: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    pushed: list[str] = []
    monkeypatch.setattr("app.cortex.whenever._say", lambda *_a, **_k: pytest.fail("the answer was pushed"))
    monkeypatch.setattr(siris.tools, "get", lambda name, get=siris.tools.get: get(name) or (object() if name == "notify" else None))
    monkeypatch.setattr(siris, "run_tool", lambda name, arguments, **_k: pushed.append(arguments["message"]))
    ask_again.add(siris, "is my resting heart rate any good?")
    down.well = True
    assert len(ask_again.check(siris)) == 1
    assert pushed == ["I've answered your question from earlier. Open SirisAI to read it."]
    assert any("heart rate" in i["title"] and i["source"] == "later" for i in siris.attention.list("open"))
    siris.conversation.add_message("asked-again-x", role="tool", content="{}", tool_name="health_summary", tool_arguments={})
    assert ask_again._keeps_home(siris, "asked-again-x", "how did I go?") and not ask_again._keeps_home(siris, "asked-again-y", "how tall is it?")  # noqa: SLF001


def test_it_only_reads_when_nobody_is_there(siris: Any, down: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.user_context import get_current_user_id, get_turn_role

    seen: list[tuple[str, str]] = []

    async def process(self: Any, _s: Any, conversation: str, _q: str, **_k: Any) -> Any:
        seen.append((get_turn_role(), get_current_user_id()))
        return SimpleNamespace(error=None, model_down=False, pending_confirmation=None, response="Yes.")

    monkeypatch.setattr(Cortex, "process", process)
    ask_again.add(siris, "is it a good time to buy a boat?")
    siris.state.set(ask_again.KEY, [{**e, "user": "sam"} for e in ask_again.waiting(siris)])
    down.well = True
    assert len(ask_again.check(siris)) == 1
    assert seen == [("self_test", "sam")] and get_turn_role() == "adult" and get_current_user_id() == "default"


def test_it_gives_up_after_three_hours_or_three_goes_and_can_be_cancelled(siris: Any, down: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[str] = []
    monkeypatch.setattr("app.cortex.whenever._say", lambda _s, _k, title, body="", severity="": sent.append(body))
    now = datetime.now(UTC)
    ask_again.add(siris, "why is the sky blue?", now=now - timedelta(hours=4))
    ask_again.check(siris, now)
    assert ask_again.waiting(siris) == [] and "more than three hours" in sent[0]
    down.well = True

    async def nothing(_s: Any, _e: Any) -> None:
        return None

    monkeypatch.setattr(ask_again, "_answer", nothing)
    ask_again.add(siris, "why is the sea salty?")
    for _ in range(3):
        ask_again.check(siris)
    assert ask_again.waiting(siris) == [] and "couldn't work it out" in sent[1]
    ask_again.add(siris, "why is the grass green?")
    from app.cortex import later

    assert len(later.cancel(siris, "grass")) == 1 and ask_again.waiting(siris) == []


def test_what_is_not_offered(siris: Any) -> None:
    from app.core import guest
    from app.core.user_context import set_turn_role

    assert ask_again.can(siris, "c", "how tall is the tower in Paris?")
    assert not ask_again.can(siris, "c", "write a letter to the council") and not ask_again.can(siris, "c", "why?") and not ask_again.can(siris, "self-test-1", "how tall is the tower in Paris?")
    guest.set_mode(siris, True)
    assert not ask_again.can(siris, "c", "how tall is the tower in Paris?")
    guest.set_mode(siris, False)
    set_turn_role("child")
    assert not ask_again.can(siris, "c", "how tall is the tower in Paris?")
    set_turn_role("adult")


def test_a_joke_needs_no_model(siris: Any, down: Any) -> None:
    told = [_ask(siris, "jokes", "tell me a joke").response for _ in range(3)]
    assert len(set(told)) == 3 and told[0] in without_model._JOKES[0]  # noqa: SLF001
    assert without_model.instead(siris, "write me a long letter about why that joke about the boss wasn't all right") is None


# ---- due dates that change ----

def _match(siris: Any, text: str) -> Any:
    for _, shape, build in due.SHAPES:
        if (m := shape.match(text)) and (got := build(siris, m)):
            return got
    return None


def _knows(siris: Any, monkeypatch: pytest.MonkeyPatch, *contents: str, reminders: list[dict[str, Any]] | None = None) -> None:
    monkeypatch.setattr(siris.memory, "list_all", lambda **_k: [{"id": i, "content": c} for i, c in enumerate(contents, 1)])
    monkeypatch.setattr(siris.reminders, "list_pending", lambda: reminders or [])


def test_told_again_replaces_what_was_told_before(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _knows(siris, monkeypatch, "My rego is due on 3 March 2027", "Sam's rego is due on 1 June 2027", "The rego is due in March and the office pays",
           reminders=[{"id": 7, "message": "Your rego is due on 3 March 2027", "due_at": "2027-02-23T22:00:00"}, {"id": 8, "message": "Call the rego office", "due_at": "2027-02-23T22:00:00"}])
    told = _match(siris, "my rego is due in May")
    assert told.calls == [("remember", {"content": "My rego is due in May 2027"}), ("delete_memory", {"memory_id": 1}), ("cancel_reminder", {"reminder_id": 7})]
    assert "instead of what you told me before" in told.say(None, None, None)
    assert _match(siris, "my rego is due on 5 January").calls[0] == ("remember", {"content": "My rego is due on 5 January 2027"})   # soon, but it's a change


def test_an_old_reminder_goes_only_with_a_yes(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.cortex import tasks

    _knows(siris, monkeypatch, "My rego is due on 3 March 2027")
    monkeypatch.setattr(tasks, "named", lambda _s, _t: [{"id": "sirisos:4", "title": "Your rego is due on 3 March 2027"}, {"id": "sirisos:5", "title": "Pay the rego"}])
    if siris.tools.get("task_delete") is None:
        from app.plugins.builtin.tasks import TaskDeleteTool

        monkeypatch.setitem(siris.tools._tools, "task_delete", TaskDeleteTool(siris))  # noqa: SLF001
    told = _match(siris, "my rego is due in May")
    assert not any(name == "task_delete" for name, _ in told.calls)
    steps, asks = told.offer()
    assert [(s.tool, s.arguments.get("id")) for s in steps] == [("set_reminder", None), ("task_delete", "sirisos:4")]
    assert asks == 'Shall I remind you a week before, and delete the old reminder, "Your rego is due on 3 March 2027"?'


def test_someone_elses_is_not_yours(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _knows(siris, monkeypatch, "Sam's rego is due on 1 June 2027")
    assert "I don't know" in _match(siris, "when's my rego due?").say([], {}, [])
    assert _match(siris, "when's Sam's rego due?").say([], {}, []).startswith("Sam's rego is due on 1 June 2027")


def test_renewing_it_puts_it_down_for_next_year(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _knows(siris, monkeypatch, "My rego is due on 10 January 2027", "My passport expires on 12 June 2031")
    done = _match(siris, "I've renewed my rego")
    steps, asks = done.offer()
    assert done.say() == "Good." and asks == "Shall I put your rego down as due again on 10 January 2028, and remind you a week before?"
    assert [s.tool for s in steps] == ["remember", "delete_memory", "set_reminder"] and steps[0].arguments == {"content": "My rego is due on 10 January 2028"}
    assert "When is it next due?" in _match(siris, "I renewed my passport").say()
    assert _match(siris, "I paid the plumber") is None


def test_everything_due_the_soonest_first(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _knows(siris, monkeypatch, "My passport expires on 12 June 2031", "My rego is due in May 2027", "I like tea")
    bills = [{"service": "Netflix", "kind": "renewal", "due_date": "2027-01-01"}, {"service": "Power", "kind": "bill", "due_date": "2027-01-02"}]
    assert _match(siris, "what expires soon?").say(bills) == "Netflix on 1 January (in 3 days), your rego in May 2027 (in about 4 months) and your passport on 12 June 2031 (in about 4.5 years)."
    assert "passport" not in _match(siris, "what's due this year?").say(bills)
    _knows(siris, monkeypatch)
    assert "Nothing that I've been told about" in _match(siris, "what renewals do I have coming up?").say([])
    assert _match(siris, "what's due today?") is None


def test_leap_day_comes_round(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(due, "_now", lambda _s: datetime(2028, 2, 20, 9, 0, tzinfo=MELB))
    _knows(siris, monkeypatch, "My rego is due on 29 February 2028")
    assert _match(siris, "I've renewed my rego").offer()[0][0].arguments["content"] == "My rego is due on 28 February 2029"
    assert date(2029, 2, 28) and json.dumps(_match(siris, "I've renewed my rego").offer()[1])
