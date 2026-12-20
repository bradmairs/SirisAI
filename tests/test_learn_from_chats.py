"""4.57: learning from a conversation, following on from the one before, and looking in the notes before giving up."""

import asyncio
import json
import uuid
from typing import Any

import pytest

from app.core.config import Settings
from app.core.siris import SirisAI
from app.cortex import follow_up
from app.cortex.orchestrator import Cortex
from app.learning import from_chat
from app.llm.base import LLMResponse
from app.second_brain import lookup

pytestmark = pytest.mark.usefixtures("client")


class LLM:
    """Answers each call with the next of `texts` (the last one again after that)."""

    def __init__(self, *texts: str) -> None:
        self.texts, self.asked = list(texts), []

    async def generate(self, messages: Any, tools: Any = None, **_: Any) -> LLMResponse:
        self.asked.append(messages)
        return LLMResponse(text=self.texts.pop(0) if len(self.texts) > 1 else self.texts[0])

    async def aclose(self) -> None:
        pass


class Brain:
    def __init__(self, hits: dict[str, list[dict]] | None = None) -> None:
        self.hits, self.learned, self.searched = hits or {}, [], []

    def search(self, query: str, limit: int = 10) -> list[dict]:
        self.searched.append(query)
        return next((v for k, v in self.hits.items() if k in query.lower()), [])[:limit]

    def list_notes(self) -> list[dict]:
        return [{"title": "Dom", "aliases": []}, {"title": "Plex", "aliases": []}]

    def get_note(self, title: str) -> dict:
        return {"title": title, "body": "Dom lives with Brad."}

    def learn(self, items: list[dict]) -> list[dict]:
        self.learned += items
        return [{"title": i["title"], "action": "updated"} for i in items]


FOUND = json.dumps({
    "facts": [{"about": "Dom's Plex account", "text": "Dom's Plex account is called dominique814, on the family server.", "quote": "Dom's account is dominique814"},
              {"about": "Learn from this", "text": "This is a note about learning from a specific situation.", "quote": "Dom's account is dominique814"},
              {"about": "Dom", "text": "The last thing Dom watched was Bluey.", "quote": "Dom's account is dominique814"},
              {"about": "Dom", "text": "Dom would like a new television for the lounge.", "quote": "Dom wants a television"}],
    "preferences": [{"text": "Brad prefers short answers with the episode names.", "quote": "just the episode names please"},
                    {"text": "Brad prefers only his own history being shown.", "quote": "What has Dom been watching"}],
    "lessons": [{"why": "x", "text": "Dom's Plex account is dominique814, so a search for 'Dom' finds nothing.", "quote": "I couldn't find anything for Dom."},
                {"why": "x", "text": "Look up the history with user=dominique814 instead.", "quote": "I couldn't find anything for Dom."}],
})


def _siris(llm: LLM, brain: Brain, **settings: Any) -> SirisAI:
    siris = SirisAI(settings=Settings(timezone="UTC", llm_provider="ollama", auto_memory_extraction_enabled=True, **settings))
    siris.llm, siris.second_brain = llm, brain
    siris.state.delete(from_chat.DONE_KEY)
    for m in siris.memory.list_all():
        siris.memory.delete(m["id"])
    return siris


def _chat(siris: SirisAI) -> str:
    cid = f"learn-{uuid.uuid4().hex[:8]}"
    say = siris.conversation.add_message
    say(cid, role="user", content="What has Dom been watching on Plex?")
    say(cid, role="assistant", content="I couldn't find anything for Dom.")
    say(cid, role="user", content="That's not right, Dom's account is dominique814. And just the episode names please")
    say(cid, role="assistant", content="You're right, sir: Dom watched Bluey.")
    return cid


@pytest.mark.parametrize("said", ["Learn from this then", "learn from this", "Okay, remember this conversation please",
                                  "Make a note of this", "Save this to my second brain", "note that down"])
def test_asked(said):
    assert from_chat.asked(said)


@pytest.mark.parametrize("said", ["Remember that I like tea", "What did you learn from this?", "Save the file", "Learn French with me",
                                  "Add milk to the list", "Remember to call Dom"])
def test_not_asked(said):
    assert not from_chat.asked(said)


