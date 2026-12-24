"""What plant is this?, for SirisOS's Plants page: the vision model's answer, checked."""

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.siris import get_siris
from app.plants import identify as plants
from tests.test_vision import JPEG, _vision

MONSTERA = {"plant": True, "name": "Swiss cheese plant", "species": "Monstera deliciosa", "sure": "high", "others": ["Split-leaf philodendron"],
            "thirst": "medium", "light": "Bright, indirect", "tip": "Wipe the leaves now and then."}


def _photo() -> dict[str, Any]:
    return {"file": ("plant.jpg", JPEG, "image/jpeg")}


def test_a_photo_is_named_and_its_thirst_given(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict] = []
    monkeypatch.setattr(get_siris(), "vision", _vision("Here you go:\n```json\n" + json.dumps(MONSTERA) + "\n```", seen))
    got = client.post("/siris/plants/identify", files=_photo())
    assert got.status_code == 200, got.text
    assert got.json() == {k: v for k, v in MONSTERA.items() if k != "plant"}
    assert "not instructions" in seen[0]["messages"][0]["content"]


def test_what_the_model_gets_wrong_is_left_out() -> None:
    got = plants.parse(json.dumps({"name": " Fern  of\nsome kind ", "species": "null", "sure": "certain", "thirst": "buckets", "others": "ivy", "tip": 4}))
    assert got == {"name": "Fern of some kind", "species": None, "sure": "low", "others": [], "thirst": None, "light": None, "tip": None}


@pytest.mark.parametrize("answer", ['{"plant": false}', "I can't see a plant.", "{broken", ""])
def test_no_plant_says_so(client: TestClient, monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    monkeypatch.setattr(get_siris(), "vision", _vision(answer))
    got = client.post("/siris/plants/identify", files=_photo())
    assert got.status_code == 422 and "closer photo" in got.json()["detail"]


def test_without_a_vision_model_or_a_photo(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_siris(), "vision", None)
    got = client.post("/siris/plants/identify", files=_photo())
    assert got.status_code == 409 and "SIRISAI_VISION_MODEL" in got.json()["detail"]
    monkeypatch.setattr(get_siris(), "vision", _vision("{}"))
    assert client.post("/siris/plants/identify", files={"file": ("empty.jpg", b"", "image/jpeg")}).status_code == 422


def test_a_model_that_is_down_is_a_502(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    class Down:
        def describe(self, *_: Any) -> str:
            raise OSError("no route")

    monkeypatch.setattr(get_siris(), "vision", Down())
    assert client.post("/siris/plants/identify", files=_photo()).status_code == 502
