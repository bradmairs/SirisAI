"""4.68: one question a day, the review built from the notes, apps' release logs, and which note answers a question."""
import asyncio
from datetime import date
from typing import Any

import pytest

from app.context import engine as ctx
from app.learning.thumbs import FEEDBACK_KEY
from app.second_brain import asking, jobs, week_note
from app.second_brain.client import SecondBrainError
from tests.test_second_brain_jobs import DAY, FakeBrain, FakeLLM, FakeNotify, _at, _siris

pytestmark = pytest.mark.usefixtures("client")  # creates the shared test database's tables

GAPS = [{"title": "Health", "kind": "fill_in", "detail": "Tell me which GP you go to.", "worth": 5},
        {"title": "shot.png", "kind": "missing_attachment", "detail": "in X", "worth": 4},
        {"title": "Lease", "kind": "confirm", "detail": "Renews in November (to confirm).", "worth": 3},
        {"title": "SirisOS", "kind": "fill_in", "detail": "the port", "worth": 0}]


def _asker(**settings: Any) -> Any:
    siris = _siris(**settings)
    for key in (asking.OPEN_KEY, asking.NEVER_KEY, asking.LOOKED_KEY, jobs.UNKNOWN_KEY, FEEDBACK_KEY):
        siris.state.set(key, None)
    for item in siris.attention.list():
        siris.attention.close(item["id"], "done")
    siris._notify_client = FakeNotify()
    return siris


def _cards(siris: Any, source: str) -> list[dict]:
    return [i for i in siris.attention.list() if i["source"] == source]


def test_one_question_a_day_the_best_first_and_none_twice_in_four_weeks() -> None:
    siris = _asker()
    siris.second_brain = FakeBrain(gaps=GAPS)
    assert asking.ask_today(siris, DAY) == {"asked": "Health"}
    assert siris._notify_client.sent[0][1].startswith("Health: Tell me which GP you go to.")
    assert asking.ask_today(siris, date(2026, 10, 7)) == {"asked": "Lease"}
    assert [c["title"] for c in _cards(siris, asking.QUESTION)] == ["Is this right? Renews in November (to confirm)."]
    assert asking.ask_today(siris, date(2026, 10, 8)) == {"asked": None}   # not the photo, nor the app
    assert _cards(siris, asking.QUESTION) == []
    assert asking.ask_today(siris, date(2026, 11, 3)) == {"asked": "Health"}


def test_no_question_on_days_with_their_own_or_when_turned_off() -> None:
    siris = _asker()
    siris.second_brain = FakeBrain(gaps=GAPS)
    assert "debrief" in asking.ask_today(siris, date(2026, 10, 9))["skipped"]
    assert "weekly" in asking.ask_today(siris, date(2026, 10, 11))["skipped"]
    off = _asker(brain_gap_questions=0)
    off.second_brain = siris.second_brain
    assert asking.ask_today(off, DAY) == {"skipped": "turned off"}
    assert siris._notify_client.sent == off._notify_client.sent == []


def test_it_runs_at_its_hour() -> None:
    siris = _asker(brain_dream_hour_local=None, brain_upkeep_hour_local=None)
    siris.second_brain = FakeBrain(gaps=GAPS)
    assert asyncio.run(jobs.run_due(siris, _at(18))) == {}
    assert asyncio.run(jobs.run_due(siris, _at(19))) == {"question": {"asked": "Health"}}
    assert asyncio.run(jobs.run_due(siris, _at(20))) == {}


def test_what_siris_had_no_answer_to_is_asked_before_any_gap() -> None:
    siris = _asker()
    siris.second_brain = FakeBrain(gaps=GAPS)
    siris.state.set(jobs.UNKNOWN_KEY, [{"date": "2026-10-03", "question": "what car does Dom drive?"},
                                       {"date": "2026-10-04", "question": "when did we move in?"}])
    assert asking.ask_today(siris, DAY) == {"asked": "what car does Dom drive?"}
    assert 'you asked "what car does Dom drive?" and Siris had nothing on it' in siris._notify_client.sent[0][1]
    assert [u["question"] for u in siris.state.get(jobs.UNKNOWN_KEY)] == ["when did we move in?"]


