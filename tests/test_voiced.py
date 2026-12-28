"""NEXT_VERSION: Jarvis in the replies that don't come from the model (app/cortex/voiced.py)."""

import asyncio
import re
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.cortex import persona, voiced
from tests.test_round_sixteen import _say as say, home as mailhouse  # noqa: F401
from tests.test_round_thirtytwo import chat as chat, home as home  # noqa: F401 - the fixtures

JARVIS = Settings(persona_style="jarvis", persona="")


@pytest.fixture(autouse=True)
def fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(voiced, "_since", 0)   # no remark unless a test asks for one
    voiced._turns.clear()  # noqa: SLF001


@pytest.mark.parametrize(("plain", "said"), [
    ("Done, the Lounge Lamp is off.", "Done, sir. The Lounge Lamp is off."),
    ("Done, except the Garage is still off.", "Done, sir, except the Garage is still off."),
    ("Okay, 10 minutes, until 4:52 pm.", "Very good, sir. 10 minutes, until 4:52 pm."),
    ("Yes, probably: 70% chance today, about 2 mm.", "Yes, sir, probably: 70% chance today, about 2 mm."),
    ("No, pihole is exited.", "No, sir, pihole is exited."),
    ("Tomorrow: Standup at 9 am.", "Tomorrow, sir: Standup at 9 am."),
    ("It's 21.4 °C in the bedroom.", "It's 21.4 °C in the bedroom, sir."),
    ("The Upstairs Landing is still on. I'll try once more in a moment.", "The Upstairs Landing is still on, sir. I'll try once more in a moment."),
    ("The Kitchen is at 78%, not 100%. I'll try again.", "I'm afraid the Kitchen is at 78%, not 100%, sir. I'll try again."),
    ("I couldn't find that.", "I'm afraid I couldn't find that, sir."),
    ("Did you mean the Bedroom or the Study Fan?", "Did you mean the Bedroom or the Study Fan, sir?"),
    ("Good night. Still on: Kitchen. Shall I turn it off?", "Good night, sir. Still on: Kitchen. Shall I turn it off?"),
    ("Sorry. The Kitchen is off.", "My mistake, sir. The Kitchen is off."),
    ("Undone: turned off Office.", "Consider it undone, sir: turned off Office."),
    ("Ticked off \"Call the plumber\".", "Ticked off \"Call the plumber\", sir."),
    ("You're welcome.", "My pleasure, sir."), ("Got it: Sam's birthday is 14 March.", "Noted, sir: Sam's birthday is 14 March."),
])
def test_in_his_manner(plain: str, said: str) -> None:
    assert voiced.put(JARVIS, plain) == said
    assert voiced.plain(said) == plain and voiced.put(JARVIS, said) == said   # said again as it was


SAMPLES = ["2 unread emails: Jo Example about Lunch on Friday?", "Jo Example, today at 3 pm, \"Saturday lunch\":\n\nAre we still on? Jo", "He lives at 12 Example St. Bring wine.", "Music: Song in the Living Room.", "", "x"]


@pytest.mark.parametrize("text", SAMPLES)
def test_left_alone(text: str) -> None:
    assert voiced.put(JARVIS, text).replace(", sir", "") == text and "St, sir" not in voiced.put(JARVIS, text)


def test_never_the_same_words_twice_running() -> None:
    said = [voiced.put(JARVIS, "Done, the lamp is off.").split(" The")[0] for _ in range(8)]
    assert all(a != b for a, b in zip(said, said[1:], strict=False)) and len(set(said)) == 4


def test_a_remark_now_and_then_and_never_over_bad_news() -> None:
    said = [voiced.put(JARVIS, "Done, all the lights are off.") for _ in range(12)]
    dry = [s for s in said if not s.endswith("lights are off.")]
    assert len(dry) == 3 and len(set(d.split("off. ")[1] for d in dry[:2])) == 2
    for bad in ("2 things aren't right: pihole has stopped.", "Done, except the Garage is still off.", "Tomorrow: Funeral at 10 am.", "I couldn't check the server."):
        voiced._since = 99  # noqa: SLF001
        assert not any(line in voiced.put(JARVIS, bad) for _, lines in voiced._REMARKS for line in lines)  # noqa: SLF001