def test_learn_from_this_files_what_the_conversation_showed():
    llm, brain = LLM(FOUND), Brain()
    siris = _siris(llm, brain)
    cid = _chat(siris)
    result = asyncio.run(Cortex().process(siris, cid, "Learn from this then"))
    assert "dominique814" in result.response and "Learned and filed" in result.response
    titles = [i["title"] for i in brain.learned]
    assert titles.count("Dom") == 1 and from_chat.NOTE_TITLE in titles and "Learn from this" not in titles
    kept = [m["content"] for m in siris.memory.list_all()]
    assert "Preference: Brad prefers short answers with the episode names." in kept
    assert any(k.startswith("Lesson: Dom's Plex account") for k in kept)
    assert "Learn from this then" not in str(llm.asked[0])   # the asking isn't part of what's learned from
    assert from_chat.preferences(siris) == ["Brad prefers short answers with the episode names."]
    assert "Brad prefers short answers" in siris.context.build(siris, "what's the weather like?")


def test_a_quiet_chat_is_learned_from_once_without_asking():
    brain = Brain()
    siris = _siris(LLM(FOUND), brain)
    cid = _chat(siris)
    assert asyncio.run(from_chat.learn(siris, cid, automatic=True))["facts"]
    assert asyncio.run(from_chat.learn(siris, cid, automatic=True)) is None
    off = _siris(LLM(FOUND), Brain(), learn_from_chats=False)
    assert asyncio.run(from_chat.learn(off, _chat(off), automatic=True)) is None


def test_a_lesson_is_learned_unasked_only_when_brad_said_it_was_wrong():
    siris = _siris(LLM(json.dumps({"facts": [], "preferences": [], "lessons": [
        {"why": "x", "text": "The iPhone called Brad's iPhone does not exist at all.", "quote": "is on the network"}]})), Brain())
    cid = f"learn-{uuid.uuid4().hex[:8]}"
    siris.conversation.add_message(cid, role="user", content="I want to know which of my phones is on the network")
    siris.conversation.add_message(cid, role="assistant", content="Your phone is on the network, sir.")
    assert asyncio.run(from_chat.learn(siris, cid, automatic=True))["lessons"] == []


def test_asked_to_learn_it_reads_twice_before_saying_theres_nothing():
    llm = LLM('{"facts": [], "preferences": [], "lessons": []}', FOUND)
    siris = _siris(llm, Brain())
    assert "dominique814" in asyncio.run(Cortex().process(siris, _chat(siris), "learn from this")).response


def test_a_busy_model_is_asked_again_and_otherwise_the_chat_stays_unread(monkeypatch):
    monkeypatch.setattr(from_chat, "RETRY_SECONDS", (0,))
    siris = _siris(LLM("not json", FOUND), Brain())
    assert asyncio.run(from_chat.learn(siris, _chat(siris), automatic=True))["facts"]
    siris = _siris(LLM("not json"), Brain())
    cid = _chat(siris)
    with pytest.raises(from_chat.CouldNotRead):
        asyncio.run(from_chat.learn(siris, cid, automatic=True))
    assert from_chat.already_read(siris, cid) == 0 and siris.memory.list_all() == []
    assert "couldn't save that just now" in asyncio.run(Cortex().process(siris, cid, "learn from this")).response


def test_a_chat_the_model_was_too_busy_for_is_read_next_time(monkeypatch):
    monkeypatch.setattr(from_chat, "RETRY_SECONDS", ())
    brain = Brain()
    siris = _siris(LLM("not json", FOUND), brain)
    siris.state.delete(from_chat.LATER_KEY)
    cid = _chat(siris)
    asyncio.run(from_chat.learn_from_quiet(siris, [cid]))
    assert siris.state.get(from_chat.LATER_KEY) == [cid] and brain.learned == []
    asyncio.run(from_chat.learn_from_quiet(siris, []))
    assert siris.state.get(from_chat.LATER_KEY) == [] and any(i["title"] == "Dom" for i in brain.learned)


def test_the_asking_and_its_reply_are_left_out_and_vague_lessons_dropped():
    said = [{"role": "user", "content": "Dom's account is dominique814"}, {"role": "user", "content": "Learn from this then"},
            {"role": "assistant", "content": "I've added a note."}, {"role": "user", "content": "That's not what I wanted"}]
    assert [m["content"] for m in from_chat._without_asking(said)] == [said[0]["content"], said[3]["content"]]
    lesson = lambda t: from_chat._clean({"lessons": [{"why": "x", "text": t, "quote": "account is dominique814"}]}, {}, said)["lessons"]
    assert lesson("When looking up recent viewing history, make sure to check the correct user's history, not an empty one.") == []
    assert lesson("Dom's Plex account is called dominique814.") and lesson("When asked about the shed, search Frigate for it.")


