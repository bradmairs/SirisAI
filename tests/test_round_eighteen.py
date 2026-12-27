"""NEXT_VERSION: weather by the hour, schedules you can pause, skip and move, and being told something every day."""

from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.cortex import instant, outside
from app.plugins.base import ConfirmationRequired
from app.plugins.builtin.weather import WeatherElsewhereTool, WeatherForecastTool, WeatherHoursTool
from app.weather.client import WeatherClient
from tests.test_round_nine import _house

NOON = datetime(2026, 12, 9, 10, 20)   # a Wednesday


class _Hours:
    """`change` puts something in some hours: {(day, hour): {...}}."""

    def __init__(self, change: Any = lambda day, hour: {}) -> None:
        self.change, self.asked = change, []   # type: ignore[var-annotated]

    def hourly(self, days: int = 2, past_days: int = 0, timezone: str = "auto") -> dict[str, Any]:
        self.asked.append((days, past_days))
        first = datetime(NOON.year, NOON.month, NOON.day)
        hours = []
        for d in range(-past_days, days):
            for h in range(24):
                at = first + timedelta(days=d, hours=h)
                hours.append({"time": at.strftime("%Y-%m-%dT%H:%M"), "temperature_c": 12 + (10 - abs(14 - h)) * (h > 4), "rain_chance_percent": 5, "rain_mm": 0, "conditions": "clear sky",
                              "uv_index": max(0, 9 - 1.5 * abs(13 - h)), "wind_kmh": 12, **self.change(d, h)})
        sun = [{"date": (first + timedelta(days=d)).date().isoformat(), "sunrise": f"{(first + timedelta(days=d)).date()}T05:55", "sunset": f"{(first + timedelta(days=d)).date()}T20:35"} for d in range(-past_days, days)]
        return {"latitude": 1, "longitude": 2, "hours": hours, "sun": sun}


