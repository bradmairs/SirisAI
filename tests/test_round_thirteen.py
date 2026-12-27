"""NEXT_VERSION: your own phrases, music and films, announcements, quiet for a while, who has what, and memories that were dropped."""

import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core import undo
from app.cortex import here, instant, later, quick, taught
from app.cortex.clarify import Question
from app.cortex.orchestrator import Cortex
from app.cortex.quick import QuickPlan
from app.household import loans
from app.llm.base import LLMResponse
from app.memory.service import MemoryStore
from app.notify import quiet, routing
from app.plugins.builtin.around import AROUND_TOOLS, AnnounceTool
from app.plugins.builtin.music import MusicMoveTool, MusicNowPlayingTool, MusicPauseAllTool, MusicPlayTool
from app.plugins.builtin.plex import WatchlistAddTool, WatchlistTool
from app.satellites import everywhere
from tests.test_round_nine import _house
from tests.test_round_twelve import _Model
from tests.test_six_467 import _Fixed

SPEAKERS = [("media_player.kitchen_sonos", "Kitchen Sonos", "playing", {"media_title": "Dreams", "media_artist": "Fleetwood Mac", "media_album_name": "Rumours", "volume_level": 0.4}),
            ("media_player.study", "Study Speaker", "idle", {})]


@pytest.fixture
def house(client: TestClient) -> Any:
    siris, ha = _house()
    ha.rows = [r for r in ha.rows if not r["entity_id"].startswith("media_player.")] + [
        {"entity_id": e, "state": s, "attributes": {"friendly_name": n, **a}} for e, n, s, a in SPEAKERS] + [
        {"entity_id": f"assist_satellite.{r}", "state": "idle", "attributes": {"friendly_name": f"{r.title()} satellite"}} for r in ("kitchen", "study")]
    siris._home_assistant_client = ha  # noqa: SLF001
    ha.mine = []
    real = ha.call_service
    ha.call_service = lambda domain, service, entity_id=None, **data: (ha.mine.append((service, entity_id, data)), real(domain, service, entity_id, **data))[1]
    for tool in (MusicPlayTool, MusicNowPlayingTool, MusicPauseAllTool, MusicMoveTool, AnnounceTool, WatchlistTool, WatchlistAddTool, *AROUND_TOOLS):
        siris.tools._tools[tool.name] = tool(siris)  # noqa: SLF001
    for key in ("loans", "watchlist", taught.KEY, "stopwatch", quiet.KEY, undo.KEY):
        siris.state.set(key, None)
    for r in siris.memory.list_all():
        siris.memory.delete(r["id"])
    here.set_room(None)
    yield siris, ha
    here.set_room(None)
    for key in ("loans", "watchlist", taught.KEY, "stopwatch", quiet.KEY):
        siris.state.set(key, None)


def _say(siris: Any, *said: str, model: Any = None) -> list[str]:
    siris.llm = model or _Model()
    talk = siris.conversation.create_conversation()

    async def go() -> list[str]:
        return [(r.response or r.error or "") for r in [await Cortex().process(siris, talk, s, use_planner=True, use_context=False) for s in said]]

    out = asyncio.run(go())
    siris.talk = talk
    return out


# ---- your own phrases ----

def test_a_phrase_does_what_you_said_it_means(house: Any) -> None:
    siris, ha = house
    assert _say(siris, "When I say movie time, turn off the kitchen light and turn on the lounge strip.", "Movie time!") == [
        "Okay. \"Movie time\" now means \"turn off the kitchen light and turn on the lounge strip\".", "Done, the Kitchen Light is off and the Lounge Strip is on."]
    assert not siris.llm.sent
    assert [m["content"] for m in siris.conversation.get_messages(siris.talk) if m["role"] == "user"][1] == "Movie time!"   # what was said is what's kept
    assert _say(siris, "what does movie time mean?")[0].startswith("You taught me that \"movie time\" means")
    assert "movie time" in _say(siris, "what phrases have I taught you?")[0]
    assert _say(siris, "forget movie time", "what have I taught you?") == ["Okay, \"movie time\" doesn't mean anything special now.", "None yet. Teach me one: \"when I say movie time, dim the lounge lights\"."]


