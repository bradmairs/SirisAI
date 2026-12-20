"""4.58: what a chat may put in Siris. The cases are the notes it really wrote, and the questions behind them."""

import asyncio
from datetime import date
from typing import Any

import pytest

from app.plugins.builtin.second_brain import BrainLearnTool, mirror_to_brain
from app.second_brain import jobs
from app.second_brain.worth_keeping import machine_conversation, pointless, statements
from tests.test_second_brain_jobs import FakeBrain, FakeLLM, _siris

pytestmark = pytest.mark.usefixtures("client")
DAY = date(2026, 10, 6)


@pytest.mark.parametrize("said", [
    "What was the last thing that was watched on plague?", "who watched there", "What did Dom watch last?",
    "No, I mean, was Terry the one that watched mob land last?", "When was the last time that gets being V watched something?",
    "So you're saying Kate and Terry both watched the same thing", "Hi SARS, how are you?", "Tell me about the house", "Brief me",
    "Testing", "Restart it", "Find my notes on the Kilmore project", "Turn off the office lights please", "Will it rain tomorrow", "",
])
def test_questions_and_requests_tell_siris_nothing(said: str) -> None:
    assert statements(said) == ""


@pytest.mark.parametrize("said", [
    "I moved the NAS to the garage.", "Dom likes carrot and chocolate cake.", "Will and I met today about the AI company.",
    "When I'm in Shepparton I sleep badly.", "We hope to get a puppy from Glenbrook in March.", "Remember that Dom's mum visits in June.",
])
def test_statements_are_kept(said: str) -> None:
    assert statements(said) == said


def test_only_the_telling_part_of_a_turn_is_kept() -> None:
    assert statements("I upgraded the server to 32 GB RAM. Is it healthy?") == "I upgraded the server to 32 GB RAM."


@pytest.mark.parametrize("title,content", [
    ("Last thing watched on Plex", "Brad: MobLand - A Different Corner, Kate: MobLand - Antwerp Blues"),
    ("Dom's recent viewing", "Dom hasn't watched anything recently."),
    ("Ryan Mairs", "I couldn't find any record of Ryan watching something recently."),
    ("TV and Movies", "watched several episodes of Breaking Bad"),
    ("Melrose East Pump Station", "No specific notes found. Relevant note: GVW Projects which lists Melrose East Pump Station."),
    ("2026-W48-review", "No relevant notes for this week."),
    ("Home Server", "Healthy."),
    ("Query Best Practices", "User prefers to confirm assumptions before re-running a query"),
    ("Device Naming Preferences", "The user may not always use the most common name for a device, so it's a good idea to ask for clarification"),
    ("Why different results were found", "Previous knowledge was used and wasn't up-to-date, the correct information was stored after user correction."),
    ("Obsidian", "The password is [secret removed by Siris], and the username is 'brad'."),
])
def test_the_notes_brad_called_pointless_are_refused(title: str, content: str) -> None:
    assert pointless({"title": title, "content": content})


@pytest.mark.parametrize("title,content", [
    ("Dom Mairs", "Dom likes carrot cake and chocolate cake."), ("Plex", "Told Siris to only show own Plex watch history, not others"),
    ("TV and Movies", "Brad's favourite show is Breaking Bad."), ("Home Server", "Upgraded to 32 GB RAM."),
    ("Home Server", "Runs Ubuntu 26.04 with an RTX 3060."), ("Getting a Puppy", "We hope to get a puppy from Glenbrook in March."),
    ("Melbourne Outings", "Saw Hans Zimmer live at Rod Laver Arena."),
])
def test_real_facts_get_through(title: str, content: str) -> None:
    assert pointless({"title": title, "content": content}) is None


def test_test_runs_are_not_brad() -> None:
    assert machine_conversation("eval-final-dom") and machine_conversation("self-test-2026-10-06")
    assert not machine_conversation("25b45f14-3861-4c") and not machine_conversation(None)


def _day(siris: Any, convos: dict[str, list[tuple[str, str]]]) -> None:
    at = "2026-10-06T02:00:00+00:00"

    class Convos:
        def recent_conversations(self, limit: int = 40) -> list[dict]:
            return [{"conversation_id": c, "last_at": at} for c in convos]

        def get_messages(self, cid: str) -> list[dict]:
            return [{"role": r, "content": t, "created_at": at} for r, t in convos[cid]]
    siris.conversation = Convos()


def test_a_day_of_plex_questions_never_reaches_the_model() -> None:
    siris = _siris()
    brain = siris.second_brain = FakeBrain({"Dom Mairs": "x"})
    siris.llm = FakeLLM('{"notes": [{"title": "Dom Mairs", "content": "Dom prefers carrot cake for his birthday."}]}')
    _day(siris, {"abc": [("user", "What did Dom watch last?"), ("assistant", "Dom hasn't watched anything recently.")],
                 "eval-final-dom": [("user", "Dom's birthday is coming up soon."), ("assistant", "26 April. He likes carrot cake.")]})
    assert asyncio.run(jobs.dream(siris, DAY)) == {"skipped": "nothing new today"}
    assert brain.learned == []


def test_the_model_sees_what_brad_said_but_not_the_answers() -> None:
    siris = _siris()
    siris.second_brain = FakeBrain()
    _day(siris, {"abc": [("user", "I moved the NAS to the garage. What's the weather?"), ("assistant", "It's 29 degrees.")]})
    material = jobs.day_material(siris, DAY)
    assert "User: I moved the NAS to the garage." in material and "weather" not in material and "29" not in material


def test_the_chat_tools_refuse_too() -> None:
    brain = FakeBrain()
    out = BrainLearnTool(brain).run(title="Dom's recent viewing", content="Dom hasn't watched anything recently.")  # type: ignore[arg-type]
    assert out["saved"] is False and "Plex" in out["skipped"]
    assert mirror_to_brain(brain, "", "User prefers to confirm assumptions before re-running a query")["saved"] is False  # type: ignore[arg-type,index]
    assert brain.learned == []


def test_learning_from_a_quiet_chat_follows_the_same_rules() -> None:
    from app.learning import from_chat

    siris = _siris()
    said = [{"role": "user", "content": "What did Dom watch last"}, {"role": "assistant", "content": "Dom hasn't watched anything."},
            {"role": "user", "content": "Dom's mum is visiting us in June."}]
    found = {"facts": [{"about": "Dom", "text": "Dom last watched MobLand a week ago.", "quote": "What did Dom watch last"},
                       {"about": "Dom", "text": "Dom's mum is visiting Brad and Dom in June.", "quote": "Dom's mum is visiting us in June"}]}
    assert [f["content"] for f in from_chat._clean(found, {}, said)["facts"]] == ["Dom's mum is visiting Brad and Dom in June."]

    class Convos:
        def get_messages(self, cid: str) -> list[dict]:
            return said
    siris.conversation = Convos()
    assert asyncio.run(from_chat.learn(siris, "eval-final-dom", automatic=True)) is None
