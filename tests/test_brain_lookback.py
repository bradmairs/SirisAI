"""NEXT_VERSION: facts that go stale, offering to fill in a person's note, briefs and past notes, and the year in review."""
import asyncio
import json
from datetime import UTC, date, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.hub.attention import act
from app.learning import from_chat
from app.llm.base import LLMResponse
from app.plugins.builtin.second_brain import BrainBriefTool, BrainPastTool
from app.second_brain import asking, jobs, people_notes, watch
from app.second_brain.client import SecondBrainError
from tests.test_brain_asking import _asker, _cards
from tests.test_card_reply import Brain, _asked, _say
from tests.test_second_brain_jobs import DAY, FakeBrain, FakeLLM

pytestmark = pytest.mark.usefixtures("client")
CAR = {"title": "Vehicles", "kind": "odometer", "detail": "The Outback has 193,000 km on it.", "as_of": "2026-07-01", "days": 97}
POWER = {"title": "Power", "kind": "price", "detail": "The plan costs $95 a month.", "as_of": "2026-07-01", "days": 97}


@pytest.fixture(autouse=True)
def _fresh() -> None:
    siris = _asker()
    siris.state.set(asking.STALE_KEY, None)
    for key in (jobs.ASKED_KEY,):
        siris.state.set(key, None)


class Knowing(Brain):
    """A vault with facts that may be old, and people whose notes say little."""
    facts = [CAR, POWER]
    little = [{"title": "Ryan Mairs", "aliases": ["Ry"], "relation": "brother", "words": 4},
              {"title": "Will Hall", "aliases": [], "relation": "", "words": 3}]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.kept: list[tuple[str, str]] = []

    def stale(self, limit: int = 10) -> list[dict]:
        return self.facts[:limit]

    def still_true(self, title: str, fact: str) -> dict:
        self.kept.append((title, fact))
        return {"action": "kept", "title": title}

    def people(self, days: int = 21, stale: int = 90) -> dict:
        return {"little": self.little, "birthdays": [], "quiet": [], "thin": []}

    def list_notes(self) -> list[dict]:
        return [{"title": t, "type": "person", "aliases": []} for t in ("Ryan Mairs", "Will Hall", "Dom Mairs")]

    def get_note(self, title: str) -> dict:
        return {"title": title, "body": "Brad's brother."}


def test_a_fact_that_may_be_old_is_the_question_once_a_week() -> None:
    siris = _asker()
    brain = siris.second_brain = Knowing(gaps=[{"title": "Health", "kind": "fill_in", "detail": "Which GP?", "worth": 5}])
    assert asking.ask_today(siris, DAY) == {"asked": "Vehicles"}
    card = _cards(siris, asking.QUESTION)[0]
    assert card["title"] == "Is this still right? Your Vehicles note says: “The Outback has 193,000 km on it.”"
    assert [a["label"] for a in card["actions"]] == ["Still right", "Not now", "Don't ask again"]
    act(siris, card["id"], "still_true")
    assert brain.kept == [("Vehicles", CAR["detail"])]
    assert asking.ask_today(siris, date(2026, 10, 7)) == {"asked": "Health"}
    assert asking.ask_today(siris, date(2026, 10, 13)) == {"asked": "Power"}


def test_an_older_engine_still_gets_its_question() -> None:
    siris = _asker()
    siris.second_brain = FakeBrain(gaps=[{"title": "Health", "kind": "fill_in", "detail": "Which GP?", "worth": 5}])
    siris.second_brain.stale = lambda limit=10: (_ for _ in ()).throw(SecondBrainError("invalid choice: 'stale'"))
    assert asking.ask_today(siris, DAY) == {"asked": "Health"}


def _stale_card(*replies: LLMResponse) -> tuple[Any, dict[str, Any], Any]:
    siris, _, model = _asked(*replies)
    siris.second_brain = Knowing()
    siris.tools.get("brain_learn")._client = siris.second_brain
    asking.ask_today(siris, DAY)
    return siris, _cards(siris, asking.QUESTION)[0], model


@pytest.mark.parametrize("said", ["yes", "Yep, that's right", "still the same"])
def test_yes_leaves_the_note_alone(client: TestClient, said: str) -> None:
    siris, card, model = _stale_card()
    assert _say(siris, said, {"id": card["id"]}, f"stale-{said}").response == "Good, I'll leave it as it is."
    assert siris.second_brain.kept == [("Vehicles", CAR["detail"])] and siris.second_brain.learned == [] and model.calls == []
    assert _cards(siris, asking.QUESTION) == []


def test_the_new_figure_goes_on_the_note(client: TestClient) -> None:
    siris, card, _ = _stale_card()
    _say(siris, "201,000 now", {"id": card["id"]}, "stale-new")
    saved = siris.second_brain.learned[0]
    assert saved["title"] == "Vehicles" and saved["content"].endswith("Brad said: 201,000 now") and siris.second_brain.kept == []


def _told(*lines: str) -> list[dict[str, Any]]:
    return [{"role": "user", "content": x} for x in lines]


