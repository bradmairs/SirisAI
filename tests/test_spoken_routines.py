"""4.88.0: "good night", "I'm heading out", "anything I need to know?", and what's said without the model."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.cortex import instant, offer, quick, without_model
from app.cortex.orchestrator import Cortex
from tests.test_six_467 import _Fixed, _say
from tests.test_spoken import _home, _House

NIGHT = {"checked": True, "lights_on": ["Lounge Lamp", "Lounge Strip", "Kitchen Light"], "media_playing": ["Lounge TV"], "unlocked": ["Back Door"], "covers_open": [],
         "house_warnings": ["Open: Laundry Window, Side Gate", "Unlocked: Back Door"], "all_clear": False,
         "tomorrow": {"first_event": "Dentist (09:00)", "weather": "sunny, 12-24°C, 10% chance of rain", "reminders": ["Bins out"]}}


class _Down:
    """A model that isn't answering."""

    asked = 0

    async def generate(self, messages, **kwargs):  # noqa: ANN001, ANN003, ANN201
        raise RuntimeError("connection refused")


def _with(night: Any = NIGHT, summary: str = "Before you go: 3 lights on. Coming up: 'Dentist' at 09:00 starts in 40 min.") -> tuple[Any, _House]:
    siris, ha = _home()
    for name, result in (("bedtime_check", night), ("departure_check", {"summary": summary})):
        siris.tools._tools.pop(name, None)  # noqa: SLF001
        siris.tools.register(_Fixed(name, result))
    siris.state.set(offer.KEY, {})
    return siris, ha


def test_good_night_and_yes(client: TestClient) -> None:
    siris, ha = _with()
    said = _say(siris, "night-1", "Good night, Siris", "yes please")
    assert said[0] == ("Good night. Still on: Lounge Lamp, Lounge Strip, Kitchen Light and Lounge TV. Unlocked: Back Door. Open: Laundry Window and Side Gate. "
                       "Tomorrow: Dentist (09:00); sunny, 12-24°C, 10% chance of rain. Reminder: Bins out. Shall I turn them off?")
    assert said[1] == "Done, 3 lights are off and the Lounge TV is off." and siris.llm.asked == 0
    assert [(d, s) for d, s, _, _ in ha.sent] == [("light", "turn_off"), ("media_player", "turn_off")]
    assert ha.sent[0][2] == ["light.lounge_lamp", "light.lounge_strip", "light.kitchen"]   # not the heater: it's night


@pytest.mark.parametrize(("answer", "expect"), [("no thanks", "Okay, I'll leave them."), ("leave them on", "Okay, I'll leave them."), ("yes but leave the kitchen on", "Fine."),
                                                ("thanks", "You're welcome."), ("what's 2 plus 2", "2 plus 2 is 4.")])
def test_only_a_plain_yes_is_a_yes(client: TestClient, answer: str, expect: str) -> None:
    siris, ha = _with()
    assert _say(siris, f"night-{answer}", "good night", answer)[1] == expect and ha.sent == []
    assert _say(siris, f"night-{answer}", "yes")[0] == "Fine." and ha.sent == []   # the offer is over


def test_an_old_offer_is_over(client: TestClient) -> None:
    siris, _ = _with()
    offer.make(siris, "night-old", [quick.QuickPlan("home_assistant_call_service", {}, "Done.")])
    assert offer.answered(siris, "night-old", "yes", datetime.now(UTC) + timedelta(minutes=6)) is None


def test_nothing_on_nothing_offered(client: TestClient) -> None:
    siris, ha = _with({"checked": True, "all_clear": True, "tomorrow": {}})
    for r in ha.rows:
        if r["entity_id"].startswith(("light.", "media_player.")):
            r["state"] = "off"
    assert _say(siris, "night-clear", "I'm going to bed") == ["Good night. Everything's off and locked up."]


