"""NEXT_VERSION: one answer to "is anything wrong?", how your day and week went, and everyday words that went to the model."""

import threading
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from app.core import guest
from app.cortex import adjust, everyday, instant, overall, quick
from app.cortex.orchestrator import PRIVATE_TOOLS
from app.homelab import internet
from app.planning import looking_back
from app.plugins.base import Tool, ToolPermission
from app.upkeep import checkup
from tests.test_round_twenty import _state
from tests.test_round_twenty import home as home  # noqa: F401 - the fixture

LOCAL = datetime.now(UTC)


class _Fake(Tool):
    description = ""
    permission = ToolPermission.READ
    parameters: dict[str, Any] = {"type": "object", "properties": {}, "required": []}

    def __init__(self, name: str, gives: Any) -> None:
        self.name, self.gives = name, gives

    def run(self, **kwargs: Any) -> Any:
        found = self.gives(**kwargs) if callable(self.gives) else self.gives
        if isinstance(found, Exception):
            raise found
        return found


@pytest.fixture
def look(home: Any, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    siris = home if hasattr(home, "tools") else home.siris
    kept = dict(siris.tools._tools)  # noqa: SLF001

    def give(name: str, gives: Any) -> None:
        siris.tools._tools[name] = _Fake(name, gives)  # noqa: SLF001

    siris.give = give
    monkeypatch.setattr(internet, "online", lambda s, timeout=3.0: True)
    monkeypatch.setattr("app.core.health.check_integrations", lambda *a, **k: [{"name": "Plex", "ok": True}, {"name": "Sonarr", "ok": True}])
    monkeypatch.setattr(siris.attention, "list", lambda *a, **k: [])
    siris.state.set(internet.STATE_KEY, {})
    siris.tools._tools.pop("ssh_server_health", None)  # noqa: SLF001
    give("server_health_check", {"warnings": [], "docker_containers": [{"names": ["/plex"], "state": "running", "status": "Up 3 days"}]})
    yield siris
    siris.tools._tools.clear()  # noqa: SLF001
    siris.tools._tools.update(kept)  # noqa: SLF001
    siris.state.set(internet.STATE_KEY, {})
    del siris.give


def ask(siris: Any, text: str) -> str:
    found = instant.match(siris, text)
    assert found is not None, text
    said, _ = instant.answer(siris, found, lambda name, arguments: siris.tools.get(name).run(**arguments))
    assert said is not None, text
    return said


@pytest.mark.parametrize("said", ["is anything wrong", "is anything wrong?", "any problems", "are there any issues", "is everything ok", "is everything working properly", "is anything broken", "what's wrong",
                                  "how are things", "how's everything going", "status report", "give me a status report", "system status", "check everything", "is anything down right now"])
def test_one_question(look: Any, said: str) -> None:
    found = instant.match(look, said)
    assert found is not None and found.calls == [("check_everything", {})]


@pytest.mark.parametrize("said", ["is anything on", "what needs my attention", "how's my day looking", "how's the server", "is anything wrong with the server", "how was the movie", "is everything off", "a problem"])
def test_other_questions(look: Any, said: str) -> None:
    found = instant.match(look, said)
    assert found is None or found.calls != [("check_everything", {})]


def test_all_well_and_not(look: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    assert ask(look, "any problems?") == "Everything's fine: the internet, the server and its 1 container, the 2 services I use and everything in the house."
    look.give("server_health_check", {"warnings": ["Container 'pihole' is exited (removed on purpose? say \"stop tracking pihole\")", "Disk usage on / is high: 93%"], "docker_containers": []})
    look.give("docker_restart_container", {})
    monkeypatch.setattr(look.attention, "list", lambda *a, **k: [{"title": "Container pihole is exited", "kind": "alert", "severity": "urgent"}, {"title": "Passport expires in 40 days", "kind": "alert", "severity": "attention"},
                                                                 {"title": "Something to read", "kind": "info", "severity": "info"}])
    said = ask(look, "any problems?")
    assert said.startswith("2 things aren't right: pihole has stopped; Disk usage on / is high: 93%. Also in your inbox: Passport expires in 40 days. Fine: the internet,")
    assert said.endswith("Say \"restart pihole\" and I'll try that.") and "exited" not in said


def test_never_fine_without_looking(look: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    look.give("server_health_check", RuntimeError("no"))
    said = ask(look, "any problems?")
    assert "I couldn't check the server." in said and "Everything's fine" not in said
    gate = threading.Event()
    look.give("server_health_check", lambda: gate.wait() and {})   # one that hangs isn't waited for
    with monkeypatch.context() as patch:
        patch.setattr(checkup, "wait", lambda jobs, timeout: None)
        assert "the server" in checkup.look(look)["unchecked"]
    gate.set()
    look.give("server_health_check", {"warnings": []})
    monkeypatch.setattr(internet, "online", lambda s, timeout=3.0: False)
    assert "the internet isn't answering" in checkup.look(look)["wrong"]
    monkeypatch.setattr(internet, "targets", lambda s: [])
    assert not any("internet" in x for v in checkup.look(look).values() if isinstance(v, list) for x in v)


def test_whats_not_responding(look: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.cortex import clarify

    rows = [_state(f"light.l{i}", "unavailable", f"Lamp {i}") for i in range(2)] + [_state("light.x", "on", "Desk"), _state("sensor.s", "unavailable", "Some Sensor")]
    monkeypatch.setattr(clarify, "states", lambda s: rows)
    assert checkup.look(look)["wrong"] == ["the Lamp 0 isn't responding", "the Lamp 1 isn't responding"]
    rows += [_state(f"light.m{i}", "unavailable", f"Spot {i}") for i in range(5)]
    assert checkup.look(look)["wrong"] == ["7 things in the house aren't responding, such as the Lamp 0 and the Lamp 1"]


# ---- how it went ----

WED = datetime(2026, 12, 9, 8, 20, tzinfo=UTC)   # 7:20 pm in Melbourne


def test_the_same_days_of_last_week() -> None:
    on = date(2026, 12, 9)   # a Wednesday
    d = lambda n: date(2026, 12, n)   # noqa: E731
    assert looking_back.spans("this-week", on) == (d(7), d(9), date(2026, 11, 30), d(2))
    assert looking_back.spans("last-week", on) == (date(2026, 11, 30), d(6), date(2026, 11, 23), date(2026, 11, 29))
    assert looking_back.spans("yesterday", on) == (d(8), d(8), d(7), d(7))
    with pytest.raises(ValueError):
        looking_back.spans("this-year", on)


def _facts(topic: str = "", start: str = "", end: str = "", **_: Any) -> Any:
    this = start >= "2026-12-07"
    if topic == "spending":
        return {"spent": 412.4 if this else 610.0, "data_until": "2026-12-09"}
    rows = [("task", "Call the bank"), ("task", "Post the form"), ("workout", "Upper 1"), ("workout", "Legs"), ("walk", "River loop"), ("spending", "Spent $20")]
    return {"events": [{"kind": k, "title": t} for k, t in (rows if this else rows[:3])]}


@pytest.fixture
def went(look: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    look.give("sirisos_facts", _facts)
    look.give("health_summary", {})
    look.give("calendar_upcoming_events", [])
    monkeypatch.setattr("app.core.clock.get_zone", lambda name=None: __import__("zoneinfo").ZoneInfo("Australia/Melbourne"))

    class _Calendar:
        def events_between(self, a: datetime, b: datetime) -> list[dict[str, Any]]:
            assert b <= WED
            return [{"summary": "Site visit", "start": "2026-12-09T14:00:00+11:00"}, {"summary": "Holiday", "start": "2026-12-09"}]

    monkeypatch.setattr(look, "calendar", _Calendar())
    days = {(date(2026, 12, 9) - timedelta(days=i)).isoformat(): {"steps": 2000 if i == 0 else 9000 if i < 3 else 7000, "sleep_hours": 7.5 if i < 3 else 6.5} for i in range(20)}
    monkeypatch.setattr("app.health.overview.days", lambda s, on, n=70: {d: v for d, v in days.items() if (on - timedelta(days=n)).isoformat() <= d <= on.isoformat()})
    return look


def test_a_week_and_a_day(went: Any) -> None:
    assert overall.told(went, looking_back.look(went, "this-week", WED)) == (
        "This week so far: 1 thing in your calendar; 2 tasks ticked off (2 the week before); 2 workouts (1 the week before); 1 walk: River loop; 9,000 steps a day (up from 7,000); "
        "7 h 30 min sleep a night (up from 6 h 30 min); $412 spent ($610 the week before).")
    assert overall.told(went, looking_back.look(went, "today", WED)) == (
        "Today: 1 thing in your calendar: Site visit; 2 tasks ticked off: Call the bank and Post the form; 2 workouts: Upper 1 and Legs; 1 walk: River loop; 2,000 steps so far; "
        "7 h 30 min sleep the night before; $412 spent.")


def test_what_the_bank_hasnt_sent_isnt_nothing(went: Any) -> None:
    went.give("sirisos_facts", lambda topic="", **k: {"spent": 0, "data_until": "2026-12-05"} if topic == "spending" else {"events": []})
    found = looking_back.look(went, "today", WED)
    assert "spent" not in found and "spent" not in overall.told(went, found)
    went.give("sirisos_facts", RuntimeError("down"))
    assert overall.told(went, looking_back.look(went, "today", WED)).endswith("I couldn't check SirisOS.")


@pytest.mark.parametrize(("said", "period"), [("how was my day", "today"), ("how did today go", "today"), ("how was yesterday", "yesterday"), ("how was last week", "last-week"), ("how did my week go", "this-week"),
                                              ("give me a summary of my week", "this-week"), ("weekly review", "this-week"), ("how am I doing this week", "this-week"), ("recap my day", "today")])
def test_which_period(look: Any, monkeypatch: pytest.MonkeyPatch, said: str, period: str) -> None:
    monkeypatch.setattr(overall, "_now", lambda s: datetime(2026, 12, 9, 19, 0))
    found = instant.match(look, said)
    assert found is not None and found.calls == [("look_back", {"period": period})]


def test_on_a_monday_and_after_midnight(look: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    period = lambda said: instant.match(look, said).calls[0][1]["period"]   # type: ignore[union-attr]  # noqa: E731
    monkeypatch.setattr(overall, "_now", lambda s: datetime(2026, 12, 7, 8, 0))
    assert period("how was my week") == "last-week" and period("how's my week going") == "this-week" and period("how was my week so far") == "this-week"
    monkeypatch.setattr(overall, "_now", lambda s: datetime(2026, 12, 9, 0, 30))
    assert period("how was my day") == "yesterday"


def test_kept_private() -> None:
    assert "look_back" in PRIVATE_TOOLS
    assert guest.is_personal_tool("look_back", "health") and guest.is_personal_tool("check_everything", "system")


# ---- words ----

@pytest.mark.parametrize(("said", "plain"), [("forecast", "what's the weather today"), ("what's the forecast for the week", "what's the weather this week"), ("weather tomorrow", "what's the weather tomorrow"),
                                             ("did I go to the gym this week", "how many workouts this week"), ("is there a package", "any parcels"), ("how are the servers", "how's the server"),
                                             ("what have I done this week", "what did i do this week")])
def test_said_another_way(said: str, plain: str) -> None:
    assert everyday.same(said) == plain


def test_the_internet_and_an_address(look: Any) -> None:
    look.give("internet_outages", {"drops": 0, "minutes_down": 0})
    assert ask(look, "how's the wifi?") == "It's working, and it hasn't dropped out in the last day."
    look.give("unifi_list_clients", [{"name": "Office NAS", "ip": "10.0.0.5"}, {"hostname": "laptop", "ip": "10.0.0.6"}])
    assert ask(look, "what's the ip address of the nas") == "Office NAS is at 10.0.0.5."
    assert ask(look, "what's the printer's ip") == "I can't see anything called printer on the network right now."
    assert instant.match(look, "what's my ip address") is None


def test_the_tv_by_what_it_is(home: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    siris = home if hasattr(home, "tools") else home.siris
    rows = [_state("media_player.a", "playing", "Bravia Lounge", device_class="tv", volume_level=.3), _state("media_player.b", "playing", "Kitchen Speaker", volume_level=.2)]
    monkeypatch.setattr("app.cortex.clarify.states", lambda s: rows)
    assert adjust._player(siris, "tv") is rows[0] and adjust._player(siris, "lounge tv") is rows[0]  # noqa: SLF001
    assert adjust._player(siris, "bedroom tv") is None  # noqa: SLF001
    assert quick._by_kind(siris, "lounge tv") == ("media_player.a", "Bravia Lounge") and quick._by_kind(siris, "lounge speaker") is None  # noqa: SLF001
    found = adjust.plan(siris, "volume up in the kitchen")
    assert found is not None and found.arguments == {"player": "media_player.b", "action": "volume", "volume_percent": 30}   # type: ignore[union-attr]
    timer = quick.plan(siris, "set a timer for the pasta 9 minutes")
    assert timer is not None and timer.arguments == {"message": "Pasta timer finished", "in_minutes": 9.0}   # type: ignore[union-attr]


def test_all_the_lights_on_a_floor(home: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    siris = home if hasattr(home, "tools") else home.siris
    seen: list[str] = []
    monkeypatch.setattr("app.cortex.here.room_lights", lambda s, text: seen.append(text))
    quick._single(siris, "turn off all the lights upstairs")  # noqa: SLF001
    assert seen == ["turn off the lights upstairs"]
