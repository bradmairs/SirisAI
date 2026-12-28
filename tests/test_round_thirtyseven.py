"""Round 37: what the services really answer. Everything here talks to the pretend ones in tests/real_services.py,
which have only the addresses the real ones have."""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import icalendar
import pytest
from fastapi.testclient import TestClient

from app.bazarr.client import BazarrClient
from app.calendar.client import CalendarClient
from app.calendar.ics import ends
from app.cleanuparr.client import CleanuparrClient
from app.cortex import instant, premises, quick, screens
from app.cortex.orchestrator import Cortex
from app.frigate.client import FrigateClient
from app.household import seen
from app.hub import extras
from app.listenarr.client import ListenarrClient
from app.plugins.builtin import bazarr, cleanuparr, listenarr, radarr, sonarr, synology, unifi
from app.radarr.client import RadarrClient, trouble
from app.sonarr.client import SonarrClient
from app.synology.client import SynologyClient
from app.unifi.client import UniFiClient
from app.voice.confirmations import describe_call
from tests.real_services import Arr, Bazarr, Cleanuparr, Frigate, Listenarr, Synology, Unifi
from tests.test_round_nine import _house

NONE = {"messages": ["No files found are eligible for import in /downloads/x"], "title": "x"}


def _row(n: int, download: str = "", **more: Any) -> dict[str, Any]:
    return {"id": n, "title": f"Some.Release.{n}.1080p-GRP", "status": "downloading", "timeleft": "00:20:00", "size": 1000, "sizeleft": 400, "downloadId": download or f"D{n}",
            "trackedDownloadStatus": "ok", "trackedDownloadState": "downloading", "statusMessages": [], **more}


FILMS = [{"id": 1, "title": "Heat", "year": 1995, "hasFile": False, "monitored": True}, {"id": 2, "title": "Dune", "year": 2021, "hasFile": False, "monitored": True}, {"id": 3, "title": "Up", "year": 2009, "hasFile": True, "monitored": True}]
SHOWS = [{"id": 7, "title": "Andor", "year": 2022, "monitored": True, "seasons": []}]


@pytest.fixture
def home(client: TestClient) -> Any:
    siris, _ = _house()
    kept = dict(siris.tools._tools)  # noqa: SLF001
    screens._kept.clear()  # noqa: SLF001
    siris.add = lambda *tools: siris.tools._tools.update({t.name: t for t in tools})  # noqa: SLF001
    yield siris
    siris.tools._tools.clear()  # noqa: SLF001
    siris.tools._tools.update(kept)  # noqa: SLF001
    del siris.add


def _arrs(siris: Any, films: list[dict[str, Any]], shows: list[dict[str, Any]]) -> tuple[Arr, Arr]:
    f, s = Arr("radarr", films, library=FILMS), Arr("sonarr", shows, library=SHOWS)
    rc, sc = RadarrClient("http://r", "k", transport=f.transport()), SonarrClient("http://s", "k", transport=s.transport())
    siris.add(radarr.RadarrListMoviesTool(rc), radarr.RadarrQueueTool(rc), radarr.RadarrRemoveQueueItemTool(rc), sonarr.SonarrListSeriesTool(sc), sonarr.SonarrQueueTool(sc), sonarr.SonarrRemoveQueueItemTool(sc))
    return f, s


def _ask(siris: Any, said: str) -> str | None:
    found = instant.match(siris, said)
    return instant.answer(siris, found, lambda n, a: siris.run_tool(n, a))[0] if found else None


# ---- downloads ----

def test_a_long_queue_is_read_to_the_end_and_a_season_is_one_download(home: Any) -> None:
    season = [_row(100 + n, "PACK", seriesId=7, series={"title": "Andor"}, seasonNumber=2, episode={"episodeNumber": n}) for n in range(1, 13)]
    _arrs(home, [_row(1, movieId=2, movie={"title": "Dune"})], season)
    assert len(home.run_tool("sonarr_queue", {})) == 12   # 10 to a page unless asked
    assert _ask(home, "what's downloading?") == "2 downloads: Dune and Andor season 2."


