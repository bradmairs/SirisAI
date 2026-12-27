"""NEXT_VERSION: another go at an answer, and what it couldn't do."""

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.cortex import offer, second_go, talk, taught
from app.learning import observe, stumbles
from app.llm.base import LLMResponse, ToolCall
from app.plugins.builtin.around import ForgetPhraseTool, TeachPhraseTool
from tests.test_round_nine import _house
from tests.test_round_thirteen import _say


class _Script:
    """Says these in turn; keeps what it was sent."""

    def __init__(self, *replies: Any) -> None:
        self.replies, self.sent = list(replies), []   # type: ignore[var-annotated]

    async def generate(self, messages: list[dict[str, Any]], **kwargs: Any) -> LLMResponse:
        self.sent.append(messages)
        r = self.replies.pop(0) if self.replies else "Fine."
        return LLMResponse(text=None, tool_calls=[ToolCall(name=r[0], arguments=r[1])]) if isinstance(r, tuple) else LLMResponse(text=r)

    async def aclose(self) -> None: ...


@pytest.fixture
def home(client: TestClient) -> Any:
    siris, ha = _house()
    ha.rows += [{"entity_id": f"sensor.{e}_h", "state": v, "attributes": {"friendly_name": f"{n} Humidity", "device_class": "humidity"}} for e, n, v in (("bath", "Bathroom", "74"), ("lounge", "Lounge", "48"))]
    for tool in (TeachPhraseTool(siris), ForgetPhraseTool(siris)):
        siris.tools._tools[tool.name] = tool  # type: ignore[index]  # noqa: SLF001

    def clean() -> None:
        for key in (stumbles.KEY, stumbles.LAST, taught.KEY, offer.KEY):
            siris.state.set(key, None)

    clean()
    yield siris, ha
    clean()


@pytest.mark.parametrize(("said", "kind", "more"), [
    ("try again", "again", ""), ("Can you check that again please?", "again", ""), ("are you sure about that?", "again", ""), ("have another go", "again", ""),
    ("that\u2019s wrong", "wrong", ""), ("no, that isn't right", "wrong", ""), ("that's still wrong", "wrong", ""), ("that's not what I asked for", "wrong", ""), ("you got that wrong", "wrong", ""),
    ("no, I asked about the bathroom", "wrong", "the bathroom"), ("that's wrong, it's in the garage", "wrong", "in the garage"), ("that's not right, I meant the lounge", "wrong", "the lounge"),
])
def test_what_asks_for_another_go(said: str, kind: str, more: str) -> None:
    found = second_go.asked(said)
    assert found is not None and (found.kind, found.more) == (kind, more)


@pytest.mark.parametrize("said", ["what's wrong with the server?", "is that light on?", "try the garage", "something's wrong with the tv", "check the weather", "look up jazz", "sure", "no", "it's right there", "are you there?", "really?"])
def test_what_doesnt(said: str) -> None:
    assert second_go.asked(said) is None


def test_asked_again_is_read_again(home: Any) -> None:
    siris, ha = home
    talk_ = _say(siris, "how humid is it in the lounge?", "are you sure?")
    assert talk_ == ["48% in the lounge.", "I checked again, and it's the same: 48% in the lounge."]

    import asyncio

    from app.cortex.orchestrator import Cortex

    next(r for r in ha.rows if r["entity_id"] == "sensor.lounge_h")["state"] = "55"
    again = asyncio.run(Cortex().process(siris, siris.talk, "check again", use_context=False))
    assert again.response == "I checked again. It's different now: 55% in the lounge." and not siris.llm.sent


def test_i_asked_about_the_bathroom(home: Any) -> None:
    siris, _ = home
    assert _say(siris, "how humid is it in the lounge?", "no, I asked about the bathroom")[1] == "74% in the bathroom. That's damp."
    assert [r["said"] for r in stumbles.every(siris)] == ["how humid is it in the lounge?"] and not siris.llm.sent


def test_wrong_gets_the_question_back_and_not_the_same_lookup(home: Any) -> None:
    siris, _ = home
    same = ("home_assistant_get_state", {"entity_id": "sensor.lounge_h"})
    model = _Script(same, "It's 48.", same, ("home_assistant_get_state", {"entity_id": "sensor.bath_h"}), "The damp room is the bathroom, at 74.")
    said = _say(siris, "tell me which of my rooms has the dampest air at present", "that's wrong", model=model)
    assert said[1] == "The damp room is the bathroom, at 74."
    second = model.sent[2]
    assert [m["content"] for m in second if m["role"] == "user"][-1] == "tell me which of my rooms has the dampest air at present"   # not "that's wrong"
    assert "It's 48." in second[-1]["content"] and "home_assistant_get_state" in second[-1]["content"]
    assert second_go.SAME[:40] in json.dumps(model.sent[3])   # it asked for the same thing, and was told
    assert observe.CORRECTION_RE.match("that isn't right")


def test_it_stops_guessing(home: Any) -> None:
    siris, _ = home
    model = _Script("Blue.", "Green.", "Red.")
    said = _say(siris, "which of my rooms is the gloomiest to look at", "that's wrong", "still wrong", "that's wrong", model=model)
    assert said[:3] == ["Blue.", "Green.", "Red."] and said[3].startswith("I've had two more goes at that") and len(model.sent) == 3
    assert [(r["said"], r["why"], r["times"]) for r in stumbles.every(siris)] == [("which of my rooms is the gloomiest to look at", "wrong", 3)]


