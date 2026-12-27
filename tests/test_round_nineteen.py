"""4.104.0: films and shows, the cameras, the Wi-Fi, power, updates and small facts, without the model."""

import asyncio
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.cortex import facts, instant, premises, quick, screens
from app.cortex.clarify import Question
from app.cortex.orchestrator import Cortex
from app.cortex.quick import QuickPlan
from app.frigate.client import FrigateClient
from app.household import energy
from app.plugins.base import ToolPermission
from app.plugins.builtin import frigate, household, household_more, plex, radarr, sonarr, unifi
from app.plugins.builtin.currency import CurrencyConvertTool
from app.radarr.client import RadarrClient, usual
from app.sonarr.client import SonarrClient
from app.voice.confirmations import describe_call
from tests.test_round_nine import _house
from tests.test_round_twelve import _Model, _tool

NOW = datetime(2026, 12, 9, 15, 20, tzinfo=UTC)   # a Wednesday; the tests' house is on UTC

FILMS = [{"id": 1, "title": "Heat", "year": 1995, "hasFile": True, "monitored": True, "status": "released", "qualityProfileId": 4, "path": "/films/Heat (1995)"},
         {"id": 2, "title": "The Matrix", "year": 1999, "hasFile": False, "monitored": True, "status": "released", "qualityProfileId": 4, "path": "/films/The Matrix"},
         {"id": 3, "title": "Milk", "year": 2008, "hasFile": True, "monitored": True, "status": "released", "qualityProfileId": 1, "path": "/old/Milk"},
         {"id": 4, "title": "Moana", "year": 2016, "hasFile": False, "monitored": True, "status": "released", "qualityProfileId": 4, "path": "/films/Moana"}]
SHOWS = [{"id": 7, "title": "Andor", "year": 2022, "monitored": True, "status": "continuing", "qualityProfileId": 2, "path": "/tv/Andor", "seasons": [
    {"seasonNumber": 0, "monitored": False}, {"seasonNumber": 1, "monitored": True, "statistics": {"episodeFileCount": 12, "episodeCount": 12, "totalEpisodeCount": 12}},
    {"seasonNumber": 2, "monitored": False, "statistics": {"episodeFileCount": 3, "episodeCount": 3, "totalEpisodeCount": 12}},
    {"seasonNumber": 3, "monitored": True, "statistics": {"episodeFileCount": 0, "episodeCount": 0, "totalEpisodeCount": 10}}]}]


class _Arr:
    """Radarr or Sonarr."""

    def __init__(self, rows: list[dict[str, Any]], found: list[dict[str, Any]], queue: list[dict[str, Any]], calendar: list[dict[str, Any]]) -> None:
        self.rows, self.found, self.queue, self.calendar, self.sent = rows, found, queue, calendar, []   # type: ignore[var-annotated]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        import json

        path = request.url.path.removeprefix("/api/v3/")
        if request.method != "GET":
            self.sent.append((request.method, path, json.loads(request.content)))
            return httpx.Response(200, json={"id": 99, "title": "x"})
        if path.startswith("series/") and path != "series/lookup":
            return httpx.Response(200, json=self.rows[0])
        return httpx.Response(200, json={
            "movie": self.rows, "series": self.rows, "movie/lookup": self.found, "series/lookup": self.found, "queue": {"records": self.queue}, "calendar": self.calendar,
            "rootfolder": [{"id": 1, "path": "/old", "freeSpace": 1}, {"id": 2, "path": "/films", "freeSpace": 1}, {"id": 3, "path": "/tv", "freeSpace": 1}],
            "qualityprofile": [{"id": 1, "name": "Any"}, {"id": 2, "name": "HD"}, {"id": 4, "name": "4K"}]}[path])