def test_dont_ask_again_is_kept() -> None:
    siris = _asker()
    siris.second_brain = FakeBrain(gaps=GAPS[:1])
    asking.ask_today(siris, DAY)
    from app.hub.attention import act

    act(siris, _cards(siris, asking.QUESTION)[0]["id"], "never")
    assert asking.open_question(siris, DAY) is None
    assert asking.ask_today(siris, date(2026, 12, 1)) == {"asked": None}


def test_the_chat_knows_what_was_asked_until_tomorrow(monkeypatch: pytest.MonkeyPatch) -> None:
    siris = _asker()
    siris.state.set(asking.OPEN_KEY, {"date": DAY.isoformat(), "question": "Which GP do you go to?"})
    monkeypatch.setattr("app.core.clock.now_local", lambda tz: _at(12).astimezone(jobs.clock.get_zone(tz)))
    assert "Which GP do you go to?" in ctx.ContextEngine().build(siris, "Dr Lee at Peck Street")
    assert "Which GP do you go to?" not in ctx.ContextEngine().build(siris, "what's the time?")
    assert asking.open_question(siris, date(2026, 10, 7)) and not asking.open_question(siris, date(2026, 10, 8))


def _down(request: str, tools: list[str], at: str = "2026-10-05T01:00:00+00:00") -> dict:
    return {"at": at, "request": request, "reply": "?", "tools": tools}


def test_a_wrong_answer_from_the_notes_asks_which_note_has_it() -> None:
    siris = _asker()
    brain = siris.second_brain = FakeBrain()
    brain.search_results = [{"title": "UniFi Network"}, {"title": "WireGuard"}, {"title": "Old", "path": "04-Archive/Old.md"}]
    taught: list[tuple[str, str]] = []
    brain.question_learned = lambda q, n: taught.append((q, n)) or {"note": n}  # type: ignore[attr-defined]
    siris.state.set(FEEDBACK_KEY, [
        _down("how do I connect to my network remotely?", ["brain_search"]),
        _down("turn off the lounge lamp", ["home_assistant_call_service"]),
        _down("what's the weather in Shepparton?", []),
        _down("how much did my power cost last month?", ["energy_summary"], "2026-10-06T01:00:00+00:00")])
    assert asyncio.run(asking.ask_which_note(siris)) == {"raised": ["how do I connect to my network remotely?"]}
    card = _cards(siris, asking.WHICH_NOTE)[0]
    assert [a["label"] for a in card["actions"]] == ["UniFi Network", "WireGuard", "None of these"]
    from app.hub.attention import act

    act(siris, card["id"], "note1")
    assert taught == [("how do I connect to my network remotely?", "WireGuard")]
    assert asyncio.run(asking.ask_which_note(siris)) == {"raised": []}


def test_none_of_these_becomes_a_question_for_brad() -> None:
    siris = _asker()
    asking._none(siris, {}, {"question": "what size are my tyres?"}, "app")
    assert [u["question"] for u in siris.state.get(jobs.UNKNOWN_KEY)] == ["what size are my tyres?"]


WEEK = {"projects": {"Melrose East": [{"note": "Pipe Materials", "date": "2026-10-05", "text": "Use DN300 gate valves."},
                                      {"note": "Melrose East", "date": "2026-10-06", "text": "Survey is booked."}]},
        "work": [{"note": "Permits", "date": "2026-10-02", "text": "Check the zone."}, {"note": "Permits", "date": "2026-10-05", "text": "Then lodge."}],
        "life": [{"note": "Dom Mairs", "date": "2026-10-04", "text": "Likes carrot cake."}],
        "home_lab": [{"note": "Cron Jobs", "date": "2026-10-04", "text": "Moved."}],
        "apps": {"SirisOS": {"updates": 18, "versions": ["12.1.0", "12.2.0"]}, "Setstra": {"updates": 1, "versions": []}},
        "decisions": [{"date": "2026-10-04", "text": "Ductile iron for the rising main."}]}


