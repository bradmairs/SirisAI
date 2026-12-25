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


POORLY = {"plant": True, "looks": "unwell", "seen": "Lower leaves are yellow and the soil looks wet.", "water": "less", "look_again_days": 10,
          "problems": [{"what": "Too much water", "why": "Yellow leaves on wet soil.", "do": "Let it dry out.", "sure": "medium"}]}


def test_a_check_up_says_whats_wrong_knowing_the_plant(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict] = []
    monkeypatch.setattr(get_siris(), "vision", _vision(json.dumps(POORLY), seen))
    about = {"name": "Monty", "species": "Monstera deliciosa", "place": "inside", "every": 7, "watered_days_ago": 1, "season": "summer"}
    got = client.post("/siris/plants/check-up", files=_photo(), data={"about": json.dumps(about)})
    assert got.status_code == 200, got.text
    assert got.json() == {k: v for k, v in POORLY.items() if k != "plant"}
    asked = seen[0]["messages"][0]["content"]
    assert "Monstera deliciosa" in asked and "every 7 days" in asked and "watered 1 days ago" in asked and "summer" in asked
    assert client.post("/siris/plants/check-up", files=_photo(), data={"about": "[1]"}).status_code == 422


def test_a_check_ups_odd_answers_are_put_right() -> None:
    got = plants.parse_check('{"looks": "Healthy", "problems": [{"what": "x"}], "water": "lots", "look_again_days": 900}')
    assert got == {"looks": "healthy", "seen": None, "problems": [], "water": "same", "look_again_days": 60}
    got = plants.parse_check('{"looks": "watch", "problems": ["dry", {"what": "Dry tips", "sure": "yes"}], "look_again_days": true}')
    assert got["problems"] == [{"what": "Dry tips", "why": None, "do": None, "sure": "low"}] and got["look_again_days"] == 14
    with pytest.raises(plants.NotAPlant):
        plants.parse_check('{"plant": false, "looks": "healthy"}')
    with pytest.raises(plants.NotAPlant):
        plants.parse_check("no idea")
    assert plants.about({"name": "{x}", "every": "7"}) == "It is recorded as: {x}."
