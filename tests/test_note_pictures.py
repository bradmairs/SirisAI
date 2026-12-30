"""The pictures a Siris note embeds, for SirisOS to show in the note."""

import os

import pytest

from app.second_brain.client import SecondBrainClient


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    for rel, data in {"03-Resources/Attachments/SirisOS History/1.0.0 Home.jpg": b"home", "Attachments/plan.PNG": b"plan",
                      "Work/old/deep/plan.png": b"deeper", "Notes/Home.md": b"# Home", "Attachments/logo.svg": b"<svg/>",
                      ".deleted/2026-11-07/secret.jpg": b"gone", ".git/x.jpg": b"git"}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    (tmp_path / "outside.jpg").write_bytes(b"outside")
    os.symlink(tmp_path / "outside.jpg", root / "Attachments" / "link.jpg")
    return SecondBrainClient(path=str(root))


def read(vault, target):
    found = vault.picture(target)
    return found.read_bytes() if found else None


def test_its_found_by_name_or_path_as_obsidian_does(vault):
    assert read(vault, "1.0.0 Home.jpg|260") == b"home"
    assert read(vault, "Attachments/plan.png") == b"plan"
    assert read(vault, "Work/old/deep/plan.png") == b"deeper"
    assert read(vault, "plan.png") == b"plan"  # the shortest path wins
    assert read(vault, "Moved/1.0.0 Home.jpg") == b"home"  # the folder it was in has changed


@pytest.mark.parametrize("target", ["../outside.jpg", "/etc/passwd", "Home.md", "logo.svg", "secret.jpg", ".deleted/2026-11-07/secret.jpg",
                                    ".git/x.jpg", "x.jpg", "link.jpg", "", "|260", "missing.jpg"])
def test_only_pictures_in_the_vault(vault, target):
    assert vault.picture(target) is None


def test_one_added_later_is_found(vault, monkeypatch):
    assert vault.picture("new.jpg") is None
    (vault.path / "Attachments" / "new.jpg").write_bytes(b"new")
    at, found = vault._picture_index
    vault._picture_index = (at - 6, found)
    assert read(vault, "new.jpg") == b"new"


def test_the_route_sends_it(client, vault, monkeypatch):
    from app.core.siris import get_siris

    siris = client.app.dependency_overrides.get(get_siris, get_siris)()
    monkeypatch.setattr(siris, "second_brain", vault)
    got = client.get("/siris/brain/picture", params={"name": "1.0.0 Home.jpg"})
    assert (got.status_code, got.content, got.headers["content-type"]) == (200, b"home", "image/jpeg")
    assert got.headers["x-content-type-options"] == "nosniff"
    assert client.get("/siris/brain/picture", params={"name": "../outside.jpg"}).status_code == 404