def test_a_name_works_inside_a_sentence(house: Any) -> None:
    siris, _ = house
    said = _say(siris, "when I say the big light I mean the kitchen light", "turn off the big light", "is the big light on?")
    assert said[0] == "Okay. When you say \"the big light\" I'll know you mean the kitchen light." and said[1] == "Done, the Kitchen Light is off." and "Kitchen Light is off" in said[2]
    assert taught.meaning(siris, "turn off the big lights") is None and taught.meaning(siris, "forget the big light") is None


def test_the_model_gets_what_it_means(house: Any) -> None:
    siris, _ = house
    taught.teach(siris, "pep talk", "write me two cheerful lines about Mondays")
    model = _Model(LLMResponse(text="Up you get."))
    assert _say(siris, "pep talk", model=model) == ["Up you get."]
    assert model.sent[0][-1]["content"] == "write me two cheerful lines about Mondays"
    assert siris.conversation.get_messages(siris.talk)[0]["content"] == "pep talk"


def test_a_phrase_still_needs_the_same_ok(house: Any) -> None:
    siris, ha = house
    taught.teach(siris, "let them in", "unlock the front door")
    siris.llm = _Model()
    result = asyncio.run(Cortex().process(siris, siris.conversation.create_conversation(), "let them in", use_planner=True, use_context=False))
    assert not any(c[1] == "unlock" for c in ha.called) and (result.pending_confirmation is not None or siris.llm.sent)


@pytest.mark.parametrize(("said", "found"), [
    ("when I say movie time dim the lounge strip to 20%", ("movie time", "dim the lounge strip to 20%")), ("from now on when I say \"bed\" turn off the kitchen light", ("bed", "turn off the kitchen light")),
    ("movie time means turn off the kitchen light", ("movie time", "turn off the kitchen light")), ("ephemeral means short-lived", None), ("what do you do when I say hello", None),
    ("when I say movie time I mean turn off the kitchen light", ("movie time", "turn off the kitchen light"))])
def test_teaching(house: Any, said: str, found: tuple[str, str] | None) -> None:
    plan = quick.plan(house[0], said)
    assert (plan is None) if found is None else (plan.tool, plan.arguments) == ("teach_phrase", {"phrase": found[0], "means": found[1]})


def test_ordinary_words_cant_be_taken_and_nothing_goes_in_circles(house: Any) -> None:
    siris, _ = house
    for phrase in ("yes", "stop", "never mind", "the light", "a", " ".join(["word"] * 9)):
        with pytest.raises(ValueError):
            taught.teach(siris, phrase, "turn off the kitchen light")
    assert "part of ordinary sentences" in _say(siris, "when I say yes, turn off the lights")[0] and not siris.llm.sent
    taught.teach(siris, "alpha one", "bravo two")
    taught.teach(siris, "bravo two", "alpha one")
    assert taught.meaning(siris, "alpha one") == "bravo two"
    taught.teach(siris, "big lamp", "bright lamp", name=True)
    taught.teach(siris, "bright lamp", "big lamp", name=True)
    assert taught.meaning(siris, "turn on the big lamp") == "turn on the bright lamp"


def test_teaching_can_be_undone(house: Any) -> None:
    siris, _ = house
    siris.run_tool("teach_phrase", {"phrase": "movie time", "means": "one thing"})
    siris.run_tool("teach_phrase", {"phrase": "movie time", "means": "another"})
    assert len(taught.every(siris)) == 1
    label, steps = undo.reverse("teach_phrase", {}, {"phrase": "movie time", "was": {"phrase": "movie time", "means": "one thing", "name": False}}, None)
    assert steps == [{"tool": "teach_phrase", "arguments": {"phrase": "movie time", "means": "one thing", "is_name": False}}] and "movie time" in label


# ---- music and films ----

@pytest.mark.parametrize(("said", "arguments"), [
    ("play some jazz in the kitchen", {"query": "jazz", "room": "kitchen"}), ("play Smoke on the Water in the kitchen", {"query": "Smoke on the Water", "room": "kitchen"}),
    ("play the album Rumours on the study speaker", {"query": "Rumours", "media_type": "album", "room": "study speaker"}), ("put some jazz on in the kitchen", {"query": "jazz", "room": "kitchen"}),
    ("play something relaxing in the study", {"query": "relaxing music", "room": "study"}), ("play Florence and the Machine in the study", {"query": "Florence and the Machine", "room": "study"})])
def test_play(house: Any, said: str, arguments: dict[str, Any]) -> None:
    plan = quick.plan(house[0], said)
    assert isinstance(plan, QuickPlan) and (plan.tool, plan.arguments) == ("music_play", arguments)