@pytest.fixture
def home(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> Any:
    siris, _ = _house()
    kept = dict(siris.tools._tools)  # noqa: SLF001
    screens._kept.clear()  # noqa: SLF001
    premises._cameras.clear()  # noqa: SLF001
    for module in (facts, screens, premises):
        monkeypatch.setattr(module, "_now", lambda s: NOW)
    siris.add = lambda *tools: siris.tools._tools.update({t.name: t for t in tools})  # noqa: SLF001
    yield siris
    siris.tools._tools.clear()  # noqa: SLF001
    siris.tools._tools.update(kept)  # noqa: SLF001
    del siris.add


def _arr(siris: Any, films: Any = None, shows: Any = None) -> tuple[_Arr, _Arr]:
    f = _Arr(FILMS, [{"title": "Dune", "year": 2021, "tmdbId": 438631}, {"title": "Dune", "year": 1984, "tmdbId": 841}, {"title": "Severance", "year": 2006, "tmdbId": 5}, {"title": "The Matrix", "year": 1999, "tmdbId": 603}],
             [{"id": 1, "movieId": 4, "title": "Moana.2016.1080p", "status": "downloading", "timeleft": "00:20:00", "size": 1000, "sizeleft": 400}],
             [{"title": "The Matrix", "inCinemas": "2026-12-11T00:00:00Z", "digitalRelease": "2027-02-02T00:00:00Z"}, {"title": "Heat", "inCinemas": "1995-12-15T00:00:00Z"}])
    s = _Arr(SHOWS, [{"title": "Severance", "year": 2022, "tvdbId": 371980}], [], [{"title": "x", "seasonNumber": 2, "episodeNumber": 4, "airDate": "2026-12-08", "series": {"title": "Andor"}},
                                                                                    {"title": "y", "seasonNumber": 2, "episodeNumber": 5, "airDate": "2026-12-11", "series": {"title": "Andor"}}])
    rc, sc = RadarrClient("http://r", "k"), SonarrClient("http://s", "k")
    rc._client, sc._client = (httpx.Client(base_url="http://x", transport=httpx.MockTransport(a)) for a in (f, s))  # noqa: SLF001
    siris.add(radarr.RadarrListMoviesTool(rc), radarr.RadarrQueueTool(rc), radarr.RadarrAddMovieTool(rc), radarr.RadarrSearchMovieTool(rc), radarr.RadarrCalendarTool(rc),
              sonarr.SonarrListSeriesTool(sc), sonarr.SonarrQueueTool(sc), sonarr.SonarrAddSeriesTool(sc), sonarr.SonarrSearchSeriesTool(sc), sonarr.SonarrCalendarTool(sc))
    return f, s


def _ask(siris: Any, said: str) -> str | None:
    found = instant.match(siris, said)
    return instant.answer(siris, found, lambda n, a: siris.run_tool(n, a))[0] if found else None


# ---- films and shows ----

def test_getting_something_new_names_it_and_asks_first(home: Any) -> None:
    films, _ = _arr(home)
    plan = quick.plan(home, "download Dune")
    assert isinstance(plan, QuickPlan) and plan.tool == "radarr_add_movie"
    assert plan.arguments == {"tmdb_id": 438631, "title": "Dune", "quality_profile_id": 4, "root_folder_path": "/films", "search_now": True, "year": 2021}   # where most films are
    assert describe_call(plan.tool, plan.arguments) == "add the film Dune (2021) and download it"
    assert quick.plan(home, "download Dune (1984)").arguments["tmdb_id"] == 841
    assert home.tools.get("radarr_add_movie").permission == ToolPermission.CONFIRM_REQUIRED
    home.llm = _Model()
    c = home.conversation.create_conversation()
    result = asyncio.run(Cortex().process(home, c, "add the film Dune to Radarr", use_planner=True, use_context=False))
    assert result.pending_confirmation and result.pending_confirmation[0] == "radarr_add_movie" and not films.sent and not home.llm.sent


def test_a_name_that_is_both_a_film_and_a_show_is_asked_about(home: Any) -> None:
    _arr(home)
    asked = quick.plan(home, "download Severance")
    assert isinstance(asked, Question) and asked.text == "The film Severance (2006) or the show Severance (2022)?"
    assert quick.plan(home, "download the show Severance").tool == "sonarr_add_series"
    home.llm = _Model()
    c = home.conversation.create_conversation()
    asyncio.run(Cortex().process(home, c, "download Severance", use_planner=True, use_context=False))
    result = asyncio.run(Cortex().process(home, c, "the show", use_planner=True, use_context=False))
    assert result.pending_confirmation and result.pending_confirmation[0] == "sonarr_add_series" and not home.llm.sent


def test_what_is_already_followed(home: Any) -> None:
    _, shows = _arr(home)
    again = quick.plan(home, "download the Matrix")
    assert (again.tool, again.arguments, again.reply) == ("radarr_search_movie", {"movie_id": 2}, "The Matrix (1999) is on your list but isn't here yet. I'm looking for it again.")
    assert quick.plan(home, "download Heat") is None and _ask(home, "download Heat") == "You already have Heat (1995)."
    assert quick.plan(home, "download Moana") is None and _ask(home, "download Moana") == "Moana (2016) is already downloading: 60% done, about 20 minutes left."
    season = quick.plan(home, "get season two of Andor")
    assert season.arguments == {"series_id": 7, "season": 2}
    home.run_tool(season.tool, season.arguments)
    assert [(m, p) for m, p, _ in shows.sent] == [("PUT", "series/7"), ("POST", "command")]   # it isn't followed, so Sonarr is asked to first
    assert shows.sent[0][2]["seasons"][2]["monitored"] is True and shows.sent[1][2] == {"name": "SeasonSearch", "seriesId": 7, "seasonNumber": 2}
    assert _ask(home, "download season 1 of Andor") == "You already have season 1 of Andor: 12 episodes."
    assert _ask(home, "download the new season of Andor") == "Season 3 of Andor isn't out yet."
    assert _ask(home, "get Andor season 9") == "I can't see a season 9 of Andor yet."


@pytest.mark.parametrize(("said", "answer"), [
    ("is Moana downloaded yet?", "Not yet: Moana is 60% done, about 20 minutes left."),
    ("how long until Moana is ready", "Not yet: Moana is 60% done, about 20 minutes left."),
    ("is Heat downloaded", "Yes, Heat (1995) is here."),
    ("has the Matrix finished downloading?", "Not yet, and it isn't downloading. The Matrix (1999) is on your list, but no copy has been found."),
    ("how's the download going?", "1 download, 60% done, about 20 minutes left."),
    ("do we have the film Milk", "Yes, Milk (2008)."),
    ("do we have milk", None),
    ("do we have Andor?", "Yes, 15 of 24 episodes of Andor. The rest are from season 2."),
    ("when's the next episode of Andor?", "The next Andor is on Friday: season 2, episode 5."),
    ("when does Andor come back", "The next Andor is on Friday: season 2, episode 5."),
    ("when does The Matrix come out", "The Matrix is in cinemas on Friday."),
    ("when does Sam come back", None),
    ("what movies are coming out?", "The Matrix is in cinemas on Friday."),
])
def test_how_films_and_shows_are_going(home: Any, said: str, answer: str | None) -> None:
    _arr(home)
    got = _ask(home, said)
    assert got == answer or answer is None and "Milk (" not in str(got)


@pytest.mark.parametrize("said", ["download the latest update", "download it", "get the milk", "find my phone", "find me a recipe", "download the report", "get a movie to watch", "add milk to the shopping list", "download something like Heat"])
def test_other_things_are_not_films(home: Any, said: str) -> None:
    _arr(home)
    found = quick.plan(home, said)
    assert not isinstance(found, Question) and (found is None or not str(getattr(found, "tool", "")).startswith(("radarr", "sonarr")))


def test_where_most_of_the_library_is() -> None:
    folders, profiles = [{"path": "/a"}, {"path": "/a/b/"}], [{"id": 1}, {"id": 2}]
    assert usual([{"path": "/a/b/X", "qualityProfileId": 2}, {"path": "/a/bc", "qualityProfileId": 9}, {"path": "/a/b/Y"}], profiles, folders) == (2, "/a/b/")
    assert usual([], profiles, folders) == (1, "/a") and usual([], [], folders) is None


def test_new_on_plex_and_who_watched(home: Any) -> None:
    now = datetime.now(UTC).timestamp()

    class _Plex:
        def recently_added(self, limit: int = 50) -> list[dict[str, Any]]:
            return [{"title": "Dune", "type": "movie", "year": 2021, "added_at": now - 3600}, {"title": "Andor: S02E04", "show": "Andor", "type": "episode", "added_at": now - 7200},
                    {"title": "Andor: S02E03", "show": "Andor", "type": "episode", "added_at": now - 7300}, {"title": "Old", "type": "movie", "added_at": now - 90 * 86400}]

    home.add(plex.PlexRecentlyAddedTool(_Plex()),  # type: ignore[arg-type]
             _tool("tautulli_recent_history", {"user": "Sam", "history": [{"title": "Andor - Four", "show": "Andor", "name": "Sam", "date": NOW.timestamp() - 17 * 3600},
                                                                          {"title": "Heat", "name": "Sam", "date": NOW.timestamp() - 40 * 3600}]}),
             _tool("tautulli_current_activity", {"user": "Sam", "streams": [{"title": "Heat", "state": "paused"}]}),
             _tool("tautulli_home_stats", [{"stat_id": "top_movies", "rows": [{"title": "Heat", "total_plays": 3}]}, {"stat_id": "top_tv", "rows": [{"title": "Andor", "total_plays": 9}]}]))
    assert _ask(home, "what's new on Plex?") == "New on Plex in the last two weeks: films, Dune (2021). Shows, Andor (2 episodes)."
    assert _ask(home, "what did Sam watch last night?") == "Sam watched 1 episode of Andor last night."
    assert _ask(home, "did Sam watch anything today") == "Sam didn't watch anything on Plex today."
    assert _ask(home, "what is Sam watching?") == "Sam has paused Heat."
    assert _ask(home, "what's the most watched film?") == "In the last month: the film Heat, played 3 times."


# ---- the cameras ----

def _cams(siris: Any, events: list[tuple[str, str, float, str | None]]) -> Any:
    class _Frigate(FrigateClient):
        def __init__(self) -> None:
            pass

        def list_cameras(self) -> list[dict]:
            return [{"name": n, "enabled": True} for n in ("front_door", "drive", "back_garden")] + [{"name": "shed", "enabled": False}]

        def events_since(self, after: datetime, limit: int = 300) -> list[dict]:
            return [{"camera": c, "label": label, "sub_label": who, "start_time": (NOW - timedelta(hours=ago)).isoformat(), "description": None} for c, label, ago, who in events]

        def latest_snapshot(self, camera: str, height: int = 720) -> bytes:
            return camera.encode()

    class _Eyes:
        def describe(self, images: list[bytes], question: str | None = None) -> str:
            asked.append((images[0].decode(), question))
            return "A red hatchback is parked there."

    asked: list[Any] = []
    client = _Frigate()
    siris._frigate_client = client  # noqa: SLF001
    siris.add(household.CameraSummaryTool(siris), frigate.FrigateListCamerasTool(client), frigate.FrigateLookAtCameraTool(client, _Eyes()))  # type: ignore[arg-type]
    return asked


@pytest.fixture
def cams(home: Any) -> Any:
    before = home._frigate_client  # noqa: SLF001
    yield lambda events: _cams(home, events)
    home._frigate_client = before  # noqa: SLF001


def test_who_came_to_the_door(home: Any, cams: Any) -> None:
    cams([("front_door", "person", 20, None), ("front_door", "person", 5.02, None), ("front_door", "person", 5, "auspost"), ("front_door", "person", 1, "Sam"), ("drive", "car", 3, None), ("drive", "person", 2, None)])
    assert _ask(home, "did anyone come to the door today?") == "The door camera saw someone twice today: 10:18 am (a courier) and 2:20 pm (Sam)."   # two sightings a minute apart are one visit
    assert _ask(home, "who was at the door last night?") == "The door camera saw someone once last night: 7:20 pm yesterday."
    assert _ask(home, "when did someone last come to the door?") == "The door camera last saw someone at 2:20 pm (Sam)."
    assert _ask(home, "did a car come into the driveway?") == "The drive camera saw a car once today: 12:20 pm."
    assert _ask(home, "did a parcel come?") == "Yes, the front door camera saw a courier at 10:20 am."
    assert _ask(home, "anything on the cameras this morning") == "Front door camera this morning: 1 person at 10:18 am."
    cams([])
    assert _ask(home, "did anyone come to the door today?") == "No, the door camera hasn't seen anyone today."
    assert _ask(home, "any movement outside last night?") == "Nothing on the cameras last night."


def test_looking_at_a_camera(home: Any, cams: Any) -> None:
    asked = cams([])
    assert _ask(home, "is there a car in the driveway?") == "A red hatchback is parked there."
    assert asked[-1][0] == "drive" and asked[-1][1].startswith("is there a car in the driveway?")
    for said, camera in (("show me the back garden camera", "back_garden"), ("who's at the front door?", "front_door"), ("what's happening in the garden", "back_garden")):
        assert _ask(home, said) and asked[-1][0] == camera, said
    n = len(asked)
    for said in ("is the light on in the garden", "what's happening at home", "show me the shed camera", "is there anything on my calendar"):
        _ask(home, said)
    assert len(asked) == n


# ---- the Wi-Fi and the internet ----

def test_who_is_on_the_wifi(home: Any) -> None:
    class _Net:
        blocked: list[str] = []

        def list_clients(self) -> list[dict]:
            return [{"id": "a", "mac": "aa", "name": "Sam's iPhone", "ip_address": "10.0.0.2", "connected_at": "2026-12-09T08:00:00Z"}, {"id": "b", "mac": "bb", "name": "ESP_1", "ip_address": "10.0.0.3", "connected_at": None},
                    {"id": "c", "mac": "cc", "name": "Kitchen TV", "ip_address": "10.0.0.4"}, {"id": "d", "mac": "dd", "name": "Bedroom TV", "ip_address": "10.0.0.5"}]

        def client_details(self) -> list[dict]:
            now = datetime.now(UTC).timestamp()
            return [{"mac": "bb", "name": None, "hostname": "ESP_1", "vendor": "Espressif", "first_seen": now - 60}, {"mac": "aa", "name": "Sam's iPhone", "first_seen": now - 90 * 86400}]

    net = _Net()
    home.state.set("network_device_names", {"bb": "Heater plug"})
    home.add(unifi.UniFiListClientsTool(net), unifi.UniFiBlockClientTool(net), unifi.UniFiUnblockClientTool(net))  # type: ignore[arg-type]
    try:
        assert _ask(home, "who's on the wifi?") == "4 devices: Bedroom TV, Heater plug, Kitchen TV and Sam's iPhone."
        assert _ask(home, "is Sam's iPhone on the wifi") == "Yes, Sam's iPhone is on the network, since 8 am."
        assert _ask(home, "is the printer on the network?") == "I can't see anything called the printer on the network right now."
        assert str(_ask(home, "any strange devices on the wifi?")).startswith("1 device new in the last week: Heater plug (made by Espressif)")
        plan = quick.plan(home, "block the heater plug from the wifi")
        assert plan.tool == "unifi_block_client" and plan.arguments == {"client_id": "b", "name": "Heater plug"}
        assert describe_call(plan.tool, plan.arguments) == "block Heater plug from the Wi-Fi"
        which = quick.plan(home, "block the TV from the internet")
        assert isinstance(which, Question) and [o.arguments["client_id"] for o in which.options] == ["c", "d"]
        assert quick.plan(home, "block it from the wifi") is None
    finally:
        home.state.set("network_device_names", {})


def test_the_internet(home: Any) -> None:
    log = {"drops": 1, "outages": [{"start": "2026-12-09T02:00:00+00:00", "end": "2026-12-09T02:12:00+00:00"}], "down_now_since": None, "average_down_mbps": 240, "average_up_mbps": 20, "speed_tests": 7, "dips": [{}]}
    home.add(_tool("internet_outages", log), _tool("run_speed_test", {"message": "The internet's running at 200 Mbps down."}, ToolPermission.SAFE_ACTION))
    assert _ask(home, "why is the internet slow?") == "It's averaged 240 Mbps down over the last week, with 1 slow spell, and it dropped out once this week."
    assert _ask(home, "was the internet down last night?") == "Yes: it dropped out at 2 am for 12 minutes."
    assert _ask(home, "did the internet go down yesterday") == "No, it was up the whole time yesterday."
    home.llm = _Model()
    c = home.conversation.create_conversation()
    first = asyncio.run(Cortex().process(home, c, "why is the internet so slow", use_planner=True, use_context=False))
    assert str(first.response).endswith("Shall I run a speed test? It takes about half a minute.")
    assert asyncio.run(Cortex().process(home, c, "yes", use_planner=True, use_context=False)).response == "The internet's running at 200 Mbps down."
    assert asyncio.run(Cortex().process(home, c, "run a speed test", use_planner=True, use_context=False)).response == "The internet's running at 200 Mbps down."
    assert not home.llm.sent


# ---- power ----

def test_power_by_the_calendar(home: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    states = [{"entity_id": "sensor.pump_energy", "state": "1", "attributes": {"friendly_name": "Pool Pump", "unit_of_measurement": "kWh", "device_class": "energy", "state_class": "total_increasing"}}]
    zone_now = datetime(2026, 12, 9, 2, 0, tzinfo=UTC)   # 1 pm on Wednesday in Melbourne

    class _Ha:
        def list_states(self, domain: str | None = None) -> list[dict]:
            return states

        def get_history_many(self, ids: Any, start: datetime, end: datetime) -> dict[str, Any]:
            first = max(start, kept[0])
            hours = int((end - first).total_seconds() // 3600)
            return {i: [(first + timedelta(hours=h), str(100 + (first + timedelta(hours=h) - datetime(2026, 11, 1, tzinfo=UTC)).total_seconds() / 3600)) for h in range(hours + 1)] for i in ids}

    kept = [datetime(2026, 11, 1, tzinfo=UTC)]
    monkeypatch.setattr(home, "_home_assistant_client", _Ha())
    monkeypatch.setattr(home.settings, "timezone", "Australia/Melbourne")
    monkeypatch.setattr(home.settings, "energy_flat_rate", 0.5)
    day = energy.over(home, "yesterday", zone_now)
    assert day["kwh"] == pytest.approx(24, abs=1.1) and day["cost"] == pytest.approx(12, abs=0.6) and day["change_percent"] == pytest.approx(0, abs=6) and day["from"] is None
    assert energy.over(home, "this week", zone_now)["kwh"] == pytest.approx(61, abs=1.1)   # Monday, Tuesday and 13 hours
    kept[0] = datetime(2026, 12, 5, tzinfo=UTC)
    month = energy.over(home, "this month", zone_now)
    assert month["from"].startswith("2026-12-05") and month["change_percent"] is None
    assert energy.over(home, "last week", zone_now)["text"].startswith("Energy last week: ")


def test_power_questions(home: Any) -> None:
    report = {"kwh": 14.2, "cost": 5.1, "change_percent": 12, "from": None, "biggest": [{"name": "House Total", "kwh": 14.2}, {"name": "Pool Pump", "kwh": 6.0}], "left_on_overnight": [{"name": "Office PC", "nights": 5, "watts": 85}], "sensors": {"energy": 2, "power": 1}}
    home.add(_tool("energy_report", report), _tool("energy_by_device", {"devices": [{"name": "Pool Pump", "kwh": 180.0, "kwh_month": 180.0, "cost_month": 54.0}, {"name": "House Total", "kwh": 400.0}]}),
             _tool("energy_status", {"configured": True, "cheap_now": False, "reasons": [], "next_cheap_window": "2026-12-09T23:00:00+00:00", "solar_watts": None}))
    assert _ask(home, "how much power did we use yesterday?") == "14.2 kWh, $5.10 yesterday, 12% more than the day before. Most of it: Pool Pump (6 kWh)."
    assert _ask(home, "what used the most power yesterday?") == "Yesterday: Pool Pump (6 kWh)."
    assert _ask(home, "what's costing the most to run?") == "Over the last month: Pool Pump (180 kWh, about $54.00 a month)."
    assert _ask(home, "how much does the pool pump cost to run?") == "Pool Pump uses about 180 kWh a month, which costs $54.00."
    assert _ask(home, "is electricity cheap right now?") == "Not now. It's next cheap from 11 pm today."
    assert _ask(home, "did we leave anything on overnight?") == "Left on overnight this week: Office PC (5 nights, about 85 watts)."


# ---- updates and the NAS ----

def test_updates_and_the_nas(home: Any) -> None:
    class _Docker:
        def list_containers(self, all_containers: bool = False) -> list[dict]:
            return [{"id": n, "names": [n], "state": "running", "status": "Up 3 days"} for n in ("plex", "sonarr", "pihole")]

    containers = _tool("docker_list_containers", [])
    containers._client = _Docker()  # type: ignore[attr-defined]  # noqa: SLF001
    volume = {"id": "volume_1", "status": "normal", "size": {"total": "8000000000000", "used": "6000000000000"}}
    home.add(containers, _tool("docker_check_updates", {"updates": [{"container": "plex"}], "up_to_date": ["sonarr"], "skipped": {"pihole": "couldn't check: timeout"}}),
             _tool("docker_update_containers", [], ToolPermission.CONFIRM_REQUIRED), _tool("synology_get_status", {"system": {"temperature": 44}, "storage": {"volumes": [volume], "disks": [{"id": "sda", "status": "warning"}]}, "backup_tasks": []}))
    assert _ask(home, "are there any updates?") == "1 container has an update: plex. I couldn't check pihole. Say \"update plex\" and I'll do it."
    assert _ask(home, "is sonarr up to date") == "sonarr is up to date."
    assert _ask(home, "is pihole up to date?") == "I can't tell for pihole: couldn't check: timeout."
    assert quick.plan(home, "update plex").arguments == {"containers": "plex"} and quick.plan(home, "update all the containers").arguments == {"containers": "all"}
    assert quick.plan(home, "update my calendar") is None
    assert describe_call("docker_update_containers", {"containers": "plex"}) == "update plex"
    assert _ask(home, "how much space is left on the NAS?") == "2.0 TB free of 8.0 TB (75% used)."   # it gave the server's own disk
    assert _ask(home, "is the NAS healthy?") == "Something needs a look: sda says warning."
    assert _ask(home, "how hot is the nas") == "The NAS is 44°."


# ---- small facts ----

def test_the_week_and_the_moon(home: Any) -> None:
    assert _ask(home, "what week is it?") == "Week 50: Monday 7 to Sunday 13 December."
    # Published times (UTC): full moons 24 December 2026 01:28 and 18 October 2005 12:14, new moons 9 December 2026 00:52 and 29 March 2025 10:58.
    for when, half in ((datetime(2026, 12, 24, 1, 28, tzinfo=UTC), 0.5), (datetime(2026, 12, 9, 0, 52, tzinfo=UTC), 0.0), (datetime(2025, 3, 29, 10, 58, tzinfo=UTC), 0.0)):
        assert abs(facts._moons(when - timedelta(days=3), half)[1] - when) < timedelta(minutes=30)  # noqa: SLF001
    assert _ask(home, "when's the next full moon?") == "The next full moon is Thursday 24 December, in 15 days."
    assert _ask(home, "is it a new moon tonight") == "Yes, it's a new moon today."


def test_other_currencies(home: Any) -> None:
    sent: list[str] = []

    def rates(request: httpx.Request) -> httpx.Response:
        sent.append(str(request.url))
        if request.url.params["base"] == "THB":
            return httpx.Response(500)
        return httpx.Response(200, json={"base": request.url.params["base"], "date": "2026-12-08", "rates": {request.url.params["symbols"]: {"USD": 1.5, "JPY": 0.01, "GBP": 2.0, "EUR": 1.7, "AUD": 0.6}[request.url.params["base"]]}})

    home.add(CurrencyConvertTool("http://rates", "AUD", httpx.MockTransport(rates)))
    assert _ask(home, "how much is 50 US dollars?") == "50 US dollars is about 75 Australian dollars, at the rate from yesterday."
    assert _ask(home, "what's 1,200 yen in dollars") == "1,200 yen is about 12 Australian dollars, at the rate from yesterday."
    assert _ask(home, "convert 20 pounds to aud") == "20 pounds is about 40 Australian dollars, at the rate from yesterday."
    assert _ask(home, "what's the exchange rate for the euro?") == "1 euro is about 1.70 Australian dollars, at the rate from yesterday."
    assert _ask(home, "how much is 10 thai baht") == "I couldn't get today's exchange rates, and I'd rather not guess."
    assert not any("50" in u or "1200" in u for u in sent)   # only the currencies leave the house
    n = len(sent)
    _ask(home, "how much is 70 US dollars?")
    assert len(sent) == n   # kept for a few hours
    for said in ("what's 30 pounds", "what's 5 pounds in kilos", "how much is a coffee"):
        assert "Australian" not in str(_ask(home, said)), said


def test_who_people_are(home: Any) -> None:
    from app.people import service

    home.add(household_more.PeopleRememberTool(home), household_more.PeopleUpcomingTool(home))
    for said, name in (("Robin's birthday is 3 March 1990", "Robin"), ("remember that Robin is my cousin", "Robin")):
        plan = quick.plan(home, said)
        assert plan.tool == "people_remember" and plan.arguments["name"] == name, said
        home.run_tool(plan.tool, plan.arguments)
    try:
        real = date.today()
        age = real.year - 1990 - ((real.month, real.day) < (3, 3))
        assert str(_ask(home, "how old is Robin?")).startswith(f"Robin is {age}")
        assert _ask(home, "who's Robin?") == "Robin is your cousin. Birthday: 3 March."
        assert _ask(home, "who is my cousin") == "Robin."
        for said in ("today is my birthday", "it's my birthday", "Paris is my favourite city", "what is my boss"):
            assert quick.plan(home, said) is None, said
        assert quick.plan(home, "Robin's birthday is 31 February") is None
    finally:
        for p in service.everyone(home):
            if p["name"] == "Robin":
                service.delete(home, p["id"])
