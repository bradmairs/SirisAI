"""NEXT_VERSION: an everyday question in other words (app/cortex/reworded.py)."""

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.cortex import instant, quick, reworded, wordings
from app.cortex.orchestrator import Cortex
from app.llm import local
from tests.test_round_twelve import _Model
from tests.test_round_twenty import _state
from tests.test_round_twenty import home as home  # noqa: F401 - the fixture
from tests.test_round_twentyfive import house as house  # noqa: F401 - the fixture
from tests.test_round_twentythree import ask as ask  # noqa: F401 - the fixture


class _Picks:
    """A model that picks the option with these words in it, or 0; and keeps what it was shown."""

    model = "picker"
    num_ctx = 8192

    def __init__(self, *wanted: str) -> None:
        self.wanted, self.shown, self.extra = wanted, [], {}

    async def generate(self, messages: Any, **extra: Any) -> Any:
        rows = messages[-1]["content"].splitlines()[1:]
        self.shown.append(rows)
        self.extra = extra
        n = next((i for i, r in enumerate(rows, 1) if r.split(". ", 1)[1] in self.wanted), 0)
        return type("R", (), {"text": json.dumps({"number": n}), "tool_calls": []})()


@pytest.fixture
def ready(house: Any, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    siris = house.siris
    siris.house.rows["person.sam"] = _state("person.sam", "home", "Sam Smith")
    for key in (reworded.KEY, reworded.NOT_KEY, reworded.ASKED_KEY, reworded.EXAM_KEY):
        siris.state.set(key, None)
    monkeypatch.setattr(siris, "_embedding_client", None)

    def use(*wanted: str) -> _Picks:
        picks = _Picks(*wanted)
        monkeypatch.setattr(local, "client", lambda s: picks)
        siris.state.set(reworded.EXAM_KEY, {"passed": True, "key": reworded._exam_key(siris)})  # noqa: SLF001
        return picks

    house.use = use
    yield house
    for key in (reworded.KEY, reworded.NOT_KEY, reworded.ASKED_KEY, reworded.EXAM_KEY):
        siris.state.set(key, None)


def _near(h: Any, said: str) -> list[str]:
    found = reworded.heard(h.siris, said)
    return [t for _, t in reworded.near(h.siris, found)] if found else []


def _say(h: Any, said: str, conversation: str | None = None) -> Any:
    siris = h.siris
    siris.llm = _Model()
    return asyncio.run(Cortex().process(siris, conversation or siris.conversation.create_conversation(), said, use_planner=False, use_context=False))


# ---- the list ----

def test_every_line_is_filled_and_does_nothing_risky() -> None:
    lines = wordings.lines()
    assert len(lines) > 170 and len(set(lines)) == len(lines)
    for line in lines:
        assert not any(w in line for w in ("unlock", "disarm", "open the garage")), line
        assert set(__import__("re").findall(r"\{(\w+)\}", line)) <= {"room", "person", "thing", "day", "past", "on"}, line


def test_rooms_and_days_in_the_list_are_understood(house: Any) -> None:
    for text in ("what's the temperature in the study", "is anyone in the study", "turn off the study lights", "what's on in the study"):
        assert quick.plan(house.siris, text) is not None or instant.match(house.siris, text) is not None, text


# ---- which it could be ----

def test_names_and_days_are_only_ever_what_was_said(ready: Any) -> None:
    near = _near(ready, "how toasty is the study")
    assert "what's the temperature in the study" in near and all("study" in t for t in near)
    assert "will it rain tomorrow" in _near(ready, "am I going to get wet tomorrow") and all("tomorrow" in t for t in _near(ready, "am I going to get wet tomorrow"))
    assert "is sam home" in _near(ready, "has sam turned up at home")
    assert "what did I spend on coffee last week" in _near(ready, "how much did I blow on coffee last week")
    assert not any("spend" in t and "coffee" not in t for t in _near(ready, "how much did I blow on coffee last week"))


def test_what_changes_the_meaning_isnt_tried(ready: Any) -> None:
    for said in ("is it not raining", "turn the lights off if nobody is home", "how warm is the study and the kitchen", "write a poem about rain", "who is home every day",
                 "did it rain yesterday or today", "unlock the house", "hot", "I got a new phone", "how was monday against last tuesday"):
        assert reworded.heard(ready.siris, said) is None, said
    assert _near(ready, "what's the weather like on mars") == [] or all("mars" in t for t in _near(ready, "what's the weather like on mars"))
    assert not any("weather" in t for t in _near(ready, "what's the weather like in 5 countries"))


# ---- a turn ----

def test_a_question_in_other_words_is_answered_and_kept(ready: Any) -> None:
    picks = ready.use("is anyone in the study")
    result = _say(ready, "any bodies lurking in the study")
    assert result.response == "Yes, there's someone in the study." and not ready.siris.llm.sent
    assert picks.extra["options"] == {"temperature": 0, "num_predict": 16, "num_ctx": 8192}
    assert [(r["said"], r["means"]) for r in reworded.every(ready.siris)] == [("any bodies lurking in the {room}", "is anyone in the {room}")]
    picks.shown.clear()
    assert "someone" in str(_say(ready, "Any bodies lurking in the study?").response) and not picks.shown   # no model at all now
    assert reworded.every(ready.siris)[0]["times"] == 2


def test_none_of_them_goes_to_the_model_once(ready: Any) -> None:
    picks = ready.use()
    _say(ready, "any bodies lurking in the study")
    assert ready.siris.llm.sent and len(picks.shown) == 1 and not reworded.every(ready.siris)
    _say(ready, "any bodies lurking in the study")
    assert ready.siris.llm.sent and len(picks.shown) == 1


def test_something_that_does_anything_is_asked_about(ready: Any) -> None:
    ready.use("turn off the study lights")
    siris, c = ready.siris, ready.siris.conversation.create_conversation()
    ready.give("home_assistant_call_service", {})
    before = len(ready.ran) if hasattr(ready, "ran") else None
    assert _say(ready, "zap the lamps in the study", c).response == "Do you mean \"turn off the study lights\"?"
    assert before is None or len(ready.ran) == before
    assert not reworded.every(siris)
    _say(ready, "yes", c)
    assert reworded.every(siris)[0]["said"] == "zap the lamps in the {room}" and reworded.every(siris)[0]["means"] == "!turn off the {room} lights"
    found = reworded.learned(siris, "zap the lamps in the kitchen")
    assert found is not None and found.text == "turn off the kitchen lights" and found.known


def test_no_means_no(ready: Any) -> None:
    ready.use("turn off the study lights")
    c = ready.siris.conversation.create_conversation()
    _say(ready, "zap the lamps in the study", c)
    _say(ready, "no", c)
    assert not reworded.every(ready.siris) and "zap the lamps in the {room}" in ready.siris.state.get(reworded.NOT_KEY)


def test_thats_wrong_forgets_it(ready: Any) -> None:
    ready.use("is anyone in the study")
    c = ready.siris.conversation.create_conversation()
    _say(ready, "how toasty is the study", c)
    assert reworded.every(ready.siris)
    _say(ready, "that's wrong", c)
    assert not reworded.every(ready.siris)


def test_a_guests_words_arent_kept(ready: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core import guest

    monkeypatch.setattr(guest, "is_on", lambda s: True)
    reworded.keep(ready.siris, reworded.Said("a", "a"), "what's on today")
    assert not reworded.every(ready.siris)


def test_its_off_until_the_model_has_passed(ready: Any) -> None:
    picks = ready.use("is anyone in the study")
    ready.siris.state.set(reworded.EXAM_KEY, None)
    _say(ready, "any bodies lurking in the study")
    assert not picks.shown and ready.siris.llm.sent
    ready.siris.state.set(reworded.EXAM_KEY, {"passed": True, "key": "another model"})
    assert not reworded.ready(ready.siris)


def test_a_model_that_hangs_or_babbles_changes_nothing(ready: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    picks = ready.use()

    async def never(*a: Any, **k: Any) -> Any:
        await asyncio.sleep(5)

    monkeypatch.setattr(reworded, "WAIT", 0.05)
    monkeypatch.setattr(picks, "generate", never)
    _say(ready, "any bodies lurking in the study")
    assert ready.siris.llm.sent

    async def babble(*a: Any, **k: Any) -> Any:
        return type("R", (), {"text": "number 99"})()

    monkeypatch.setattr(picks, "generate", babble)
    _say(ready, "any bodies lurking in the study")
    assert ready.siris.llm.sent and not reworded.every(ready.siris)


# ---- the test it has to pass ----

def test_the_examples_are_sound() -> None:
    known = {line.lstrip("!") for line in wordings.lines()}
    rows = reworded.examples()
    assert len(rows) >= 60 and sum(r["means"] is None for r in rows) >= 15
    for r in rows:
        for means in r["means"] or []:
            shape = means
            for word in ("yesterday", "tomorrow", "friday", "tonight"):
                shape = shape.replace(word, "{day}")
            assert means in known or shape in known or shape.replace("{day}", "{past}") in known or "coffee" in means, means


class _Knows(_Picks):
    async def generate(self, messages: Any, **extra: Any) -> Any:
        said = messages[-1]["content"].splitlines()[0].removeprefix("Said: ")
        row = next(r for r in reworded.examples() if reworded._plain(r["say"]) == said)  # noqa: SLF001
        self.wanted = tuple(row["means"] or [])
        return await super().generate(messages, **extra)


def test_a_good_model_passes_and_a_guesser_doesnt(ready: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    siris = ready.siris
    monkeypatch.setattr(local, "client", lambda s: _Knows())
    good = asyncio.run(reworded.exam(siris))
    assert good["passed"] and not good["wrong"] and good["right"] >= 50 and good["message"].startswith("On: ") and reworded.ready(siris)
    assert reworded.nightly(siris, datetime.now(UTC)) == {"skipped": "nothing has changed since the last one"}

    class _First(_Picks):
        async def generate(self, messages: Any, **extra: Any) -> Any:
            return type("R", (), {"text": '{"number": 1}'})()

    monkeypatch.setattr(local, "client", lambda s: _First())
    bad = asyncio.run(reworded.exam(siris))
    assert not bad["passed"] and len(bad["wrong"]) > 10 and not reworded.ready(siris)

    class _Silent(_Picks):
        async def generate(self, messages: Any, **extra: Any) -> Any:
            raise RuntimeError("down")

    monkeypatch.setattr(local, "client", lambda s: _Silent())
    assert "stays off" in asyncio.run(reworded.exam(siris))["message"]


def test_the_page(ready: Any, client: TestClient) -> None:
    from app.core.siris import get_siris

    siris = get_siris()
    reworded.keep(siris, reworded.Said("how toasty is the study", "how toasty is the {room}", {"room": "study"}), "what's the temperature in the {room}")
    assert client.get("/siris/upkeep/rewordings").json()["items"][0]["means"] == "what's the temperature in the {room}"
    assert client.request("DELETE", "/siris/upkeep/rewordings", params={"said": "how toasty is the {room}"}).json()["items"] == []
    assert client.request("DELETE", "/siris/upkeep/rewordings", params={"said": "nothing"}).status_code == 404
    assert "rewordings-test" in client.get("/checks").text
