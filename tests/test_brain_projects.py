"""One question about a project at a time (4.74), and undoing a change to the notes."""
import json
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

from app.hub.attention import act
from app.plugins.builtin.second_brain import BrainUndoTool
from app.second_brain import projects, warm_engine
from app.second_brain.client import SecondBrainClient
from tests.test_brain_asking import _asker

DAY = date(2026, 12, 23)


class Brain:
    def __init__(self) -> None:
        self.found = {"all_ticked": [{"title": "Deck", "tasks": 5}],
                      "stale_projects": [{"title": "SirisDrone", "days_idle": 60}, {"title": "SirisLearn", "days_idle": 40}]}
        self.set: list[tuple[str, str]] = []

    def insights(self, days: int = 30) -> dict:
        return self.found

    def project_status(self, title: str, status: str) -> dict:
        self.set.append((title, status))
        return {"title": title, "status": status}


def _fresh():
    siris = _asker()
    siris.state.set(projects.ASKED_KEY, {})
    siris.state.set(projects.OPEN_KEY, {})
    return siris


def _card(siris) -> dict:
    cards = [i for i in siris.attention.list("open") if i["source"] == projects.SOURCE]
    assert len(cards) == 1
    return cards[0]


def test_finished_first_then_the_idle_ones_one_at_a_time() -> None:
    siris = _fresh()
    brain = siris.second_brain = Brain()
    assert projects.ask_today(siris, DAY) == {"asked": "Deck"}
    card = _card(siris)
    assert card["title"] == "Is Deck finished?" and "All 5 of its tasks are ticked." in card["body"]
    assert [a["label"] for a in card["actions"]] == ["Finished", "Still going"]
    assert projects.ask_today(siris, DAY + timedelta(days=1)) == {"waiting": "Is Deck finished?"}
    act(siris, card["id"], "active")
    assert brain.set == [("Deck", "active")]
    brain.found["all_ticked"] = []   # the engine keeps "still going" in the note
    assert projects.ask_today(siris, DAY + timedelta(days=2)) == {"asked": "SirisDrone"}
    card = _card(siris)
    assert card["title"] == "Is SirisDrone active or on hold?" and [a["label"] for a in card["actions"]] == ["Active", "On hold"]
    act(siris, card["id"], "on_hold")
    assert brain.set[-1] == ("SirisDrone", "on-hold")
    brain.found["stale_projects"].pop(0)
    assert projects.ask_today(siris, DAY + timedelta(days=3)) == {"asked": "SirisLearn"}
    # Not answered in a week: it makes way, and isn't asked again for four weeks.
    assert projects.ask_today(siris, DAY + timedelta(days=10)) == {"asked": None}
    assert not [i for i in siris.attention.list("open") if i["source"] == projects.SOURCE]
    assert projects.ask_today(siris, DAY + timedelta(days=31)) == {"asked": "SirisLearn"}


def test_an_older_engine_only_has_idle_projects() -> None:
    siris = _fresh()
    siris.second_brain = Brain()
    del siris.second_brain.found["all_ticked"]
    assert projects.ask_today(siris, DAY) == {"asked": "SirisDrone"}


def test_undo_runs_the_engines(tmp_path: Path) -> None:
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "brain.py").write_text("")
    calls: list[list[str]] = []

    def run(args, **kwargs):
        calls.append(args[2:])
        if "Nothing" in args:
            return SimpleNamespace(returncode=1, stdout="", stderr="No change to 'Nothing' on this machine that can be undone.")
        return SimpleNamespace(returncode=0, stdout=json.dumps({"action": "undone", "what": "learn", "notes": ["Vehicles"]}), stderr="")

    tool = BrainUndoTool(SecondBrainClient(str(tmp_path), runner=run))
    assert tool.run(title="Vehicles")["notes"] == ["Vehicles"]
    assert tool.run()["action"] == "undone"
    assert calls == [["undo", "--output", "json", "--", "Vehicles"], ["undo", "--output", "json"]]
    assert "can be undone" in tool.run(title="Nothing")["error"]


def test_the_warm_engine_prefers_the_live_note_to_an_archived_copy(tmp_path: Path) -> None:
    for folder in ("Notes", "04-Archive"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "Plex.md").write_text(folder)
    engine = SimpleNamespace(load_vault=None, vault_files=lambda: [tmp_path / "Notes/Plex.md", tmp_path / "04-Archive/Plex.md"],
                             Note=lambda p: SimpleNamespace(title=p.stem, folder=p.parent.name))
    warm_engine.keep_notes(engine)
    assert engine.load_vault()["plex"].folder == "Notes"