def test_what_is_stuck_and_why(home: Any) -> None:
    films, _ = _arrs(home, [_row(1, movieId=1, movie={"title": "Heat"}, status="completed", trackedDownloadStatus="warning", trackedDownloadState="importPending", statusMessages=[NONE]), _row(2, movieId=2, movie={"title": "Dune"})], [])
    said = _ask(home, "what's stuck?")
    assert said is not None and said.startswith("1 download is stuck. Heat: there's nothing in it that can be used.") and "clear the stuck download" in said
    assert (_ask(home, "why isn't Heat downloaded yet?") or "").startswith("Heat is stuck, because there's nothing in it")
    assert (_ask(home, "is Heat downloaded yet?") or "").startswith("Not yet: Heat is stuck, because")
    plan = quick.plan(home, "clear the stuck download")
    assert plan.tool == "radarr_remove_queue_item" and plan.arguments == {"queue_id": 1, "blocklist": True, "name": "Heat"}
    assert describe_call(plan.tool, plan.arguments) == "remove the download of Heat and look for another copy"
    asked = asyncio.run(Cortex().process(home, home.conversation.create_conversation(), "clear the stuck download", use_planner=False))
    assert asked.pending_confirmation and len(films.queue) == 2   # never without a yes
    home.run_tool(plan.tool, plan.arguments, confirmed=True)
    assert [r["id"] for r in films.queue] == [2] and next(p for m, _, p in films.asked if m == "DELETE")["blocklist"] == "true"
    assert _ask(home, "is anything stuck?") == "Nothing's stuck. 1 download is on the way."


def test_two_stuck_ones_are_not_guessed_between(home: Any) -> None:
    bad = {"trackedDownloadStatus": "warning", "statusMessages": [NONE]}
    _arrs(home, [_row(1, movie={"title": "Heat"}, **bad), _row(2, movie={"title": "Dune"}, **bad)], [])
    assert not isinstance(quick.plan(home, "clear the stuck download"), quick.QuickPlan)


@pytest.mark.parametrize(("row", "why"), [
    ({}, None), ({"trackedDownloadStatus": "warning", "errorMessage": "The download is stalled with no connections"}, "nobody is sharing it at the moment"),
    ({"status": "downloadClientUnavailable"}, "the download program isn't answering"),
    ({"trackedDownloadState": "importBlocked", "statusMessages": [{"messages": ["Found matching movie via grab history, but release was matched to movie by ID. Manual Import required."]}]}, "it isn't sure it's the right one, so it wants you to import it by hand"),
    ({"trackedDownloadStatus": "warning", "statusMessages": [{"messages": ["Not an upgrade for existing movie file"]}]}, "the copy you have is as good or better"),
    ({"trackedDownloadStatus": "error", "trackedDownloadState": "failedPending"}, "the download failed"), ({"trackedDownloadStatus": "warning"}, "it doesn't say why")])
def test_the_reason_in_plain_words(row: dict[str, Any], why: str | None) -> None:
    assert trouble({**_row(1), **row}) == why


def test_an_episode_is_on_the_day_it_is_here() -> None:
    """Sunday night in New York is Monday afternoon in Melbourne, and what's between two moments is asked for in UTC."""
    from zoneinfo import ZoneInfo

    here = ZoneInfo("Australia/Melbourne")
    today = datetime.now(here).replace(hour=12, minute=0, second=0, microsecond=0)
    early = today.replace(hour=1)   # still yesterday in UTC
    rows = [{"title": "E", "seasonNumber": 2, "episodeNumber": 4, "airDate": (at - timedelta(days=1)).date().isoformat(), "airDateUtc": at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "series": {"title": "Andor"}} for at in (today, early)]
    found = SonarrClient("http://s", "k", timezone="Australia/Melbourne", transport=Arr("sonarr", calendar=rows).transport()).calendar(0)
    assert [r["air_date"] for r in found] == [today.date().isoformat()] * 2 and found[0]["airs_at"].startswith(today.strftime("%Y-%m-%dT12:00"))