@pytest.mark.parametrize("said", ["play a game", "play Dune on the TV", "play it again", "put on the kettle", "play the trailer", "play that again", "listen to me", "put on the radio", "play it cool", "I want to hear the weather"])
def test_not_music(house: Any, said: str) -> None:
    here.set_room("kitchen")
    plan = quick.plan(house[0], said)
    assert plan is None or getattr(plan, "tool", "") != "music_play"


def test_where_to_play_is_the_room_youre_in_or_asked(house: Any) -> None:
    siris, ha = house
    here.set_room("kitchen")
    assert _say(siris, "play triple j") == ["Playing triple j on the Kitchen Sonos."] and ha.mine[-1] == ("play_media", "media_player.kitchen_sonos", {"media_id": "triple j"})
    here.set_room(None)
    next(r for r in ha.rows if r["entity_id"] == "media_player.study")["state"] = "paused"
    assert isinstance(quick.plan(siris, "play triple j"), Question)
    assert _say(siris, "play triple j", "the study") == ["Where: the Kitchen Sonos or the Study Speaker?", "Playing triple j on the Study Speaker."]
    assert _say(siris, "play some music in the study") == ["Done, the Study Speaker is playing."]


def test_music_later_and_when_something_happens(house: Any) -> None:
    siris, _ = house
    plan = quick.plan(siris, "in 10 minutes tell everyone dinner's ready")
    assert plan.tool == "do_later" and plan.arguments["tool_name"] == "announce" and plan.reply.startswith("Okay, I'll say \"Dinner's ready\" everywhere ")
    assert later.add(siris, plan.arguments["tool_name"], plan.arguments["arguments"], datetime.fromisoformat(plan.arguments["at"]), plan.arguments["what"])["id"]
    plan = quick.plan(siris, "when Sam gets home play some jazz in the kitchen")
    assert plan.tool == "when_happens" and plan.arguments["what"] == "play jazz in the kitchen"
    both = quick.plan(siris, "play jazz in the kitchen and turn off the kitchen light")
    assert [s.tool for s in both.steps] == ["music_play", "home_assistant_call_service"]


def test_whats_playing(house: Any) -> None:
    siris, _ = house
    assert _say(siris, "who sings this?", "what album is this?", "what's playing in the kitchen?", "what's playing in the study?", "what's this song?") == [
        "That's Fleetwood Mac, with Dreams.", "It's from Rumours by Fleetwood Mac.", "Dreams by Fleetwood Mac, on the Kitchen Sonos.", "Nothing's playing on the Study Speaker.",
        "Dreams by Fleetwood Mac on the Kitchen Sonos."]
    assert _say(siris, "move the music to the study", "pause everything") == ["Done, it's on the Study Speaker now.", "Done, the Kitchen Sonos is paused."] and not siris.llm.sent


def test_turning_it_down_is_for_the_room_youre_in(house: Any) -> None:
    siris, ha = house
    next(r for r in ha.rows if r["entity_id"] == "media_player.study").update(state="playing")
    siris.tools._tools["home_assistant_media_control"] = _Fixed("home_assistant_media_control", {})  # noqa: SLF001
    here.set_room("kitchen")
    assert quick.plan(siris, "turn the music down").arguments["player"] == "media_player.kitchen_sonos"


def test_the_watchlist(house: Any) -> None:
    siris, _ = house
    assert _say(siris, "add the grand budapest hotel to my watchlist", "what's on my watchlist?", "take budapest off my watchlist", "what's on my watch list?") == [
        "Done, The Grand Budapest Hotel is on your watchlist.", "On your watchlist: The Grand Budapest Hotel.", "Done, The Grand Budapest Hotel is off your watchlist.",
        "Your watchlist is empty. Say \"add Dune to my watchlist\"."]
    assert quick.plan(siris, "remind me to watch the oven") is None and quick.plan(siris, "remind me to watch the game at 7pm").tool == "set_reminder"


# ---- announcements ----

