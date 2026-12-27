"""NEXT_VERSION: your health over time, the gym, tasks, meetings, the servers, SirisAI itself, the rooms and people, without the model."""

from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.cortex import agenda, instant, later, machines, mine, quick, rooms, trends
from app.health import gym, gym_sessions
from app.household import loans
from app.plugins.base import Tool, ToolPermission
from tests.test_round_twenty import _state
from tests.test_round_twenty import home as home  # noqa: F401 - the fixture

ZONE = ZoneInfo("Australia/Melbourne")
NOW = datetime(2026, 12, 9, 10, 0, tzinfo=ZONE)   # a Wednesday
TODAY = NOW.date()


class _Gives(Tool):
    description = "x"
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def __init__(self, name: str, gives: Any) -> None:
        self.name, self.gives, self.asked = name, gives, []  # type: ignore[var-annotated]

    def run(self, **kwargs: Any) -> Any:
        self.asked.append(kwargs)
        found = self.gives(**kwargs) if callable(self.gives) else self.gives
        if isinstance(found, Exception):
            raise found
        return found


class _Health:
    def __init__(self) -> None:
        self.kept: dict[str, dict[str, float]] = {}

    def series(self, metric: str, since: str, user_id: str | None = None) -> list[tuple[str, float]]:
        return sorted((d, v) for d, v in self.kept.get(metric, {}).items() if d >= since)

    def fill(self, metric: str, values: dict[int, float]) -> None:
        self.kept[metric] = {(TODAY - timedelta(days=n)).isoformat(): v for n, v in values.items()}


