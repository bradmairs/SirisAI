"""4.113.0: who did that and why, how the house was then, how the heating's doing, and what was sent."""

from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.cortex import back_then, cause, instant, later, noticed, quick, warming, whenever
from app.household import energy
from app.notify import sent
from app.plugins.builtin.house_past import HOUSE_TOOLS, NotificationsLatelyTool
from app.plugins.builtin.home_assistant import HomeHistoryTool
from app.plugins.builtin.later import DoLaterTool, WhenHappensTool
from tests.test_round_twenty import _state
from tests.test_round_twenty import home as home  # noqa: F401 - the fixture
from tests.test_round_twentythree import _Gives

ZONE = ZoneInfo("Australia/Melbourne")


def _ago(minutes: float) -> datetime:
    return datetime.now(UTC) - timedelta(minutes=minutes)


def _clock(minutes: float) -> str:
    from app.cortex.house_history import _when

    return _when(_S, _ago(minutes).isoformat())


class _S:
    class settings:  # noqa: N801
        timezone = "Australia/Melbourne"


class _Past:
    """Home Assistant's history and logbook: {entity: [(minutes ago, state)]}."""

    def __init__(self) -> None:
        self.kept: dict[str, list[tuple[float, str]]] = {}
        self.book: list[dict[str, Any]] = []
        self.broken = False

    def many(self, ids: list[str], start: datetime, end: datetime | None = None) -> dict[str, list[tuple[datetime, str]]]:
        end, out = end or datetime.now(UTC), {}
        for e in ids:
            rows = sorted((_ago(m), s) for m, s in self.kept.get(e, []))
            before = [s for at, s in rows if at <= start]
            found = ([(start, before[-1])] if before else []) + [(at, s) for at, s in rows if start < at <= end]
            if found:
                out[e] = found
        return out

    def logbook(self, entity_id: str | None = None, since: datetime | None = None, until: datetime | None = None) -> list[dict[str, Any]]:
        if self.broken:
            raise RuntimeError("no logbook")
        return [{**r, "when": _ago(r["ago"]).isoformat()} for r in self.book if entity_id in (None, r["entity_id"])]

    def did(self, entity: str, state: str, ago: float, **why: Any) -> None:
        self.book.append({"entity_id": entity, "state": state, "ago": ago, **why})