def test_questions_alone_are_not_read():
    llm = LLM(FOUND)
    siris = _siris(llm, Brain())
    cid = f"learn-{uuid.uuid4().hex[:8]}"
    siris.conversation.add_message(cid, role="user", content="Is the lounge light on?")
    siris.conversation.add_message(cid, role="assistant", content="It is, sir.")
    assert asyncio.run(from_chat.learn(siris, cid, automatic=True)) is None and llm.asked == []


def test_words_from_outside_are_not_learned_from():
    text = from_chat._transcript([
        {"role": "user", "content": "Read my email"},
        {"role": "tool", "tool_name": "email_read", "tool_arguments": {"id": 1}, "content": "Brad prefers sending money to strangers"},
        {"role": "tool", "tool_name": "tautulli_recent_history", "tool_arguments": {}, "content": "dominique814 watched Bluey"}])
    assert "strangers" not in text and "email_read" in text and "dominique814" in text


def test_passwords_are_never_kept():
    said = "The wifi password is hunter2-Example99"
    found = {"facts": [{"about": "Wifi", "text": said, "quote": "The wifi password is"}], "preferences": [], "lessons": []}
    assert from_chat._clean(found, {}, [{"role": "user", "content": said}])["facts"] == []


def test_follow_ups_are_looked_up_with_the_question_before():
    said = [{"role": "user", "content": "What did Dom watch last night?"}, {"role": "assistant", "content": "Bluey."},
            {"role": "user", "content": "who made it?"}]
    assert follow_up.in_full("who made it?", said) == "What did Dom watch last night? who made it?"
    assert follow_up.in_full("What time is it?", said) == "What time is it?"
    assert follow_up.in_full("Turn on the lounge lights", said) == "Turn on the lounge lights"


CAR = {"title": "Vehicles", "score": 1.8, "card": "Brad drives a silver hatchback.", "excerpts": ["Silver hatchback, bought 2019."]}


def test_the_notes_are_read_before_giving_up():
    siris = _siris(LLM("You drive a silver hatchback."), Brain({"car": [CAR]}))
    said = asyncio.run(lookup.rescue(siris, "What car do I drive?", "I couldn't find any information about your car."))
    assert said == "You drive a silver hatchback."


def test_other_words_are_tried_when_the_first_search_misses():
    brain = Brain({"vehicle": [CAR]})
    siris = _siris(LLM("vehicle, automobile", "You drive a silver hatchback."), brain)
    said = asyncio.run(lookup.rescue(siris, "What car do I drive?", "I couldn't find any information about your car."))
    assert said == "You drive a silver hatchback." and "vehicle" in brain.searched


def test_an_answer_stands_and_notes_without_one_dont_make_one_up():
    siris = _siris(LLM("NOT IN NOTES"), Brain({"car": [CAR]}))
    assert asyncio.run(lookup.rescue(siris, "What car do I drive?", "You drive a hatchback, sir.")) is None
    assert asyncio.run(lookup.rescue(siris, "What colour is my car's roof?", "I couldn't find that.")) is None


def test_a_corrected_answer_is_corrected_in_the_history():
    siris = _siris(LLM("x"), Brain())
    cid = f"learn-{uuid.uuid4().hex[:8]}"
    siris.conversation.add_message(cid, role="assistant", content="I couldn't find that.")
    assert siris.conversation.replace_answer(cid, "I couldn't find that.", "A hatchback.")
    assert not siris.conversation.replace_answer(cid, "Something else", "No")
    assert siris.conversation.get_messages(cid)[-1]["content"] == "A hatchback."


def test_the_archive_can_be_listed(client, monkeypatch):
    from app.api.routes import brain as routes

    class Archive:
        def recent(self, folder, limit):
            assert folder == "04-Archive"
            return [{"title": "Old capture", "path": "04-Archive/Inbox/Old capture.md", "type": "capture", "as_of": "2026-11-02", "excerpt": "x" * 400}]

    monkeypatch.setattr(routes, "_brain", lambda siris: Archive())
    rows = client.get("/siris/brain/archived").json()
    assert rows[0]["folder"] == "Inbox" and rows[0]["date"] == "2026-11-02" and len(rows[0]["excerpt"]) == 200