def test_what_needs_an_ok_isnt_offered(client: TestClient) -> None:
    from app.plugins.builtin.home_assistant import HomeAssistantCallServiceTool

    siris, ha = _with()
    siris.tools._tools.pop("home_assistant_call_service")  # noqa: SLF001
    siris.tools.register(HomeAssistantCallServiceTool(ha, siris.events, ["switch"]))
    steps, names = offer.turn_off(siris, heaters=True)
    assert names == ["Lounge TV"] and len(steps) == 1


def test_heading_out(client: TestClient) -> None:
    siris, ha = _with()
    said = _say(siris, "out-1", "I'm heading out", "go ahead")
    assert said[0].endswith("starts in 40 min. Shall I turn them off?") and "the Hallway Heater is off" in said[1]
    ha.rows += [{"entity_id": f"person.{n}", "state": "home", "attributes": {"friendly_name": n}} for n in ("alex", "jo")]
    ha.sent.clear()
    said = _say(siris, "out-2", "I'm off to work")
    assert said[0].endswith("starts in 40 min.")   # someone's still home


def test_your_own_good_night_comes_first(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    siris, _ = _with()
    if siris.tools.get("run_protocol") is None:
        siris.tools.register(_Fixed("run_protocol", {}))
    monkeypatch.setattr(siris.protocols, "list", lambda: [{"name": "goodnight"}])
    assert instant.match(siris, "good night") is None and instant.match(siris, "I'm heading out") is not None


@pytest.mark.parametrize("said", ["good night's sleep tips", "I'm out of milk", "I'm off sick", "is everything ok with the car", "what's going on with the server", "any problems with my plan", "going out for dinner on Friday"])
def test_not_those(client: TestClient, said: str) -> None:
    siris, _ = _with()
    assert instant.match(siris, said) is None


def test_anything_i_need_to_know(client: TestClient) -> None:
    siris, _ = _with()
    for i in siris.attention.list("open"):
        siris.attention.close(i["id"], "dismissed")
    assert _say(siris, "any-0", "what needs my attention?") == ["Nothing needs you right now."]
    siris.attention.raise_item("t:1", "alert", "The disk is nearly full", source="test", severity="urgent")
    siris.attention.raise_item("t:2", "alert", "The car needs a service", source="test")
    assert quick.plan(siris, "dismiss the second one", "any-1") is None   # nothing was read out yet
    said = _say(siris, "any-1", "anything I need to know?", "dismiss the second one")
    assert said[0].startswith("2 things need you, 1 urgent. First, urgent: The disk is nearly full.") and said[1] == "Okay, that's gone." and siris.llm.asked == 0
    assert [i["title"] for i in siris.attention.list("open") if i["source"] == "test"] == ["The disk is nearly full"]
    assert quick.plan(siris, "dismiss the seventh one", "any-1") is None


def test_the_model_being_down_is_said_plainly(client: TestClient) -> None:
    siris, _ = _with()
    siris.llm = _Down()
    result = asyncio.run(Cortex().process(siris, "down-1", "write a letter to my landlord", use_planner=False))
    assert result.model_down and result.error.startswith(without_model.SAYS) and "timers and reminders" in result.error and "LLM" not in result.error
    assert asyncio.run(Cortex().process(siris, "down-1", "turn off the kitchen light")).response == "Done, the Kitchen Light is off."


def test_the_closest_note_is_quoted_not_reworded(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.second_brain import lookup

    siris, _ = _with()
    monkeypatch.setattr(siris, "second_brain", object(), raising=False)
    monkeypatch.setattr(lookup, "from_notes", lambda brain, q, n: [{"title": "Hot Water", "excerpts": ["The valve is **behind** the [[Laundry|laundry]] door."]}])
    said = without_model.say(siris, "where's the hot water valve?")
    assert 'The closest of your notes is "Hot Water": The valve is behind the laundry door.' in said or "behind the Laundry door" in said
    assert "Hot Water" not in without_model.say(siris, "write a poem")
    from app.core import guest

    monkeypatch.setattr(guest, "is_on", lambda s: True)
    assert "Hot Water" not in without_model.say(siris, "where's the hot water valve?")
