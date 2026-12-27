"""4.105.2: found by using it in a real house. What isn't there is said so, everything at once is asked about, and "cancel that"
cancels it."""

import asyncio
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.cortex import clarify, instant, premises, quick
from app.cortex.orchestrator import Cortex
from app.cortex.quick import QuickPlan
from app.email import waiting
from app.email.client import EmailClient
from app.household import energy
from app.llm.base import LLMResponse, ToolCall
from app.planning import week
from app.plugins.base import ConfirmationRequired
from tests.test_bigger_round import NOW as MAIL_NOW
from tests.test_bigger_round import _mail, _row
from tests.test_round_nineteen import _arr, _ask
from tests.test_round_nineteen import home as cinema  # noqa: F401
from tests.test_round_twelve import _Model, _tool
from tests.test_round_twenty import _say, _state, home  # noqa: F401

MODEL = "chat: model chose this tool while responding to the user's request"


def _only(home: Any, *rows: dict[str, Any]) -> None:
    """A small house: a light, a TV and whatever else is given."""
    home.house.rows = {r["entity_id"]: r for r in (_state("light.desk", "off", "Office Desk Light", supported_color_modes=["onoff"]), _state("media_player.tv", "off", "Lounge TV", device_class="tv"),
                                                  _state("light.tv", "off", "TV Light", supported_color_modes=["onoff"]), *rows)}


# ---- everything at once ----

def test_everything_but_something_unknown_changes_nothing(home: Any) -> None:
    result = _say(home, "turn everything off except the pool pump")
    assert result.response == "I don't know which one is the pool pump, so I've left everything as it is. What's it called in Home Assistant?" and not home.house.sent


def test_the_heater_is_the_one_thing_that_heats(home: Any) -> None:
    _only(home, _state("climate.lounge", "heat", "Lounge AC", temperature=20, hvac_modes=["off", "heat"]))
    assert _say(home, "turn everything off except the heater").response == "Nothing else is on."
    _only(home)
    assert _say(home, "turn everything off").response == "Nothing I can see is on." and not home.house.sent


@pytest.mark.parametrize("arguments", [
    {"domain": "light", "service": "turn_off", "entity_id": "all"}, {"domain": "switch", "service": "turn_off", "service_data": {"all_switch": "true"}},
    {"domain": "light", "service": "turn_off", "service_data": {"entity_id": ["light.lamp", "all"]}}, {"domain": "homeassistant", "service": "turn_off"}, {"domain": "climate", "service": "turn_off"},
])
def test_the_model_asks_before_everything_of_a_kind(home: Any, arguments: dict[str, Any]) -> None:
    for trigger in (MODEL, "planner: step 1 of an in-progress plan"):
        with pytest.raises(ConfirmationRequired):
            home.run_tool("home_assistant_call_service", dict(arguments), trigger=trigger)
    assert not home.house.sent


def test_one_thing_or_what_was_said_plainly_is_done(home: Any) -> None:
    home.run_tool("home_assistant_call_service", {"domain": "light", "service": "turn_off", "entity_id": "light.lamp"}, trigger=MODEL)
    home.run_tool("home_assistant_call_service", {"domain": "light", "service": "turn_off", "service_data": {"area_id": "lounge"}}, trigger=MODEL)
    assert len(home.house.sent) == 2


def test_the_model_turning_off_every_light_is_a_question_in_a_chat(home: Any) -> None:
    home.llm = _Model(LLMResponse(text="", tool_calls=[ToolCall("home_assistant_call_service", {"domain": "light", "service": "turn_off", "entity_id": "all"})]))
    result = asyncio.run(Cortex().process(home, home.conversation.create_conversation(), "it is far too bright all over this place, sort it out", use_planner=False, use_context=False))
    assert result.pending_confirmation and result.pending_confirmation[0] == "home_assistant_call_service" and not home.house.sent


# ---- what isn't there ----

