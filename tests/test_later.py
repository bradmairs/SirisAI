"""NEXT_VERSION: several quick commands at once, and things for later."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core import clock
from app.cortex import later, quick
from app.plugins.builtin.home_assistant import HomeAssistantCallServiceTool, HomeAssistantMediaControlTool
from tests.test_six_467 import _Ha, _say, _siris

ZONE = clock.get_zone("Australia/Melbourne")
NOW = datetime(2026, 9, 27, 20, 0, tzinfo=ZONE).astimezone(UTC)   # 8 pm


def _house(domains: tuple[str, ...] = ("light", "switch", "climate", "media_player", "fan")):  # noqa: ANN202
    ha = _Ha({"light.lounge": ("Lounge Lights", "on"), "light.kitchen": ("Kitchen Light", "on"), "media_player.tv": ("Lounge TV", "on"),
              "climate.heater": ("Hallway Heater", "heat"), "fan.bedroom": ("Bedroom Fan", "off"), "switch.pump": ("Salt and Pepper Lamp", "on"),
              "lock.front": ("Front Door", "locked")})
    siris = _siris(ha)
    siris.state.set(later.KEY, [])
    siris.tools._tools.pop("home_assistant_call_service", None)  # noqa: SLF001
    siris.tools.register(HomeAssistantCallServiceTool(ha, siris.events, list(domains)))
    return siris, ha


def _local(plan: quick.QuickPlan) -> str:
    return f"{datetime.fromisoformat(plan.arguments['at']).astimezone(ZONE):%a %H:%M}"


def _plan(siris, text: str, now: datetime = NOW):  # noqa: ANN001, ANN202
    return later.plan(siris, text, lambda t: quick._single(siris, t), now)  # noqa: SLF001


@pytest.mark.parametrize(("said", "expect"), [
    ("turn off the lounge lights and the TV", [("turn_off", "light.lounge"), ("turn_off", "media_player.tv")]),
    ("Turn the kitchen light and the bedroom fan off, please.", [("turn_off", "light.kitchen"), ("turn_off", "fan.bedroom")]),
    ("turn the kitchen light off and turn on the bedroom fan", [("turn_off", "light.kitchen"), ("turn_on", "fan.bedroom")]),
    ("turn off the kitchen light, the lounge lights and the tv", [("turn_off", "light.kitchen"), ("turn_off", "light.lounge"), ("turn_off", "media_player.tv")]),
])
def test_several_at_once_without_the_model(client: TestClient, said: str, expect: list[tuple[str, str]]) -> None:
    siris, ha = _house()
    (answer,) = _say(siris, f"483-{said}", said)
    assert [c[1:] for c in ha.called] == expect and siris.llm.asked == 0
    assert answer.startswith("Done, ") and answer.count("Done") == 1 and " and " in answer


@pytest.mark.parametrize("said", [
    "turn off the kitchen light and the moon", "turn off the kitchen light and unlock the front door", "turn off the kitchen light and tell me a joke",
    "turn off the kitchen light if nobody's home", "turn on the fan and turn off the kitchen light at 11", "turn the kitchen light off every night at 11",
    "remind me to turn off the kitchen light at 11", "turn off everything except the kitchen light and the tv", "unlock the front door in 10 minutes",
])
def test_what_isnt_wholly_understood_goes_to_the_model_untouched(client: TestClient, said: str) -> None:
    siris, ha = _house()
    assert quick.plan(siris, said) is None and ha.called == []


@pytest.mark.parametrize(("said", "when", "service"), [
    ("turn the heater off in 30 minutes", "Sun 20:30", "turn_off"), ("in half an hour turn off the heater", "Sun 20:30", "turn_off"),
    ("turn off the heater in an hour and a half", "Sun 21:30", "turn_off"), ("turn off the heater in two hours", "Sun 22:00", "turn_off"),
    ("lights off at 11", "Sun 23:00", "turn_off"), ("turn off all the lights at 6", "Mon 06:00", "turn_off"),
    ("turn on the kitchen light tomorrow at 7am", "Mon 07:00", "turn_on"), ("tomorrow morning at 7 turn on the kitchen light", "Mon 07:00", "turn_on"),
    ("turn off the heater at 10:30 pm", "Sun 22:30", "turn_off"), ("turn off the heater at midnight", "Mon 00:00", "turn_off"),
    ("turn off the heater tonight at 1", "Mon 01:00", "turn_off"), ("at 21:15 turn the tv off", "Sun 21:15", "turn_off"),
])
def test_the_time_is_understood(client: TestClient, said: str, when: str, service: str) -> None:
    siris, _ = _house()
    plan = _plan(siris, said)
    assert isinstance(plan, quick.QuickPlan) and plan.tool == "do_later" and _local(plan) == when
    assert plan.arguments["arguments"]["service"] == service


@pytest.mark.parametrize("said", ["turn off the heater tomorrow at 7", "turn off the heater at 25", "turn off the heater in 9 days", "turn off the heater in 200 hours",
                                  "turn off the heater at 6pm today"])
def test_a_time_that_could_be_two_or_has_gone_is_left_to_the_model(client: TestClient, said: str) -> None:
    siris, _ = _house()
    assert _plan(siris, said) is None


def test_for_a_while_does_it_now_and_undoes_it_after(client: TestClient) -> None:
    siris, ha = _house()
    (answer,) = _say(siris, "483-for", "turn the bedroom fan on for 20 minutes")
    assert ha.called == [("fan", "turn_on", "fan.bedroom")]
    assert answer.startswith("Done, the Bedroom Fan is on. I'll turn the Bedroom Fan off at ")
    later.run(siris, datetime.now(UTC) + timedelta(minutes=21))
    assert ha.called[-1] == ("fan", "turn_off", "fan.bedroom") and later.waiting(siris) == []


def test_two_for_later_are_said_once_and_both_run_once(client: TestClient) -> None:
    siris, ha = _house()
    (answer,) = _say(siris, "483-two", "turn off the kitchen light and the tv in 10 minutes")
    assert answer.startswith("Okay, I'll turn the Kitchen Light off and turn the Lounge TV off at ") and answer.count(" at ") == 1 and ha.called == []
    assert later.run(siris) == [] and len(later.waiting(siris)) == 2
    soon = datetime.now(UTC) + timedelta(minutes=11)
    assert [r["ok"] for r in later.run(siris, soon)] == [True, True] and later.run(siris, soon) == []
    assert [c[2] for c in ha.called] == ["light.kitchen", "media_player.tv"]


def test_a_name_with_and_in_it_is_one_thing(client: TestClient) -> None:
    siris, ha = _house()
    _say(siris, "483-salt", "turn off the salt and pepper lamp in 5 minutes")
    assert [e["arguments"]["entity_id"] for e in later.waiting(siris)] == ["switch.pump"]


def test_which_one_is_asked_for_later_too(client: TestClient) -> None:
    ha = _Ha()
    siris = _siris(ha)
    siris.state.set(later.KEY, [])
    asked, done = _say(siris, "483-which", "turn off the lounge in 20 minutes", "the strip")
    assert asked == "Did you mean the Lounge Lamp or the Lounge Strip?" and done.startswith("Okay, I'll turn the Lounge Strip off at ")
    assert ha.called == [] and len(later.waiting(siris)) == 1


def test_a_tv_needs_no_ok_even_when_home_assistant_does(client: TestClient) -> None:
    siris, ha = _house(domains=())
    siris.tools.register(HomeAssistantMediaControlTool(ha))
    assert quick.plan(siris, "turn off the kitchen light and the tv") is None
    assert _say(siris, "483-tv", "turn on the tv for 10 minutes")[0].startswith("Done, the Lounge TV is on. I'll turn the Lounge TV off at ")
    later.run(siris, datetime.now(UTC) + timedelta(minutes=11))
    assert [c[1] for c in ha.called] == ["turn_on", "turn_off"]


def test_what_needs_an_ok_cant_wait(client: TestClient) -> None:
    siris, ha = _house(domains=("light",))
    assert _plan(siris, "turn off the kitchen light in 5 minutes") is not None and quick.plan(siris, "turn off the tv in 5 minutes") is None
    for name, arguments in (("home_assistant_call_service", {"domain": "lock", "service": "unlock", "entity_id": "lock.front"}), ("do_later", {}), ("recall", {}), ("nope", {})):
        with pytest.raises(ValueError):
            siris.tools.get("do_later").run(tool_name=name, arguments=arguments, in_minutes=5)
    assert later.waiting(siris) == [] and ha.called == []


def test_an_ok_taken_away_since_is_respected(client: TestClient) -> None:
    siris, ha = _house()
    _say(siris, "483-revoked", "turn off the tv in 5 minutes")
    siris.tools._tools.pop("home_assistant_call_service")  # noqa: SLF001
    siris.tools.register(HomeAssistantCallServiceTool(ha, siris.events, []))
    (done,) = later.run(siris, datetime.now(UTC) + timedelta(minutes=6))
    assert not done["ok"] and ha.called == []
    assert any(i["source"] == "later" and "didn't turn the Lounge TV off" in i["title"] for i in siris.attention.list())


def test_one_missed_while_it_was_off_is_said_not_done(client: TestClient) -> None:
    siris, ha = _house()
    _say(siris, "483-missed", "turn off the tv in 5 minutes")
    (done,) = later.run(siris, datetime.now(UTC) + timedelta(hours=3))
    assert not done["ok"] and ha.called == []


def test_seeing_cancelling_and_undoing(client: TestClient) -> None:
    siris, ha = _house()
    _say(siris, "483-cancel", "turn off the heater in 30 minutes", "turn off the tv in 30 minutes")
    assert [p["what"] for p in siris.tools.get("planned_actions").run()] == ["turn the Hallway Heater off", "turn the Lounge TV off"]
    assert _say(siris, "483-cancel", "cancel the heater timer") == ["Okay, I won't turn the Hallway Heater off."]
    _say(siris, "483-cancel", "undo that")
    assert later.waiting(siris) == [] and siris.llm.asked == 0 and ha.called == []
    from app.learning import observe

    observe.corrections(siris)
    from app.learning.reflection import learned_cases

    assert not any("undo_last" in c.get("expect", []) for c in learned_cases(siris))