@pytest.fixture
def ask(home: Any, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    monkeypatch.setattr(home.settings, "timezone", "Australia/Melbourne")
    instant._all_shapes()   # noqa: SLF001 - loads the modules that copy `_now`, so they don't keep the one below
    for module in (instant, mine, trends, agenda, machines, rooms):
        monkeypatch.setattr(module, "_now", lambda s: NOW)
    monkeypatch.setattr(home, "health", _Health())

    def give(name: str, gives: Any) -> _Gives:
        home.tools._tools[name] = tool = _Gives(name, gives)  # noqa: SLF001
        return tool

    def say(said: str) -> str | None:
        found = instant.match(home, said)
        return instant.answer(home, found, lambda n, a: home.tools.get(n).run(**a))[0] if found else None

    for name in ("health_history", "health_goals", "health_overview", "gym_sessions", "gym_progress"):
        give(name, [] if name == "health_goals" else {})
    say.give, say.siris, say.health = give, home, home.health  # type: ignore[attr-defined]
    return say


# ---- health over time ----

def test_a_stretch_of_sleep(ask: Any) -> None:
    ask.health.fill("sleep_hours", {0: 7.0, 1: 6.5, 2: 8.25, **{n: 7.0 for n in range(3, 40)}})
    assert ask("how did I sleep this week?") == "This week you averaged 7 h 15 min a night, from 6 h 30 min (yesterday) to 8 h 15 min (Monday). Your usual is 7 h."
    assert ask("what was my best sleep this week?") == "8 h 15 min, 2 days ago, on Monday 7 December. That's the best this week."
    assert ask("what was my worst sleep this month?") == "6 h 30 min, the night before yesterday. That's the worst this month."
    assert ask("how many nights did I sleep less than 7 hours this month?") == "1 night this month with under 7 hours' sleep, out of the 9 I have."


def test_steps_leave_today_out_of_an_average(ask: Any) -> None:
    ask.health.fill("steps", {0: 900, 1: 12000, 2: 8000})
    assert ask("what's my average steps this week?") == "This week your steps averaged 10,000 a day, from 8,000 (Monday) to 12,000 (yesterday). That's over 2 days."
    assert ask("how many steps did I do yesterday?") == "12,000 steps yesterday."
    assert ask("how many days did I walk 10k steps this month?") == "1 day this month with 10,000 or more steps, out of the 3 I have."
    assert ask("what's the most steps I've done in a day?") == "12,000 steps, yesterday. That's the highest in the last year."


@pytest.mark.parametrize(("lately", "before", "said", "lead"), [
    (60, 55, "is my resting heart rate going up?", "Yes: 60 lately, against 55 the month before."), (50, 55, "is my resting heart rate going up?", "No, the other way: 50 lately, against 55 the month before."),
    (50, 55, "is my resting heart rate getting better?", "Yes: "), (55.4, 55, "is my resting heart rate improving?", "No, about the same: "), (50, 55, "how is my resting heart rate trending?", "It's down: ")])
def test_up_or_down(ask: Any, lately: float, before: float, said: str, lead: str) -> None:
    ask.health.fill("resting_heart_rate", {n: lately if n < 14 else before for n in range(45)})
    assert ask(said).startswith(lead)


def test_too_little_to_say(ask: Any) -> None:
    ask.health.fill("heart_rate_variability", {0: 50, 1: 52})
    assert ask("is my hrv going down?") == "I don't have enough HRV yet to say: 2 days lately and 0 days before that."
    assert ask("how did I sleep last week?") == "I have no sleep from Health last week."


def test_this_month_against_last(ask: Any) -> None:
    ask.health.fill("sleep_hours", {n: 7.5 if n < 9 else 6.5 for n in range(45)})
    assert ask("am I sleeping better than last month?") == "Yes: 7 h 30 min a night this month, against 6 h 30 min last month."


def test_weight_since(ask: Any) -> None:
    ask.health.fill("weight_kg", {0: 80.0, 100: 82.4, 160: 84.0})
    assert ask("how much weight have I lost since July?") == "4.0 kg lost since July: 84.0 kg on 2 July, 80.0 kg today."
    assert ask("how much weight have I gained since July?").startswith("The other way: 4.0 kg lost")


def test_a_goal(ask: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    ask.health.fill("steps", {0: 6200})
    assert ask("did I hit my step goal today?") == "You haven't given me a step goal. You've done 6,200 steps today."
    g = {"metric": "steps", "title": "3 million steps", "done": 2_800_000.0, "percent": 93.3, "on_pace": True}
    monkeypatch.setattr("app.health.insights.goals_progress", lambda s: [g])
    ask.give("health_goals", [g])
    assert ask("how close am I to my step goal?") == "3 million steps: 2,800,000 so far, 93.3% of the way and on pace."


# ---- the gym ----

def test_the_gym(ask: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    every = [{"date": "2026-12-07", "title": "Push", "volume": 5200}, {"date": "2026-12-08", "title": "Legs", "volume": 8000}]
    monkeypatch.setattr(gym_sessions, "find", lambda s, a, b: ([r for r in every if a.isoformat() <= r["date"] <= b.isoformat()], "sirisos"))
    assert ask("how many workouts this week?") == "2 workouts this week: Push and Legs. 13,200 kg lifted."
    assert ask("how much did I lift this week?") == "13,200 kg this week, over 2 workouts."
    asked = ask.give("gym_sessions", {"sessions": [{"date": "2026-12-04", "title": "Push", "minutes": 55, "records": ["Bench press 100 kg"], "exercises": [
        {"name": "Bench press", "sets": ["40 kg × 10 (warm-up)", "90 kg × 5", "100 kg × 3 @9"]}, {"name": "Dips", "sets": ["12 reps"]}]}]})
    assert ask("what did I do at the gym on Friday?") == "5 days ago, on Friday 4 December: Push, 55 minutes. Bench press 2 sets, best 100 kg × 3; Dips 1 set. Records: Bench press 100 kg."
    assert asked.asked[0]["since"] == asked.asked[0]["until"] == "2026-12-04"


def test_the_best_lift_and_whats_next(ask: Any) -> None:
    gym.keep(ask.siris, {"lifts": {"Bench Press": {"best": 118, "last": [{"date": "2026-12-04", "e1rm": 112.5, "top": 100}]}, "Back Squat": {"best": 150, "last": []}},
                         "next": {"routine": "PPL", "day": "Legs", "exercises": [{"name": "Squat", "sets": 3, "reps": "5-8", "weight": 120}]}})
    try:
        assert ask("what's my bench press max?") == "Bench Press: about 112.5 kg for one rep, worked out from 100 kg 5 days ago, on Friday 4 December. Your best is 118 kg."
        assert ask("what's my next workout?") == "Next is Legs: Squat 3×5-8 at 120 kg."
        ask.give("health_overview", {"readiness": {"score": 41, "band": "Low", "advice": "Take it easy."}})
        assert ask("should I train today?") == "Your readiness is 41, low. Take it easy. Next is Legs: Squat 3×5-8 at 120 kg."
        assert ask("what's my best friend's name?") is None
    finally:
        ask.siris.state.set(gym._key(), None)  # noqa: SLF001


# ---- tasks ----

TASKS = {"date": "2026-12-09", "overdue": [{"title": "Call the bank", "due": "2026-12-06", "time": None}], "today": [{"title": "Send the report", "due": "2026-12-09", "time": "10:30"}, {"title": "Buy stamps", "due": "2026-12-09", "time": None}],
         "week": [{"title": "Book the car in", "due": "2026-12-11", "time": "09:00"}], "hidden_work": 0}


def test_tasks(ask: Any) -> None:
    ask.give("sirisos_facts", TASKS)
    ask.give("bills_upcoming", [{"due_date": "2026-12-10", "label": "Power $212 due Thu 10 Dec"}, {"due_date": "2027-01-20", "label": "Rego"}])
    assert ask("what's overdue?") == "1 task overdue: Call the bank (3 days late)."
    assert ask("what should I do first?") == "Send the report (at 10:30 am). After that: Call the bank (3 days late) and Buy stamps."   # it's in half an hour
    assert ask("how many tasks do I have?").startswith("4 tasks with a date: 1 overdue, 2 due today and 1 later this week. Call the bank (3 days late), ")
    assert ask("what's due this week?") == "Send the report (at 10:30 am), Buy stamps and Book the car in (Friday at 9 am). Bills: Power $212 due Thu 10 Dec."
    assert ask("what tasks are due tomorrow?") == "Nothing's due tomorrow."
    assert "can only read your tasks" in ask("mark call the bank as done")
    assert ask("add a task to call the plumber").endswith("say \"remind me to call the plumber tomorrow at 9\".")


def test_tasks_with_sirisos_away(ask: Any) -> None:
    ask.give("sirisos_facts", RuntimeError("down"))
    assert ask("what's overdue?") is None   # the model says what's wrong
    ask.give("bills_upcoming", [])
    assert ask("what's due today?") == "Nothing's due today. I couldn't read your tasks."


# ---- the calendar ----

def _event(day: int, start: str, end: str, title: str, *who: str) -> dict[str, Any]:
    on = (TODAY + timedelta(days=day)).isoformat()
    return {"summary": title, "start": f"{on}T{start}:00+11:00", "end": f"{on}T{end}:00+11:00", "attendees": list(who)}


def test_the_week_in_meetings(ask: Any) -> None:
    ask.give("calendar_upcoming_events", [_event(0, "11:00", "12:00", "Design review", "Sam Example", "jo@example.com"), _event(0, "11:30", "12:30", "Clash"), _event(1, "09:00", "09:30", "Standup"),
                                          {"summary": "Public holiday", "start": "2026-12-10", "end": "2026-12-11"}, _event(8, "09:00", "10:00", "Next week")])
    assert ask("what meetings do I have this week?") == "3 things this week, 2 hours in all: Design review today at 11 am, Clash today at 11:30 am and Standup tomorrow at 9 am."
    assert ask("who am I meeting today?") == "Sam Example and jo at 11 am (Design review); Clash at 11:30 am."
    assert ask("how much free time do I have today?") == "6 hours today from now until 5:30 pm. The longest stretch is 12:30 pm to 5:30 pm."
    assert ask("how many meetings do I have on Friday?") == "Nothing with a time in your calendar on Friday."


def test_pay_day(ask: Any) -> None:
    ask.give("sirisos_facts", {"lines": [], "cashflow": {"next_pay": "2026-12-15"}})
    assert ask("when do I get paid?") == "Tuesday 15 December, in 6 days."


# ---- the servers and SirisAI ----

def _box(name: str, state: str = "running", status: str = "Up 3 days (healthy)") -> dict[str, Any]:
    return {"names": [name], "state": state, "status": status}


def test_containers(ask: Any) -> None:
    ask.give("docker_list_containers", [_box("plex"), _box("sonarr", status="Up 2 hours (unhealthy)"), _box("old", "exited", "Exited (0) 3 weeks ago"), _box("db", "exited", "Exited (1) 5 minutes ago"), _box("loop", "restarting", "Restarting (1)")])
    assert ask("which containers are down?") == "Db is stopped with an error; loop is restarting over and over; sonarr is running but unhealthy; old is stopped. The other one is fine."
    ask.give("docker_list_containers", [_box("plex"), _box("sonarr")])
    assert ask("are all my containers running?") == "Yes, all 2 are running."
    assert ask("which containers are down?") == "None: all 2 are running."


def test_the_server_it_runs_on(ask: Any) -> None:
    ask.siris.tools._tools.pop("ssh_server_health", None)  # noqa: SLF001
    ask.give("system_info", {"cpu_percent": 91.0, "memory": {"total_gb": 32.0, "used_gb": 8, "percent_used": 25.0}, "disk": {"/": {"percent_used": 95.2}}, "booted_at": "2026-12-01T03:00:00+00:00"})
    ask.give("docker_usage", [{"name": "ollama", "cpu_percent": 310.0}, {"name": "plex", "cpu_percent": 2.0}])
    ask.give("docker_list_containers", [_box("plex")])
    assert ask("how long has the server been up?") == "The server has been up 7 days, since Tuesday 1 December at 2 pm."
    assert ask("when was the server last rebooted?") == "The server last started 7 days ago, on Tuesday 1 December at 2 pm."
    assert ask("how much memory is free?") == "24 GB free of 32 GB (25% used)."
    assert ask("why is the server slow?") == "The server is busy: processor about 91%, memory 25%. Also: / is 95% full. The busiest container is ollama (310%)."
    assert ask("is everything ok with the server?") == "Not quite. The server: / is 95% full."
    ask.give("docker_usage", RuntimeError("no docker"))
    assert ask("why is the server slow?").startswith("The server is busy")


def test_servers_over_ssh(ask: Any) -> None:
    class _Host:
        def __init__(self, name: str) -> None:
            self.name = name

    rows = [{"server": "tower", "load": [0.5, 0.4, 0.3], "cpus": 8, "up": "3 weeks, 2 days", "memory": {"total_mb": 64000, "used_percent": 40}, "disks": [{"mount": "/", "used_percent": 61, "free": "100G"}], "warnings": []}, {"server": "nas", "error": "timed out"}]
    tool = ask.give("ssh_server_health", lambda server="": rows[0] if server == "tower" else rows)
    tool._client = type("C", (), {"hosts": [_Host("tower"), _Host("nas")]})()  # noqa: SLF001
    ask.siris.tools._tools.pop("docker_list_containers", None)  # noqa: SLF001
    assert ask("how long has tower been up?") == "tower has been up 3 weeks 2 days."
    assert ask("is tower ok?") == "Yes: tower is fine (up 3 weeks, 2 days, memory 40%, fullest disk 61%)."
    assert ask("is everything ok with the server?") == "Not quite. I couldn't reach nas."
    assert ask("how busy is tower?") == "tower is hardly working: processor about 5%, memory 40%."
    assert ask("how is dinner going?") is None


def test_itself(ask: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    ask.give("sirisai_health", {"version": "9.9.9", "up_hours": 50, "problems": [], "replies": {"where": {"verdict": "Usually about 2 seconds."}}})
    assert ask("what version are you?").startswith("I'm version 9.9.9, and I've been running for 2 days.")
    assert ask("are you working?") == "Yes, I'm here and all's well." and ask("how fast are you?") == "Usually about 2 seconds."
    ask.give("sirisai_health", {"problems": ["Radarr isn't answering."]})
    assert ask("are you ok?") == "I'm here, but not everything is right: Radarr isn't answering."
    monkeypatch.setattr(ask.siris.settings, "llm_provider", "ollama")
    monkeypatch.setattr(ask.siris.settings, "ollama_model", "some-model:8b")
    assert "running some-model:8b on your own Ollama server" in ask("which model are you using?")


def test_whats_new(tmp_path: Any) -> None:
    log = tmp_path / "CHANGELOG.md"
    log.write_text("# Changelog\n\n## 5.1.0 — 2027-01-01\n\n- **Faster answers.** They're faster.\n- **Fixed:** a crash when saying `x`. And more.\n\n## 5.0.0 — 2026-12-31\n\n- **Old.** x\n")
    assert machines.changes("5.1.0", log) == ["Faster answers", "Fixed: a crash when saying `x`"]
    assert machines.changes("4.0.0", log) == [] and machines.changes("5.1.0", tmp_path / "none") == []


# ---- the rooms ----

def _rooms(siris: Any) -> None:
    for room, t, h in (("bedroom", "18.5", "61"), ("lounge", "24.5", "48"), ("study", "23", "50")):
        siris.house.rows[f"sensor.{room}_temperature"] = _state(f"sensor.{room}_temperature", t, f"{room.title()} Temperature", device_class="temperature", unit_of_measurement="°C")
        siris.house.rows[f"sensor.{room}_humidity"] = _state(f"sensor.{room}_humidity", h, f"{room.title()} Humidity", device_class="humidity", unit_of_measurement="%")
    siris.house.rows["sensor.fridge_temperature"] = _state("sensor.fridge_temperature", "4", "Fridge Temperature", device_class="temperature", unit_of_measurement="°C")
    siris.house.rows["sensor.cpu_temperature"] = _state("sensor.cpu_temperature", "49", "Server CPU Temperature", device_class="temperature", unit_of_measurement="°C")
    for e in [e for e in siris.house.rows if e.startswith("climate.")]:
        del siris.house.rows[e]


def test_the_rooms(ask: Any) -> None:
    _rooms(ask.siris)
    assert ask("which room is the warmest?") == "The Lounge, at 24.5 °C. Then the Study, at 23 °C."
    assert ask("which room is the coldest?").startswith("The Bedroom, at 18.5 °C.") and ask("which is the most humid room?").startswith("The Bedroom, at 61%.")
    assert ask("what's the average temperature in the house?") == "22.0 °C on average: Lounge 24.5, Study 23 and Bedroom 18.5."


@pytest.mark.parametrize(("inside", "outside", "said", "answer"), [
    (26, 19, "should I open the windows?", "Yes: it'll cool the house down. It's 26 °C inside and 19 outside."), (24, 36, "should I open the windows?", "No: it would let the heat in. It's 24 °C inside and 36 outside."),
    (24, 36, "should I close the windows?", "Yes: open, they'd let the heat in. It's 24 °C inside and 36 outside."), (20, 8, "should I open the windows?", "No: it would let the warmth out. It's 20 °C inside and 8 outside."),
    (24, 36, "is it warmer inside or outside?", "It's warmer outside: 24 °C inside and 36 outside."), (24, 36, "is it cooler inside than outside?", "Yes: 24 °C inside and 36 outside.")])
def test_in_or_out(ask: Any, monkeypatch: pytest.MonkeyPatch, inside: float, outside: float, said: str, answer: str) -> None:
    monkeypatch.setattr(rooms, "_temperatures", lambda s, kind="temperature": [("Lounge", inside, {})])
    ask.give("weather_current", {"temperature_c": outside, "conditions": "clear"})
    assert ask(said) == answer


def test_a_things_power_and_the_automations(ask: Any) -> None:
    h = ask.siris.house.rows
    h["sensor.dryer_power"] = _state("sensor.dryer_power", "2180", "Dryer Power", device_class="power", unit_of_measurement="W")
    assert ask("how much power is the dryer using?") == "The dryer is using 2.2 kW."
    h["automation.porch"] = _state("automation.porch", "on", "Porch Light", last_triggered="2026-12-08T19:05:00+00:00")
    h["automation.blinds"] = _state("automation.blinds", "off", "Blinds", last_triggered=None)
    h["automation.gone"] = _state("automation.gone", "unavailable", "Old One")
    assert ask("which automations ran today?") == "1 automation today: Porch Light at 6:05 am. That's the last time each one ran."
    assert ask("are any automations off?") == "Old One can't run: something in it is wrong or missing. Blinds is turned off."


def test_what_its_been_told_about_someone(ask: Any) -> None:
    ask.give("recall", [])
    ids = [ask.siris.memory.remember(t)["id"] for t in ("Robin is allergic to nuts", "Robin's coffee order is a flat white", "The robinia needs pruning")]
    try:
        assert ask("what do you know about Robin?") == "You told me: Robin's coffee order is a flat white and Robin is allergic to nuts."
        assert "robinia" not in ask("what do you know about Robin?")
        assert ask("what is Robin allergic to?") == "You told me: Robin is allergic to nuts."
        assert ask("what's Robin's coffee order?") == "You told me: Robin's coffee order is a flat white."
        assert ask("what does Robin hate?") is None and ask("what do you know about bridges?") is None
    finally:
        for i in ids:
            ask.siris.memory.delete(i)


# ---- what's playing, for a while ----

def test_a_sleep_timer_and_a_break(ask: Any) -> None:
    for e in [e for e in ask.siris.house.rows if e.startswith("media_player.")]:
        del ask.siris.house.rows[e]
    ask.siris.house.rows["media_player.tv"] = _state("media_player.tv", "playing", "Lounge TV")
    found = quick.plan(ask.siris, "set a sleep timer for half an hour")
    assert isinstance(found, quick.QuickPlan) and found.reply == "Okay, I'll pause the Lounge TV at 10:30 am." and found.arguments["arguments"] == {"player": "media_player.tv", "action": "pause"}
    found = quick.plan(ask.siris, "pause the tv for 5 minutes")
    assert isinstance(found, later.Several) and [s.tool for s in found.steps] == ["home_assistant_media_control", "do_later"] and found.reply == "Paused. I'll play the Lounge TV again in 5 minutes, at 10:05 am."
    ask.siris.house.rows["media_player.tv"]["state"] = "off"
    assert rooms.command(ask.siris, "sleep timer 30 minutes") is None


# ---- small things ----

def test_a_name_of_only_spaces(ask: Any) -> None:
    loans.add(ask.siris, "drill", "Sam")
    try:
        assert len(loans.find(ask.siris, "drill", "  ")) == 1 and loans.find(ask.siris, "drill", "Jo") == []
    finally:
        loans.back(ask.siris, "drill")


def test_how_windy_isnt_a_yes_or_no(ask: Any) -> None:
    ask.give("weather_current", {"temperature_c": 20, "wind_speed_kmh": 12, "humidity_percent": 60})
    assert ask("how windy is it?") == "The wind is 12 km/h." and ask("how humid is it outside?") == "60% humidity." and ask("is it windy?") == "Not really: the wind is 12 km/h."


def test_older_answers_are_kept(ask: Any) -> None:
    """These had a fuller answer, or belong to something else."""
    for said in ("is everything ok", "what should I do today", "how's the weather going", "what's the best sleep music", "how much have I lost", "is Sam ok", "what's my best mate's name", "what's new"):
        text = instant._tidy(said)  # noqa: SLF001
        for name, shape, build in [*agenda.SHAPES, *trends.SHAPES, *machines.SHAPES]:
            m = shape.match(text)
            assert m is None or (name in ("ok", "lost", "containers")) or build(ask.siris, m) is None, (said, name)


def test_spans(ask: Any) -> None:
    for said, a, b in (("this week", date(2026, 12, 7), TODAY), ("last week", date(2026, 11, 30), date(2026, 12, 6)), ("last month", date(2026, 11, 1), date(2026, 11, 30)), ("the last 10 days", date(2026, 11, 30), TODAY),
                       ("in december", date(2026, 12, 1), TODAY), ("in february", date(2026, 2, 1), date(2026, 2, 28)), ("last wednesday", date(2026, 12, 2), date(2026, 12, 2)), ("the past year", TODAY - timedelta(days=364), TODAY)):
        assert trends.span(ask.siris, said)[:2] == (a, b), said


@pytest.mark.parametrize(("was", "days", "said", "answer"), [
    (82.0, 10, "am I losing weight?", "Yes: 2.0 kg lost since 29 November. You're 80 kg now."), (78.0, 40, "am I losing weight?", "No, the other way: 2.0 kg gained since 30 October. You're 80 kg now."),
    (80.1, 10, "am I gaining weight?", "No, you're steady: 80 kg, about the same as on 29 November."), (82.0, 1, "am I losing weight?", "I can't say yet: 80 kg, today. I need an earlier weight to compare it with.")])
def test_losing_weight_is_a_yes_or_no(ask: Any, was: float, days: int, said: str, answer: str) -> None:
    ask.health.fill("weight_kg", {0: 80.0, days: was})
    assert ask(said) == answer


def test_the_best_day_out(ask: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.cortex import outside

    monkeypatch.setattr(outside, "_now", lambda s: NOW)
    ask.give("weather_forecast", [{"date": "2026-12-09", "high_c": 36, "rain_chance_percent": 0, "conditions": "clear"}, {"date": "2026-12-10", "high_c": 21, "rain_chance_percent": 80, "conditions": "rain"},
                                  {"date": "2026-12-11", "high_c": 23, "rain_chance_percent": 10, "conditions": "partly cloudy"}])
    assert ask("which day is best for a walk this week?") == "Friday: partly cloudy, high 23 °C, 10% chance of rain. Then today, at 36 °C."
    assert ask("will I need an umbrella tomorrow?") == "Yes, probably: 80% chance tomorrow."


def test_good_night_doesnt_list_a_room_twice(ask: Any) -> None:
    ask.give("bedtime_check", {"lights_on": ["Lounge", "Hall"], "media_playing": ["Lounge", "Study TV"], "tomorrow": {}})
    assert ask("good night").startswith("Good night. Still on: Lounge, Hall, Lounge (playing) and Study TV.")