def test_a_joke_and_a_reminder_arent_done_twice(home: Any) -> None:
    siris, ha = home
    model = _Script("A joke.", "Another.")
    assert _say(siris, "tell me a joke", "try again", model=model)[1] == "Another."
    assert "You already answered" not in json.dumps(model.sent[1])
    before = len(ha.called)
    _say(siris, "turn on the lounge lamp", "try again")
    assert len(ha.called) == before + 2   # a light does no harm twice
    before = len(siris.reminders.list_pending())
    _say(siris, "remind me to water the pots in 3 hours", "try again")
    assert len(siris.reminders.list_pending()) <= before + 1


# ---- what it couldn't do ----

def test_said_another_way_it_can_learn_the_first(home: Any) -> None:
    siris, ha = home
    model = _Script("I can't help with that.", "I can't help with that.", "I can't help with that.")
    said = _say(siris, "make the lounge lamp go bye bye", "turn off the lounge lamp", "yes", "make the lounge lamp go bye bye", model=model)
    assert said[1].endswith("Next time you say \"make the lounge lamp go bye bye\", shall I do that?")
    assert "now means \"turn off the lounge lamp\"" in said[2] and said[3].startswith("Done")


def test_it_doesnt_offer_for_something_else_or_after_a_no(home: Any) -> None:
    siris, _ = home
    give_up = ["I can't help with that."] * 3
    assert "Next time" not in _say(siris, "make the lounge lamp go bye bye", "turn off the kitchen fan", model=_Script(*give_up))[1]
    said = _say(siris, "make the lounge lamp go bye bye", "turn off the lounge lamp", "no thanks", model=_Script(*give_up))
    assert said[2] == "Okay, I won't." and not taught.every(siris)


def test_the_list_by_voice_on_the_page_and_in_the_week(home: Any) -> None:
    siris, _ = home
    assert _say(siris, "what couldn't you do this week?") == ["Nothing that I know of in the last week."]
    stumbles.note(siris, "make it cosy in here", "couldnt")
    stumbles.note(siris, "Make it cosy in here!", "couldnt")
    stumbles.note(siris, "that's wrong", "wrong")   # says nothing by itself
    assert _say(siris, "what do you get wrong?")[0].startswith("2 things in the last week that I couldn't do or got wrong: \"Make it cosy in here\" (2 times).")
    assert stumbles.lines(siris)[0].startswith("Couldn't do, or you said it was wrong: Make it cosy in here! (2x).")
    done = stumbles.teach(siris, "Make it cosy in here!", "dim the lounge lamp to 20%")
    assert done["known"] and not stumbles.every(siris)
    assert _say(siris, "make it cosy in here")[0].startswith("Done")


def test_the_page_can_settle_them(client: TestClient) -> None:
    from app.core.siris import get_siris

    siris = get_siris()
    siris.state.set(stumbles.KEY, None)
    stumbles.note(siris, "do the evening thing", "couldnt")
    assert client.get("/siris/upkeep/stumbles").json()["items"][0]["what"] == "Couldn't do it"
    assert client.post("/siris/upkeep/stumbles", json={"said": "do the evening thing", "means": "do the evening thing"}).status_code == 422
    assert client.post("/siris/upkeep/stumbles", json={"said": "do the evening thing"}).json()["items"] == []
    assert client.post("/siris/upkeep/stumbles", json={"said": "do the evening thing"}).status_code == 404


def test_nothing_is_kept_for_a_guest_or_a_test(home: Any) -> None:
    from app.core.user_context import get_turn_role, set_turn_role

    siris, _ = home
    was = get_turn_role()
    try:
        set_turn_role("self_test")
        stumbles.note(siris, "make it cosy in here", "couldnt")
    finally:
        set_turn_role(was)
    assert not stumbles.every(siris) and talk.gave_up("I can't help with that.")


def test_what_failed_is_tried_whole(home: Any) -> None:
    siris, _ = home

    class _Down(_Script):
        async def generate(self, messages: list[dict[str, Any]], **kwargs: Any) -> LLMResponse:
            self.sent.append(messages)
            if len(self.sent) == 1:
                raise RuntimeError("no model")
            return LLMResponse(text="The kitchen.")

    model = _Down()
    assert _say(siris, "which of my rooms is the gloomiest to look at", "try again", model=model)[1] == "The kitchen."
    assert any(m["content"] == "which of my rooms is the gloomiest to look at" for m in model.sent[-1])


def test_a_reading_in_other_words_isnt_called_a_change() -> None:
    was = second_go.Before("how humid is it", "Fairly dry in there, about 48.", [("home_assistant_get_state", {}, {"state": "48"})])
    assert second_go.compared(was, "48% in the lounge.") == "I checked again: 48% in the lounge."


def test_a_sum_is_worked_out_again_without_the_model(home: Any) -> None:
    siris, _ = home
    assert _say(siris, "what's 15% of 80", "are you sure?")[1] == "I checked again, and it's the same: 15% of 80 is 12." and not siris.llm.sent


def test_no_i_said_six(home: Any) -> None:
    from app.plugins.builtin.reminders import ChangeReminderTool, SetReminderTool

    siris, _ = home
    for tool in (SetReminderTool, ChangeReminderTool):
        siris.tools._tools[tool.name] = tool(siris.reminders, siris.settings.timezone)  # type: ignore[index]  # noqa: SLF001
    assert _say(siris, "remind me to call Sam tomorrow at 5pm", "that's not right, I said 6pm")[1].endswith("6:00 pm: Call Sam.")
    for r in siris.reminders.list_pending():
        siris.reminders.cancel(r["id"])