def test_plain_stays_plain_and_your_own_name() -> None:
    line = "Done, the lamp is off."
    assert voiced.put(Settings(persona_style="plain"), line) == line and voiced.put(Settings(persona_style=""), line) == line
    assert voiced.put(Settings(persona_style="jarvis", persona="Call me Alex. Be kind."), line) == "Done, Alex. The lamp is off."
    voiced._turns.clear()  # noqa: SLF001
    unnamed = Settings(persona_style="jarvis", persona="Don't call me sir.")
    assert voiced.put(unnamed, line) == "Done. The lamp is off." and voiced.put(unnamed, "It's 9 am.") == "It's 9 am." and persona.stopped(unnamed) == "Of course."
    assert voiced.called(Settings(persona="Call me when it's done")) == "sir" and persona.filler(JARVIS) == "One moment, sir."


def test_only_the_owner_is_sir() -> None:
    from app.core import user_context

    line, owned = "It's 9 am.", Settings(persona_style="jarvis", persona="", owner_user_ids="alex")
    for who, said in (("alex", "It's 9 am, sir."), ("jo", line), (user_context.DEFAULT_USER_ID, "It's 9 am, sir.")):
        token = user_context._current_user_id.set(who)  # noqa: SLF001
        assert voiced.put(owned, line) == said
        user_context._current_user_id.reset(token)  # noqa: SLF001
    role = user_context._turn_role.set("child")  # noqa: SLF001
    assert voiced.put(JARVIS, line) == line and voiced.put(JARVIS, "Done, the lamp is off.") == "Done. The lamp is off."
    user_context._turn_role.reset(role)  # noqa: SLF001


def test_the_facts_are_word_for_word() -> None:
    """Every number and quoted word in, every one out."""
    for text in ("City Power: $212.40, due on Sunday.", "8 minutes and 53 seconds left on the pasta timer; 10 minutes left.", "Your steps averaged 8,200 a day, from 8,050 (yesterday) to 8,350 (21 Dec). About your usual 8,675.",
                 "Okay, I'll turn the Kitchen off at 4:52 pm.", "1 container has an update: plex.", "Okay, I'll say \"dinner's ready\" everywhere at 6 pm."):
        said = voiced.put(JARVIS, text)
        assert re.findall(r"[\d.,:$]*\d|\"[^\"]*\"", said) == re.findall(r"[\d.,:$]*\d|\"[^\"]*\"", text), said