def test_everyone_hears_it_and_a_room_thats_off_is_named(house: Any) -> None:
    siris, ha = house
    assert _say(siris, "tell everyone dinner's ready") == ["Done, I said it in 2 rooms."]
    assert {(s, e, d["message"]) for s, e, d in ha.mine} == {("announce", f"assist_satellite.{r}", "Dinner's ready.") for r in ("kitchen", "study")}
    ha.mine.clear()
    assert _say(siris, "tell the kitchen I'm on my way") == ["Done, I said it in the kitchen."] and [e for _, e, _ in ha.mine] == ["assist_satellite.kitchen"]
    real = ha.call_service

    def one_is_off(domain: str, service: str, entity_id: Any = None, **data: Any) -> Any:
        if entity_id == "assist_satellite.study":
            raise RuntimeError("gone")
        return real(domain, service, entity_id, **data)

    ha.call_service = one_is_off
    assert everywhere.announce(siris, "Hello.")["message"] == "Done, I said it in the kitchen. I couldn't reach the study."
    with pytest.raises(RuntimeError):
        everywhere.announce(siris, "Hello.", "study")
    with pytest.raises(ValueError, match="no voice satellite in the garage"):
        everywhere.announce(siris, "Hello.", "the garage")


def test_its_own_satellites_play_it(house: Any) -> None:
    siris, ha = house
    ha.rows = [r for r in ha.rows if not r["entity_id"].startswith("assist_satellite.")]
    heard: list[Any] = []
    siris.tools._tools["speak_in_current_room"] = type("Speak", (), {"name": "speak_in_current_room", "_speech": lambda self, m: m.encode()})()  # noqa: SLF001
    siris.satellites.register("round_13_den", "http://den.local:9000/")
    siris.satellites.list_satellites = lambda: [{"room": "round_13_den", "callback_url": "http://den.local:9000/"}]
    out = everywhere.announce(siris, "Hello.", transport=httpx.MockTransport(lambda r: (heard.append((str(r.url), r.content)), httpx.Response(200))[1]))
    assert heard == [("http://den.local:9000/play", b"Hello.")] and out["rooms"] == ["round 13 den"]


@pytest.mark.parametrize("said", ["tell the kitchen lights to turn off", "tell Sam I'm late", "tell me when dinner is ready", "tell everyone when the washing machine is done", "tell everyone about the party"])
def test_not_an_announcement(house: Any, said: str) -> None:
    plan = quick.plan(house[0], said)
    assert plan is None or getattr(plan, "tool", "") != "announce"


# ---- quiet for a while ----

class _Pushes:
    def __init__(self) -> None:
        self.sent: list[str] = []

    def send(self, message: str, **kwargs: Any) -> None:
        self.sent.append(message)

    def close(self) -> None: ...


def test_quiet_holds_what_can_wait_and_says_it_after(house: Any) -> None:
    siris, _ = house
    siris.settings.quiet_hours = ""
    pushes = _Pushes()
    client = routing.RoutedNotifyClient(pushes, siris)
    siris.pending_notifications.take(quiet.CATEGORY)
    assert _say(siris, "don't disturb me for an hour")[0].startswith("Okay, quiet until ")
    assert client.send("The washing is done") == "held" and client.send("Take the bins out", priority="high") == "pushed" and pushes.sent == ["Take the bins out"]
    assert quiet.check(siris) is None
    told: list[Any] = []
    siris.tools._tools["notify"] = _Fixed("notify", {})  # noqa: SLF001
    siris.run_tool = lambda name, arguments, **kwargs: told.append(arguments)
    assert quiet.check(siris, datetime.now(UTC) + timedelta(minutes=61)) == "- The washing is done" and told[0]["title"] == "While it was quiet"
    assert quiet.check(siris, datetime.now(UTC) + timedelta(minutes=62)) is None and quiet.until(siris) is None


def test_quiet_can_be_ended_and_its_length_read(house: Any) -> None:
    siris, _ = house
    assert _say(siris, "do not disturb for 2 hours", "you can talk again", "turn off do not disturb")[1:] == ["Okay, you'll hear from me as usual.", "I wasn't holding anything back."]
    assert quick.plan(siris, "don't disturb me for an hour and a half").arguments == {"minutes": 90} and quick.plan(siris, "be quiet") is None
    assert 0 < quick.plan(siris, "don't disturb me until tomorrow morning").arguments["minutes"] <= 36 * 60


# ---- who has what ----