def test_what_he_said_about_someone_is_offered_once_and_added_as_said() -> None:
    siris = _asker()
    brain = siris.second_brain = Knowing()
    chat = _told("What's Ryan's birthday?", "My brother works as a builder over in Nelson.")
    assert people_notes.offer(siris, chat, set()) == "Ryan Mairs"
    card = _cards(siris, people_notes.SOURCE)[0]
    assert card["title"] == "Add this to Ryan Mairs's note?" and "works as a builder" in card["body"]
    act(siris, card["id"], "add")
    assert brain.learned[0]["title"] == "Ryan Mairs"
    assert brain.learned[0]["content"] == "Brad said: “My brother works as a builder over in Nelson.”"
    assert people_notes.offer(siris, chat, set()) is None                       # not twice
    assert people_notes.offer(siris, _told("Ryan has two kids named Ella and Finn."), {"Ryan Mairs"}) is None   # filed already


@pytest.mark.parametrize("said", [
    "Is Ryan coming over for dinner?", "I'm calling Ryan about the fence", "Ryan is coming around for dinner tonight", "Ryan rang.",
    "Will the heater turn itself off at ten", "Will went and sorted out all of the plants", "Dom started a new job at the hospital",
    "Remind me to buy Ryan a present for Christmas", "Ryan and Will Hall both went to school in Nelson"])
def test_passing_things_questions_and_others_are_not_offered(said: str) -> None:
    brain = Knowing()
    assert people_notes.said_about(_told(said), brain.little, [n["title"] for n in brain.list_notes()]) == []


def test_a_quiet_chat_offers_what_the_model_left() -> None:
    siris = _asker(auto_memory_extraction_enabled=True, llm_provider="ollama")
    siris.second_brain = Knowing()
    siris.llm = FakeLLM(json.dumps({"facts": [], "preferences": [], "lessons": []}))
    siris.state.delete(from_chat.DONE_KEY)
    siris.conversation.add_message("people-offer-1", role="user", content="Ryan bought a house in Richmond with my help")
    asyncio.run(from_chat.learn(siris, "people-offer-1", automatic=True))
    assert len(_cards(siris, people_notes.SOURCE)) == 1


class Looking:
    def brief(self, topic: str) -> dict:
        if topic == "Zanzibar":
            raise SecondBrainError("Nothing in the notes on 'Zanzibar'")
        return {"title": "Melrose East Pump Station", "as_of": "2026-12-18", "markdown": "# Melrose", "tasks": ["x"] * 50}

    def past(self, title: str, on: str, to: str = "") -> dict:
        return {"title": title, "on": on, "to": to or "now", "text": "v1.2", "added": [], "removed": []}


def test_the_tools_say_what_was_found_or_why_not() -> None:
    assert BrainBriefTool(Looking()).run(topic="Melrose East") == {"title": "Melrose East Pump Station", "as_of": "2026-12-18", "markdown": "# Melrose"}
    assert "Zanzibar" in BrainBriefTool(Looking()).run(topic="Zanzibar")["error"]
    assert BrainPastTool(Looking()).run(title="GVW Dashboard", on="2026-10-31")["text"] == "v1.2"


def test_the_year_is_reviewed_once_in_early_january_and_never_lists_tasks() -> None:
    siris = _asker()
    brain = siris.second_brain = FakeBrain()
    brain.year = lambda y: {"year": y, "markdown": "## Decided\n- **2026-10-24** Stop impulse buying PC games."}
    siris.llm = FakeLLM("You decided to stop impulse buying games, and it has mostly held.")
    assert asyncio.run(jobs.year_review(siris, date(2027, 1, 2))) == {"written": "2026 in review"}
    item = brain.learned[-1]
    assert item["folder"] == "03-Resources/Year Reviews" and item["tags"] == ["year-review"]
    assert item["content"].startswith("You decided") and "## Decided" in item["content"]
    assert "No tasks" in jobs.YEAR_PROMPT and "2026 in review" in siris._notify_client.sent[0][1]
    brain.year = lambda y: {"markdown": ""}
    brain.notes.clear()
    assert "skipped" in asyncio.run(jobs.year_review(siris, date(2027, 1, 3)))


def test_the_year_review_runs_from_the_second_of_january_only(monkeypatch: pytest.MonkeyPatch) -> None:
    siris = _asker(brain_dream_hour_local=None, brain_upkeep_hour_local=None, brain_question_hour_local=None, brain_debrief_hour_local=None)
    siris.second_brain = FakeBrain()
    ran = []

    async def review(siris: Any, day: date) -> dict:
        ran.append(day.isoformat())
        return {}

    async def nothing(*a: Any) -> dict:
        return {}

    monkeypatch.setattr(jobs, "year_review", review)
    monkeypatch.setattr(jobs, "monthly_review", nothing)
    for when in (datetime(2027, 1, 1, 10, tzinfo=UTC), datetime(2027, 1, 2, 10, tzinfo=UTC), datetime(2027, 1, 20, 10, tzinfo=UTC),
                 datetime(2027, 2, 2, 10, tzinfo=UTC)):
        asyncio.run(jobs.run_due(siris, when))
    assert ran == ["2027-01-02"]


def test_a_failed_backup_test_is_said(tmp_path: Any) -> None:
    siris = _asker()
    siris.second_brain = FakeBrain()
    siris.second_brain.path, siris.second_brain.git_sync = tmp_path, False
    now = datetime(2027, 3, 1, tzinfo=UTC)
    beats = tmp_path / ".siris-heartbeats.json"
    beats.write_text(json.dumps({"backup-test": {"last_ok": "2027-02-10T00:00:00+00:00"}}))
    assert "backup-test" not in watch.problems(siris, now)
    beats.write_text(json.dumps({"backup-test": {"last_ok": "2027-01-01T00:00:00+00:00", "error": "3 notes don't open"}}))
    assert "3 notes don't open" in watch.problems(siris, now)["backup-test"]