def test_the_review_says_what_changed_in_the_notes_own_words() -> None:
    text = week_note.compose(WEEK, ["Cobram", "Melrose East"], ["Book the Subaru in"], [], ["- Overdue"], {"Sleep": ["- 7 h"], "Servers": ["- x"]})
    assert "**[[Melrose East]]**\n- Survey is booked.\n- Use DN300 gate valves. ([[Pipe Materials]])" in text
    assert "Nothing written down for [[Cobram]]." in text
    assert "- [[Permits]]: Then lodge. (and 1 more update)" in text
    assert "19 updates: SirisOS (18, now 12.2.0), Setstra (1).\nAlso: [[Cron Jobs]]." in text
    heads = [line[3:] for line in text.splitlines() if line.startswith("## ")]
    assert heads == ["GVW projects", "Decided", "Done", "Learned at work", "Life", "Sleep", "Still open", "Apps and home lab"]
    assert week_note.compose({}, [], [], [], []) == "A quiet week: nothing written down."


def test_the_weekly_review_job() -> None:
    siris = _siris()
    brain = siris.second_brain = FakeBrain({"Lessons Learned": "- order the survey earlier ([[Melrose East]], 2026-10-02)\n- old ([[X]], 2026-09-01)\n"})
    brain.week = lambda days=7: WEEK  # type: ignore[attr-defined]
    brain.activity_entries = [{"date": "2026-10-05", "line": "✅ Done in [[Car Servicing]]: Book the Subaru in"},
                              {"date": "2026-09-20", "line": "✅ Done in [[Old]]: last month"}]
    brain.open_tasks = [{"task": "Renew rego", "note": "Car Servicing", "due": "2026-10-15"},
                        {"task": "Send report", "note": "Planning", "due": "2026-10-01"}, {"task": "Later", "note": "X", "due": "2026-12-01"}]
    siris.llm = FakeLLM("You mostly worked on Melrose East, and the planning report is overdue.")
    assert asyncio.run(jobs.weekly_review(siris, DAY)) == {"written": "2026-W41-review"}
    text = brain.learned[0]["content"]
    assert text.startswith("You mostly worked on Melrose East, and the planning report is overdue.\n\n## GVW projects")
    assert "- [[Car Servicing]]: Book the Subaru in" in text and "last month" not in text
    assert "- order the survey earlier ([[Melrose East]])" in text and "- old" not in text
    assert "- Overdue since 1 Oct: Send report ([[Planning]])\n- Due 15 Oct: Renew rego ([[Car Servicing]])" in text and "Later" not in text


def test_the_review_is_still_written_when_parts_are_missing() -> None:
    siris = _siris()
    brain = siris.second_brain = FakeBrain()   # an engine with no `week`
    siris.llm = FakeLLM("## Heading\n- the model ignored the instructions")
    assert asyncio.run(jobs.weekly_review(siris, DAY)) == {"written": "2026-W41-review"}
    assert "ignored the instructions" not in brain.learned[0]["content"]


def test_an_apps_older_updates_go_to_its_release_log_once_its_state_is_written() -> None:
    siris = _siris()
    brain = siris.second_brain = FakeBrain({"SirisOS": "<!-- siris:current-state -->\nPort 8800.\n<!-- /siris:current-state -->\n" + "x" * 90000,
                                            "Setstra": "An app."})
    brain.app_updates = lambda keep: [{"title": "Setstra", "moved": 2}, {"title": "SirisOS", "moved": 16}]  # type: ignore[attr-defined]
    calls: list = []
    brain.compact = lambda *a: calls.append(a)  # type: ignore[attr-defined]
    brain.set_block = lambda *a: calls.append(a[:2])  # type: ignore[attr-defined]
    siris.llm = FakeLLM("- Runs on port 8800.")
    assert asyncio.run(jobs.tidy_apps(siris)) == {"moved": ["SirisOS"]}
    assert calls == [("SirisOS", "current-state"), ("SirisOS", 2, True)]
    assert "Port 8800." in siris.llm.messages[1]["content"]
    siris.llm = FakeLLM("  ")
    assert asyncio.run(jobs.tidy_apps(siris)) == {"moved": []}

    def old(keep: int) -> list:
        raise SecondBrainError("unrecognized arguments: --apps")

    brain.app_updates = old  # type: ignore[attr-defined]
    assert "skipped" in asyncio.run(jobs.tidy_apps(siris))
