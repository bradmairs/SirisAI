"""Round forty-three: own lists in SirisOS, when to leave for what's in the calendar, one reading of the house a turn, and guests."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.core import guest
from app.core.user_context import _current_user_id
from app.cortex import anchored, around, here
from app.home_assistant.client import HomeAssistantClient, one_reading
from app.household import getting_there, own_lists, places
from app.weather.client import WeatherClient

MELB = ZoneInfo("Australia/Melbourne")
TOWNS = {"geelong": ("Geelong", "Victoria", -38.147, 144.36), "ballarat": ("Ballarat", "Victoria", -37.56, 143.85)}


@pytest.fixture
def siris(client: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    from app.core.siris import get_siris

    s = get_siris()

    def find(name: str) -> dict[str, Any] | None:
        if name.lower() == "nowhere":
            raise httpx.ConnectTimeout("slow")
        row = TOWNS.get(name.split(",")[0].strip().lower())
        return dict(zip(("name", "admin1", "latitude", "longitude"), row, strict=True)) if row else None

    monkeypatch.setattr(s, "_weather_client", SimpleNamespace(find_place=find), raising=False)
    monkeypatch.setattr("app.cortex.clarify.states", lambda _s: [])
    monkeypatch.setattr(places, "_towns", {})
    keys = (places.KEY, f"{places.KEY}:sam", places.ASKED_KEY, own_lists.KEY, own_lists.OPEN_KEY, own_lists.GONE_KEY, guest.STATE_KEY)
    for k in keys:
        s.state.set(k, None)
    yield s
    for k in keys:
        s.state.set(k, None)


# ---- lists, from SirisOS ----

def test_lists_are_made_and_changed_through_the_hub(siris: Any, client: Any) -> None:
    base = "/siris/hub/v1/lists"
    made = client.post(f"{base}/own", json={"name": "camping checklist", "items": ["tent", "torch"]}).json()["own"][0]
    assert made["name"] == "Camping checklist" and [i["text"] for i in made["items"]] == ["Tent", "Torch"]
    one = f"{base}/own/{made['id']}"
    assert client.post(f"{one}/items/done", json={"item": "Tent"}).json()["own"][0]["items"][0]["done"] is True
    assert client.post(f"{one}/items/done", json={"item": "Tent", "done": False}).json()["own"][0]["items"][0]["done"] is False
    assert [i["text"] for i in client.post(f"{one}/items", json={"item": "matches"}).json()["own"][0]["items"]] == ["Tent", "Torch", "Matches"]
    assert len(client.post(f"{one}/items/remove", json={"item": "Torch"}).json()["own"][0]["items"]) == 2
    assert client.post(f"{one}/items/remove", json={"item": "boat"}).status_code == 409
    gone = client.delete(one).json()
    assert gone["own"] == [] and gone["can_restore"] == "Camping checklist"
    assert client.post(f"{one}/again").status_code == 404
    assert client.post(f"{base}/own/restore").json()["own"][0]["id"] == made["id"]


def test_lists_stay_put_and_are_named_well(siris: Any, client: Any) -> None:
    for name in ("camping", "packing for Lorne"):
        own_lists.make(siris, name, ["Tent"])
    rows = client.get("/siris/hub/v1/lists").json()["own"]
    assert [r["name"] for r in rows] == ["Packing list for Lorne", "Camping list"]
    after = client.post(f"/siris/hub/v1/lists/own/{rows[1]['id']}/items/done", json={"item": "Tent"}).json()["own"]
    assert [r["id"] for r in after] == [r["id"] for r in rows]


def test_a_guest_sees_and_changes_no_lists(siris: Any, client: Any) -> None:
    own_lists.make(siris, "presents", ["Book"])
    guest.set_mode(siris, True)
    assert client.get("/siris/hub/v1/lists").json()["own"] is None
    assert client.post("/siris/hub/v1/lists/own", json={"name": "x"}).status_code == 403


def test_ticking_on_a_phone_leaves_the_speaker_where_it_was(siris: Any, client: Any) -> None:
    own_lists.make(siris, "camping", ["Tent", "Torch", "Hat"])
    key = next(iter(own_lists.every(siris)))
    own_lists.walk(siris)
    client.post(f"/siris/hub/v1/lists/own/{key}/items/done", json={"item": "Hat"})
    assert own_lists.reply(siris, "yes")["message"] == "Torch?"
    client.post(f"/siris/hub/v1/lists/own/{key}/items/remove", json={"item": "Tent"})   # what's asked about has moved
    assert own_lists.walking(siris) is None
    client.post("/siris/hub/v1/lists/own", json={"name": "presents"})
    assert not own_lists.current(siris)["asked"]   # type: ignore[index]


# ---- when to leave ----

def _event(title: str, where: str | None, hours: float = 3) -> dict[str, Any]:
    at = datetime.now(UTC) + timedelta(hours=hours)
    return {"summary": title, "start": at.isoformat(), "end": (at + timedelta(hours=1)).isoformat(), "location": where}


def test_where_an_event_is(siris: Any) -> None:
    street = places.for_event(siris, _event("Dentist", "Smile Clinic\n12 Example Street, Geelong VIC 3220, Australia"))
    assert street and street["at"] == (-38.147, 144.36) and "12 Example Street" in street["send"] and street["label"] == "Dentist"
    assert places.for_event(siris, _event("Lunch", "The Old Pub, Ballarat"))["at"] == (-37.56, 143.85)   # type: ignore[index]
    assert places.for_event(siris, _event("Dentist", "Smile Clinic")) is None
    places.save(siris, "the dentist", "Geelong")
    assert places.for_event(siris, _event("Dentist check-up", None)) and places.for_event(siris, _event("Dentist", "Smile Clinic"))
    assert places.for_event(siris, _event("Dentist", "Zoom call")) is None
    unknown = places.for_event(siris, _event("Visit", "3 Example Road, Nowhere"))   # the lookup is down: Waze may know the street
    assert unknown and unknown["at"] is None and unknown["send"]


def test_only_a_town_is_ever_looked_up() -> None:
    assert places._towns_in("Smile Clinic, 12 Example Street, Geelong VIC 3220, Australia") == ["Geelong"]  # noqa: SLF001
    assert places._towns_in("12 Example Street Geelong") == ["Geelong"]  # noqa: SLF001
    assert places._towns_in("Sam's place") == [] and places._towns_in("Unit 4/12 Example St") == []  # noqa: SLF001


def _leaving(siris: Any, monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, Any]], minutes: int | None = 60, traffic: bool = False) -> None:
    monkeypatch.setattr(siris, "calendar", SimpleNamespace(events_between=lambda a, b: rows), raising=False)
    monkeypatch.setattr(siris, "_home_assistant_client", object(), raising=False)
    monkeypatch.setattr(siris.settings, "leave_by_extra_minutes", 5)
    monkeypatch.setattr(getting_there, "trip", lambda _s, end=None, **_k: {"there": False, "at": "home", "km": 65.0, "minutes": minutes, "traffic": traffic})


def test_when_to_leave_for_the_next_thing(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _leaving(siris, monkeypatch, [_event("Call the bank", None, 1), _event("Lunch", "Pub, Ballarat")])
    said = anchored._leave_next(siris, anchored._LEAVE_NEXT.match("when do I need to leave")).say()  # type: ignore[arg-type, union-attr]  # noqa: SLF001
    assert said.startswith("Leave ") and "about 1 hour by car, going by the distance, with 5 to spare" in said and "Lunch is" in said
    left = anchored._leave_next(siris, anchored._LEAVE_NEXT.match("how long until I need to leave")).say()  # type: ignore[arg-type, union-attr]  # noqa: SLF001
    assert left.startswith("1 hour and 5")
    _leaving(siris, monkeypatch, [_event("Lunch", "Pub, Ballarat", 0.5)], 60, True)
    assert anchored._leave_next(siris, anchored._LEAVE_NEXT.match("do I need to leave yet")).say().startswith("Now: it's about 1 hour by car in the traffic now")  # type: ignore[arg-type, union-attr]  # noqa: SLF001
    _leaving(siris, monkeypatch, [_event("Call the bank", None, 1)])
    assert "nothing coming up that I know the way to. Call the bank" in anchored._leave_next(siris, anchored._LEAVE_NEXT.match("when should we leave")).say()  # type: ignore[arg-type, union-attr]  # noqa: SLF001


def test_the_alert_covers_a_place_it_was_told(siris: Any) -> None:
    from app.meetings import leave

    places.save(siris, "the gym", "Geelong")
    assert leave._told(siris, {"location": "Gym"}) == "-38.14700,144.36000" and leave._told(siris, {"location": "Boardroom"}) is None  # noqa: SLF001


# ---- places ----

def test_somebody_elses_office_is_theirs(siris: Any) -> None:
    places.save(siris, "the office", "Geelong")
    token = _current_user_id.set("sam")
    try:
        assert places.known(siris)["office"]["where"].startswith("Geelong")
        places.save(siris, "the office", "Ballarat")
        assert places.known(siris)["office"]["where"].startswith("Ballarat")
    finally:
        _current_user_id.reset(token)
    assert places.known(siris)["office"]["where"].startswith("Geelong")


def test_a_lookup_that_is_down_is_said_and_one_that_worked_is_kept(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="isn't answering"):
        places.save(siris, "the vet", "nowhere")
    assert places._find(siris, "Geelong") is not None  # noqa: SLF001
    monkeypatch.setattr(siris, "_weather_client", SimpleNamespace(find_place=lambda _n: 1 / 0))
    assert places._find(siris, "geelong")["name"] == "Geelong"   # type: ignore[index]  # noqa: SLF001


def test_two_towns_of_one_name() -> None:
    rows = [{"name": "Newcastle", "admin1": "New South Wales", "country": "Australia", "latitude": -32.9, "longitude": 151.8, "population": 322000},
            {"name": "Newcastle", "admin1": "England", "country": "United Kingdom", "latitude": 54.97, "longitude": -1.61, "population": 9_000_000}]
    client = WeatherClient("http://weather", -37.8, 144.9, transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"results": rows})))
    assert client.find_place("Newcastle")["alike"] and client.find_place("Newcastle, England")["admin1"] == "England"   # type: ignore[index]
    assert not client.find_place("Newcastle, England")["alike"] and places._in("Newcastle in England") == "Newcastle, England"   # type: ignore[index]  # noqa: SLF001


# ---- the house, read once ----

def test_the_house_is_read_once_a_turn_until_something_changes() -> None:
    reads: list[str] = []
    states = [{"entity_id": "light.a", "state": "off", "attributes": None}]

    def answer(request: httpx.Request) -> httpx.Response:
        reads.append(request.method)
        if request.method == "POST":
            states[0]["state"] = "on"
            return httpx.Response(200, json=[])
        return httpx.Response(200, json=states)

    ha = HomeAssistantClient("http://ha", "t", transport=httpx.MockTransport(answer))
    ha.list_states(), ha.list_states()
    assert reads == ["GET", "GET"]   # not in a turn: always read afresh
    with one_reading():
        first = ha.list_states()
        first[0]["attributes"]["x"] = 1
        assert ha.list_states("light")[0]["attributes"] == {} and len(reads) == 3
        ha.call_service("light", "turn_on", "light.a")
        assert ha.list_states()[0]["state"] == "on"
    ha.list_states()
    assert reads.count("GET") == 5


# ---- guests, and spelling ----

def test_a_guest_is_not_told_where_people_are() -> None:
    rows = [{"entity_id": "light.a", "state": "on"}, {"entity_id": "person.sam", "state": "home"}, {"entity_id": "device_tracker.phone", "state": "home"}]
    assert guest.withhold(rows) == rows[:1] and guest.withhold({"matches": rows})["matches"] == rows[:1]
    assert "state" not in guest.withhold(rows[1])
    assert all(guest.is_personal_tool(n, "misc") for n in ("weekly_review", "price_watches", "career_drafts", "list_pending_notifications", "home_assistant_get_history"))


def test_a_guest_asking_home_assistant(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.plugins.builtin.home_assistant import HomeAssistantListEntitiesTool

    ha = SimpleNamespace(list_states=lambda domain=None: [{"entity_id": "person.sam", "state": "home"}, {"entity_id": "light.a", "state": "on"}])
    monkeypatch.setitem(siris.tools._tools, "home_assistant_list_entities", HomeAssistantListEntitiesTool(ha))  # type: ignore[arg-type]  # noqa: SLF001
    assert "person.sam" in json.dumps(siris.run_tool("home_assistant_list_entities", {}, trigger="chat: x"))
    guest.set_mode(siris, True)
    assert "person.sam" not in json.dumps(siris.run_tool("home_assistant_list_entities", {}, trigger="chat: x"))


def test_spelling_is_for_what_was_said_aloud() -> None:
    m = around._SPELL.match("how do you spell necessary")  # noqa: SLF001
    assert m and around._spell(None, m) is None   # type: ignore[arg-type]  # noqa: SLF001
    token = here._aloud.set(True)  # noqa: SLF001
    try:
        assert around._spell(None, m).say() == "Necessary: N, E, C, E, S, S, A, R, Y."   # type: ignore[arg-type, union-attr]  # noqa: SLF001
        assert around._spell(None, around._SPELL.match("how is Sam")) is None   # type: ignore[arg-type]  # noqa: SLF001
    finally:
        here._aloud.reset(token)  # noqa: SLF001