@pytest.fixture
def out(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> Any:
    siris, _ = _house()
    monkeypatch.setattr(outside, "_now", lambda s: NOON.replace(tzinfo=UTC))

    def ask(said: str, change: Any = lambda day, hour: {}) -> str | None:
        siris.tools._tools["weather_hours"] = WeatherHoursTool(_Hours(change))  # type: ignore[arg-type,index]  # noqa: SLF001
        found = instant.match(siris, said)
        return instant.answer(siris, found, lambda n, a: siris.run_tool(n, a))[0] if found else None

    yield ask
    for name in ("weather_hours", "weather_elsewhere"):
        siris.tools._tools.pop(name, None)  # type: ignore[attr-defined]  # noqa: SLF001


def _rain(day: int, *hours: int, chance: int = 70) -> Any:
    return lambda d, h: {"rain_chance_percent": chance, "rain_mm": 1.5, "conditions": "moderate rain"} if d == day and h in hours else {}


@pytest.mark.parametrize(("said", "change", "answer"), [
    ("what time will it rain?", _rain(0, 15, 16), "Around 3 pm: 70% chance."),
    ("when is it going to rain", _rain(1, 9), "Around 9 am tomorrow: 70% chance."),
    ("when will it rain tomorrow?", _rain(0, 15), "No rain in sight tomorrow."),
    ("what time will it rain", lambda d, h: {"rain_chance_percent": 35} if (d, h) == (0, 15) else {}, "It may not rain in the next two days. The most likely time is 3 pm, at 35%."),
    ("when will it stop raining?", _rain(0, 10, 11, 12), "It should ease around 1 pm."),
    ("when will it stop raining?", _rain(0, 20), "It isn't forecast to be raining now, or in the next hour."),
    ("will it rain this afternoon?", _rain(0, 15), "Yes, probably: up to 70% around 3 pm this afternoon."),
    ("do I need an umbrella this evening?", _rain(0, 15), "Unlikely: next to no chance this evening."),
    ("should I bring the washing in?", _rain(0, 15), "Not yet, but have it in by 3 pm: 70% chance of rain then."),
    ("should I bring the washing in?", _rain(0, 11), "Yes, soon: there's a 70% chance of rain at 11 am."),
    ("will it rain tonight", _rain(1, 2), "Yes, probably: up to 70% around 2 am tonight."),
])
def test_rain(out: Any, said: str, change: Any, answer: str) -> None:
    assert out(said, change) == answer


def test_the_washing(out: Any) -> None:
    assert out("should I hang the washing out?") == "Yes, it's dry until about 9 pm today, with up to 22 °C and light wind."
    assert out("can I put the washing out", _rain(0, 11, 12, 13, 14, 15, 16, 17, 18, 19)) == "I wouldn't today: rain is possible from 11 am (70%). Tomorrow looks better: dry for 15 hours from 6 am."
    assert str(out("is tomorrow a good day to dry the washing", _rain(1, 14))).startswith("Yes, it's dry until about 2 pm tomorrow")


def test_a_good_time_for_something(out: Any) -> None:
    assert out("is it a good day to mow the lawn?", _rain(0, 16, 17)) == "Yes. 10 am to 4 pm is best today: dry, 18 to 22 °C. The UV gets to 9, so cover up."
    assert out("when's the best time to go for a walk tomorrow?", lambda d, h: {"temperature_c": 38} if h >= 11 else {}) == "6 am to 11 am is best tomorrow: dry, 14 to 18 °C. The UV gets to 4, so cover up."
    assert out("is it a good day for a bbq", lambda d, h: {"rain_chance_percent": 80, "rain_mm": 2}) == "Not really today: rain is likely."


@pytest.mark.parametrize(("said", "answer"), [
    ("will it be cold tonight?", "Not really: down to 12 °C around 12 am tonight."),
    ("how cold will it get tonight", "Down to 12 °C around 12 am tonight."),
    ("is it going to be hot tomorrow?", "Not really: up to 22 °C around 2 pm tomorrow."),
    ("will it be windy on Friday", "Not really: up to 12 km/h around 7 am on Friday."),
    ("what will the temperature be at 3pm?", "About 21 °C at 3 pm, clear sky."),
    ("what's the weather at 7 tomorrow", "About 15 °C at 7 am tomorrow, clear sky."),
    ("what's the overnight low", "Down to 12 °C around 12 am tonight."),
    ("is it windy tomorrow?", "Not really: up to 12 km/h around 7 am tomorrow."),
    ("what's the weather in 3 hours", "About 21 °C at 1 pm, clear sky."),
    ("what's the uv today?", "It's 4 now, moderate. It gets to 9, very high, around 1 pm. Cover up until 6 pm."),
    ("do I need sunscreen tomorrow", "Yes. The UV gets to 9, very high, around 1 pm tomorrow. Cover up from 9 am to 6 pm."),
])
def test_how_it_will_be(out: Any, said: str, answer: str | None) -> None:
    found = out(said)
    assert found == answer if answer else found


def test_the_week_and_yesterday(out: Any) -> None:
    warm = lambda d, h: {"temperature_c": 35 if h == 15 else 20} if d == 2 else {"temperature_c": 18} if d == -1 else {}  # noqa: E731
    assert out("what's the hottest day this week?", warm) == "Friday, with a top of 35 °C."
    assert out("which day is the wettest", _rain(3, 9, 10)) == "Saturday, with 70% chance of rain and about 3 mm."
    assert out("is it colder than yesterday?", warm) == "No, 4 degrees warmer: a top of 22 °C today and 18 yesterday."
    assert out("will tomorrow be hotter than today", lambda d, h: {"temperature_c": 30} if d == 1 else {}) == "Yes, 8 degrees warmer: a top of 30 °C tomorrow and 22 today."


def _elsewhere(places: list[dict[str, Any]]) -> tuple[WeatherClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if "geocoding" in request.url.host:
            return httpx.Response(200, json={"results": places})
        if "current" in request.url.params:
            return httpx.Response(200, json={"current": {"temperature_2m": 24.4, "relative_humidity_2m": 60, "weather_code": 1, "wind_speed_10m": 9, "precipitation": 0}})
        days = [(date(2026, 12, 9) + timedelta(days=i)).isoformat() for i in range(3)]
        return httpx.Response(200, json={"daily": {"time": days, "weather_code": [1, 61, 1], "temperature_2m_max": [27, 21, 25], "temperature_2m_min": [17, 15, 16], "precipitation_sum": [0, 4, 0],
                                                   "precipitation_probability_max": [5, 65, 10], "uv_index_max": [9, 5, 9]}})

    return WeatherClient("https://api.open-meteo.com", -37.8, 144.9, transport=httpx.MockTransport(handler)), seen


def test_somewhere_else(client: TestClient) -> None:
    siris, _ = _house()
    weather, seen = _elsewhere([{"name": "Newcastle", "admin1": "England", "country": "United Kingdom", "latitude": 54.97, "longitude": -1.61, "population": 192382},
                                {"name": "Newcastle", "admin1": "New South Wales", "country": "Australia", "latitude": -32.92, "longitude": 151.78, "population": 322278}])
    siris.tools._tools["weather_elsewhere"] = WeatherElsewhereTool(weather)  # type: ignore[index]  # noqa: SLF001

    def ask(said: str) -> str | None:
        found = instant.match(siris, said)
        return instant.answer(siris, found, lambda n, a: siris.run_tool(n, a))[0] if found and found.calls and found.calls[0][0] == "weather_elsewhere" else None

    try:
        assert ask("what's the weather in Newcastle?") == "It's 24 °C and mainly clear in Newcastle. Today's top is 27."
        assert seen[-1].url.params["latitude"] == "-32.92"   # the near one
        assert "-37.8" not in str(seen[0].url)   # where home is isn't sent with the name
        assert ask("will it rain in Newcastle tomorrow") == "Yes, probably: 65% chance in Newcastle tomorrow."
        assert ask("how hot is it in the lounge") is None and ask("what's the weather in the morning") is None
        assert WeatherElsewhereTool(_elsewhere([])[0]).run("Nowhereville") == {}
    finally:
        siris.tools._tools.pop("weather_elsewhere", None)  # type: ignore[attr-defined]  # noqa: SLF001
    assert WeatherForecastTool.name == "weather_forecast"


# ---- what happens at set times ----

HEAT = "Turn the Hallway Heater on every weekday at 6:00 am"
PORCH = "Turn the Kitchen Light on every day half an hour before sunset"
LATE = "Turn the Lounge Lamp off every day at 12:00 am"


@pytest.fixture
def home(client: TestClient) -> Any:
    from app.cortex import plans, schedules
    from app.plugins.builtin.home_assistant import HomeAssistantDeleteAutomationTool
    from app.plugins.builtin.later import ScheduleChangeTool, ScheduleMoveTool

    siris, ha = _house()
    ha.configs = {}
    for number, name, at in (("31", HEAT, "06:00:00"), ("32", PORCH, None), ("33", LATE, "00:00:00")):
        ha.rows.append({"entity_id": f"automation.a{number}", "state": "on", "attributes": {"id": number, "friendly_name": name}})
        ha.configs[number] = {"id": number, "alias": name, "description": "kept", "triggers": [{"trigger": "time", "at": at} if at else {"trigger": "sun", "event": "sunset", "offset": "-00:30:00"}],
                              "conditions": [{"condition": "time", "weekday": ["mon"]}], "actions": [{"action": "climate.turn_on", "target": {"entity_id": "climate.hallway"}}], "mode": "single"}
    ha.get_automation = lambda i: dict(ha.configs[i])

    def save(i: str, config: dict[str, Any]) -> dict[str, Any]:
        ha.configs[i] = config
        next(r for r in ha.rows if r["attributes"].get("id") == i)["attributes"]["friendly_name"] = config["alias"]
        return {"result": "ok"}

    ha.save_automation = save
    plain = ha.call_service

    def call(domain: str, service: str, entity_id: Any = None, **data: Any) -> Any:
        if domain == "automation":
            ha.sent.append((domain, service, entity_id, data))
            ha.get_state(entity_id)["state"] = "on" if service == "turn_on" else "off"
            return []
        return plain(domain, service, entity_id, **data)

    ha.call_service = call
    for tool in (ScheduleChangeTool(siris), ScheduleMoveTool(siris), HomeAssistantDeleteAutomationTool(ha)):
        siris.tools._tools[tool.name] = tool  # noqa: SLF001
    siris.state.set(plans.KEY, [{"id": i, "what": w, "at": "2026-12-01T00:00:00+00:00"} for i, w in (("31", HEAT), ("32", PORCH), ("33", LATE))])
    siris.state.set(schedules.SKIPS, [])
    yield siris, ha
    siris.state.set(plans.KEY, [])
    siris.state.set(schedules.SKIPS, [])
    for r in siris.reminders.list_pending():
        siris.reminders.cancel(r["id"])


def _state(ha: Any, number: str) -> str:
    return str(ha.get_state(f"automation.a{number}")["state"])


@pytest.mark.parametrize(("said", "trigger", "days", "name"), [
    ("turn the kitchen light on at 6am on weekdays", {"platform": "time", "at": "06:00:00"}, 5, "every weekday at 6:00 am"),
    ("on mondays and thursdays at 7pm turn on the kitchen light", {"platform": "time", "at": "19:00:00"}, 2, "every Monday and Thursday at 7:00 pm"),
    ("turn the kitchen light on half an hour before sunset every day", {"platform": "sun", "event": "sunset", "offset": "-00:30:00"}, 0, "every day half an hour before sunset"),
    ("every weekend 90 minutes after sunrise turn off the kitchen light", {"platform": "sun", "event": "sunrise", "offset": "+01:30:00"}, 2, "every weekend 90 minutes after sunrise"),
    ("always turn off the kitchen light at midnight", {"platform": "time", "at": "00:00:00"}, 0, "every day at 12:00 am"),
    ("turn off the kitchen light at 11 at night every day", {"platform": "time", "at": "23:00:00"}, 0, "every day at 11:00 pm"),
])
def test_other_ways_to_set_one_up(home: Any, said: str, trigger: dict[str, Any], days: int, name: str) -> None:
    from app.cortex import quick

    found = quick.plan(home[0], said)
    assert found is not None and found.tool == "home_assistant_create_automation", (said, found)  # type: ignore[union-attr]
    a = found.arguments  # type: ignore[union-attr]
    assert a["trigger"] == [trigger] and a["alias"].endswith(name) and len((a.get("condition") or [{"weekday": []}])[0]["weekday"]) == days


@pytest.mark.parametrize("said", ["turn on the kitchen light on monday at 7pm", "turn on the kitchen light at 7pm", "always unlock the front door at 6pm", "every day turn on the kitchen light"])
def test_not_a_standing_one(home: Any, said: str) -> None:
    from app.cortex import quick

    found = quick.plan(home[0], said)
    assert getattr(found, "tool", None) != "home_assistant_create_automation"


def _do(siris: Any, said: str) -> str:
    from app.cortex import quick

    found = quick.plan(siris, said)
    assert found is not None and hasattr(found, "tool"), (said, found)
    done = siris.run_tool(found.tool, found.arguments, confirmed=True)
    return str(found.reply or done["message"])


def test_pause_and_start_again(home: Any) -> None:
    siris, ha = home
    assert _do(siris, "pause the hallway heater schedule") == "Okay, that's paused until you say to start it again: turn the Hallway Heater on."
    assert _state(ha, "31") == "off"
    assert _do(siris, "resume the hallway heater schedule").startswith("Okay, that's on again") and _state(ha, "31") == "on"
    assert _state(ha, "32") == "on"


def test_skip_a_day_and_it_comes_back(home: Any) -> None:
    from app.cortex import plans, schedules

    siris, ha = home
    sunday = datetime(2026, 12, 6, 2, tzinfo=UTC)
    zone = schedules.clock.get_zone(siris.settings.timezone)
    monday = date(2026, 12, 7)
    said = schedules.skip(siris, "31", monday, sunday)
    assert said["message"] == "Okay, I'll skip it tomorrow: turn the Hallway Heater on. It carries on after that." and _state(ha, "31") == "on"
    start = datetime(2026, 12, 7, tzinfo=zone)
    assert schedules.check(siris, start - timedelta(minutes=1)) == 0
    assert schedules.check(siris, start + timedelta(seconds=20)) == 1 and _state(ha, "31") == "off"
    # Home Assistant is away when the day ends, for hours: it's still switched back on.
    good, ha.list_states = ha.list_states, lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down"))
    with pytest.raises(RuntimeError):
        schedules.check(siris, start + timedelta(days=1, seconds=5))
    ha.list_states = good
    assert schedules.check(siris, start + timedelta(days=1, hours=9)) == 1 and _state(ha, "31") == "on" and schedules.skipping(siris) == {}
    assert schedules.skip(siris, "31", date(2026, 12, 12), sunday)["message"] == "It doesn't run on Saturday: it's every weekday."
    assert "already run" in schedules.skip(siris, "31", monday, start + timedelta(hours=8))["message"]
    assert [e["on"] for e in plans.every(siris)] == [True, True, True]


def test_one_at_midnight_is_switched_well_before(home: Any) -> None:
    from app.cortex import schedules

    siris, ha = home
    zone = schedules.clock.get_zone(siris.settings.timezone)
    night = datetime(2026, 12, 8, tzinfo=zone)
    schedules.skip(siris, "33", date(2026, 12, 8), night - timedelta(hours=10))
    assert schedules.check(siris, night - timedelta(hours=5)) == 1 and _state(ha, "33") == "off"
    assert schedules.check(siris, night + timedelta(hours=1)) == 0 and schedules.check(siris, night + timedelta(hours=7)) == 1 and _state(ha, "33") == "on"


def test_what_you_do_by_hand_stands(home: Any) -> None:
    from app.cortex import plans, schedules

    siris, ha = home
    zone = schedules.clock.get_zone(siris.settings.timezone)
    day = datetime(2026, 12, 7, tzinfo=zone)
    schedules.skip(siris, "31", date(2026, 12, 7), day - timedelta(hours=5))
    ha.get_state("automation.a31")["state"] = "off"   # paused in Home Assistant before the day came
    assert schedules.check(siris, day + timedelta(minutes=1)) == 0 and schedules.skipping(siris) == {}
    assert schedules.check(siris, day + timedelta(days=2)) == 0 and _state(ha, "31") == "off"
    ha.get_state("automation.a31")["state"] = "on"
    schedules.skip(siris, "31", date(2026, 12, 7), day - timedelta(hours=5))
    plans.switch(siris, "every:31", False, "test")
    assert schedules.skipping(siris) == {} and _state(ha, "31") == "off"


def test_skipping_by_voice_shows_and_can_be_taken_back(home: Any) -> None:
    from app.cortex import plans, quick, schedules

    siris, _ = home
    assert _do(siris, "skip the kitchen light tomorrow").startswith("Okay, I'll skip it tomorrow")
    assert "(skipping tomorrow)" in plans.said(plans.everything(siris))
    assert _do(siris, "don't skip the kitchen light tomorrow").startswith("Okay, it'll run as usual") and schedules.skipping(siris) == {}
    assert _do(siris, "don't turn on the kitchen light tomorrow").startswith("Okay, I'll skip it tomorrow")
    assert getattr(quick.plan(siris, "skip this song"), "tool", None) != "schedule_change"
    assert getattr(quick.plan(siris, "turn off the hallway heater"), "tool", None) != "schedule_change"


def test_another_time(home: Any) -> None:
    from app.cortex import plans, quick

    siris, ha = home
    found = quick.plan(siris, "change the hallway heater schedule to 6:30")
    assert found.tool == "schedule_move" and found.arguments["at"] == "06:30"  # type: ignore[union-attr]
    with pytest.raises(ConfirmationRequired):
        siris.run_tool(found.tool, found.arguments)  # type: ignore[union-attr]
    from app.voice.confirmations import describe_call

    assert describe_call(found.tool, found.arguments) == "turn the Hallway Heater on at 6:30 am instead of 6:00 am, every weekday"  # type: ignore[union-attr]
    assert _do(siris, "change the hallway heater schedule to 6:30") == "Done, it's at 6:30 am now: turn the Hallway Heater on."
    kept = ha.configs["31"]
    assert kept["triggers"] == [{"trigger": "time", "at": "06:30:00"}] and kept["alias"].endswith("every weekday at 6:30 am")
    assert kept["conditions"] and kept["actions"] and kept["description"] == "kept" and "id" not in kept
    assert plans.every(siris)[0]["what"].endswith("at 6:30 am")
    assert getattr(quick.plan(siris, "set the hallway heater to 21"), "tool", None) != "schedule_move"
    with pytest.raises(ValueError, match="set time"):
        siris.run_tool("schedule_move", {"automation_id": "32", "at": "07:00"}, confirmed=True)
    with pytest.raises(ValueError, match="I set up"):
        siris.run_tool("schedule_change", {"action": "pause", "automation_id": "999"})


# ---- told something at a set time ----

def test_told_the_weather_every_morning(home: Any) -> None:
    from app.core import scheduler
    from app.cortex import quick, schedules
    from tests.test_six_467 import _Fixed

    siris, _ = home
    today = schedules.datetime.now(schedules.clock.get_zone(siris.settings.timezone)).date()
    days = [{"date": (today + timedelta(days=i)).isoformat(), "weekday": f"{today + timedelta(days=i):%A}", "conditions": "clear sky", "high_c": 26, "low_c": 14, "rain_chance_percent": 5, "rain_mm": 0} for i in range(3)]
    old = {n: siris.tools._tools.get(n) for n in ("weather_forecast", "weather_current")}  # noqa: SLF001
    siris.tools._tools["weather_forecast"] = _Fixed("weather_forecast", days)  # noqa: SLF001
    siris.tools._tools["weather_current"] = _Fixed("weather_current", {"temperature_c": 18, "conditions": "clear sky"})  # noqa: SLF001
    try:
        found = quick.plan(siris, "tell me the weather every weekday at 7am")
        assert found.tool == "set_reminder" and found.arguments["message"] == "Tell you: what's the weather"  # type: ignore[union-attr]
        assert found.reply.startswith("Okay, I'll tell you the weather every weekday at 7:00 am")  # type: ignore[union-attr]
        asked = quick.plan(siris, "every morning at 7 tell me if it's going to rain")
        assert asked.arguments["message"].startswith("Tell you if: ")  # type: ignore[union-attr]
        assert quick.plan(siris, "tell me my bank balance every day at 7am") is None   # money doesn't go out in a notification
        said = schedules.due(siris, "Tell you: what's the weather")
        assert said and "18" in said
        assert schedules.due(siris, asked.arguments["message"]) is None   # type: ignore[union-attr]  # it isn't going to
        days[0]["rain_chance_percent"] = 80
        assert "80%" in str(schedules.due(siris, asked.arguments["message"]))  # type: ignore[union-attr]
        assert schedules.due(siris, "Bins") == "Bins"
        siris.run_tool(found.tool, found.arguments)  # type: ignore[union-attr]
        sent: list[str] = []
        siris._notify_client, before = type("N", (), {"send": lambda self, m, **k: sent.append(m)})(), siris._notify_client  # noqa: SLF001
        try:
            assert scheduler.deliver_due_reminders(siris, datetime.now(UTC) + timedelta(days=5)) >= 1
        finally:
            siris._notify_client = before  # noqa: SLF001
        assert any("18" in m for m in sent) and any(r["message"].startswith("Tell you: ") for r in siris.reminders.list_pending())
        assert _do(siris, "stop telling me the weather every weekday") == "Okay, I won't tell you that any more."
    finally:
        for n, t in old.items():
            siris.tools._tools.pop(n, None) if t is None else siris.tools._tools.__setitem__(n, t)  # noqa: SLF001


# ---- small ones ----

def test_when_am_i_free(home: Any) -> None:
    from tests.test_six_467 import _Fixed

    siris, _ = home
    zone = instant.clock.get_zone(siris.settings.timezone)
    day = (datetime.now(zone) + timedelta(days=1)).date()
    at = lambda h, m=0: datetime(day.year, day.month, day.day, h, m, tzinfo=zone).isoformat()  # noqa: E731
    rows = [{"summary": "Stand-up", "start": at(9), "end": at(9, 30)}, {"summary": "Dentist", "start": at(14), "end": at(15)}]
    was = siris.tools._tools.get("calendar_check_conflicts")  # noqa: SLF001

    def ask() -> str:
        found = instant.match(siris, "when am I free tomorrow?")
        assert found is not None
        return instant.answer(siris, found, lambda n, a: siris.run_tool(n, a))[0] or ""

    try:
        siris.tools._tools["calendar_check_conflicts"] = _Fixed("calendar_check_conflicts", rows)  # noqa: SLF001
        assert ask().startswith("Tomorrow you're free until 9 am, 9:30 am to 2 pm and from 3 pm on.")
        siris.tools._tools["calendar_check_conflicts"] = _Fixed("calendar_check_conflicts", [])  # noqa: SLF001
        assert ask().startswith("Nothing in your calendar tomorrow, so whenever you like.")
    finally:
        siris.tools._tools.pop("calendar_check_conflicts", None) if was is None else siris.tools._tools.__setitem__("calendar_check_conflicts", was)  # noqa: SLF001


def test_a_timer_for_something(home: Any) -> None:
    from app.cortex import quick

    found = quick.plan(home[0], "set a timer for the pasta for 9 minutes")
    assert found.tool == "set_reminder" and found.arguments == {"message": "Pasta timer finished", "in_minutes": 9.0}  # type: ignore[union-attr]


def test_a_guest_cant_hear_or_change_the_schedules(home: Any) -> None:
    from app.core import guest

    siris, _ = home
    guest.set_mode(siris, True, 1)
    try:
        assert {"planned_actions", "cancel_planned_action", "schedule_change", "schedule_move"} <= siris._guest_hidden_tools()  # noqa: SLF001
        assert instant.match(siris, "what's planned?") is None
    finally:
        guest.set_mode(siris, False)
