"""Round forty-four: follow-ups, when things are due, what you've said before, and a house that hangs."""

from __future__ import annotations

import json
import time
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.calendar.remember import RememberedCalendar
from app.core import patience
from app.cortex import anchored, away, due, holidays, instant, leaning, told_before
from app.home_assistant.client import HomeAssistantClient, one_reading
from app.learning import stumbles
from app.sirisos.client import SirisOSClient

MELB = ZoneInfo("Australia/Melbourne")
TODAY = date(2026, 12, 29)


@pytest.fixture
def siris(client: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    from app.core.siris import get_siris

    s = get_siris()
    monkeypatch.setattr(s.settings, "timezone", "Australia/Melbourne")
    for module in (due, holidays, told_before):
        monkeypatch.setattr(module, "_now", lambda _s: datetime(2026, 12, 29, 14, 0, tzinfo=MELB))
    return s


# ---- a service that hangs ----

def _hung(seen: list[str], fine: bool = False) -> httpx.MockTransport:
    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if fine:
            return httpx.Response(200, json=[])
        raise httpx.ReadTimeout("timed out", request=request)

    return httpx.MockTransport(answer)


def test_a_house_that_hangs_is_waited_for_once_a_turn() -> None:
    seen: list[str] = []
    ha = HomeAssistantClient("http://ha/proxy", "t", transport=_hung(seen))
    with one_reading():
        for _ in range(5):
            with pytest.raises(httpx.ReadTimeout):
                ha.list_states()
        with pytest.raises(httpx.ReadTimeout):
            ha.running()
        assert len(seen) == 1 and ha.silent() is not None
    for _ in range(2):   # the next turn, or a job of its own, asks again
        with pytest.raises(httpx.ReadTimeout):
            ha.list_states()
    assert len(seen) == 3 and ha.silent() is None


def test_a_slow_command_does_not_mean_the_house_is_gone() -> None:
    seen: list[str] = []
    ha = HomeAssistantClient("http://ha", "t", transport=_hung(seen))
    with one_reading():
        with pytest.raises(httpx.HTTPError):
            ha._client.post("/api/services/light/turn_on", json={})  # noqa: SLF001
        assert ha.silent() is None


def test_sirisos_is_waited_for_once_and_not_for_long() -> None:
    waited: list[float] = []

    def answer(request: httpx.Request) -> httpx.Response:
        waited.append(request.extensions["timeout"]["read"])
        raise httpx.ReadTimeout("timed out", request=request)

    there = SirisOSClient("http://sirisos", "k", transport=httpx.MockTransport(answer))
    with patience.turn():
        for _ in range(3):
            with pytest.raises(httpx.ReadTimeout):
                there.apps()
    with pytest.raises(httpx.ReadTimeout):
        there.apps()
    assert waited == [10.0, 20.0]


def test_what_is_said_when_the_house_hangs(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    ha = HomeAssistantClient("http://ha", "t", transport=_hung([]))
    monkeypatch.setattr(siris, "_home_assistant_client", ha)
    with one_reading():
        assert away.who_is_silent(siris) is None
        with pytest.raises(httpx.ReadTimeout):
            ha.list_states()
        gone = away.silent(siris)
        assert gone is not None and away.who_is_silent(siris) == "Home Assistant"
        assert "I can't tell" in str(away.answer(siris, "c", "who's home?", gone))
        assert "its lists" in str(away.answer(siris, "c", "add milk to the shopping list", gone))
        assert away.answer(siris, "c", "tell me a joke", gone) is None


def test_a_calendar_read_that_failed_is_not_waited_for_again_at_once() -> None:
    clock, reads = [100.0], []

    class Source:
        name = "Home"

        def events_between(self, a: datetime, b: datetime) -> list[dict[str, Any]]:
            reads.append(a)
            raise TimeoutError("no answer")

    kept = RememberedCalendar(Source(), clock=lambda: clock[0])
    now = datetime.now(UTC)
    for _ in range(3):
        with pytest.raises(TimeoutError):
            kept.events_between(now, now + timedelta(days=1))
    assert len(reads) == 1
    clock[0] += 11
    with pytest.raises(TimeoutError):
        kept.events_between(now, now + timedelta(days=1))
    assert len(reads) == 2


def test_the_calendar_account_has_a_time_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.calendar import client as module

    asked: dict[str, Any] = {}
    monkeypatch.setattr(module.caldav, "DAVClient", lambda **k: asked.update(k))
    module.CalendarClient("https://dav", "u", "p")
    assert asked["timeout"] == 20


# ---- leaning on what was just said ----

def _turn(siris: Any, said: list[str], *ran: tuple[str, dict[str, Any], Any]) -> Any:
    conversation = siris.conversation.create_conversation()
    for tool, arguments, result in ran:
        siris.conversation.add_message(conversation, role="tool", content=json.dumps(result), tool_name=tool, tool_arguments=arguments)
    return SimpleNamespace(siris=siris, conversation_id=conversation, said=said)


def test_it_is_the_film_just_asked_about(siris: Any) -> None:
    turn = _turn(siris, ["have i seen mobland"], ("tautulli_watched", {"title": "mobland", "user": "me"}, {"plays": [{"show": "MobLand"}]}))
    assert leaning.ways(turn, "has Sam seen it") == ["has Sam seen MobLand"]
    assert leaning.ways(turn, "when did I last watch it") == ["when did I last watch MobLand"]
    assert leaning.ways(turn, "where am i up to") == ["where am i up to in MobLand"]
    assert leaning.ways(turn, "is it on plex") == ["is MobLand on plex"]
    assert leaning.ways(turn, "is it raining") == [] and leaning.ways(turn, "is it") == []
    assert leaning.ways(_turn(siris, ["what time is it"]), "has Sam seen it") == []


def test_there_is_the_place_just_asked_about(siris: Any) -> None:
    turn = _turn(siris, ["how far is ballarat"], ("trip_time", {"to": "Ballarat"}, {}))
    assert leaning.ways(turn, "how long would it take to get there") == ["how long will it take to get to Ballarat"]
    assert leaning.ways(turn, "when should I leave to get there by 5pm") == ["when should I leave to get to Ballarat by 5pm"]
    assert leaning.ways(turn, "what's the weather there tomorrow") == ["what's the weather in Ballarat tomorrow"]
    event = _turn(siris, ["when is the dentist"], ("calendar_find_event", {"name": "dentist"}, [{"summary": "Dentist"}]))
    assert leaning.ways(event, "when should I leave") == ["when should i leave for the dentist"]


def test_the_one_after_that_and_the_night_before(siris: Any) -> None:
    assert leaning.ways(_turn(siris, ["when's the next public holiday"]), "and the one after that") == ["when is the 2nd next public holiday"]
    assert leaning.ways(_turn(siris, ["when is the 2nd next public holiday"]), "is that a long weekend") == ["is the 2nd next public holiday a long weekend"]
    assert leaning.ways(_turn(siris, ["how did i sleep last night"]), "and the night before") == ["how did i sleep yesterday"]
    assert leaning.ways(_turn(siris, ["how did i sleep on monday"]), "the night before that") == ["how did i sleep on Sunday"]
    assert leaning.ways(_turn(siris, ["what's the temperature in the kitchen"]), "is it warmer than the office") == ["is the kitchen warmer than the office"]
    assert leaning.ways(_turn(siris, ["what's the temperature in the kitchen"]), "is it warmer than usual") == []


def test_they_are_who_was_asked_about(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.household import phones

    monkeypatch.setattr(phones, "person", lambda _s, who=None: ({}, False) if who and who.lower() == "sam" else None)
    turn = _turn(siris, ["where's Sam"])
    assert leaning.ways(turn, "when will they be home") == ["when will Sam be home"]
    assert leaning.ways(turn, "how far away are they") == ["how far away is Sam"]
    assert leaning.ways(_turn(siris, ["where's the cat"]), "when will they be home") == []


# ---- public holidays ----

def _holidays(siris: Any, text: str, rows: list[tuple[str, str]]) -> str | None:
    for name, shape, build in holidays.SHAPES:
        if m := shape.match(text):
            return build(siris, m).say({"where": "Victoria", "holidays": [{"date": d, "name": n} for d, n in rows]})  # type: ignore[union-attr]
    return None


def test_long_weekends(siris: Any) -> None:
    rows = [("2027-01-01", "New Year's Day"), ("2027-01-26", "Australia Day"), ("2027-03-08", "Labour Day"), ("2027-03-26", "Good Friday"), ("2027-03-27", "Easter Saturday"), ("2027-03-28", "Easter Sunday"), ("2027-03-29", "Easter Monday")]
    assert _holidays(siris, "when is the 2nd next public holiday", rows) == "Australia Day, Tuesday 26 January 2027, 28 days away."
    assert _holidays(siris, "is the 2nd next public holiday a long weekend", rows) == "No, it's a Tuesday."
    assert _holidays(siris, "is the next public holiday a long weekend", rows) == "Yes: Friday 1 January 2027 to Sunday 3 January 2027."
    assert _holidays(siris, "when's the next long weekend?", rows[1:]) == "Saturday 6 March 2027 to Monday 8 March 2027, for Labour Day: 67 days away."
    assert _holidays(siris, "when's the next long weekend?", rows[3:]) == "Friday 26 March 2027 to Monday 29 March 2027, for Good Friday: 87 days away."


# ---- when things are due ----

def _due(siris: Any, text: str, *found: Any) -> tuple[Any, str | None]:
    for _, shape, build in due.SHAPES:
        if (m := shape.match(text)) and (got := build(siris, m)):
            return got, got.say(*(found or (None,) * len(got.calls)))
    return None, None


def test_told_once_and_asked_later(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    told, said = _due(siris, "my rego is due on 3 March")
    assert told.calls == [("remember", {"content": "My rego is due on 3 March 2027"})] and "your rego is due on 3 March 2027, in about 9 weeks" in str(said)
    steps, asks = told.offer()
    assert steps[0].arguments == {"message": "Your rego is due on 3 March 2027", "at": "2027-02-24T09:00"} and asks == "Shall I remind you a week before?"
    assert "a month before" in _due(siris, "my passport expires 12 June 2031")[0].offer()[1]
    monkeypatch.setattr(siris.memory, "list_all", lambda **_k: [{"content": "My rego is due on 3 March 2027"}, {"content": "The boiler is due for a service at the end of June 2026"}])
    assert _due(siris, "when's my rego due?", [], {}, [])[1] == "Your rego is due on 3 March 2027, in about 9 weeks."
    assert str(_due(siris, "when is the boiler due for a service?", [], {}, [])[1]).endswith("June 2026: that was about 6 months ago.")


def test_what_is_left_alone(siris: Any) -> None:
    for text in ("my report is due on Friday", "the washing is due tomorrow", "my rego is due on 5 January", "my rego is due on 31 April", "the train is due in March",
                 "when's the next train due?", "when is it due?", "when is the power bill due?", "when does the TV warranty expire?"):
        assert _due(siris, text)[0] is None, text


def test_due_from_tasks_bills_and_the_calendar(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(siris.memory, "list_all", lambda **_k: [])
    tasks = {"overdue": [], "today": [], "week": [{"title": "Book car service", "due": "2026-12-31"}], "later": []}
    assert _due(siris, "when is my car service due?", [], tasks, [])[1] == '"Book car service" is on your list for Thursday 31 December, in 2 days.'
    assert _due(siris, "when's Netflix due?", [], {}, [{"service": "Netflix", "label": "Netflix", "kind": "renewal", "due_date": "2027-01-01"}])[1] == "The Netflix renewal is due Friday 1 January 2027, in 3 days."
    assert _due(siris, "when is my rego due?", [{"summary": "Rego", "start": "2027-02-01"}], {}, [])[1] == "Rego is in your calendar for Monday 1 February 2027, in about 5 weeks."
    assert "my rego is due on 3 March" in str(_due(siris, "when is my rego due?", [], {}, [])[1])
    assert _due(siris, "when is my rego due?", None, None, None)[1] is None   # nothing could be looked at


# ---- what was said before ----

def test_what_you_said_about_something(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(siris.memory, "list_all", lambda **_k: [{"content": "The spare key is under the blue pot"}])
    rows = [{"role": "user", "text": "what did I say about the fence?", "when": "Tue 29 Dec 13:00"}, {"role": "assistant", "text": "The fence is fine", "when": "Tue 29 Dec 13:00"},
            {"role": "user", "text": "the fence quote is $1200 from Bob.", "when": "Fri 4 Dec 10:00"}, {"role": "user", "text": "the fence quote is $1200 from Bob.", "when": "Thu 3 Dec 10:00"}]

    def ask(text: str) -> str | None:
        m = told_before._SAID.match(text)  # noqa: SLF001
        found = told_before._said(siris, m) if m else None  # noqa: SLF001
        return found.say([], rows) if found else None

    assert ask("what did I say about the fence?") == 'On 4 December you said: "the fence quote is $1200 from Bob".'
    assert ask("did I mention the fence?") == 'Yes. On 4 December you said: "the fence quote is $1200 from Bob".'
    assert ask("what did I tell you about the spare key?") == "You told me: The spare key is under the blue pot."
    assert ask("did I mention the pool?") == "Not that I can find." and ask("what did I say about the pool?") is None
    assert ask("what did I say about it?") is None and ask("what did I say about the fence yesterday?") is None


# ---- lists, leaving, and offers to learn ----

def test_a_list_there_is_not(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.cortex import own_lists as said
    from app.household import own_lists

    siris.state.set(own_lists.KEY, None)
    monkeypatch.setattr("app.cortex.clarify.states", lambda _s: [])
    found = instant.match(siris, "what's on the camping list?")
    assert found is not None and found.say(None) == 'There\'s no camping list. Say "make a camping list" and I\'ll start one.'
    assert said._none(siris, said._SHOW.match("what's on the shopping list")) is None  # type: ignore[arg-type]  # noqa: SLF001


def test_leaving_when_something_else_is_on(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.household import places

    now = datetime(2026, 12, 29, 1, 0, tzinfo=UTC)
    row = lambda title, a, b, where=None: {"summary": title, "start": (now + timedelta(hours=a)).isoformat(), "end": (now + timedelta(hours=b)).isoformat(), "location": where}  # noqa: E731
    monkeypatch.setattr(places, "for_event", lambda _s, e: {"label": "x"} if e.get("location") else None)

    def said(rows: list[dict[str, Any]]) -> str:
        monkeypatch.setattr(siris, "calendar", SimpleNamespace(events_between=lambda a, b: rows), raising=False)
        return anchored._in_between(siris, {"summary": "Dentist"}, now + timedelta(hours=3), now + timedelta(hours=4), now, MELB)  # noqa: SLF001

    assert said([row("Dentist", 4, 5), {"summary": "Leave", "start": "2026-12-29", "end": "2026-12-30"}]) == ""
    assert said([row("Site visit", 1, 3.5, "Geelong")]) == ". But Site visit runs until 3:30 pm"
    assert said([row("Lunch", 1, 2, "Geelong")]) == ". That's from where you are now, and Lunch comes first"
    assert said([row("Call", 1, 2)]) == ""


def test_two_different_things_are_not_one_said_two_ways() -> None:
    related = stumbles._related  # noqa: SLF001
    assert related("kill the lounge lights", "turn off the lounge lights") and related("whats the wether", "whats the wether like")
    assert not related("turn on the heater", "turn on the tv") and not related("what's the weather in Geelong", "what's the weather")
    assert not related("what's on tomorrow", "what's on friday")


def test_a_guest_is_told_nothing_of_it(siris: Any) -> None:
    from app.core import guest

    guest.set_mode(siris, True)
    try:
        for text in ("when's my rego due?", "what did I say about the fence?", "what's on the camping list?", "my rego is due on 3 March"):
            found = instant.match(siris, text)
            assert found is None or not found.calls, text
    finally:
        guest.set_mode(siris, False)