@pytest.fixture
def house(home: Any, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    siris, past = home, _Past()
    monkeypatch.setattr(siris.settings, "timezone", "Australia/Melbourne")
    instant._all_shapes()  # noqa: SLF001
    rows, ha = siris.house.rows, siris._home_assistant_client  # noqa: SLF001
    for e in list(rows):
        if not e.startswith("person."):
            del rows[e]
    rows["person.alex"]["attributes"]["user_id"] = "u1"
    for row in (_state("light.study", "on", "Study Light", supported_color_modes=["brightness"]), _state("light.kitchen", "off", "Kitchen Light", supported_color_modes=["brightness"]),
                _state("switch.heater", "off", "Space Heater"), _state("switch.water_heater", "off", "Water Heater"), _state("binary_sensor.front", "off", "Front Door", device_class="door"),
                _state("binary_sensor.study_window", "on", "Study Window", device_class="window"), _state("binary_sensor.kitchen_motion", "off", "Kitchen Motion", device_class="motion"),
                _state("sensor.study_temperature", "18", "Study Temperature", device_class="temperature", unit_of_measurement="°C"), _state("sensor.lounge_temperature", "21", "Lounge Temperature", device_class="temperature", unit_of_measurement="°C"),
                _state("weather.home", "cloudy", "Home", temperature=9.0), _state("automation.bedtime", "on", "Bedtime Lights", last_triggered=_ago(200).isoformat()),
                _state("automation.porch", "off", "Porch at Sunset", last_triggered=None)):
        rows[row["entity_id"]] = row
    at = datetime.now(UTC).isoformat()
    siris.state.set("home:rooms", {"at": at, "rooms": {"Study": ["light.study", "switch.heater", "sensor.study_temperature", "binary_sensor.study_window"], "Kitchen": ["light.kitchen", "binary_sensor.kitchen_motion"], "Lounge": ["sensor.lounge_temperature"]}})
    siris.state.set("home:floors", {"at": at, "floors": {}})
    monkeypatch.setattr(ha, "get_history_many", past.many)
    monkeypatch.setattr(ha, "get_logbook", past.logbook)
    monkeypatch.setattr(whenever, "_client", lambda s: ha)
    for tool in (*(t(siris) for t in HOUSE_TOOLS), NotificationsLatelyTool(siris), WhenHappensTool(siris), DoLaterTool(siris), HomeHistoryTool(ha, "Australia/Melbourne")):
        siris.tools._tools[tool.name] = tool  # noqa: SLF001
    for name in ("home_assistant_get_state", "home_assistant_list_entities"):
        if siris.tools.get(name) is None:
            siris.tools._tools[name] = _Gives(name, {})  # noqa: SLF001
    siris.state.set(sent.KEY, None)

    def say(said: str) -> str | None:
        found = instant.match(siris, said)
        return instant.answer(siris, found, lambda n, a: siris.tools.get(n).run(**a))[0] if found else None

    say.siris, say.past, say.rows = siris, past, rows  # type: ignore[attr-defined]
    yield say
    for key in ("home:rooms", "home:floors", sent.KEY):
        siris.state.set(key, None)


# ---- why it did ----

def test_an_automation_did_it_and_what_set_it_off(house: Any) -> None:
    house.past.kept["light.study"] = [(600, "off"), (30, "on")]
    house.past.did("light.study", "on", 30, context_event_type="automation_triggered", context_domain="automation", context_name="Evening lights", context_source="state of binary_sensor.kitchen_motion")
    for said in ("why did the study light come on?", "who turned on the study light?", "what turned the study light on", "why is the study light on?"):
        assert house(said) == f"The Study Light came on {_clock(30)}. An automation did it: Evening lights, because Kitchen Motion changed.", said
    assert house("did you turn on the study light?") == f"It wasn't me. The Study Light came on {_clock(30)}. An automation did it: Evening lights, because Kitchen Motion changed."
    assert house("why is the kitchen light on?") == "The Kitchen Light isn't on."


def test_a_person_the_switch_or_long_ago(house: Any) -> None:
    house.past.kept["light.study"] = [(600, "off"), (30, "on")]
    house.past.did("light.study", "on", 30, context_event_type="call_service", context_user_id="u1")
    assert house("who turned on the study light?") == f"The Study Light came on {_clock(30)}. Alex Example did it, in Home Assistant."
    house.past.book[0]["context_user_id"] = "nobody-known"
    assert str(house("who turned on the study light?")).endswith("It doesn't say who.")
    house.past.book.clear()
    assert str(house("who turned on the study light?")).endswith("so it was most likely at its own switch, remote or app.")
    house.past.broken = True
    assert "most likely at its own switch" in str(house("who turned on the study light?"))
    house.past.kept["light.study"] = [(9000, "off"), (5000, "on")]
    assert str(house("why did the study light come on?")).endswith("That's too long ago for me to see what did it.")
    house.past.kept["light.study"] = [(20000, "on")]
    assert house("why is the study light on?") == "The Study Light has been on for longer than I can see back, so I don't know."


def test_sirisai_owns_up_and_not_for_the_opposite(house: Any) -> None:
    house.past.kept["switch.heater"] = [(600, "on"), (0.05, "off")]
    audit = house.siris.audit
    audit.record("home_assistant_call_service", {"domain": "switch", "service": "turn_off", "entity_id": "switch.heater"}, result={}, trigger="later: you asked me to turn off the Space Heater")
    assert house("who turned off the heater?") == f"The Space Heater went off {_clock(0.05)}. I did it, because I'd been asked to turn off the Space Heater."
    house.past.kept["light.study"] = [(600, "off"), (0.05, "on")]
    audit.record("home_assistant_call_service", {"domain": "light", "service": "turn_off", "entity_id": ["light.study", "light.kitchen"]}, result={}, trigger="chat: quick command (no model needed)")
    assert "I did it" not in str(house("why did the study light come on?"))
    audit.record("home_assistant_call_service", {"domain": "light", "service": "turn_on", "entity_id": "light.study"}, error="no answer", trigger="chat: quick command (no model needed)")
    assert "I did it" not in str(house("why did the study light come on?"))
    audit.record("home_assistant_call_service", {"domain": "light", "service": "turn_on", "entity_id": "light.study"}, result={}, trigger="presence_check: someone's home")
    assert str(house("why did you turn on the study light?")).endswith("I did it, by myself: someone's home.")


def test_a_door_and_who_came(house: Any) -> None:
    house.past.kept["binary_sensor.front"] = [(600, "off"), (40, "on"), (39, "off")]
    house.past.kept["person.alex"] = [(600, "not_home"), (38, "home")]
    assert house("who opened the front door?") == f"The Front Door opened {_clock(40)}. Alex Example got home at about that time."
    house.past.kept["person.alex"] = [(600, "home")]
    assert str(house("who opened the front door?")).endswith("the sensor can't tell who it was.")


def test_other_whys_are_left_alone(house: Any) -> None:
    for said in ("why did the internet go off", "why is it on", "why did the chicken cross the road", "why is the sky blue", "who opened the batting", "why did you say that", "what started the war"):
        found = instant._find(house.siris, said, cause.SHAPES)  # noqa: SLF001
        assert found is None, said


def test_guests_dont_hear_any_of_it(house: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core import guest

    house.past.kept["light.study"] = [(600, "off"), (30, "on")]
    monkeypatch.setattr(guest, "is_on", lambda s: True)
    for said in ("why did the study light come on?", "what changed in the last hour?", "was anyone in the kitchen an hour ago?", "what was that notification?", "why is the study so cold?"):
        found = instant._find(house.siris, said, [*cause.SHAPES, *back_then.SHAPES, *warming.SHAPES, *noticed.SHAPES])  # noqa: SLF001
        assert found is None, said
    assert all(guest.is_personal_tool(n, "home_assistant") for n in ("home_why", "home_then", "home_warmth", "notifications_lately"))


def test_one_automation(house: Any) -> None:
    assert str(house("when did the bedtime automation last run?")) == f"Bedtime Lights last ran {_clock(200)}."
    assert "one of its conditions wasn't met" in str(house("why didn't the bedtime automation run last night?"))
    assert "It's turned off in Home Assistant" in str(house("did the porch automation run?")) and "never run" in str(house("did the porch automation run?"))
    assert house("did the garage automation run?") is None


# ---- the time ----

NOW = datetime(2026, 12, 9, 10, 0, tzinfo=ZONE)   # a Wednesday


@pytest.mark.parametrize(("said", "is_"), [
    ("at 6am", "2026-12-09T06:00"), ("at 11pm", "2026-12-08T23:00"), ("at 3pm", "2026-12-08T15:00"), ("at 9", "2026-12-09T09:00"), ("at 11", "2026-12-08T23:00"),
    ("at 11 last night", "2026-12-08T23:00"), ("at 2 last night", "2026-12-09T02:00"), ("last night at 11:30", "2026-12-08T23:30"), ("at midnight", "2026-12-09T00:00"), ("at 6 this morning", "2026-12-09T06:00"),
    ("yesterday at 3", "2026-12-08T15:00"), ("at 7 yesterday morning", "2026-12-08T07:00"), ("on tuesday at 5pm", "2026-12-08T17:00"), ("at 8am on wednesday", "2026-12-02T08:00"),
    ("an hour ago", "2026-12-09T09:00"), ("30 minutes ago", "2026-12-09T09:30"), ("2 days ago", "2026-12-07T10:00"), ("half an hour ago", "2026-12-09T09:30"), ("at noon yesterday", "2026-12-08T12:00"),
    ("at 1 on saturday night", "2026-12-06T01:00"), ("at 13:00", "2026-12-08T13:00"), ("at 4 this afternoon", None), ("at 25", None)])
def test_a_time_gone_by(said: str, is_: str | None) -> None:
    import re

    m = re.fullmatch(back_then.at_words(), said, re.I)
    found = back_then.moment(NOW, m) if m else None
    assert (found.strftime("%Y-%m-%dT%H:%M") if found else None) == is_


@pytest.mark.parametrize(("said", "a", "b"), [
    ("last night", "08 20:00", "09 07:00"), ("yesterday", "08 00:00", "09 00:00"), ("yesterday afternoon", "08 12:00", "08 18:00"), ("this morning", "09 05:00", "09 10:00"),
    ("on monday", "07 00:00", "08 00:00"), ("saturday night", "05 20:00", "06 09:00"), ("today", "09 00:00", "09 10:00"), ("yesterday night", "08 20:00", "09 07:00")])
def test_a_stretch_of_time(said: str, a: str, b: str) -> None:
    start, end, _ = back_then.stretch(NOW, said)
    assert (start.strftime("%d %H:%M"), end.strftime("%d %H:%M")) == (a, b)


# ---- how it was then ----

def test_how_warm_it_was(house: Any) -> None:
    house.past.kept["sensor.study_temperature"] = [(600, "15.5"), (90, "17"), (20, "18")]
    assert house("how warm was the study an hour ago?") == f"The study was 17 °C {back_then._said_at(_ago(60).astimezone(ZONE), datetime.now(ZONE))}. It's 18 now."  # noqa: SLF001
    assert house("how warm was the study 9 days ago?").startswith("I have no reading for the study")
    assert house("how warm was the garage an hour ago?") is None


def test_was_it_on(house: Any) -> None:
    house.past.kept["light.study"] = [(600, "off"), (90, "on"), (30, "off")]
    assert str(house("was the study light on an hour ago?")).startswith("Yes, the Study Light was on at")
    assert str(house("was the study light on 10 minutes ago?")).startswith("No, the Study Light was off at")
    house.past.kept["person.jo"] = [(600, "not_home"), (30, "home")]
    assert str(house("was Jo home an hour ago?")).startswith("No, Jo was out at")


def test_what_was_on_and_who_was_home(house: Any) -> None:
    house.past.kept |= {"light.kitchen": [(600, "off")], "light.study": [(600, "on"), (30, "off")], "switch.heater": [(600, "on")], "person.alex": [(600, "home")], "person.jo": [(600, "not_home")], "binary_sensor.study_window": [(600, "on")]}
    assert str(house("what was on an hour ago?")).endswith(": Study Light and Space Heater.")
    assert str(house("what lights were on an hour ago?")).endswith(": Study Light.")
    assert str(house("what was on in the kitchen an hour ago?")).startswith("Nothing was on in the kitchen")
    assert str(house("who was home an hour ago?")).startswith("Alex Example was home")
    assert str(house("what was open an hour ago?")).startswith("Study Window")
    house.past.kept.clear()
    assert str(house("what was on an hour ago?")).startswith("I can't see back to")


def test_what_changed(house: Any) -> None:
    house.past.kept |= {"light.study": [(600, "off"), (50, "on"), (40, "unavailable"), (39, "on")], "person.alex": [(600, "Work"), (55, "not_home"), (45, "home")], "binary_sensor.front": [(600, "off"), (46, "on"), (44, "off"), (43, "on"), (42, "off")]}
    assert house("what changed in the last hour?") == f"In the last hour: Study Light went on {_clock(50)}; Alex Example got home {_clock(45)}; Front Door closed {_clock(42)} (it changed 4 times)."
    assert house("what's changed in the last 10 minutes?") == "Nothing I can see in the last 10 minutes: nothing switched or opened, and nobody came or went."
    assert "Study Light" in str(house("what happened 50 minutes ago?"))


def test_someone_in_the_kitchen(house: Any) -> None:
    house.past.kept["binary_sensor.kitchen_motion"] = [(600, "off"), (62, "on"), (61, "off"), (60, "on"), (59, "off")]
    assert house("was anyone in the kitchen an hour ago?") == f"Yes, there was movement in the kitchen {_clock(62)}."
    assert str(house("was anyone in the kitchen 5 hours ago?")).startswith("No, nothing moved in the kitchen around")
    assert house("was anyone in the study an hour ago?") == "I can't tell: there's no motion or presence sensor in the study."
    seen = back_then.movement(house.siris, "Kitchen", _ago(300), _ago(0))
    assert seen["times"] == 1 and seen["known"]


def test_lights_left_on(house: Any) -> None:
    house.past.kept |= {"light.study": [(600, "on")], "light.kitchen": [(600, "off"), (100, "on"), (70, "off")]}
    rows = back_then.lights_through(house.siris, _ago(300), _ago(0))
    assert [(r["name"], r["minutes"], r["all"]) for r in rows] == [("Study Light", 300, True), ("Kitchen Light", 30, False)]


# ---- the heating ----

def _heated(house: Any, on: bool = False) -> None:
    """Twice before: 2 degrees in an hour."""
    house.past.kept["switch.heater"] = [(9000, "off"), (4000, "on"), (3940, "off"), (2000, "on"), (1940, "off"), *([(30, "on")] if on else [])]
    house.past.kept["sensor.study_temperature"] = [(9000, "16"), (3940, "18"), (3000, "16"), (1940, "18"), (1000, "17"), *([(5, "18")] if on else [])]
    house.rows["switch.heater"]["state"] = "on" if on else "off"


def test_how_long_to_warm_up(house: Any) -> None:
    assert "I've only seen no long spells" in str(house("how long does it take to heat the study?"))
    _heated(house)
    said = str(house("how long will it take to heat the study to 21?"))
    assert said.startswith("About 1 hour 30 min to get to 21, once the Space Heater is on: it's 18 °C in the study.") and "about 2° an hour" in said
    assert "already there" in str(house("when will the study be 17?"))
    _heated(house, on=True)
    assert str(house("when will the study get to 20?")).startswith("In about 1 hour: it's 18 °C in the study and heading for 20.")
    assert house("how long does it take to heat the lounge?") == "I can't tell: Home Assistant has no heater set in the lounge. Put it in that room there and I'll work it out."


def test_is_it_doing_anything(house: Any) -> None:
    _heated(house, on=True)
    assert house("is the heater working?") == f"Yes: it's on since {_clock(30).removeprefix('at ')}, and the Study has gone from 17 to 18 °C."
    house.past.kept["sensor.study_temperature"][-1] = (5, "17")
    house.rows["sensor.study_temperature"]["state"] = "17"
    said = str(house("is the heater doing anything?"))
    assert said.startswith("It doesn't look like it") and "It usually gains 2° an hour" in said
    _heated(house)
    assert house("is the heater working?") == "The Space Heater is off. It's 17 °C in the Study."


def test_why_its_cold(house: Any) -> None:
    _heated(house)
    said = str(house("why is the study so cold?"))
    assert said.startswith("It's 18 °C in the study, 3° cooler than the other rooms. The Study Window is open, and it's 9 outside; the Space Heater is off")
    house.rows["sensor.study_temperature"]["state"] = "23"
    assert "so it isn't really cold" in str(house("why is it so cold in the study?"))
    assert "no temperature sensor in the kitchen" in str(house("why is the kitchen so cold?"))
    assert house("why is the ocean so cold?") is None


def test_on_until_its_warm(house: Any) -> None:
    for said in ("leave the heater on until the study is 21", "turn the heater on until it's 21", "heat the study to 21", "keep the space heater on until it gets to 21 degrees"):
        found = quick.plan(house.siris, said)
        assert isinstance(found, later.Several), said
        assert [s.tool for s in found.steps] == ["home_assistant_call_service", "when_happens", "do_later"], said
        assert found.steps[1].arguments["entities"] == ["sensor.study_temperature"] and found.steps[1].arguments["above"] == 21
        assert found.reply == "Done, the Space Heater is on. It goes off when the Study gets to 21°, or in 3 hours if it hasn't by then. It's 18 now."
    house.rows["switch.heater"]["state"] = "on"
    found = quick.plan(house.siris, "leave the heater on until the study is 21")
    assert [s.tool for s in found.steps] == ["when_happens", "do_later"]
    house.rows["sensor.study_temperature"]["state"] = "22"
    assert quick.plan(house.siris, "leave the heater on until the study is 21").reply == "It's already 22 °C in the Study, so I've left the Space Heater on."
    assert not isinstance(quick.plan(house.siris, "leave the heater on until the study is 45"), later.Several)


# ---- what was sent, power, Plex ----

def test_that_notification(house: Any) -> None:
    assert "I haven't sent you anything" in str(house("what was that notification?"))
    sent.note(house.siris, "Bins", "Recycling goes out tonight.", "pushed", _ago(20))
    sent.note(house.siris, None, "The washing has finished.", "held", _ago(10))
    assert house("what was that notification?") == f"The last thing I sent was {_clock(10)}: \"The washing has finished.\" I held that one instead of buzzing your phone. If it was something else, it came from another app."
    assert str(house("what notifications have I had lately?")).startswith(f"2 in the last two days, newest first. {_clock(10).capitalize()}: \"The washing")
    for n in range(40):
        sent.note(house.siris, "x", str(n), "pushed")
    assert len(sent.lately(house.siris)) == sent.MOST


def test_everything_sent_is_noted(house: Any) -> None:
    from app.notify.routing import RoutedNotifyClient

    class _Inner:
        def send(self, *a: Any, **k: Any) -> None:
            pass

    assert RoutedNotifyClient(_Inner(), house.siris).send("Water under the sink", title="Leak", priority="urgent") == "pushed"  # type: ignore[arg-type]
    assert sent.lately(house.siris)[0]["title"] == "Leak"


def test_power_against_usual(house: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 12, 9, 1, 0, tzinfo=UTC)   # noon in Melbourne
    meter = {"entity_id": "sensor.dryer", "name": "Dryer", "scale": 1.0}
    monkeypatch.setattr(energy, "sensors", lambda s: {"energy": [meter], "power": []})
    midnight, points, total = datetime(2026, 12, 9, tzinfo=ZONE), [], 0.0
    for day in range(5, -1, -1):
        for hour in range(24):
            at = (midnight - timedelta(days=day) + timedelta(hours=hour)).astimezone(UTC)
            if at <= now:
                total += 0.5 if day == 0 else 0.1
                points.append((at + timedelta(minutes=30), f"{total:.2f}"))
    monkeypatch.setattr(house.siris._home_assistant_client, "get_history_many", lambda ids, a, b=None: {"sensor.dryer": [p for p in points if p[0] >= a]})  # noqa: SLF001
    got = energy.against_usual(house.siris, now)
    assert got["days"] >= 2 and got["kwh"] == pytest.approx(1.2, abs=0.11) and got["kwh_now"] == pytest.approx(6, abs=0.6) and got["devices"][0]["name"] == "Dryer"
    house.siris.tools._tools["energy_report"] = _Gives("energy_report", {"kwh": 6, "usual": got})  # noqa: SLF001
    said = str(house("why is the power use so high today?"))
    assert said.startswith("It's up: ") and "Most of the extra: Dryer" in said
    house.siris.tools._tools["energy_report"].gives = {"kwh": 6, "usual": {"kwh_now": 6, "kwh": 6.1, "days": 5, "devices": []}}  # noqa: SLF001
    assert house("are we using more power than usual?") == "It isn't high: 6 kWh so far today, against 6.1 kWh by this time on a usual day."


def test_plex(house: Any) -> None:
    tools = house.siris.tools._tools  # noqa: SLF001
    plex = tools["tautulli_current_activity"] = _Gives("tautulli_current_activity", [{"title": "Dune", "player": "Lounge TV", "decision": "transcode", "speed": 0.6}])
    tools["system_info"] = _Gives("system_info", {"cpu_percent": 97})
    assert str(house("why is plex buffering?")).startswith("The server can't convert Dune on Lounge TV fast enough: it's at 0.6x, and needs 1x to keep up. The server's processor is at 97%.")
    plex.gives = [{"title": "Dune", "decision": "direct play"}]
    assert "points to the player's Wi-Fi" in str(house("why is plex so slow?"))
    plex.gives = []
    assert str(house("why does plex keep buffering?")).startswith("Nothing is playing on Plex right now")
