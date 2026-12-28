"""Round forty-two: getting anywhere, what's been watched, public holidays, and lists and alerts gone over again."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.cortex import holidays as days_said
from app.cortex import own_lists as lists_said
from app.cortex import places as said
from app.cortex import watched
from app.household import getting_there, own_lists, places
from app.notify import outbox
from app.planning import holidays
from app.tautulli.client import TautulliClient

MELB = ZoneInfo("Australia/Melbourne")
TOWNS = {"geelong": ("Geelong", "Victoria", -38.147, 144.36), "tullamarine": ("Tullamarine", "Victoria", -37.7, 144.88), "paris": ("Paris", "Île-de-France", 48.85, 2.35), "rock": ("Rock Creek", "Texas", 30.0, -97.0)}


@pytest.fixture
def siris(client: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    from app.core.siris import get_siris
    from app.plugins.builtin.phones import MyPlacesTool

    s = get_siris()

    def find(name: str) -> dict[str, Any] | None:
        row = TOWNS.get(name.split(",")[0].strip().lower())
        return dict(zip(("name", "admin1", "latitude", "longitude"), row, strict=True)) if row else None

    monkeypatch.setattr(s, "_weather_client", SimpleNamespace(find_place=find), raising=False)
    monkeypatch.setitem(s.tools._tools, "my_places", MyPlacesTool(s))  # noqa: SLF001
    keys = (places.KEY, places.ASKED_KEY, own_lists.KEY, own_lists.OPEN_KEY, outbox.KEY)
    for k in keys:
        s.state.set(k, None)
    yield s
    for k in keys:
        s.state.set(k, None)


# ---- places ----

def _tell(siris: Any, text: str) -> Any:
    plan = said.command(siris, text)
    return siris.tools.get("my_places").run(**plan.arguments)["message"] if plan else None


def test_a_place_is_told_kept_and_forgotten(siris: Any) -> None:
    assert _tell(siris, "the gym is in Geelong") == "Okay, the gym is in Geelong, Victoria."
    assert _tell(siris, "the airport is at 12 Airport Drive, Tullamarine VIC 3043") == "Okay, the airport is at 12 Airport Drive, Tullamarine VIC 3043."
    assert places.resolve(siris, "the airport")["lat"] == -37.7 and places.resolve(siris, "my gym")["name"] == "the gym"
    assert "The gym is in Geelong" in places.every(siris)["message"]
    assert "forgotten" in _tell(siris, "forget where the gym is") and places.resolve(siris, "the gym") is None
    with pytest.raises(ValueError, match="couldn't find"):
        places.save(siris, "the office", "Nowhereville")


@pytest.mark.parametrize("text", ["the dentist is at 3pm on Friday", "the passport is in the kitchen", "the gym is at 5:30", "the car keys are in the drawer", "it's in Geelong", "in 5 minutes", "the shop is in the garage"])
def test_what_does_not_say_where_a_place_is(siris: Any, text: str) -> None:
    assert said.command(siris, text) is None


def test_being_asked_where_it_is(siris: Any) -> None:
    said._unknown(siris, "the beach").say()  # type: ignore[union-attr]  # noqa: SLF001
    assert said.command(siris, "in 5 minutes") is None and said.command(siris, "what's the time") is None
    assert _tell(siris, "it's in Geelong") == "Okay, the beach is in Geelong, Victoria."
    assert said.command(siris, "it's in Geelong") is None   # answered


def test_towns_by_name_only_when_that_is_the_name(siris: Any) -> None:
    states = [{"entity_id": "zone.home", "state": "0", "attributes": {"latitude": -37.8, "longitude": 144.9}}]
    assert getting_there.anywhere(siris, states, "Geelong")["label"] == "Geelong"
    assert getting_there.anywhere(siris, states, "home")["entity"] == "zone.home"
    for name in ("rock", "the rock", "work", "boil an egg"):
        assert getting_there.anywhere(siris, states, name) is None, name


def _trip(minutes: int | None, traffic: bool = False, **more: Any) -> dict[str, Any]:
    return {"who": "Alex", "you": True, "to": "the airport", "there": False, "at": "home", "km": 20.0, "minutes": minutes, "usual_minutes": None, "traffic": traffic, **more}


def test_when_to_leave_and_when_you_would_arrive(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(said, "_goes", lambda _s, _t: (True, None))
    monkeypatch.setattr(said, "_now", lambda _s: datetime(2027, 1, 5, 14, 0, tzinfo=MELB))
    monkeypatch.setattr(siris.settings, "leave_by_extra_minutes", 5)
    m = said._LEAVE.match("when should I leave to get to the airport by 5")  # noqa: SLF001
    answer = said._leave(siris, m)  # type: ignore[arg-type]  # noqa: SLF001
    assert m and answer and answer.calls == [("trip_time", {"to": "the airport"})]
    assert answer.say(_trip(26)) == "Leave by 4:29 pm to get to the airport by 5 pm. It's 26 minutes by car, plus 5 to spare. That's a rough guess from the distance."
    assert "traffic as it is now" in str(answer.say(_trip(26, True)))
    assert str(answer.say(_trip(200, True))).startswith("Now: it's 3 hours and 20 minutes")
    assert "isn't sharing its location" in str(answer.say(_trip(None, km=None))) and "too far" in str(answer.say(_trip(None)))
    m = said._ARRIVE.match("what time will I get to the airport if I leave at 3")  # noqa: SLF001
    assert str(said._arrive(siris, m).say(_trip(26, True))).startswith("About 3:26 pm")  # type: ignore[arg-type, union-attr]  # noqa: SLF001
    assert said._time(siris, "9am") == datetime(2027, 1, 6, 9, 0, tzinfo=MELB) and said._time(siris, "25") is None  # noqa: SLF001


# ---- public holidays ----

def test_holidays_are_the_states_own() -> None:
    assert holidays.where("Australia/Melbourne") == ("AU", "VIC", "Victoria") and holidays.where("Pacific/Auckland")[0] == "NZ"  # type: ignore[index]
    vic = {r["name"]: r["date"] for r in holidays.between("Australia/Melbourne", date(2027, 1, 1), date(2027, 12, 31)) or []}
    assert vic["Labour Day"] == "2027-03-08" and vic["Melbourne Cup Day"] == "2027-11-02" and vic["the extra day for Boxing Day"] == "2027-12-28"
    assert "Melbourne Cup Day" not in {r["name"] for r in holidays.between("Australia/Perth", date(2027, 1, 1), date(2027, 12, 31)) or []}
    assert holidays.where("UTC") is None and holidays.between("UTC", date(2027, 1, 1), date(2027, 2, 1)) is None


@pytest.mark.parametrize(("asked", "expect"), [
    ("when's the next public holiday", "New Year's Day, Friday 1 January 2027, 3 days away."),
    ("how many days until the next public holiday", "3 days away: New Year's Day, Friday 1 January 2027."),
    ("is Friday a public holiday", "Yes, it's New Year's Day."),
    ("is Monday a public holiday", "No, Monday 4 January isn't a public holiday in Victoria."),
    ("is it a public holiday today", "No, today isn't a public holiday in Victoria."),
    ("any public holidays in june", "1 in June: King's Birthday, Monday 14 June 2027."),
    ("any public holidays next week", "No public holidays next week in Victoria."),
    ("when's labour day", "Monday 8 March 2027."),
    ("when is canberra day", "That isn't a public holiday in Victoria."),
])
def test_holidays_said(asked: str, expect: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core import clock
    from app.plugins.builtin.holidays import PublicHolidaysTool

    now = datetime(2026, 12, 29, 9, 0, tzinfo=MELB)
    monkeypatch.setattr(days_said, "_now", lambda _s: now)
    monkeypatch.setattr(clock, "now_local", lambda _z: now)
    fake = SimpleNamespace(settings=SimpleNamespace(timezone="Australia/Melbourne"))
    found = next(f for _n, rx, build in days_said.SHAPES if (m := rx.match(asked)) and (f := build(fake, m)))
    assert found.say(PublicHolidaysTool(fake).run(**found.calls[0][1])) == expect


# ---- what's been watched ----

def _plays(rows: list[dict[str, Any]]) -> tuple[TautulliClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"response": {"result": "success", "data": {"data": rows}}})

    return TautulliClient("http://tautulli", "k", transport=httpx.MockTransport(answer)), seen


def _film(title: str, at: int, done: float = 1, percent: int = 98) -> dict[str, Any]:
    return {"media_type": "movie", "title": title, "full_title": title, "grandparent_title": "", "date": at, "watched_status": done, "percent_complete": percent, "friendly_name": "Alex"}


def _episode(show: str, n: int, at: int) -> dict[str, Any]:
    return {"media_type": "episode", "title": f"Part {n}", "full_title": f"{show} - Part {n}", "grandparent_title": show, "parent_media_index": 2, "media_index": n, "date": at, "watched_status": 1, "percent_complete": 99}


def test_plays_are_only_of_the_title_asked_for() -> None:
    client, seen = _plays([_film("Dune", 100), _film("Dune Drifter", 200), _film("Dune", 300, 0.25, 30), _episode("Dune", 1, 50)])
    rows = client.plays_of("dune", [1, 2])
    assert [r["date"] for r in rows] == [300, 100, 50] and not rows[0]["finished"] and rows[1]["finished"]
    assert seen[0].url.params["user_id"] == "1,2" and seen[0].url.params["search"] == "dune"
    assert [r["title"] for r in _plays([_film("Dune: Part Two", 100)])[0].plays_of("Dune")] == ["Dune: Part Two"]
    assert _plays([_film("Dune: Part Two", 100), _film("Dune: Part One", 90)])[0].plays_of("Dune") == []   # which one?
    assert len(_plays([_film("Mr. and Mrs. Smith", 100)])[0].plays_of("Mr & Mrs Smith")) == 1


def _watched(asked: str, rows: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch) -> str | None:
    from app.plugins.builtin.tautulli import TautulliWatchedTool

    monkeypatch.setattr(watched, "_now", lambda _s: datetime(2027, 1, 5, 14, 0, tzinfo=MELB))
    client, _ = _plays(rows)
    tool = TautulliWatchedTool(client, "alex")
    monkeypatch.setattr(tool, "_mine", lambda: ("alex", [1]))
    found = next((f for _n, rx, build in watched.SHAPES if (m := rx.match(asked)) and (f := build(None, m))), None)
    return found.say(tool.run(**found.calls[0][1])) if found else None


def test_what_has_been_seen(monkeypatch: pytest.MonkeyPatch) -> None:
    at = int(datetime(2027, 1, 2, 20, 0, tzinfo=MELB).timestamp())
    assert _watched("have I seen Dune", [_film("Dune", at)], monkeypatch) == "Yes, you watched Dune last Saturday."
    assert _watched("have I seen Dune", [_film("Dune", at, 0.25, 30)], monkeypatch) == "Only part of it: You watched 30% of Dune last Saturday."
    assert "Not on Plex, as far as" in str(_watched("have I seen Dune", [], monkeypatch))
    show = [_episode("The Office", 4, at), _episode("The Office", 3, at - 9000)]
    assert _watched("what episode of The Office am I up to", show, monkeypatch) == "The Office: the last you watched was season 2 episode 4, Part 4, last Saturday."
    assert _watched("when did I last watch The Office", show, monkeypatch) == "You've watched 2 episodes of The Office. The last was season 2 episode 4, Part 4, last Saturday."
    for text in ("have you seen my keys", "did I see the doctor", "have I seen it", "have I watched Dune last night"):
        assert _watched(text, [], monkeypatch) is None, text


def test_a_guest_is_not_told_what_anyone_watched() -> None:
    from app.core import guest

    assert all(guest.is_personal_tool(n, None) for n in ("tautulli_watched", "tautulli_recent_history", "tautulli_home_stats", "tautulli_get_users"))


# ---- lists and alerts, gone over again ----

def test_yes_is_for_the_list_only_when_it_was_just_asked(siris: Any) -> None:
    own_lists.make(siris, "camping", ["Tent", "Torch"])
    here, elsewhere = siris.conversation.create_conversation(), siris.conversation.create_conversation()
    siris.conversation.add_message(here, role="assistant", content=own_lists.walk(siris)["message"])
    assert lists_said.command(siris, "yes", here) is not None and lists_said.command(siris, "yes", elsewhere) is None
    siris.conversation.add_message(here, role="assistant", content="Shall I turn the lights off?")
    assert lists_said.command(siris, "yes", here) is None
    plan = lists_said.command(siris, "continue the list", here)
    assert plan is not None and siris.tools.get("my_lists").run(**plan.arguments)["message"] == "Tent?"


def test_the_list_is_home_assistants_unless_ones_own_was_just_used(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.cortex import clarify

    monkeypatch.setattr(clarify, "states", lambda _s: [{"entity_id": "todo.shopping", "state": "1", "attributes": {"friendly_name": "Shopping"}}])
    own_lists.make(siris, "camping", ["Tent"])
    assert lists_said.command(siris, "add milk to the list") is not None
    now = siris.state.get(own_lists.OPEN_KEY)
    siris.state.set(own_lists.OPEN_KEY, {**now, "at": (datetime.fromisoformat(now["at"]) - timedelta(minutes=10)).isoformat()})
    assert lists_said.command(siris, "add milk to the list") is None and lists_said.command(siris, "add rope to the camping list") is not None


def test_a_long_outage_keeps_the_pressing_alerts(siris: Any) -> None:
    outbox.keep(siris, "Leak", "Water under the sink", "urgent", buttons=True)
    for n in range(outbox.MOST + 5):
        outbox.keep(siris, "Note", f"Thing {n}")
    rows = outbox.waiting(siris)
    assert len(rows) == outbox.MOST and rows[0]["title"] == "Leak" and "to answer" in rows[0]["message"] and rows[-1]["message"] == f"Thing {outbox.MOST + 4}"