def test_a_whole_chat_keeps_its_thread(chat: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(chat.siris.settings, "persona_style", "jarvis")
    said = chat("add milk to the shopping list", "and eggs", "take off the eggs", "undo that", "what's 15% of 80?", "plus 20", "set a timer for 5 minutes", "actually 10", "stop it", "thanks")
    assert all(re.search(r"\bsir\b", s) and s.count("sir") == 1 for s in said), said
    assert sorted(chat.list) == ["Eggs", "Milk"] and "12 plus 20 is 32" in said[5] and "Cancelled: Timer" in said[8]
    kept = [m["content"] for m in chat.siris.conversation.get_messages(chat.conversation) if m["role"] == "assistant"]
    assert kept == said   # what's shown, said aloud and kept is the same


def test_try_again_knows_its_the_same_answer(chat: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(chat.siris.settings, "persona_style", "jarvis")
    assert chat("what's 15% of 80?", "try again")[1].startswith("I checked again, and it's the same: 15% of 80 is 12")


def test_saying_no_out_loud(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.siris import get_siris
    from app.voice.confirmations import PendingVoiceConfirmation, pending_voice_confirmations
    from app.voice.turn import VoiceTurn

    siris = get_siris()
    monkeypatch.setattr(siris.settings, "persona_style", "jarvis")
    conversation = siris.conversation.create_conversation()
    pending_voice_confirmations.put(conversation, PendingVoiceConfirmation(tool_name="x", arguments={}, used_planner=False))

    async def go() -> list[dict[str, Any]]:
        return [e async for e in VoiceTurn(siris, conversation, "no", synthesize=False).run()]

    assert asyncio.run(go())[-1]["response"] == "Very good, sir. I won't do that."


def test_someone_elses_words_are_read_as_they_are(chat: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from app.cortex import instant, orchestrator

    monkeypatch.setattr(chat.siris.settings, "persona_style", "jarvis")
    monkeypatch.setattr(orchestrator.instant, "match", lambda siris, prompt, conversation_id: instant.Instant([], lambda: "Are you free at noon?", as_is=prompt == "read it"))
    assert chat("read it", "ask it") == ["Are you free at noon?", "Are you free at noon, sir?"]


@pytest.mark.parametrize(("asked", "wants"), [
    ("bring jarvis back", {"style": "jarvis"}), ("bring back jarvis", {"style": "jarvis"}), ("talk like jarvis", {"style": "jarvis"}), ("talk plainly", {"style": "plain"}),
    ("drop the butler act", {"style": "plain"}), ("turn off jarvis mode", {"style": "plain"}), ("stop calling me sir", {"call_me": ""}), ("call me Alex", {"call_me": "Alex"}),
    ("call me sir again", {"call_me": "sir"}), ("call me back", None), ("call me later", None), ("call me a taxi", None), ("call me when it's done", None), ("call my mum", None),
])
def test_asking_for_it(chat: Any, asked: str, wants: dict[str, str] | None) -> None:  # noqa: F811
    from app.cortex import quick

    plan = quick.plan(chat.siris, asked, chat.conversation)
    assert (plan is None or plan.tool != "set_manner") if wants is None else (plan.tool, plan.arguments) == ("set_manner", wants)


def test_changing_it_and_back(chat: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:  # noqa: F811
    monkeypatch.setenv("SIRISAI_OVERRIDES_FILE", str(tmp_path / "o.json"))
    monkeypatch.setenv("SIRISAI_PERSONA", "Be kind.")
    settings = chat.siris.settings
    monkeypatch.setattr(settings, "persona_style", "plain")
    monkeypatch.setattr(settings, "persona", "Be kind.")
    said = chat("bring jarvis back", "call me Alex", "what's 15% of 80?", "undo that", "stop calling me sir", "what's 10% of 80?", "call me sir", "talk plainly", "what's 20% of 80?")
    assert said[0] == "I'm back, and at your service, sir." and said[1].endswith("Alex. I'll call you Alex.") and said[2] == "15% of 80 is 12, Alex.", said
    assert said[5] == "10% of 80 is 8." and said[6].endswith("sir. I'll call you sir.") and said[7].startswith("Okay, plain answers") and said[8] == "20% of 80 is 16.", said
    assert settings.persona_style == "plain" and settings.persona == "Be kind."


def test_what_he_says_out_loud() -> None:
    said = [voiced.aloud(JARVIS, "The washing machine has finished.", "Washing") for _ in range(4)]
    assert said[0].endswith("sir. Washing. The washing machine has finished.") and said[0] != said[1] and said[0] == said[3]
    assert voiced.aloud(Settings(persona_style="plain"), "It's done.", "SirisAI: x") == "It's done."


def test_a_guest_cant_change_it() -> None:
    from app.core import guest
    from app.core.siris import _CATEGORY_NAMES

    assert guest.is_personal_tool("set_manner", _CATEGORY_NAMES["set_manner"])


def test_which_email_was_said_is_still_known(mailhouse: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """The subject is as it was sent, so "the second one" is still found by it."""
    siris, _, mail, _ = mailhouse
    monkeypatch.setattr(siris.settings, "persona_style", "jarvis")
    said = say(siris, "any new emails?", "read the second one")
    assert "Lunch on Friday?" in said[0] and mail.read_ones == ["29"] and said[1].endswith("Are you free at noon?")
