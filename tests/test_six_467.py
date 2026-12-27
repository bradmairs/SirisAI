"""4.67: a top 20, asking which one you mean, checking the details and whole answers, fewer tools and fewer cards."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.siris import SirisAI
from app.cortex import clarify, instant, quick
from app.cortex.orchestrator import Cortex
from app.llm.base import LLMResponse, ToolCall
from app.plugins.base import Tool, ToolPermission
from app.plugins.builtin.home_assistant import HomeAssistantCallServiceTool, HomeAssistantResolveEntityTool


class _Ha:
    """A house with two things in the lounge that share a name."""

    def __init__(self, names: dict[str, tuple[str, str]] | None = None) -> None:
        names = names or {"light.lounge_lamp": ("Lounge Lamp", "on"), "light.lounge_strip": ("Lounge Strip", "off"), "light.kitchen": ("Kitchen Light", "on"),
                          "switch.bat": ("Bat Symbol", "off"), "switch.bat_plug": ("Bat Symbol Plug", "on"), "lock.front": ("Front Door", "locked"),
                          "cover.garage": ("Garage Door", "closed"), "binary_sensor.back_door": ("Back Door", "on")}
        self.rows = [{"entity_id": e, "state": s, "attributes": {"friendly_name": n, **({"device_class": "door"} if e.startswith("binary") else {})}}
                     for e, (n, s) in names.items()]
        self.called: list[tuple[str, str, Any]] = []

    def list_states(self, domain: str | None = None) -> list[dict[str, Any]]:
        return [r for r in self.rows if domain is None or r["entity_id"].startswith(domain + ".")]

    def get_state(self, entity_id: str) -> dict[str, Any]:
        return next(r for r in self.rows if r["entity_id"] == entity_id)

    def get_state_or_none(self, entity_id: str) -> dict[str, Any] | None:
        return next((r for r in self.rows if r["entity_id"] == entity_id), None)

    def call_service(self, domain: str, service: str, entity_id: Any = None, **data: Any) -> list[Any]:
        self.called.append((domain, service, entity_id))
        for r in self.rows:
            if r["entity_id"] in (entity_id if isinstance(entity_id, list) else [entity_id]) and service.startswith("turn_"):
                r["state"] = service.removeprefix("turn_")
                if "brightness_pct" in data and "brightness" in r["attributes"]:
                    r["attributes"]["brightness"] = round(data["brightness_pct"] * 2.55)
        return []


class _Fixed(Tool):
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}
    description = "stand-in"

    def __init__(self, name: str, result: Any) -> None:
        self.name, self.result, self.asked = name, result, []

    def run(self, **kwargs: Any) -> Any:
        self.asked.append(kwargs)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class _Llm:
    def __init__(self, *replies: LLMResponse) -> None:
        self.replies, self.asked = list(replies), 0

    async def generate(self, messages, **kwargs):  # noqa: ANN001, ANN003
        self.asked += 1
        return self.replies.pop(0) if self.replies else LLMResponse(text="Fine.")


def _siris(ha: _Ha | None = None, *tools: Tool, replies: tuple[LLMResponse, ...] = ()) -> SirisAI:
    siris = SirisAI(settings=Settings(_env_file=None, auto_memory_extraction_enabled=False, home_assistant_no_confirm_domains="light,switch",
                                      timezone="Australia/Melbourne"))
    siris.state.set(quick.LEARNED_KEY, {})   # the tests share one database
    siris.llm = _Llm(*replies)
    siris.model_router = type("R", (), {"pick": lambda self, llm, prompt, role=None: ("general", llm)})()
    if ha is not None:
        siris.tools.register(HomeAssistantResolveEntityTool(ha))
        siris.tools.register(HomeAssistantCallServiceTool(ha, siris.events, ["light", "switch"]))
    for tool in tools:
        siris.tools._tools.pop(tool.name, None)  # noqa: SLF001
        siris.tools.register(tool)
    return siris


def _say(siris: SirisAI, conversation: str, *said: str, planner: bool = False) -> list[str]:
    async def go() -> list[str]:
        return [(await Cortex().process(siris, conversation, s, use_planner=planner)).response or "" for s in said]
    return asyncio.run(go())


# ---- which one? ----

def test_two_that_fit_are_asked_about_and_the_answer_is_done(client: TestClient) -> None:
    ha = _Ha()
    siris = _siris(ha)
    asked, done = _say(siris, "467-which", "turn off the lounge", "the strip")
    assert asked == "Did you mean the Lounge Lamp or the Lounge Strip?" and done == "Done, the Lounge Strip is off."
    assert ha.called == [("light", "turn_off", "light.lounge_strip")] and siris.llm.asked == 0


@pytest.mark.parametrize(("answer", "expect"), [
    ("the first one", ["light.lounge_lamp"]), ("lamp please", ["light.lounge_lamp"]), ("the second", ["light.lounge_strip"]),
    ("the last one", ["light.lounge_strip"]), ("both", ["light.lounge_lamp", "light.lounge_strip"]), ("neither", []), ("Lounge Strip.", ["light.lounge_strip"]),
])
def test_ways_of_answering(client: TestClient, answer: str, expect: list[str]) -> None:
    ha = _Ha()
    _say(_siris(ha), f"467-ways-{answer}", "turn on the lounge", answer)
    assert [c[2] for c in ha.called] == expect


def test_a_different_question_drops_it(client: TestClient) -> None:
    ha = _Ha()
    siris = _siris(ha)
    said = _say(siris, "467-drop", "turn on the lounge", "tell me a joke about lamps and strips please", "the lamp")
    assert ha.called == [] and said[1] == "Fine."
    assert clarify.answered(siris, "467-drop", "the lamp") is None


def test_an_old_question_is_over(client: TestClient) -> None:
    siris = _siris(_Ha())
    clarify.ask(siris, "467-old", clarify.Question([clarify.Option("A lamp", "x", {}), clarify.Option("B lamp", "x", {})]), datetime.now(UTC) - timedelta(minutes=6))
    assert clarify.answered(siris, "467-old", "a lamp") is None


def test_an_exact_name_wins_and_plural_lights_are_all_of_them(client: TestClient) -> None:
    ha = _Ha()
    siris = _siris(ha)
    assert quick.plan(siris, "turn on the bat symbol").arguments["entity_id"] == "switch.bat"
    both = quick.plan(_siris(_Ha({"light.a": ("Lounge Light Left", "on"), "light.b": ("Lounge Light Right", "on")})), "turn off the lounge lights")
    assert both.arguments["entity_id"] == ["light.a", "light.b"] and both.reply == "Done, the Lounge Light Left and Lounge Light Right are off."
    assert isinstance(quick.plan(siris, "turn off the lights"), clarify.Question)   # which room? asked, since 4.96.0
    assert quick.plan(siris, "turn off all the lights").arguments == {"domain": "light", "service": "turn_off", "entity_id": "all"}
    assert quick.plan(siris, "turn on all the lights") is None


def test_the_same_answer_three_times_stops_the_question(client: TestClient) -> None:
    siris = _siris(_Ha())
    for i in range(3):
        _say(siris, f"467-learn-{i}", "turn off the lounge", "the lamp")
    assert quick.plan(siris, "turn off the lounge").arguments["entity_id"] == "light.lounge_lamp"
    siris.state.set(quick.LEARNED_KEY, {})


def _call(entity: str) -> LLMResponse:
    return LLMResponse(text="", tool_calls=[ToolCall(name="home_assistant_call_service", arguments={"domain": entity.split(".")[0], "service": "turn_on", "entity_id": entity})])


@pytest.mark.parametrize("planner", [False, True])
def test_the_models_guess_between_two_is_a_question(client: TestClient, planner: bool) -> None:
    ha = _Ha()
    siris = _siris(ha, replies=(_call("light.lounge_lamp"),))
    asked, done = _say(siris, f"467-model-{planner}", "it's dark, could you put something on in the lounge for me", "the strip", planner=planner)
    assert asked == "Did you mean the Lounge Lamp or the Lounge Strip?" and done == "Done, the Lounge Strip."
    assert ha.called == [("light", "turn_on", "light.lounge_strip")]


@pytest.mark.parametrize("planner", [False, True])
def test_the_one_you_named_beats_the_one_the_model_chose(client: TestClient, planner: bool) -> None:
    ha = _Ha()
    _say(_siris(ha, replies=(_call("light.kitchen"),)), f"467-right-{planner}", "it's getting dark so would you put the lounge lamp on for me", planner=planner)
    assert ha.called == [("light", "turn_on", "light.lounge_lamp")]


@pytest.mark.parametrize(("said", "earlier"), [
    ("turn it on", ""), ("put the lounge lights on would you", ""), ("the lounge one, turn it on", "the Lounge Lamp is off"), ("turn on the light", ""),
    ("turn the kitchen light and the lounge on", ""),
])
def test_when_not_to_ask(client: TestClient, said: str, earlier: str) -> None:
    args = {"domain": "light", "service": "turn_on", "entity_id": "light.lounge_lamp"}
    settled = clarify.settle(_siris(_Ha()), said, "home_assistant_call_service", args, earlier)
    assert settled.question is None and settled.arguments == args


# ---- everyday questions ----

def _local(days: int, hour: int) -> str:
    from app.core import clock

    return (clock.now_local("Australia/Melbourne") + timedelta(days=days)).replace(hour=hour, minute=30, second=0, microsecond=0).isoformat()


def _date(days: int) -> str:
    return _local(days, 9)[:10]


FORECAST = [{"date": _date(i), "conditions": "slight rain", "high_c": 24.6, "low_c": 12, "rain_chance_percent": 70, "rain_mm": 2} for i in range(7)]
CASES: list[tuple[str, str, Any, str]] = [
    ("What's on tomorrow?", "calendar_upcoming_events", [{"summary": "Dentist", "start": _local(1, 14)}, {"summary": "Gym", "start": _local(2, 6)}], "Tomorrow: Dentist at 2:30 pm."),
    ("Do I have anything on tomorrow?", "calendar_upcoming_events", [], "Nothing in your calendar tomorrow."),
    ("Will it rain tomorrow?", "weather_forecast", FORECAST, "Yes, probably: 70% chance tomorrow, about 2 mm."),
    ("What's the weather tomorrow", "weather_forecast", FORECAST, "Tomorrow: slight rain, high 25 °C, low 12, 70% chance of rain."),
    ("What's the weather like?", "weather_current", {"temperature_c": 18.2, "conditions": "partly cloudy"}, "It's 18 °C outside and partly cloudy."),
    ("Are any lights on right now?", "home_assistant_list_entities", [{"entity_id": "light.a", "name": "Kitchen", "state": "on"}, {"entity_id": "light.b", "name": "Hall", "state": "off"}], "1 light on: Kitchen."),
    ("Is the house locked up?", "house_status_check", {"checked": True, "open_openings": ["Back Door"], "unlocked_locks": []}, "Open: Back Door."),
    ("Who's home right now?", "home_assistant_list_entities", [{"entity_id": "person.a", "name": "Alex", "state": "home"}, {"entity_id": "person.b", "name": "Jo", "state": "not_home"}], "Alex is home; Jo is out."),
    ("Is Jo home?", "home_assistant_list_entities", [{"entity_id": "person.b", "name": "Jo Smith", "state": "Work"}], "No, Jo Smith is at Work."),
    ("What did Sam watch last on Plex?", "tautulli_recent_history", {"user": "sam99", "history": [{"title": "Andor - Ep 2", "name": "Sam", "show": "Andor", "date": datetime.now(UTC).timestamp()}, {"title": "Dune", "date": 1}]}, "Sam last watched Andor - Ep 2, today. Before that: Dune."),
    ("Is anyone watching Plex right now?", "tautulli_current_activity", [], "Nobody's watching Plex."),
    ("When's the next episode of the shows I follow?", "sonarr_calendar", [{"series_title": "Andor", "air_date": _date(1)}], "Andor tomorrow."),
    ("Do I have any unread emails?", "email_list_unread", [{"from": "Jo Smith <jo@example.com>", "subject": "Lunch", "important": True}, {"from": "x", "subject": "y", "important": False}], "2 unread emails, 1 important: Jo Smith about Lunch."),
    ("What reminders do I have?", "list_reminders", [{"message": "Bins out", "due_at": datetime.fromisoformat(_local(1, 19)).astimezone(UTC).replace(tzinfo=None).isoformat()}], "1 reminder: Bins out, tomorrow at 7:30 pm."),
    ("What bills are due soon?", "bills_upcoming", [{"label": "Netflix renews Mon 5 Jan for $25.99", "service": "Netflix"}], "Netflix renews Mon 5 Jan for $25.99."),
    ("Are any parcels on the way?", "parcel_list", [{"label": "Shoes", "status_text": "in transit", "eta": None}], "1 parcel: Shoes (in transit)."),
    ("How did I sleep last night?", "health_overview", {"sleep": {"last_night": {"hours": 7.5}, "score": 84, "band": "Good"}}, "You slept 7 h 30 min, a sleep score of 84 (good)."),
    ("What's my readiness today?", "health_overview", {"readiness": {"score": 72, "band": "Steady", "advice": "Train as planned."}}, "Your readiness is 72, steady. Train as planned."),
    ("Is the home server healthy?", "server_health_check", {"system": {"cpu_percent": 12.0, "memory": {"percent_used": 40}, "disk": {"/": {"percent_used": 95.0}}}, "docker_containers": [{"names": ["plex"], "state": "exited"}]}, "Not quite: plex isn't running properly and / is 95% full."),
    ("Which containers have updates available?", "docker_check_updates", {"updates": [{"container": "plex"}]}, "1 container has an update: plex."),
    ("What music is playing?", "music_now_playing", [{"where": "Kitchen", "title": "Song", "artist": "Band"}], "Song by Band in the Kitchen."),
]


@pytest.mark.parametrize(("question", "tool", "result", "expect"), CASES, ids=[c[0] for c in CASES])
def test_everyday_questions_need_no_model(client: TestClient, question: str, tool: str, result: Any, expect: str) -> None:
    siris = _siris(None, _Fixed(tool, result))
    if tool != "tautulli_current_activity":
        siris.tools._tools.pop("tautulli_current_activity", None)  # noqa: SLF001
    assert _say(siris, f"467-{question[:30]}", question) == [expect]
    assert siris.llm.asked == 0


def test_what_a_thing_is_doing(client: TestClient) -> None:
    ha = _Ha()
    siris = _siris(ha, *[type("S", (_Fixed,), {"run": lambda self, entity_id="", **k: ha.get_state(entity_id)})("home_assistant_get_state", None)])
    said = _say(siris, "467-state", "Is the Bat Symbol on or off right now?", "is the front door locked?", "is the garage door open?", "is the back door open", "is the lounge on?")
    assert said == ["The Bat Symbol is off.", "The Front Door is locked.", "The Garage Door is closed.", "The Back Door is open.", "The Lounge Lamp is on and the Lounge Strip is off."]


def test_the_model_takes_over_when_it_cant_be_worded(client: TestClient) -> None:
    siris = _siris(None, _Fixed("weather_current", RuntimeError("down")))
    assert _say(siris, "467-down", "What's the weather like?") == ["Fine."] and siris.llm.asked == 1
    siris = _siris(None, _Fixed("weather_current", {"temperature_c": None}))
    assert _say(siris, "467-odd", "What's the weather like?") == ["Fine."]
    assert [m["role"] for m in siris.conversation.get_messages("467-odd")] == ["user", "assistant"]   # nothing half done left behind


@pytest.mark.parametrize("question", [
    "what's on the agenda for the project meeting tomorrow", "will it rain on Mars", "is the plan on track", "what did we decide about the lights",
    "who's home on the lease", "what time is it when the kettle boils", "are any lights on and is the door locked", "how did I sleep in the hotel",
])
def test_other_questions_go_to_the_model(client: TestClient, question: str) -> None:
    siris = _siris(_Ha(), *[_Fixed(t, []) for t in ("calendar_upcoming_events", "weather_forecast", "home_assistant_list_entities", "health_overview")])
    assert instant.match(siris, question) is None


def test_whats_playing_says_both(client: TestClient) -> None:
    siris = _siris(None, _Fixed("music_now_playing", [{"title": "Song"}]), _Fixed("tautulli_current_activity", [{"name": "Jo", "title": "Dune", "state": "playing"}]))
    assert _say(siris, "467-both", "what's playing?") == ["Music: Song. Plex: Jo is watching Dune."]


def test_guests_dont_get_personal_answers(client: TestClient) -> None:
    from app.core import guest

    siris = _siris(None, _Fixed("calendar_upcoming_events", []))
    assert instant.match(siris, "what's on tomorrow") is not None
    old, guest.is_on = guest.is_on, lambda s: True
    try:
        assert instant.match(siris, "what's on tomorrow") is None
    finally:
        guest.is_on = old


# ---- the details ----

def test_the_details_of_a_call_are_checked() -> None:
    from app.evals.tool_choice import details

    case = {"args": {"home_assistant_call_service": {"service": ["turn_on"], "entity_id": ["kitchen"]}, "set_reminder": {"at": ["18:00", "6pm"]},
                     "weather_forecast": {"day|days": ["tomorrow", "2"]}, "home_assistant_get_state": {"entity_id": ["tv light 3"]}}}
    assert details(case, "home_assistant_call_service", {"service": "turn_on", "entity_id": "light.kitchen_main"}) == []
    assert details(case, "home_assistant_call_service", {"service": "turn_on", "entity_id": "light.bedroom"}) == ["entity_id: light.bedroom"]
    assert details(case, "home_assistant_call_service", {"service": "turn_off"}) == ["service: turn_off", "entity_id: nothing"]
    assert details(case, "set_reminder", {"at": "2026-12-22T18:00"}) == [] and details(case, "set_reminder", {"at": "2026-12-22T06:00"})
    assert details(case, "weather_forecast", {"days": 2}) == [] and details(case, "weather_forecast", {"days": 1}) == ["day: 1"]
    assert details(case, "home_assistant_get_state", {"entity_id": "light.tv_light_3"}) == []
    assert details(case, "recall", {}) is None and details({}, "set_reminder", {}) is None


def test_details_are_a_number_of_their_own(client: TestClient) -> None:
    from app.evals import tool_choice

    siris = _siris(_Ha(), replies=(_call("light.kitchen"), _call("light.lounge_lamp")))
    ask = {"prompt": "turn on the kitchen lights", "expect": ["home_assistant_call_service"], "args": {"home_assistant_call_service": {"entity_id": ["kitchen"]}}}
    found = tool_choice.choice_report(siris, [ask, {**ask, "prompt": "kitchen lights on"}])
    assert found["accuracy"] == 100.0 and found["details"]["accuracy"] == 50.0
    assert found["details"]["wrong"] == [{"prompt": "kitchen lights on", "tool": "home_assistant_call_service", "wrong": ["entity_id: light.lounge_lamp"]}]


def test_cases_from_the_real_house_never_run_anything(client: TestClient) -> None:
    from app.evals import tool_choice

    ha = _Ha()
    siris = _siris(ha)
    cases = tool_choice.house_cases(siris)
    assert len(cases) == 5 and all(quick.plan(siris, c["prompt"]) is None for c in cases)
    tool_choice.choice_report(siris, cases)
    assert ha.called == [] and tool_choice.house_cases(_siris()) == []


# ---- the top 20 ----

def _on_this_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.core.scheduler.run_on_main_loop", lambda coro, timeout=None: asyncio.run(coro))


def test_the_top_20_is_yours_to_change(client: TestClient) -> None:
    from app.evals import favourites

    siris = _siris()
    favourites.save(siris, None)
    assert len(favourites.items(siris)) == 20
    assert favourites.save(siris, ["What's on today?", " what's on  today ", "", "Feed the cat"]) == ["What's on today?", "Feed the cat"]
    assert "Feed the cat" in favourites.items(siris)
    with pytest.raises(ValueError):
        favourites.save(siris, [f"thing {i}" for i in range(31)])
    with pytest.raises(ValueError):
        favourites.save(siris, ["x" * 201])
    favourites.save(siris, None)


def test_every_starting_one_is_recognised_without_the_model(client: TestClient) -> None:
    from app.evals import favourites

    names = ["brief_me", "calendar_upcoming_events", "weather_forecast", "home_assistant_list_entities", "house_status_check", "music_now_playing", "tautulli_current_activity",
             "tautulli_recent_history", "radarr_queue", "sonarr_queue", "sonarr_calendar", "email_list_unread", "list_reminders", "bills_upcoming", "parcel_list", "health_overview", "server_health_check"]
    siris = _siris(_Ha(), *[_Fixed(n, []) for n in names])
    assert {ask: favourites.how(siris, ask)["how"] for ask in favourites.DEFAULTS if favourites.how(siris, ask)["how"] not in ("instant", "command")} == {}
    bare = _siris()
    for tool in ("sonarr_calendar", "email_list_unread"):
        bare.tools._tools.pop(tool, None)  # noqa: SLF001
    assert favourites.how(bare, "Do I have any unread emails?")["how"] == "not_set_up"


def test_the_top_20_are_tested_and_two_bad_nights_is_a_card(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.evals import favourites

    _on_this_loop(monkeypatch)
    ha = _Ha()
    siris = _siris(ha, _Fixed("weather_current", {"temperature_c": 20, "conditions": "clear"}))
    siris.settings.llm_provider = "ollama"
    siris.state.set(favourites.RESULTS_KEY, None)
    favourites.save(siris, ["What's the weather like?", "Turn off the kitchen light", "Turn on the lounge", "tell me about zebras"])

    class Lost(_Llm):
        async def generate(self, messages, **kwargs):  # noqa: ANN001, ANN003
            return LLMResponse(text="I couldn't find that information.")

    siris.llm = Lost()
    night = datetime(2026, 12, 20, 17, tzinfo=UTC)
    try:
        found = favourites.run(siris, night)
        by = {i["ask"]: i for i in found["items"]}
        assert by["What's the weather like?"]["right"] and by["What's the weather like?"]["answer"] == "It's 20 °C outside and clear."
        assert by["Turn off the kitchen light"]["right"] and "Asks first" in by["Turn on the lounge"]["note"] and ha.called == []
        assert by["tell me about zebras"]["right"] is False and by["tell me about zebras"]["nights"] == 1
        favourites.run(siris, night)   # the same night again doesn't count twice
        assert not [i for i in siris.attention.list() if i["key"] == favourites.CARD]
        favourites.run(siris, night + timedelta(days=1))
        card = next(i for i in siris.attention.list() if i["key"] == favourites.CARD)
        assert "zebras" in card["body"] and card["title"] == "1 of your top 4 isn't being answered"
        siris.llm = _Llm()
        favourites.run(siris, night + timedelta(days=2))
        assert not [i for i in siris.attention.list() if i["key"] == favourites.CARD]
        assert not [c for c in siris.conversation.recent_conversations(50) if c["conversation_id"].startswith("self-test")]
    finally:
        favourites.save(siris, None)
        siris.state.set(favourites.RESULTS_KEY, None)


# ---- asked again ----

@pytest.fixture
def marked_wrong(client: TestClient, monkeypatch: pytest.MonkeyPatch):  # noqa: ANN201
    from app.evals import replay
    from app.learning.thumbs import FEEDBACK_KEY

    _on_this_loop(monkeypatch)
    siris = _siris(None, _Fixed("tautulli_recent_history", {"history": [{"title": "Dune"}]}))
    siris.settings.llm_provider = "ollama"
    old = siris.state.get(FEEDBACK_KEY)

    def mark(request: str, **more: Any) -> None:
        siris.state.set(FEEDBACK_KEY, [{"at": "2026-12-19T00:00:00+00:00", "request": request, "reply": "Nothing.", "tools": ["tautulli_recent_history"], "note": "", "right_tool": None, **more}])
    siris.state.set(replay.KEY, None)
    yield siris, mark
    siris.state.set(FEEDBACK_KEY, old or [])
    siris.state.set(replay.KEY, None)


NIGHT = datetime(2026, 12, 20, 17, tzinfo=UTC)
USED = LLMResponse(text="", tool_calls=[ToolCall(name="tautulli_recent_history", arguments={})])


def _mine(siris: SirisAI, request: str) -> dict[str, Any]:
    from app.evals import replay

    return (siris.state.get(replay.KEY) or {}).get(request) or {}


def test_a_wrong_answer_is_put_right_after_three_good_nights(marked_wrong) -> None:  # noqa: ANN001
    from app.evals import replay

    siris, mark = marked_wrong
    ask = "which film was watched by the zebra keeper"
    mark(ask)
    for night in range(3):
        siris.llm = _Llm(USED, LLMResponse(text="They watched Dune."), LLMResponse(text="RIGHT: it names the film the tool returned."))
        replay.run(siris, NIGHT + timedelta(days=night), limit=1)
        assert _mine(siris, ask)["right"] is True and _mine(siris, ask)["done"] is (night == 2)
    assert replay.run(siris, NIGHT + timedelta(days=4), limit=1)["tried"] == 0 or not siris.llm.replies


def test_what_the_judge_and_the_rules_say(marked_wrong) -> None:  # noqa: ANN001
    from app.evals import replay

    siris, mark = marked_wrong
    ask = "which film was watched by the giraffe keeper"
    for replies, right, why in [
        ((USED, LLMResponse(text="Nothing.")), False, "It said the same thing again."),
        ((USED, LLMResponse(text="I couldn't find that information.")), False, "It gave up."),
        ((USED, LLMResponse(text="Arrival."), LLMResponse(text="WRONG: the tool says Dune.")), False, "the tool says Dune."),
        ((USED, LLMResponse(text="Dune."), LLMResponse(text="Hmm, hard to say.")), None, ""),
    ]:
        siris.state.set(replay.KEY, None)
        mark(ask)
        siris.llm = _Llm(*replies)
        replay.run(siris, NIGHT, limit=1)
        assert (_mine(siris, ask)["right"], _mine(siris, ask)["why"]) == (right, why)


def test_requests_that_change_something_arent_asked_again(marked_wrong) -> None:  # noqa: ANN001
    from app.evals import replay

    siris, mark = marked_wrong
    for request, more in [("restart the zebra container now", {"tools": ["remember"]}), ("and what about zebras", {}), ("make zebra dinner tonight", {"tools": []})]:
        mark(request, **more)
        assert request not in [m["request"] for m in replay.marked(siris, NIGHT)]


# ---- fewer tools ----

def test_tools_nobody_uses_can_be_hidden_and_come_back(client: TestClient, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    from app.core import settings_overrides
    from app.upkeep import tool_usage

    monkeypatch.setattr(settings_overrides, "path", lambda: tmp_path / "overrides.json")
    siris = _siris(None, _Fixed("zebra_logbook", {"text": "ok"}), _Fixed("zebra_feeder", {}))
    siris.run_tool("zebra_feeder", {}, trigger="chat: test")
    siris.run_tool("zebra_logbook", {}, trigger="nightly job")
    unused = {u["name"]: u for u in tool_usage.overview(siris)["unused"]}
    assert "zebra_feeder" not in unused and "remember" not in unused and unused["zebra_logbook"]["why"] == "Only used by SirisAI's own jobs"
    after = tool_usage.choose(siris, ["zebra_logbook"], [])
    assert [h["name"] for h in after["hidden"]] == ["zebra_logbook"]
    names = lambda ask: {s["function"]["name"] for s in siris.available_tool_specs(ask)}  # noqa: E731
    assert "zebra_logbook" not in names("tell me something") and "zebra_logbook" in names("what's in the zebra logbook?")
    siris.llm = _Llm(LLMResponse(text="", tool_calls=[ToolCall(name="zebra_logbook", arguments={})]), LLMResponse(text="It's fine."))
    _say(siris, "467-back", "what's in the zebra logbook?")
    assert siris.hidden_tool_names() == set()
    with pytest.raises(ValueError):
        tool_usage.choose(siris, ["remember"], [])
    with pytest.raises(ValueError):
        tool_usage.choose(siris, ["no_such_tool"], [])


# ---- fewer cards ----

def test_a_kind_you_never_use_is_suggested_and_goes_in_the_summary(client: TestClient, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    from app.core import settings_overrides
    from app.hub import attention, cards
    from app.upkeep import reliability

    monkeypatch.setattr(settings_overrides, "path", lambda: tmp_path / "overrides.json")
    siris = _siris()
    feed = siris.attention
    for i in range(6):
        for source, does in (("zebra_news", "dismiss"), ("zebra_food", "acknowledge")):
            item = feed.raise_item(f"{source}:{i}", "notice", f"{source} {i}", source=source, severity="info")
            attention.act(siris, item["id"], does)
    kinds = {k["source"]: k for k in cards.report(siris)["kinds"]}
    assert kinds["zebra_news"]["suggested"] and kinds["zebra_news"]["dismissed"] == 6 and not kinds["zebra_food"]["suggested"]
    offer = cards.propose(siris)
    assert "zebra_news" in offer["body"].lower().replace(" ", "_")
    waiting = feed.raise_item("zebra_news:open", "notice", "Zebra open", source="zebra_news", severity="info")
    cards.choose(siris, ["zebra_news"], [])
    assert feed.get(waiting["id"])["status"] == "quiet"
    feed.raise_item("zebra_news:new", "notice", "Zebra foal born", source="zebra_news", severity="info")
    shown = {i["key"] for i in feed.list("open", limit=500)} | {i["key"] for i in feed.list(None, limit=500)}
    assert not shown & {"zebra_news:new", "zebra_news:open"}
    feed.raise_item("zebra_news:urgent", "alert", "Zebra out!", source="zebra_news", severity="urgent")
    feed.raise_item("zebra_news:ok", "confirm", "Approve: zebra", source="zebra_news", severity="attention")
    assert {"zebra_news:urgent", "zebra_news:ok"} <= {i["key"] for i in feed.list("open", limit=500)}
    assert any("Zebra foal born" in line for line in cards.lines(siris))
    assert "From the cards you turned off" in reliability.text({**reliability.build(siris), "quiet": cards.lines(siris)})
    cards.choose(siris, [], ["zebra_news"])
    feed.raise_item("zebra_news:new", "notice", "Zebra foal born", source="zebra_news", severity="info")
    assert "zebra_news:new" in {i["key"] for i in feed.list("open", limit=500)}
    for source in ("reminders", "watch", "intruder_check", "house"):
        with pytest.raises(ValueError):
            cards.choose(siris, [source], [])
    for item in feed.list("open", limit=500):
        if item["source"].startswith("zebra") or item["source"] == cards.SOURCE:
            feed.close(item["id"], "done")


def test_the_checks_page_routes(client: TestClient) -> None:
    for path in ("top20", "replays", "tools", "cards"):
        assert client.get(f"/siris/upkeep/{path}").status_code == 200
    assert client.put("/siris/upkeep/top20", json={"items": ["x" * 300]}).status_code == 422
    changed = client.put("/siris/upkeep/top20", json={"items": ["What's on today?"]}).json()
    assert [i["ask"] for i in changed["items"]] == ["What's on today?"] and changed["yours"]
    assert len(client.put("/siris/upkeep/top20", json={"items": None}).json()["items"]) == 20
    assert client.post("/siris/upkeep/tools", json={"off": ["nope"]}).status_code == 422
    assert client.post("/siris/upkeep/cards", json={"off": ["reminders"]}).status_code == 422
    page = client.get("/checks").text
    assert "Your top 20" in page and "Answers you marked wrong" in page


def test_sleep_answered_instantly_isnt_kept_where_a_hosted_model_could_read_it(client: TestClient) -> None:
    for provider, kept in (("anthropic", False), ("ollama", True)):
        siris = _siris(None, _Fixed("bills_upcoming", [{"label": "Power due Thu 24 Dec for $987", "service": "Power"}]))
        siris.settings.llm_provider = provider
        result = _say(siris, f"467-private-{provider}", "What bills are due soon?")
        said = " ".join(m["content"] or "" for m in siris.conversation.get_messages(f"467-private-{provider}"))
        assert ("987" in said) is kept and "987" in result[-1], said