def test_lending_and_getting_it_back(house: Any) -> None:
    siris, _ = house
    assert _say(siris, "I lent the drill to Sam", "who has my drill?", "where's my drill?", "what have I lent out?", "Sam gave the drill back", "what have I lent out?") == [
        "Okay, I'll remember Sam has your drill.", "Sam has your drill, since today.", "Sam has your drill, since today.", "Drill, to Sam, since today.",
        "Good, you have your drill back from Sam.", "Nothing, as far as I know. Tell me when you do: \"I lent the drill to Sam\"."]
    assert _say(siris, "I borrowed Jo's ladder", "what have I borrowed?", "I gave the ladder back to Jo") == [
        "Okay, I'll remember you borrowed the ladder from Jo.", "Ladder, from Jo, since today.", "Good, the ladder is back with Jo."] and not siris.llm.sent


@pytest.mark.parametrize("said", ["Sam has a cold", "I gave Sam a book", "the washing is back", "Sam gave the dog a treat", "I lent him a hand", "Sam has the car"])
def test_not_a_loan(house: Any, said: str) -> None:
    plan = quick.plan(house[0], said)
    assert plan is None or getattr(plan, "tool", "") not in ("lend", "returned")


def test_one_thing_is_in_one_place(house: Any) -> None:
    siris, _ = house
    loans.add(siris, "the drill", "Sam")
    loans.add(siris, "drill", "Jo")
    assert [(r["what"], r["who"]) for r in loans.every(siris)] == [("drill", "Jo")]


# ---- what it's told ----

class _Alike:
    """Everything is nearly the same as everything else, as one sentence with a word changed is to a real one."""

    def embed(self, text: str) -> list[float]:
        return [1.0, 0.0]


def test_something_new_isnt_dropped_as_a_duplicate(client: TestClient) -> None:
    from app.db.session import SessionLocal

    store = MemoryStore(SessionLocal, embedding_client=_Alike())
    who = {"user_id": "round-13"}
    first = store.remember("My passport is in the top drawer", **who)
    assert store.remember("My passport is in the car", **who)["content"] == "My passport is in the car"
    assert store.remember("The passport is in the top drawer", **who)["id"] == first["id"] and len(store.list_all(**who)) == 2
    assert store.remember("Room 12 is the study", **who)["id"] != store.remember("Room 13 is the study", **who)["id"]


def test_it_moved(house: Any) -> None:
    siris, _ = house
    assert _say(siris, "I put my passport in the top drawer", "I put my passport in the car", "where's my passport?")[2] == "Your passport is in the car."
    assert _say(siris, "remember that Sam likes his tea black", "forget that") == ["Okay, I'll remember that.", "Okay, I've forgotten it."]
    assert not any("tea" in r["content"] for r in siris.memory.list_all())
    assert _say(siris, "remember that my car is parked on level 3", "where's my car?")[1] == "Your car is parked on level 3."
    assert quick.plan(siris, "remember that the alarm code is 1234") is None


# ---- odds and ends ----

def test_odds_and_ends(house: Any) -> None:
    siris, _ = house
    siris.tools._tools["meal_plan"] = _Fixed("meal_plan", {"saved": instant._now(siris).date().isoformat(), "plan": [{"day": f"{instant._now(siris):%A}", "meal": "tacos"}]})  # noqa: SLF001
    today = instant._now(siris).date()  # noqa: SLF001
    siris.tools._tools["calendar_find_event"] = _Fixed("calendar_find_event", [{"summary": "Recycling bin", "start": (today + timedelta(days=1)).isoformat()}, {"summary": "Robin's party", "start": today.isoformat()}])  # noqa: SLF001
    assert _say(siris, "start a stopwatch", "stop the stopwatch", "stop the stopwatch", "cancel my alarm", "what's for dinner?", "which bin is it this week?")[1:] == [
        "Stopped at a moment.", "The stopwatch isn't running.", "There's no alarm set.", "Tacos, by your meal plan.", "Recycling bin: tomorrow."]
    ago = today - timedelta(days=10)
    assert _say(siris, f"how many days since {ago.day} {ago:%B}?")[0].startswith("10 days, since ")
    assert "Still on: " in _say(siris, "did I leave anything on?")[0]


def test_the_model_is_offered_them(house: Any) -> None:
    siris, _ = house
    for asked, tool in (("announce that lunch is served", "announce"), ("who borrowed my tent", "lent_and_borrowed"), ("don't disturb me while I work", "be_quiet"), ("I want to teach you a phrase", "teach_phrase")):
        assert tool in json.dumps(siris.available_tool_specs(asked, [])), asked
    assert isinstance(today := date.today(), date) and today
