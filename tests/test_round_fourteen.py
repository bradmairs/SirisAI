"""4.99.0: hearing the names in your house, putting right what was misheard, and "no, I meant the lamp"."""

import asyncio
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core import undo
from app.cortex import corrected, here, misheard, quick, spoken, taught
from app.cortex.clarify import Question
from app.voice import hearing
from app.voice.base import NullSpeechToTextClient
from app.voice.openai_compatible import OpenAICompatibleSTTClient
from tests.test_round_nine import _house
from tests.test_round_thirteen import _say


@pytest.fixture
def house(client: TestClient) -> Any:
    siris, ha = _house()
    siris._home_assistant_client = ha  # noqa: SLF001
    for key in (undo.KEY, corrected.KEY, taught.KEY, quick.LEARNED_KEY):
        siris.state.set(key, None)
    here.set_room(None)
    for r in siris.reminders.list_pending():
        siris.reminders.cancel(r["id"])
    yield siris, ha
    for key in (undo.KEY, corrected.KEY, taught.KEY, quick.LEARNED_KEY):
        siris.state.set(key, None)


def _did(ha: Any) -> list[tuple[str, Any]]:
    return [(c[1], c[2]) for c in ha.called]


# ---- hearing the names ----

def test_the_names_are_the_ones_in_the_house(house: Any) -> None:
    siris, ha = house
    ha.rows = [*ha.rows, {"entity_id": "person.sam", "state": "home", "attributes": {"friendly_name": "Sam Example"}},
               {"entity_id": "light.gone", "state": "unavailable", "attributes": {"friendly_name": "Gone Light"}}]
    taught.teach(siris, "movie time", "turn off the kitchen light")
    found = hearing.names(siris)
    assert found[:2] == ["movie time", "Sam"] or found[0] == "movie time" and "Sam" in found
    assert "Kitchen Light" in found and "Gone Light" not in found and "Example" not in " ".join(found)
    assert hearing.prompt(["Kitchen Light", "Sam"]) == "Kitchen Light, Sam." and len(hearing.prompt([f"Name {i} here" for i in range(200)])) <= hearing.LONGEST + 1
    assert hearing.prompt([]) == ""


@pytest.mark.parametrize(("url", "home"), [("http://localhost:8081", True), ("http://192.168.1.20:8000", True), ("http://speaches:8000", True), ("http://ai.local", True),
                                           ("https://api.openai.com", False), ("https://8.8.8.8", False), ("", False)])
def test_only_a_server_at_home_is_told(house: Any, url: str, home: bool) -> None:
    siris, _ = house
    assert hearing.at_home(url) is home
    siris.settings.stt_base_url = url
    stt = OpenAICompatibleSTTClient(url or "http://x", "m")
    hearing.expect_names(siris, stt)
    assert (stt.expect is not None) is home
    siris.settings.stt_expect_names = False
    off = OpenAICompatibleSTTClient(url or "http://x", "m")
    hearing.expect_names(siris, off)
    hearing.expect_names(siris, NullSpeechToTextClient())
    assert off.expect is None


def _stt(answer: Any, names: str = "Kitchen Light, Lounge Lamp, Sam.") -> tuple[OpenAICompatibleSTTClient, list[bytes]]:
    sent: list[bytes] = []

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append(request.read())
        return answer(sent[-1])

    stt = OpenAICompatibleSTTClient("http://localhost:1", "whisper")
    stt._client = httpx.AsyncClient(base_url="http://localhost:1", transport=httpx.MockTransport(respond))  # noqa: SLF001
    stt.expect = lambda: names
    return stt, sent


def test_the_names_go_with_the_sound() -> None:
    stt, sent = _stt(lambda body: httpx.Response(200, json={"text": "Turn off the Lounge Lamp."}))
    assert asyncio.run(stt.transcribe(b"sound")) == "Turn off the Lounge Lamp."
    assert b'name="prompt"' in sent[0] and b"Kitchen Light, Lounge Lamp, Sam." in sent[0]
    stt, sent = _stt(lambda body: httpx.Response(200, json={"text": "Hi"}), names="")
    asyncio.run(stt.transcribe(b"sound"))
    assert b'name="prompt"' not in sent[0]


def test_a_server_that_wont_take_them_still_hears() -> None:
    stt, sent = _stt(lambda body: httpx.Response(422) if b'name="prompt"' in body else httpx.Response(200, json={"text": "Hello there"}))

    async def twice() -> list[str]:
        return [await stt.transcribe(b"sound"), await stt.transcribe(b"sound")]

    assert asyncio.run(twice()) == ["Hello there", "Hello there"] and len(sent) == 3   # asked with names only once


