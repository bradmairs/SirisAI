"""4.36: a note's history from Siris' git history, and putting a version back (SirisOS's What changed?)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.second_brain.client import SecondBrainClient as SecondBrain, SecondBrainError


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True)


@pytest.fixture
def brain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[SecondBrain, list[tuple[str, str]]]:
    _git(tmp_path, "init", "-q")
    note = tmp_path / "Notes" / "Plex.md"
    note.parent.mkdir()
    note.write_text("---\ntype: note\n---\n# Plex\n\nMedia server on the NAS.\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "siris: learned Plex")
    note.write_text("---\ntype: note\n---\n# Plex\n\nMedia server on the home server, port 32400.\n")
    _git(tmp_path, "commit", "-q", "-am", "siris: Brad edited Plex")
    b = SecondBrain(str(tmp_path))
    edits: list[tuple[str, str]] = []
    monkeypatch.setattr(b, "get_note", lambda title: {"title": "Plex", "path": "Notes/Plex.md"} if title.lower() == "plex" else None)
    monkeypatch.setattr(b, "edit_note", lambda title, body, expect=None: edits.append((title, body)) or {"title": title, "action": "edited"})
    return b, edits


def test_history_shows_each_change_newest_first(brain) -> None:
    b, _ = brain
    h = b.note_history("plex")
    assert h["title"] == "Plex" and [c["message"] for c in h["changes"]] == ["siris: Brad edited Plex", "siris: learned Plex"]
    newest = h["changes"][0]
    assert newest["added"] == ["Media server on the home server, port 32400."] and newest["removed"] == ["Media server on the NAS."]
    with pytest.raises(SecondBrainError):
        b.note_history("nope")


def test_a_version_goes_back_as_an_edit_with_the_frontmatter_kept(brain) -> None:
    b, edits = brain
    first = b.note_history("Plex")["changes"][-1]["commit"]
    b.restore_version("Plex", first)
    assert edits == [("Plex", "# Plex\n\nMedia server on the NAS.\n")]
    with pytest.raises(SecondBrainError):
        b.restore_version("Plex", "not-a-commit")
    with pytest.raises(SecondBrainError):
        b.restore_version("Plex", "0" * 40)