@pytest.mark.parametrize(("said", "answer"), [
    ("did anyone come to the door today?", "I can't tell: there's no door camera or doorbell connected."),
    ("who's at the door?", "I can't tell: there's no door camera or doorbell connected."),
    ("is there a car in the driveway?", "I can't tell: there are no cameras connected."),
    ("when did the front door last open?", "I can't tell: the front door has no sensor in Home Assistant."),
    ("did I leave the garage open?", "I can't tell: the garage has no sensor in Home Assistant."),
    ("did the garage door open last night?", "I can't tell: the garage door has no sensor in Home Assistant."),
    ("arm the alarm", "There's no house alarm in Home Assistant, so I can't arm it."),
    ("is the alarm on?", "There's no house alarm in Home Assistant, so I can't tell."),
    ("start the vacuum", "There's no robot vacuum in Home Assistant, so I can't."),
    ("vacuum the kitchen", "There's no robot vacuum in Home Assistant, so I can't."),
    ("set the fan to low", "There's no fan in Home Assistant, so I can't."),
])
def test_what_the_house_does_not_have(home: Any, said: str, answer: str) -> None:
    _only(home)
    assert _say(home, said).response == answer
    home.house.rows = {}   # Home Assistant gave nothing: that isn't the same as having none
    assert _ask(home, said) != answer


def test_a_house_that_has_them_never_hears_it(home: Any) -> None:
    for said in ("is the alarm on?", "is the vacuum done?", "when did the back door last open?", "did I leave the back door open?"):
        assert "Home Assistant" not in (_ask(home, said) or "")
    assert _ask(home, "is there a book in the kitchen?") is None
    _only(home, _state("switch.fan", "off", "Bedroom Fan"))
    assert "There's no fan" not in (_ask(home, "set the fan to low") or "")