@pytest.mark.parametrize(("text", "kept"), [
    ("Thanks for watching!", False), ("[BLANK_AUDIO]", False), ("you", False), ("Kitchen Light, Lounge Lamp, Sam.", False), ("Subtitles by the Amara.org community", False),
    ("Thank you.", True), ("Kitchen light", True), ("Turn off the kitchen light, lounge lamp, and tell Sam", True), ("play the music", True)])
def test_silence_isnt_words(text: str, kept: bool) -> None:
    assert hearing.heard(text, "Kitchen Light, Lounge Lamp, Sam.") == (text if kept else "")


def test_no_turn_waits_for_the_names(house: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    siris, _ = house
    monkeypatch.setattr(hearing, "names", lambda s: (time.sleep(0.2), ["Kitchen Light"])[1])
    expect = hearing.Names(siris)
    began = time.monotonic()
    assert expect() == "" and time.monotonic() - began < 0.1
    for _ in range(40):
        if expect():
            break
        time.sleep(0.05)
    assert expect() == "Kitchen Light."

    def down(s: Any) -> Any:
        raise RuntimeError("Home Assistant is away")

    monkeypatch.setattr(hearing, "names", down)
    expect.refresh()
    assert expect() == "Kitchen Light."   # what was known before


# ---- what was misheard ----

@pytest.mark.parametrize(("said", "done"), [
    ("turn of the lounge lamp", ("turn_off", "light.lounge_lamp")), ("turn off the launch lamp", ("turn_off", "light.lounge_lamp")), ("tun on the kitchen light", ("turn_on", "light.kitchen")),
    ("turn on the kitchen lite", ("turn_on", "light.kitchen")), ("turn off the living room lamp", ("turn_off", "light.lounge_lamp")), ("turn the kitchen light of", ("turn_off", "light.kitchen")),
    ("turn off the kitchen light turn off the kitchen light", ("turn_off", "light.kitchen")), ("I need the kitchen light on", ("turn_on", "light.kitchen")),
    ("make sure the kitchen light is off", ("turn_off", "light.kitchen")), ("the kitchen light should be off", ("turn_off", "light.kitchen"))])
def test_put_right(house: Any, said: str, done: tuple[str, str]) -> None:
    siris, ha = house
    ha.called.clear()
    assert _say(siris, said)[0].startswith("Done, the ") and _did(ha) == [done] and not siris.llm.sent
    assert siris.conversation.get_messages(siris.talk)[0]["content"] == said   # what was said is what's kept


@pytest.mark.parametrize("said", ["turn off the bathroom light", "turn on the oven", "turn off the chicken light", "turn off the router", "unlock the frunt dour", "open the garidge",
                                  "what a lovely day", "turn of events", "the whether report is unclear", "write a poem about light"])
def test_left_for_the_model(house: Any, said: str) -> None:
    siris, ha = house
    ha.called.clear()
    assert _say(siris, said) == ["Fine."] and not ha.called


def test_a_guess_is_asked_about(house: Any) -> None:
    siris, ha = house
    ha.called.clear()
    assert _say(siris, "turn on the lounge step", "yes") == ["Did you mean the Lounge Strip?", "Done, the Lounge Strip is on."] and _did(ha) == [("turn_on", "light.lounge_strip")]
    ha.called.clear()
    assert _say(siris, "turn on the lounge step", "no") == ["Did you mean the Lounge Strip?", "Okay, I've left them alone."] and not ha.called


def test_nothing_is_opened_on_a_guess(house: Any) -> None:
    siris, _ = house
    for tool, arguments in (("home_assistant_call_service", {"domain": "lock", "service": "unlock"}), ("home_assistant_call_service", {"domain": "cover", "service": "open_cover"}),
                            ("home_assistant_call_service", {"service": "alarm_disarm"}), ("docker_restart_container", {})):
        assert misheard._risky(quick.QuickPlan(tool, arguments, None))  # noqa: SLF001
    assert not misheard._risky(quick.QuickPlan("home_assistant_call_service", {"domain": "light", "service": "turn_on"}, None))  # noqa: SLF001
    siris.settings.quick_commands = False
    try:
        assert misheard.mend(siris, "turn of the lounge lamp") is None
    finally:
        siris.settings.quick_commands = True


@pytest.mark.parametrize(("said", "right"), [("set a timer for 10 minuets", "set a timer for 10 minutes"), ("set a time for 10 minutes", "set a timer for 10 minutes"),
                                             ("at milk to the shopping list", "add milk to the shopping list"), ("what's the whether tomorrow", "what's the weather tomorrow"),
                                             ("remind me too call mum at 5pm", "remind me to call mum at 5pm"), ("is the front door lock", "is the front door locked"),
                                             ("turn off the kitchen light", "turn off the kitchen light"), ("who is home", "who's home")])
def test_words_that_sound_alike(said: str, right: str) -> None:
    assert misheard.fix(said) == right


def test_how_words_sound() -> None:
    assert misheard.sound("launch") == misheard.sound("lounge") and misheard.sound("heater") == misheard.sound("heeter") and misheard.sound("lamp") != misheard.sound("strip")
    assert misheard.sound("") == "" and misheard.sound("99") == ""


# ---- no, I meant ----

@pytest.mark.parametrize(("first", "then", "reply", "last"), [
    ("turn off the kitchen light", "no, I meant the lounge lamp", "Sorry. The Lounge Lamp is off.", ("turn_off", "light.lounge_lamp")),
    ("turn off the kitchen light", "not that one, the lounge lamp", "Sorry. The Lounge Lamp is off.", ("turn_off", "light.lounge_lamp")),
    ("turn off the kitchen light", "no, turn off the lounge lamp", "Sorry. The Lounge Lamp is off.", ("turn_off", "light.lounge_lamp")),
    ("turn off the kitchen light", "sorry, I meant on", "Sorry. The Kitchen Light is on.", ("turn_on", "light.kitchen")),
    ("dim the lounge lamp to 30%", "no, 50", "Sorry. The Lounge Lamp is at 50%.", ("turn_on", "light.lounge_lamp"))])
def test_put_back_and_done_right(house: Any, first: str, then: str, reply: str, last: tuple[str, str]) -> None:
    siris, ha = house
    was = next(r["state"] for r in ha.rows if r["entity_id"] == "light.kitchen")
    ha.called.clear()
    assert _say(siris, first, then)[1] == reply and not siris.llm.sent
    did = _did(ha)
    assert len(did) == 3 and did[-1] == last
    if "kitchen" in first and "lamp" in then:
        assert did[1] == (f"turn_{was}", "light.kitchen")   # the wrong one is as it was


def test_changed_halfway(house: Any) -> None:
    siris, ha = house
    ha.called.clear()
    assert _say(siris, "turn off the kitchen light, no wait, the lounge lamp") == ["Done, the Lounge Lamp is off."] and _did(ha) == [("turn_off", "light.lounge_lamp")]
    assert _say(siris, "I said turn off the kitchen light") == ["Done, the Kitchen Light is off."] and not siris.llm.sent


def test_put_it_back(house: Any) -> None:
    siris, ha = house
    ha.called.clear()
    assert _say(siris, "turn off the kitchen light", "no, don't")[1] == "Okay, I've put that back." and len(_did(ha)) == 2
    assert _say(siris, "turn off the kitchen light", "not the kitchen, the lounge")[1] == "Sorry. The Lounge Lamp and Lounge Strip are off."


def test_music_in_the_wrong_room(house: Any) -> None:
    from app.plugins.builtin.music import MusicMoveTool, MusicPlayTool

    siris, ha = house
    ha.rows = [r for r in ha.rows if not r["entity_id"].startswith("media_player.")] + [
        {"entity_id": f"media_player.{r}", "state": "playing" if r == "study" else "idle", "attributes": {"friendly_name": f"{r.title()} Speaker"}} for r in ("kitchen", "study")]
    for tool in (MusicPlayTool, MusicMoveTool):
        siris.tools._tools[tool.name] = tool(siris)  # noqa: SLF001
    assert _say(siris, "play jazz in the study", "no, the kitchen") == ["Playing jazz on the Study Speaker.", "Done, it's on the Kitchen Speaker now."]


def test_corrected_twice(house: Any) -> None:
    siris, ha = house
    ha.called.clear()
    assert _say(siris, "turn off the kitchen light", "no, the lounge lamp", "no, the lounge strip")[1:] == ["Sorry. The Lounge Lamp is off.", "Sorry. The Lounge Strip is off."]
    assert len(_did(ha)) == 5 and _did(ha)[-1] == ("turn_off", "light.lounge_strip") and _did(ha)[-2][1] == "light.lounge_lamp"


def test_wrong_one(house: Any) -> None:
    siris, ha = house
    ha.called.clear()
    assert _say(siris, "turn off the kitchen light", "wrong one", "the lounge lamp") == ["Done, the Kitchen Light is off.", "Sorry, I've put that back. Which one did you mean?", "Sorry. The Lounge Lamp is off."]
    assert _did(ha)[-1] == ("turn_off", "light.lounge_lamp") and siris.state.get(corrected.KEY) is None
    assert _say(siris, "turn off the kitchen light", "wrong one", "what time is it?")[2].startswith("It's ")   # changed the subject


@pytest.mark.parametrize("then", ["no", "no thanks", "no it's fine", "no worries", "sorry", "I said thank you", "wait, never mind"])
def test_not_a_correction(house: Any, then: str) -> None:
    siris, ha = house
    ha.called.clear()
    _say(siris, "turn off the kitchen light", then)
    assert _did(ha) == [("turn_off", "light.kitchen")]


def test_only_the_command_just_before(house: Any) -> None:
    siris, _ = house
    _say(siris, "turn off the kitchen light")
    later = datetime.now(UTC) + timedelta(minutes=10)
    assert corrected.plan(siris, "no, the lounge lamp", siris.talk, later) is None and corrected.plan(siris, "no, the lounge lamp", None) is None
    _say(siris, "what time is it?")
    assert corrected.plan(siris, "no, the lounge lamp", siris.talk) is None


def test_the_shopping_list(house: Any) -> None:
    siris, ha = house
    undone: list[Any] = []
    label, steps = undo.reverse("home_assistant_add_todo_item", {"item": "Milk"}, {"added": "Milk", "list": "todo.shopping"}, None)
    assert label == "added Milk to the list" and steps == [{"tool": "home_assistant_complete_todo_item", "arguments": {"item": "Milk", "list_name": "todo.shopping"}}] and not undone
    said = _say(siris, "add cream to the shopping list", "no, I meant oat milk", "actually, take that off")
    assert said == ["Added cream to the Shopping List.", "Sorry. Added oat milk to the Shopping List.", "Okay, it's off the list."] and not siris.llm.sent
    said = _say(siris, "add milk to the shopping list", "no, I meant almond milk")
    assert said == ["Milk is on the Shopping List already.", "Sorry. Added almond milk to the Shopping List."] and not siris.llm.sent


def test_a_timer_is_in_minutes_not_oclock(house: Any) -> None:
    siris, _ = house
    assert _say(siris, "set a timer for 10 minutes", "no, 15")[1].startswith("Okay, 15 minutes left")
    left = [r for r in siris.reminders.list_pending() if "imer" in r["message"]]
    due = datetime.fromisoformat(left[0]["due_at"]).replace(tzinfo=UTC)
    assert len(left) == 1 and timedelta(minutes=14) < due - datetime.now(UTC) <= timedelta(minutes=15)
    siris.reminders.cancel(left[0]["id"])


def test_what_did_you_hear(house: Any) -> None:
    siris, _ = house
    assert _say(siris, "what time is it", "what did you hear?")[1] == "I heard: \"what time is it\"."


def test_a_question_with_one_answer() -> None:
    from app.cortex.clarify import Option

    assert Question([Option("Lounge Strip", "t", {})]).text == "Did you mean the Lounge Strip?"
    assert spoken.command("I want to go on") == "I want to go on"


def test_an_undo_that_cant_is_said_and_kept(house: Any, client: TestClient) -> None:
    siris, ha = house
    _say(siris, "turn off the kitchen light")

    tool = siris.tools._tools["home_assistant_call_service"]  # noqa: SLF001
    real = tool.run

    def away(*a: Any, **k: Any) -> Any:
        if k.get("entity_id") == "light.kitchen":
            raise RuntimeError("That light is away")
        return real(*a, **k)

    tool.run = away
    with pytest.raises(RuntimeError):
        undo.undo_last(siris)
    assert undo.last(siris) is not None   # it can be tried again
    said = _say_on(siris, "no, the lounge lamp")
    assert "didn't work for putting the first one back" in said and "the Lounge Lamp is off" in said and not said.startswith("Sorry")


def _say_on(siris: Any, text: str) -> str:
    from app.cortex.orchestrator import Cortex

    result = asyncio.run(Cortex().process(siris, siris.talk, text, use_planner=True, use_context=False))
    return result.response or result.error or ""


def test_have_i_heard_from_is_still_about_email() -> None:
    from app.cortex import instant

    assert instant._HEARD.match("have i heard from sam") and not instant._HEARD.match("what did you hear")  # noqa: SLF001
