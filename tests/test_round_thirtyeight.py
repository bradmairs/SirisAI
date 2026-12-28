"""Round 38: told without being asked (stuck downloads, the NAS), Home Assistant's own scripts and automations, and
services that say why, or fail partway."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core import plain_errors, scheduler
from app.cortex import instant, quick, screens
from app.home_assistant.client import HomeAssistantClient, HomeAssistantRefused
from app.homelab import trouble
from app.hub import attention
from app.llm.ollama import ModelStopped, OllamaClient
from app.notify.client import NotifyClient
from app.parcels.service import SeventeenTrackClient
from app.plugins.builtin import radarr, sonarr, synology
from app.radarr.client import RadarrClient
from app.sonarr.client import SonarrClient
from app.synology.client import SynologyClient
from app.upkeep import checkup
from app.websearch.client import WebAccessError, WebSearchClient
from tests.real_services import Arr, Synology
from tests.test_round_nine import _house

NOW = datetime(2026, 12, 28, 1, 0, tzinfo=UTC)
STALLED = {"trackedDownloadStatus": "warning", "errorMessage": "The download is stalled with no connections"}
STATES = [("script.goodnight", "off", "Goodnight"), ("script.movie_time", "off", "Movie Time"), ("automation.porch", "on", "Porch Light at Sunset"), ("automation.hall", "off", "Hall Motion"), ("automation.old", "unavailable", "Old Heater")]


_test = [0]   # the tests share a database, and a download is only told about once


def _row(n: int, title: str, **more: Any) -> dict[str, Any]:
    return {"id": n, "title": f"R.{n}", "movieId": n, "movie": {"title": title}, "status": "downloading", "timeleft": "00:20:00", "size": 1000, "sizeleft": 400, "downloadId": f"D{n}-{_test[0]}",
            "trackedDownloadStatus": "ok", "trackedDownloadState": "downloading", "statusMessages": [], **more}


@pytest.fixture
def home(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> Any:
    siris, _ = _house()
    _test[0] += 1
    kept = dict(siris.tools._tools)  # noqa: SLF001
    screens._kept.clear()  # noqa: SLF001
    for key in (trouble.SINCE_KEY, trouble.NAS_KEY, trouble.NAS_SEEN, "security:urgent"):
        siris.state.set(key, None)
    for source in (trouble.DOWNLOADS, trouble.NAS):
        siris.attention.sync(source, [])
    siris.add = lambda *tools: siris.tools._tools.update({t.name: t for t in tools})  # noqa: SLF001
    yield siris
    for source in (trouble.DOWNLOADS, trouble.NAS):
        siris.attention.sync(source, [])
    siris.tools._tools.clear()  # noqa: SLF001
    siris.tools._tools.update(kept)  # noqa: SLF001
    del siris.add


def _films(siris: Any, queue: list[dict[str, Any]]) -> Arr:
    f = Arr("radarr", queue)
    rc, sc = RadarrClient("http://r", "k", transport=f.transport()), SonarrClient("http://s", "k", transport=Arr("sonarr").transport())
    siris.add(radarr.RadarrQueueTool(rc), radarr.RadarrRemoveQueueItemTool(rc), sonarr.SonarrQueueTool(sc))
    return f


def _cards(siris: Any, source: str) -> list[dict[str, Any]]:
    return [i for i in siris.attention.list("open") if i["source"] == source]


# ---- told without being asked ----

def test_a_stuck_download_gets_three_hours_then_one_card(home: Any) -> None:
    real = _films(home, [_row(1, "Heat", **STALLED), _row(2, "Dune")])
    trouble.check(home, NOW)
    trouble.check(home, NOW + timedelta(hours=2, minutes=59))
    assert not _cards(home, "downloads")
    assert trouble.check(home, NOW + timedelta(hours=3))["stuck"] == ["Heat"]
    card, = _cards(home, "downloads")
    assert card["title"] == "The download of Heat is stuck" and card["body"] == "Nobody is sharing it at the moment."
    assert [a["label"] for a in card["actions"]] == ["Find another copy", "Got it"] and "Heat" in card["actions"][0]["confirm"]
    attention.act(home, card["id"], "clear")
    assert [r["id"] for r in real.queue] == [2] and not _cards(home, "downloads")


def test_said_got_it_is_said_once_and_one_that_starts_again_goes_away(home: Any) -> None:
    real = _films(home, [_row(1, "Heat", **STALLED), _row(2, "Dune", **STALLED)])
    for hours in (0, 4):
        trouble.check(home, NOW + timedelta(hours=hours))
    heat = next(c for c in _cards(home, "downloads") if "Heat" in c["title"])
    attention.act(home, heat["id"], "acknowledge")
    real.queue[:] = [_row(1, "Heat"), _row(2, "Dune")]
    trouble.check(home, NOW + timedelta(hours=5))
    assert not _cards(home, "downloads")
    real.queue[:] = [_row(1, "Heat", **STALLED), _row(2, "Dune", **STALLED)]   # stuck again: the three hours start again
    for hours, cards in ((6, 0), (8, 0), (9, 1)):
        trouble.check(home, NOW + timedelta(hours=hours))
        assert len(_cards(home, "downloads")) == cards
    assert "Dune" in _cards(home, "downloads")[0]["title"]   # Heat was answered


def test_many_at_once_is_one_card_and_radarr_being_off_changes_nothing(home: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _films(home, [_row(n, f"Film {n}", **STALLED) for n in range(1, 6)])
    for hours in (0, 4):
        trouble.check(home, NOW + timedelta(hours=hours))
    card, = _cards(home, "downloads")
    assert card["title"] == "5 downloads are stuck"
    monkeypatch.setattr(RadarrClient, "queue", lambda self: (_ for _ in ()).throw(httpx.ConnectError("off")))
    trouble.check(home, NOW + timedelta(hours=5))
    assert len(_cards(home, "downloads")) == 1 and len(home.state.get(trouble.SINCE_KEY)) == 5


def test_one_that_needs_a_person_is_not_offered_for_removal(home: Any) -> None:
    _films(home, [_row(1, "Heat", trackedDownloadState="importBlocked", statusMessages=[{"messages": ["Manual Import required."]}])])
    for hours in (0, 4):
        trouble.check(home, NOW + timedelta(hours=hours))
    card, = _cards(home, "downloads")
    assert "clear" not in [a["id"] for a in card["actions"]] and "Radarr's Activity page" in card["body"]


def _nas(siris: Any, **disk: Any) -> Synology:
    real = Synology({"volumes": [{"id": "volume_1", "status": "normal", "size": {"total": "1000", "used": "400"}}],
                     "disks": [{"id": "sata1", "name": "Drive 1", "status": "normal", **disk}, {"id": "sata2", "name": "Drive 2", "status": "not_use"}]})
    siris.add(synology.SynologyGetStatusTool(SynologyClient("http://n", "u", "p", transport=real.transport())))
    return real


def test_the_nas_is_watched(home: Any) -> None:
    real = _nas(home)
    assert trouble.check(home, NOW)["nas"] == []   # a spare drive isn't trouble
    real.storage["disks"][0]["exceed_bad_sector_thr"] = True
    real.storage["volumes"][0].update(status="degrade", size={"total": "1000", "used": "950"})
    assert "nas" not in trouble.check(home, NOW + timedelta(hours=1))   # every three hours
    trouble.check(home, NOW + timedelta(hours=3))
    cards = {c["title"]: c["severity"] for c in _cards(home, "nas")}
    assert cards == {"NAS: volume 1 says degrade": "urgent", "NAS: Drive 1 has too many bad sectors": "attention", "NAS: volume 1 is over 90% full": "attention"}
    real.storage["disks"][0]["exceed_bad_sector_thr"] = False
    real.storage["volumes"][0].update(status="normal", size={"total": "1000", "used": "500"})
    trouble.check(home, NOW + timedelta(hours=6))
    assert len(_cards(home, "nas")) == 3   # one good look could be luck
    trouble.check(home, NOW + timedelta(hours=9))
    assert not _cards(home, "nas")
    real.storage["disks"][0]["exceed_bad_sector_thr"] = True
    trouble.check(home, NOW + timedelta(days=90))
    assert len(_cards(home, "nas")) == 1   # another time is another card


def test_is_anything_wrong_knows_about_both(home: Any) -> None:
    now = datetime.now(UTC)
    _films(home, [_row(1, "Heat", **STALLED), _row(2, "Dune", **STALLED)])
    _nas(home, exceed_bad_sector_thr=True)
    home.state.set(trouble.SINCE_KEY, {f"radarr:D1-{_test[0]}": (now - timedelta(hours=9)).isoformat(), f"radarr:D2-{_test[0]}": now.isoformat()})
    found = checkup.look(home)
    assert "the download of Heat is stuck (nobody is sharing it at the moment)" in found["wrong"] and not any("Dune" in w for w in found["wrong"])
    assert "on the NAS, Drive 1 has too many bad sectors" in found["wrong"]


def test_a_failed_backup_is_pushed_once_a_day_not_four_times(home: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[str] = []

    class Briefing:
        hours = 30

        def run(self) -> dict[str, Any]:
            Briefing.hours += 6
            return {"urgent": [f"Backup 'VMs' needs attention: last successful run was {Briefing.hours} hours ago"], "warnings": []}

    monkeypatch.setattr(home.tools, "get", lambda name, get=home.tools.get: Briefing() if name == "security_briefing" else get(name) or (object() if name == "notify" else None))
    monkeypatch.setattr(home, "run_tool", lambda name, args, **k: sent.append(args["message"]))
    for _ in range(4):
        scheduler.run_security_watch(home)
    assert len(sent) == 1
    home.state.set("security:urgent", {k: (datetime.now(UTC) - timedelta(hours=24)).isoformat() for k in home.state.get("security:urgent")})
    scheduler.run_security_watch(home)
    assert len(sent) == 2


# ---- Home Assistant ----

def _ha(answer: Any) -> tuple[HomeAssistantClient, list[tuple[str, dict[str, Any]]]]:
    asked: list[tuple[str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append((str(request.url).removeprefix("http://ha"), json.loads(request.content or b"{}")))
        return answer(request)

    return HomeAssistantClient("http://ha", "t", transport=httpx.MockTransport(handler)), asked


def test_a_script_is_started_without_waiting_for_its_end() -> None:
    ha, asked = _ha(lambda r: httpx.Response(200, json=[]))
    ha.call_service("script", "goodnight", minutes=5)
    ha.call_service("script", "turn_on", entity_id="script.goodnight")
    assert asked == [("/api/services/script/turn_on", {"entity_id": "script.goodnight", "variables": {"minutes": 5}}), ("/api/services/script/turn_on", {"entity_id": "script.goodnight"})]


def test_one_that_is_slow_is_still_going_and_never_sent_twice() -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    ha, asked = _ha(slow)
    assert ha.call_service("automation", "trigger", entity_id="automation.porch") == {"still_running": True} and len(asked) == 1


def test_why_home_assistant_said_no_is_passed_on() -> None:
    ha, _ = _ha(lambda r: httpx.Response(400, json={"message": "Provided temperature 40 is not valid. Accepted range is 7 to 35"}))
    with pytest.raises(HomeAssistantRefused) as no:
        ha.call_service("climate", "set_temperature", entity_id="climate.x", temperature=40)
    assert plain_errors.say(no.value, "home_assistant_call_service") == "Home Assistant said no: Provided temperature 40 is not valid. Accepted range is 7 to 35"
    ha, _ = _ha(lambda r: httpx.Response(500, text="500 Internal Server Error"))
    with pytest.raises(httpx.HTTPStatusError) as broke:
        ha.call_service("light", "turn_on")
    assert "problem of its own" in plain_errors.say(broke.value, "home_assistant_call_service")


def test_a_service_that_only_answers_is_asked_for_its_answer() -> None:
    ha, asked = _ha(lambda r: httpx.Response(200, json={"service_response": {"weather.home": {"forecast": [1]}}}) if "return_response" in str(r.url)
                    else httpx.Response(400, json={"message": "Service call requires responses but caller did not ask for responses. Add ?return_response to query parameters."}))
    assert ha.call_service("weather", "get_forecasts", entity_id="weather.home", type="daily") == {"weather.home": {"forecast": [1]}} and len(asked) == 2


@pytest.mark.parametrize(("said", "service", "entity"), [
    ("run the goodnight script", "script.turn_on", "script.goodnight"), ("run movie time", "script.turn_on", "script.movie_time"), ("stop the goodnight script", "script.turn_off", "script.goodnight"),
    ("trigger the porch light automation", "automation.trigger", "automation.porch"), ("turn off the porch light automation", "automation.turn_off", "automation.porch"),
    ("turn the hall motion automation back on", "automation.turn_on", "automation.hall"), ("disable the hall motion automation", "automation.turn_off", "automation.hall")])
def test_scripts_and_automations_by_name(home: Any, monkeypatch: pytest.MonkeyPatch, said: str, service: str, entity: str) -> None:
    _own(monkeypatch)
    plan = quick.plan(home, said)
    assert isinstance(plan, quick.QuickPlan) and plan.tool == "home_assistant_call_service"
    assert (f"{plan.arguments['domain']}.{plan.arguments['service']}", plan.arguments["entity_id"]) == (service, entity)


def _own(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.cortex import clarify

    real = clarify.states
    monkeypatch.setattr(clarify, "states", lambda siris: [*real(siris), *({"entity_id": e, "state": s, "attributes": {"friendly_name": n}} for e, s, n in STATES)])


def test_what_scripts_there_are(home: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _own(monkeypatch)

    def ask(said: str) -> str:
        found = instant.match(home, said)
        assert found is not None, said
        return instant.answer(home, found, lambda n, a: home.run_tool(n, a))[0] or ""

    assert "Goodnight" in ask("what scripts do I have?")
    assert "Hall Motion" in ask("list the automations in home assistant") and "turned off" in ask("how many automations do I have?")
    assert quick.plan(home, "run a bath") is None and quick.plan(home, "run the dishwasher script") is None


# ---- search, the model, ntfy, parcels ----

def _searx(status: int = 200, **found: Any) -> WebSearchClient:
    return WebSearchClient("http://searx", transport=httpx.MockTransport(lambda r: httpx.Response(status, json={"results": [], "answers": [], "infoboxes": [], "unresponsive_engines": [], **found})))


def test_a_search_that_could_not_be_made_is_not_nothing_found() -> None:
    with pytest.raises(WebAccessError, match="google: too many requests"):
        _searx(unresponsive_engines=[["google", "too many requests"]]).search("x")
    with pytest.raises(WebAccessError, match="add json"):
        _searx(403).search("x")
    assert _searx().search("x") == []
    found = _searx(answers=[{"answer": "1 mile = 1.609 km", "url": "https://a"}], results=[{"title": "T", "url": "https://b", "content": None}]).search("x")
    assert [r["snippet"] for r in found] == ["1 mile = 1.609 km", ""]
    duck = WebSearchClient(transport=httpx.MockTransport(lambda r: httpx.Response(202, text="<div class='anomaly-modal'>Select all squares</div>")))
    with pytest.raises(WebAccessError, match="refusing"):
        duck.search("x")


def test_a_model_that_stops_partway_is_not_an_empty_answer() -> None:
    async def heard(*lines: dict[str, Any]) -> str | None:
        text = "\n".join(json.dumps(line) for line in lines)
        model = OllamaClient("http://o", "m", transport=httpx.MockTransport(lambda r: httpx.Response(200, text=text)))
        out = [c async for c in model.stream_generate([{"role": "user", "content": "hi"}])]
        return out[-1].response.text if out[-1].response else None

    word = {"message": {"content": "Hello"}, "done": False}
    assert asyncio.run(heard(word, {"message": {"content": ""}, "done": True})) == "Hello"
    for lines in ((word, {"error": "out of memory"}), ({"error": "out of memory"},), ({"message": {"content": ""}, "done": False},)):
        with pytest.raises(ModelStopped):
            asyncio.run(heard(*lines))


def test_a_second_machine_takes_over_from_a_model_that_never_started() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=json.dumps({"error": "out of memory"} if request.url.host == "one" else {"message": {"content": "Hi"}, "done": True}))

    async def run() -> str | None:
        model = OllamaClient("http://one", "m", transport=httpx.MockTransport(answer), fallback_base_urls=["http://two"])
        return [c async for c in model.stream_generate([{"role": "user", "content": "hi"}])][-1].response.text   # type: ignore[union-attr]

    assert asyncio.run(run()) == "Hi"


def test_a_notification_never_has_more_buttons_than_ntfy_takes() -> None:
    sent: list[dict[str, Any]] = []
    NotifyClient("http://n", "t", transport=httpx.MockTransport(lambda r: sent.append(json.loads(r.content)) or httpx.Response(200))).send("x", actions=[{"action": "view", "label": str(n), "url": "http://x"} for n in range(5)])
    assert len(sent[0]["actions"]) == 3


def test_parcels_in_forties_with_the_carriers_name_and_a_refusal_said() -> None:
    sizes: list[int] = []

    def answer(request: httpx.Request) -> httpx.Response:
        rows = json.loads(request.content)
        if request.url.path.endswith("register"):
            code = {"NEW": None, "OLD": -18019901}.get(rows[0]["number"], -18010012)
            return httpx.Response(200, json={"code": 0, "data": {"accepted": [], "rejected": [] if code is None else [{"number": rows[0]["number"], "error": {"code": code, "message": "The format is invalid."}}]}})
        sizes.append(len(rows))
        return httpx.Response(200, json={"code": 0, "data": {"accepted": [{"number": r["number"], "carrier": 1151, "track_info": {"latest_status": {"status": "InTransit"}, "tracking": {"providers": [{"provider": {"key": 1151, "name": "Australia Post"}}]}}} for r in rows]}})

    track = SeventeenTrackClient("k", transport=httpx.MockTransport(answer))
    found = track.track([str(n) for n in range(90)])
    assert sizes == [40, 40, 10] and len(found) == 90 and found["0"]["carrier"] == "Australia Post"
    track.register("NEW")
    track.register("OLD")
    with pytest.raises(ValueError, match="won't track BAD: The format is invalid."):
        track.register("BAD")