def test_a_film_is_shown_by_the_date_still_to_come(home: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime.now(UTC)
    film = {"title": "Dune", "inCinemas": (now - timedelta(days=90)).isoformat(), "digitalRelease": (now - timedelta(days=30)).isoformat(), "physicalRelease": (now + timedelta(days=3)).isoformat()}
    monkeypatch.setattr(home, "_radarr_client", RadarrClient("http://r", "k", transport=Arr("radarr", calendar=[film]).transport()), raising=False)
    monkeypatch.setattr(home, "_sonarr_client", None, raising=False)
    shown = extras.watch(home).movies[0]
    assert shown.kind == "physical" and shown.release == (now + timedelta(days=3)).date().isoformat()


# ---- subtitles, audiobooks and Cleanuparr ----

def test_subtitles_are_named_and_looked_for(home: Any) -> None:
    en = [{"name": "English", "code2": "en"}]
    real = Bazarr([{"title": "Heat", "missing_subtitles": en}], [{"seriesTitle": "Andor", "episodeTitle": "a", "episode_number": f"2x{n}", "missing_subtitles": en} for n in (1, 2)])
    c = BazarrClient("http://b", "k", transport=real.transport())
    home.add(bazarr.BazarrWantedMoviesTool(c), bazarr.BazarrWantedEpisodesTool(c), bazarr.BazarrSearchWantedSubtitlesTool(c))
    assert (_ask(home, "what's missing subtitles?") or "").startswith("Missing subtitles: 1 film (Heat) and 2 episodes (2 of Andor).")
    plan = quick.plan(home, "look for missing subtitles")
    home.run_tool(plan.tool, plan.arguments)
    assert len(real.ran) == 2


def test_audiobooks(home: Any) -> None:
    c = ListenarrClient("http://l", "k", transport=Listenarr([{"title": "Emma", "status": "Downloading", "progress": 41.6}],
                        [{"title": "Dune", "authors": ["Frank Herbert"], "fileCount": 3, "added": "2026-12-01T00:00:00Z"}, {"title": "Emma", "authors": ["Jane Austen"], "fileCount": 0, "added": "2026-12-02T00:00:00Z"}]).transport())
    home.add(listenarr.ListenarrQueueTool(c), listenarr.ListenarrLibraryTool(c))
    assert _ask(home, "what audiobooks are downloading?") == "1 audiobook: Emma, 42% done."
    assert _ask(home, "do we have the audiobook of Dune?") == "Yes, Dune by Frank Herbert."
    assert _ask(home, "do we have Emma on audiobook?") == "Emma by Jane Austen is on the list, but not here yet."
    assert _ask(home, "do we have the audiobook of Ulysses?") == "No, there's no audiobook of Ulysses in Listenarr."


def test_what_cleanuparr_did_is_not_taken_for_a_claim(home: Any) -> None:
    c = CleanuparrClient("http://c", "k", transport=Cleanuparr(removals={"total": 3, "byReason": {"Stalled": 2, "FailedImport": 1}}, searches={"total": 3, "grabbed": 2}).transport())
    home.add(cleanuparr.CleanuparrReportTool(c))
    said = asyncio.run(Cortex().process(home, home.conversation.create_conversation(), "what has Cleanuparr removed this week?", use_planner=False)).response
    assert said == "In the last week, Cleanuparr removed 3 bad downloads (2 stalled and 1 failed import) and found 2 replacements."


# ---- the Wi-Fi ----

def test_blocking_from_chat_and_letting_back_on(home: Any) -> None:
    real = Unifi([{"id": "c1", "macAddress": "AA:BB:CC:DD:EE:01", "name": "Old Tablet"}])
    c = UniFiClient(base_url="https://u", api_key="k", transport=real.transport())
    home.add(unifi.UniFiListClientsTool(c), unifi.UniFiBlockClientTool(c), unifi.UniFiUnblockClientTool(c))
    premises._cameras.clear()  # noqa: SLF001
    assert _ask(home, "what's blocked from the wifi?") == "Nothing's blocked."
    for said, blocked in (("block Old Tablet from the wifi", True), ("unblock Old Tablet from the wifi", False)):
        plan = quick.plan(home, said)
        assert isinstance(plan, quick.QuickPlan), said
        home.run_tool(plan.tool, plan.arguments, confirmed=True)
        assert bool(real.blocked) is blocked
        assert ("Old Tablet" in (_ask(home, "what's blocked from the wifi?") or "")) is blocked


# ---- the NAS ----

def test_the_nas_backups_and_a_drive_going_bad(home: Any) -> None:
    now = datetime.now(UTC)
    disk = {"id": "sata2", "name": "Drive 2", "status": "normal", "exceed_bad_sector_thr": True}
    ran = (now - timedelta(hours=5)).astimezone(instant._now(home).tzinfo).strftime("%Y/%m/%d %H:%M")  # noqa: SLF001
    nas = Synology({"volumes": [], "disks": [disk]}, [{"task_id": 1, "name": "Photos", "last_bkp_result": "done", "last_bkp_time": ran}])
    home.add(synology.SynologyGetStatusTool(SynologyClient("http://n", "u", "p", transport=nas.transport())))
    assert (_ask(home, "did the NAS backup run?") or "").startswith("Yes, Photos is up to date. The last one finished ")
    assert "Drive 2 has too many bad sectors" in (_ask(home, "is the NAS ok?") or "")
    nas.hyper_backup = False
    assert _ask(home, "did the NAS backup run?") == "The NAS has no Hyper Backup tasks."


# ---- people on camera ----

def _at(n: str, at: datetime, camera: str = "front_door") -> dict[str, Any]:
    return {"id": n, "camera": camera, "label": "person", "start_time": at.timestamp()}


def test_someone_noticed_late_is_not_missed(home: Any) -> None:
    now = datetime.now(UTC)
    real = Frigate([_at("old", now - timedelta(minutes=20))])
    c = FrigateClient(base_url="http://f", transport=real.transport())
    look = lambda: seen.new(home, "t37", c.recent_events(label="person", limit=15), now)  # noqa: E731
    home.state.set("t37", None)
    home.state.set("t37:ids", None)
    assert look() is None   # what's there at first is old
    real.events.append(_at("front", now - timedelta(seconds=30)))
    assert [e["id"] for e in look()] == ["front"]
    real.events.append(_at("back", now - timedelta(seconds=45), "back_door"))   # seen first, sure of it later
    assert [e["id"] for e in look()] == ["back"]
    assert look() == []


def test_after_an_update_nobody_is_announced_twice(home: Any) -> None:
    """Until now only the newest time was kept."""
    now = datetime.now(UTC)
    c = FrigateClient(base_url="http://f", transport=Frigate([_at("a", now - timedelta(seconds=90)), _at("b", now - timedelta(seconds=60))]).transport())
    events = c.recent_events(label="person", limit=15)
    home.state.set("t37b", max(e["start_time"] for e in events))
    home.state.set("t37b:ids", None)
    assert seen.new(home, "t37b", events, now) == []


def test_a_busy_day_is_read_to_the_start_with_scores_and_without_pictures() -> None:
    now = datetime.now(UTC)
    real = Frigate([_at(str(n), now - timedelta(minutes=n + 1)) for n in range(700)])
    c = FrigateClient(base_url="http://f", transport=real.transport())
    assert len(c.events_since(now - timedelta(days=1))) == 700
    assert c.recent_events(limit=1)[0]["top_score"] == 0.83
    assert all(str(sent.get("include_thumbnails")) == "0" for _, path, sent in real.asked if path == "/api/events")


# ---- the calendar ----

def test_a_called_off_event_is_left_out_and_a_length_gives_an_end() -> None:
    def event(name: str, *lines: str) -> str:
        return "\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:x", "BEGIN:VEVENT", f"UID:{name}", f"SUMMARY:{name}", *lines, "END:VEVENT", "END:VCALENDAR", ""])

    class Found:
        def __init__(self, text: str) -> None:
            self.icalendar_instance = icalendar.Calendar.from_ical(text)
            self.icalendar_component = self.icalendar_instance.walk("VEVENT")[0]

    class One:
        name = "Home"

        def search(self, **k: Any) -> list[Any]:
            return [Found(event("Off", "DTSTART:20261221T000000Z", "DTEND:20261221T010000Z", "STATUS:CANCELLED")), Found(event("On", "DTSTART:20261221T000000Z", "DURATION:PT90M")), Found(event("Day", "DTSTART;VALUE=DATE:20261221"))]

        date_search = search

    c = CalendarClient.__new__(CalendarClient)
    c._list = lambda: [One()]   # type: ignore[method-assign]  # noqa: SLF001
    try:
        found = c.events_between(datetime(2026, 12, 20, tzinfo=UTC), datetime(2026, 12, 23, tzinfo=UTC))
    except AttributeError as exc:   # says which part of the real one is missing here
        pytest.fail(str(exc))
    assert [e["summary"] for e in found] == ["On", "Day"] or sorted(e["summary"] for e in found) == ["Day", "On"]
    on = next(e for e in found if e["summary"] == "On")
    assert datetime.fromisoformat(on["end"]) - datetime.fromisoformat(on["start"]) == timedelta(minutes=90)
    assert ends(Found(event("Day", "DTSTART;VALUE=DATE:20261221")).icalendar_component).dt.isoformat() == "2026-12-22"


def test_the_fault_tests_stand_ins_say_404_to_what_is_not_there() -> None:
    from tests.faults import mock_services as ms

    assert ms.syn({"api": "SYNO.Core.Storage", "method": "list"})["success"] is False
    assert ms.route("listenarr", "/api/v1/queue", "GET", {}, {})[0] == 404 and ms.route("cleanuparr", "/api/v1/stats", "GET", {}, {})[0] == 404
    assert httpx.codes.NOT_FOUND == ms.unifi("/proxy/network/integration/v1/sites/s/clients/c/actions", "POST")[0]
    assert Path(ms.__file__).exists()