def test_containers_with_no_docker(home: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(home.tools._tools, "docker_usage", raising=False)  # noqa: SLF001
    assert _ask(home, "which container uses the most memory?") == "I can't see the containers: Docker isn't connected to SirisAI."
    monkeypatch.setitem(home.tools._tools, "docker_usage", _tool("docker_usage", [{"name": "plex", "cpu_percent": 1.0, "memory_mb": 2048}]))  # noqa: SLF001
    assert _ask(home, "which container uses the most memory?") == "plex (2.0 GB) is using the most."
    assert _ask(home, "clean the kitchen") is None


def test_someone_whose_phone_cannot_be_reached(home: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.people import service

    monkeypatch.setattr(service, "everyone", lambda siris, now=None: [{"name": "Robin Example"}])
    assert _ask(home, "tell Robin I'm running late") == "I can't reach Robin's phone, so I haven't sent anything. It needs the Home Assistant app, with Robin set up as a person there."
    assert _ask(home, "tell Zorp I'm running late") is None and _ask(home, "tell Robin a joke") is None


def test_no_doors_is_only_said_where_there_are_some(home: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    quiet = {"people": [], "doors": [], "locks": [], "bell": [], "alarms": [], "did": [], "inbox": [], "open_now": []}
    for watches, ending in ((True, "Nobody came or went, and no doors opened."), (False, "Nobody came or went.")):
        monkeypatch.setitem(home.tools._tools, "home_recap", _tool("home_recap", {**quiet, "watches_doors": watches}))  # noqa: SLF001
        assert (_ask(home, "what happened last night?") or "").endswith(ending)


# ---- answers ----

def test_the_nas_from_home_assistant(home: Any) -> None:
    unit = {"unit_of_measurement": "TB"}
    _only(home, _state("sensor.box_volume_1_volume_used", "88.5", "Volume used"), _state("sensor.box_volume_1_used_space", "6.8", "Used space", **unit), _state("sensor.box_volume_1_status", "attention", "Status"))
    assert _ask(home, "how much space is left on the NAS?") == "About 884 GB free of 7.7 TB (88% used)."
    assert _ask(home, "is the NAS ok?") == "Something needs a look: volume 1 says \"attention\" and volume 1 is 88% full."
    _only(home)
    assert _ask(home, "how much space is left on the NAS?") == premises._NAS_BLIND  # noqa: SLF001 - it gave the server's own disk


def test_visitors_who_came_yesterday_are_still_here_tomorrow(home: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(instant, "_now", lambda s: datetime(2026, 12, 9, 9, 0, tzinfo=UTC))   # a Wednesday
    rows = [{"summary": "Visitors", "start": "2026-12-08", "end": "2026-12-12"}, {"summary": "Leave", "start": "2026-12-10", "end": "2026-12-11"}, {"summary": "Gone", "start": "2026-12-07", "end": "2026-12-09"},
            {"summary": "Trip", "start": "2026-12-11", "end": "2027-01-07"}]
    home.tools._tools["calendar_upcoming_events"] = _tool("calendar_upcoming_events", rows)  # noqa: SLF001
    assert (_ask(home, "what's on tomorrow?") or "").startswith("Tomorrow: Visitors (all day) and Leave (all day).")
    assert "Gone" not in (_ask(home, "what's on today?") or "Gone")
    said = _ask(home, "what's on this week?") or ""
    assert "Visitors (until Friday)" in said and "Trip (until Wednesday 6 January)" in said   # not "until Wednesday", weeks away


def test_the_tv_is_not_the_light_behind_it(home: Any) -> None:
    _only(home)
    from app.cortex import house_history

    assert house_history._which(home, "tv", "on")["entity_id"] == "media_player.tv"  # noqa: SLF001
    assert _ask(home, "is the TV on?") == "The Lounge TV is off."


def test_a_lamp_is_a_light(home: Any) -> None:
    _only(home)
    plan = quick.plan(home, "turn on the office desk lamp")
    assert isinstance(plan, QuickPlan) and plan.arguments["entity_id"] == "light.desk"
    assert clarify.matching(clarify.states(home), "garden lamp", ("light",)) == []


def test_one_meter_for_each_plug() -> None:
    def meter(name: str) -> dict[str, Any]:
        return {"entity_id": f"sensor.{name}", "state": "1", "attributes": {"friendly_name": name, "device_class": "energy", "state_class": "total_increasing", "unit_of_measurement": "kWh"}}

    ha = SimpleNamespace(list_states=lambda domain: [meter(n) for n in ("Tree Today's consumption", "Tree This month's consumption", "Fridge energy", "Heater Total consumption", "Heater Today's consumption")])
    siris = SimpleNamespace(_home_assistant_client=ha, settings=SimpleNamespace(energy_ignore=""))
    assert [(m["name"], m["entity_id"]) for m in energy.sensors(siris)["energy"]] == [
        ("Tree", "sensor.Tree This month's consumption"), ("Fridge energy", "sensor.Fridge energy"), ("Heater", "sensor.Heater Total consumption")]


def test_a_show_that_is_not_followed(cinema: Any) -> None:  # noqa: F811
    _arr(cinema)
    assert _ask(cinema, "do we have the show Severance?") == "No, Severance (2022) isn't on the server. Say \"download Severance\" and I'll find it."
    assert _ask(cinema, "when's the next episode of Severance?") == "No, Severance (2022) isn't on the server. Say \"download Severance\" and I'll find it."
    assert _ask(cinema, "do we have Dune?") is None and "Dune" in (_ask(cinema, "do we have the film Dune?") or "")   # one plain word could be a thing in the cupboard
    assert _ask(cinema, "do we have milk?") is None


def test_a_birthday_in_the_calendar_too_is_said_once() -> None:
    day = {"date": "2026-12-10", "weekday": "Thursday", "events": [{"summary": "Sam\u2019s Birthday"}], "also": ["Sam's birthday", "rain likely"]}
    assert week.lines({"days": [day]}, date(2026, 12, 9)) == ["Tomorrow: Sam\u2019s Birthday (all day); rain likely."]


# ---- "no", and "cancel that" ----

def test_no_to_nothing(home: Any) -> None:
    assert _say(home, "no").response == "Okay."
    c = home.conversation.create_conversation()
    _say(home, "turn off the lounge lamp", c)
    assert _say(home, "no", c).response == "Okay. If you want that put back, say \"undo that\"."
    c = home.conversation.create_conversation()   # tried, and it didn't work: there's nothing to put back
    home.conversation.add_message(c, role="user", content="do a thing")
    home.conversation.add_message(c, role="tool", content='{"error": "No."}', tool_name="home_assistant_call_service", tool_arguments={})
    assert _say(home, "no", c).response == "Okay."


def test_cancel_that_cancels_the_plan_just_made(home: Any) -> None:
    from app.cortex import plans

    c = home.conversation.create_conversation()
    _say(home, "in two hours turn off the lounge lamp", c)
    _say(home, "in three hours turn off the kitchen light", home.conversation.create_conversation())
    assert len(plans.everything(home)) == 2
    assert "Lounge Lamp" in _say(home, "cancel that", c).response
    left = plans.everything(home)
    assert len(left) == 1 and "itchen" in left[0]["what"]
    home.run_tool("cancel_planned_action", {"which": left[0]["id"]})


# ---- email ----

def test_a_shop_is_not_waiting_for_an_answer(client: TestClient) -> None:
    siris, mail = _mail()
    mail.rows = [*mail.rows, _row("20", "Cinema <ticketing@cinema.example>", "brad@home.example", "Your booking", 7, "<20@h>"), _row("21", "Gym <kate@gym.example>", "brad@home.example", "New year", 7, "<21@h>")]
    mail.bodies.update({"20": "Can you see this?", "21": "Ready to start?\n\nUnsubscribe"})
    assert [r["who"] for r in waiting.look(siris, MAIL_NOW)["to_answer"]] == ["Kim Lee"]


class _Box:
    """An IMAP connection that counts how often it's asked."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def select(self, *a: Any, **k: Any) -> tuple[str, list[bytes]]:
        return "OK", [b"3"]

    def uid(self, what: str, which: Any, *rest: Any) -> tuple[str, list[Any]]:
        if what == "search":
            return "OK", [b"3 4 9"]
        self.asked.append(which)
        rows: list[Any] = []
        for n in which.split(","):
            if n != "4":   # deleted since
                rows += [(f"1 (UID {n} BODY[] {{10}}".encode(), f"Subject: x\r\n\r\nBody {n}".encode()), b")"]
        return "OK", rows

    def logout(self) -> None:
        pass


def test_many_emails_on_one_connection() -> None:
    mail, box, signed_in = EmailClient("imap.example.com", "me@example.com", "x"), _Box(), []
    mail._imap = lambda: signed_in.append(1) or box  # type: ignore[assignment, method-assign, func-returns-value]  # noqa: SLF001
    assert mail.read_many(["3", "4", "9"]) == {"3": "Body 3", "9": "Body 9"} and box.asked == ["3,4,9"] and len(signed_in) == 1
    assert mail.newest() == "9"


def test_cancel_that_reminder_is_the_one_just_set(home: Any) -> None:
    c = home.conversation.create_conversation()
    _say(home, "remind me to water the ferns tomorrow at 5pm", home.conversation.create_conversation())
    _say(home, "remind me to post the parcel at 7 tomorrow", c)
    _say(home, "am", c)
    assert "arcel" in _say(home, "cancel that reminder", c).response
    waiting_ = [r["message"] for r in home.run_tool("list_reminders", {})]
    assert "Water the ferns" in waiting_ and "Post the parcel" not in waiting_


def test_buttons_in_an_email_are_not_read_as_links() -> None:
    from app.cortex import that

    assert that.words_of("[Shop](https://a.example/x)\n[Shop](https://a.example/y)\nSee https://b.example/z") == "Shop\nSee (link)"
