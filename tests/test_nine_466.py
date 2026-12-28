"""4.66: why an answer, the service test, speed, model comparison, fewer tools, meeting prep, one weekly summary."""

import asyncio
import json
import threading
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core import daily_jobs, scheduler
from app.core.config import Settings
from app.core.siris import SirisAI, get_siris
from app.cortex import timings, why
from app.cortex.orchestrator import Cortex
from app.db.models import AttentionItem
from app.db.session import SessionLocal
from app.evals import compare
from app.llm.base import LLMResponse, ToolCall
from app.meetings import prep
from app.plugins.selector import NARROW, ToolSelector
from app.upkeep import live_check, reliability, week_review
from app.main import app


def _clear_feed() -> None:
    with SessionLocal() as session:
        session.query(AttentionItem).delete()
        session.commit()


# ---- why did you say that ----

@pytest.mark.parametrize("said", ["Why did you say that?", "how do you know?", "Where did you get that from?", "what's your source?", "ok, says who"])
def test_asking_why_is_recognised(said: str) -> None:
    assert why.asked(said)


@pytest.mark.parametrize("said", ["why did you restart plex?", "what's on", "where is it", "how do you know Sam", "where did I leave that", "what is it on"])
def test_other_questions_arent(said: str) -> None:
    assert not why.asked(said)


class _Llm:
    def __init__(self, *replies: LLMResponse) -> None:
        self.replies, self.asked = list(replies), 0

    async def generate(self, messages, **kwargs):  # noqa: ANN001, ANN003
        self.asked += 1
        return self.replies.pop(0) if self.replies else LLMResponse(text="Fine.")


def test_why_reads_back_what_the_answer_was_based_on(client: TestClient) -> None:
    asyncio.run(_why_reads_back())


async def _why_reads_back() -> None:
    siris = SirisAI(settings=Settings(_env_file=None, auto_memory_extraction_enabled=False))
    siris.llm = _Llm(LLMResponse(text=None, tool_calls=[ToolCall(name="list_goals", arguments={})]), LLMResponse(text="You have no goals."))
    conversation = siris.conversation.create_conversation()
    await Cortex().process(siris, conversation, "what are my goals?")
    before = siris.llm.asked
    events: list[dict] = []

    async def seen(event: dict) -> None:
        events.append(event)

    result = await Cortex(on_event=seen).process(siris, conversation, "Why did you say that?")
    assert siris.llm.asked == before   # from the record, not the model
    assert "list goals" in result.response and "what are my goals?" in result.response
    assert events[-1]["type"] == "final"
    again = await Cortex().process(siris, conversation, "how do you know that?")
    assert "list goals" in again.response   # asking twice still means the same answer


def test_why_in_a_new_chat_makes_nothing_up(client: TestClient) -> None:
    siris = SirisAI(settings=Settings(_env_file=None))
    siris.llm = _Llm()
    result = asyncio.run(Cortex().process(siris, siris.conversation.create_conversation(), "why did you say that?"))
    assert "nothing to explain" in result.response and siris.llm.asked == 0


def test_an_answer_from_the_models_own_knowledge_says_so() -> None:
    turn = {"question": "how tall is Everest", "tools": [], "notes": [], "memories": []}
    assert "already knows" in why.explain(turn)
    assert "Climbing" in why.explain({**turn, "notes": ["Climbing"]}) and "already knows" not in why.explain({**turn, "notes": ["Climbing"]})


def test_secrets_dont_get_kept(client: TestClient) -> None:
    siris = SirisAI(settings=Settings(_env_file=None))
    call = SimpleNamespace(name="ssh_power", arguments={"pin": "4821", "server": "nas"}, result={}, error=None)
    result = SimpleNamespace(error=None, response="Done.", plan=[], tool_call=call, model_role="general", number_check=None)
    why.keep(siris, "why-secret", "reboot the nas", result, "model")
    kept = json.dumps(why.last(siris, "why-secret"))
    assert "4821" not in kept and "nas" in kept


# ---- the service test ----

def test_the_service_test_only_reads_and_says_what_to_fix(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.plugins.base import ToolPermission

    siris = SirisAI(settings=Settings(_env_file=None))
    ran: list[str] = []

    def tool(name: str, answer: object, permission: ToolPermission = ToolPermission.READ) -> SimpleNamespace:
        def run(**kwargs: object) -> object:
            ran.append(name)
            if isinstance(answer, Exception):
                raise answer
            return answer
        return SimpleNamespace(name=name, permission=permission, run=run)

    refused = httpx.HTTPStatusError("401", request=httpx.Request("GET", "http://x"), response=httpx.Response(401))
    fakes = {"plex_library_sections": tool("plex_library_sections", [{"title": "Movies"}, {"title": "TV"}]),
             "home_assistant_list_entities": tool("home_assistant_list_entities", refused),
             "docker_list_containers": tool("docker_list_containers", [], ToolPermission.CONFIRM_REQUIRED)}
    monkeypatch.setattr(siris.tools, "get", lambda name: fakes.get(name))
    monkeypatch.setattr(live_check, "_model", lambda _s: "ok")

    def refuse(instruction: str) -> str:   # 4.78.1: Hermes is asked for a word, not just whether it's there
        raise httpx.ConnectError("Connection refused")

    monkeypatch.setattr(siris, "_hermes_client", SimpleNamespace(run_task=refuse))
    found = live_check.run(siris)
    rows = {r["name"]: r for r in found["services"]}
    assert "docker_list_containers" not in ran and "Docker" not in rows
    assert rows["Plex"]["ok"] and rows["Plex"]["found"] == "2 libraries"
    assert not rows["Home Assistant"]["ok"] and "Make a new one" in rows["Home Assistant"]["fix"]
    assert not rows["Hermes"]["ok"]
    assert "Not working" in found["summary"] and "Plex" not in found["summary"]
    assert found["services"][0]["ok"] is False   # what's broken comes first


def test_a_service_that_never_answers_doesnt_hold_up_the_rest(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    release = threading.Event()
    siris = SirisAI(settings=Settings(_env_file=None))
    monkeypatch.setattr(live_check, "_checks", lambda _s: [("Slow", "plex_x", lambda: release.wait(5) and "x"), ("Quick", "docker_x", lambda: "yes")])
    try:
        found = live_check.run(siris, timeout=0.3)
    finally:
        release.set()
    rows = {r["name"]: r for r in found["services"]}
    assert rows["Quick"]["ok"] and "No answer" in rows["Slow"]["found"]


def test_every_service_test_tool_exists_and_only_reads() -> None:
    from app.plugins.base import ToolPermission
    from tests.test_tool_choice_evals import fully_configured_settings

    siris = SirisAI(settings=fully_configured_settings())
    for label, name, _, _ in live_check.READS:
        tool = siris.tools.get(name)
        if tool is not None:
            assert tool.permission == ToolPermission.READ, label
    assert sum(siris.tools.get(name) is not None for _, name, _, _ in live_check.READS) >= 15


def test_synology_answers_more_than_once() -> None:
    """Found by the service test: each status read closed the client for good."""
    from app.synology.client import SynologyClient

    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"success": True, "data": {"sid": "s"}})

    synology = SynologyClient("http://nas", "u", "p", transport=httpx.MockTransport(answer))
    for _ in range(2):
        with synology:
            assert synology.get_system_status() is not None


# ---- speed ----

def test_where_the_time_goes() -> None:
    found = timings.where({"model": {"p50_ms": 3000, "p95_ms": 9000}, "context": {"p50_ms": 1000, "p95_ms": 2000}, "total": {"p50_ms": 4200, "p95_ms": 11000}})
    assert [p["share"] for p in found["parts"]] == [75, 25]
    assert "4.2 s" in found["verdict"] and "model deciding" in found["verdict"]
    assert timings.where({})["parts"] == []


def test_the_checks_page_and_its_routes(client: TestClient) -> None:
    assert "Test my services" in client.get("/checks").text
    assert set(client.get("/siris/upkeep/speed").json()) >= {"where", "slowest", "slow_tools"}
    assert client.get("/siris/upkeep/live-check").status_code == 200
    assert client.get("/siris/upkeep/models/compare").status_code == 200
    assert client.get("/siris/conversations/nope/why").status_code == 404


# ---- comparing models ----

def _model(name: str, accuracy: float, seconds: float, in_use: bool = False) -> dict:
    return {"model": name, "accuracy": accuracy, "seconds": seconds, "in_use": in_use}


def test_only_a_clearly_better_model_is_recommended() -> None:
    now = _model("a", 88.0, 2.0, True)
    assert compare._best([now, _model("b", 90.0, 2.0)]) is None              # two points is luck
    assert compare._best([now, _model("b", 95.0, 3.0)])["model"] == "b"
    assert compare._best([now, _model("b", 88.0, 1.0)])["model"] == "b"      # as good, twice as quick
    assert compare._best([now, _model("b", 70.0, 0.2)]) is None              # quick and wrong
    assert compare._best([{**now, "error": "x"}, _model("b", 99.0, 1.0)]) is None


def test_comparing_models_ends_with_a_card_to_switch(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_feed()
    siris = SirisAI(settings=Settings(_env_file=None, llm_provider="ollama", ollama_model="old"))
    cases = [{"prompt": f"q{i}", "expect": ["list_goals"]} for i in range(10)]
    monkeypatch.setattr(compare.tool_choice, "all_cases", lambda _s: cases)
    monkeypatch.setattr(compare.tool_choice, "applicable", lambda _s, c: (c, []))
    monkeypatch.setattr(compare, "own_questions", lambda *a, **k: [{"prompt": "mine", "expect": ["list_goals"]}])
    narrowed: list[bool | None] = []

    class Model:
        def __init__(self, name: str) -> None:
            self.name = name

        async def generate(self, *a: object, **k: object) -> LLMResponse:
            return LLMResponse(text="OK")

        async def aclose(self) -> None: ...

    async def choose(_s: object, prompt: str, llm: Model) -> tuple[str, dict]:
        narrowed.append(NARROW.get())
        return ("list_goals" if llm.name == "new" or prompt in ("q1", "q2") else "echo"), {}

    monkeypatch.setattr("app.upkeep.models.build", lambda _s, name: Model(name))
    monkeypatch.setattr(compare.tool_choice, "_choose_call", choose)
    state = compare.run(siris, ["new"])
    assert state["recommend"] == "new" and [m["accuracy"] for m in state["models"]] == [20.0, 100.0]
    assert state["tool_list"]["longer"]["accuracy"] == 20.0 and False in narrowed and NARROW.get() is None
    assert state["differ"][0]["prompt"] == "mine"
    card = next(i for i in siris.attention.list() if i["key"] == "models:comparison")
    assert card["actions"][0]["label"] == "Switch to new"
    with pytest.raises(ValueError):
        compare.start(SirisAI(settings=Settings(_env_file=None, llm_provider="none")))


def test_your_own_questions_are_first_ones_that_one_tool_answered(client: TestClient) -> None:
    siris = SirisAI(settings=Settings(_env_file=None))
    say = siris.conversation.add_message
    one = siris.conversation.create_conversation()
    say(one, role="user", content="what goals am I tracking zebra")
    say(one, role="tool", content="[]", tool_name="list_goals")
    say(one, role="assistant", content="None.")
    say(one, role="user", content="and what about zebra tomorrow")
    say(one, role="tool", content="[]", tool_name="list_goals")
    failed = siris.conversation.create_conversation()
    say(failed, role="user", content="which reminders are failing zebra")
    say(failed, role="tool", content='{"error": "x"}', tool_name="list_reminders")
    found = [q for q in compare.own_questions(siris, limit=500) if "zebra" in q["prompt"]]
    assert found == [{"prompt": "what goals am I tracking zebra", "expect": ["list_goals"]}]


# ---- fewer tools ----

def test_narrowing_drops_the_weak_ones_and_keeps_each_familys_best() -> None:
    from app.evals import tool_choice
    from tests.test_tool_choice_evals import fully_configured_settings

    siris = SirisAI(settings=fully_configured_settings(tool_selection_max=20))
    specs = [s for s in siris.available_tool_specs()]
    assert specs
    short, full = (ToolSelector(20, None, narrow=n) for n in (True, False))
    prompts = [c["prompt"] for c in tool_choice.load_cases()]
    assert sum(len(short.select(p, specs)) for p in prompts) < 0.9 * sum(len(full.select(p, specs)) for p in prompts)


# ---- meeting prep ----

class _Brain:
    lookup_cache: dict

    def search(self, query: str, limit: int = 6) -> list[dict]:
        return [{"title": "Harbour Bridge Project", "excerpts": ["Waiting on the harbour survey."], "score": 9},
                {"title": "Pasta", "excerpts": ["Boil the water."], "score": 8}]   # search always finds something

    def tasks(self) -> list[dict]:
        return [{"task": "Send Sam the drawings", "note": "Harbour Bridge Project", "due": "2026-12-23"}, {"task": "Buy salt", "note": "Pasta", "due": None}]


def _meeting(start: datetime, title: str = "Harbour weekly meeting", hours: float = 1) -> dict:
    return {"summary": title, "start": start.isoformat(), "end": (start + timedelta(hours=hours)).isoformat(), "location": "Room 4",
            "attendees": ["sam.lee@example.com", "me@example.com"]}


def _siris_with(events: list[dict]) -> SirisAI:
    siris = SirisAI(settings=Settings(_env_file=None, email_username="me@example.com"))
    siris.second_brain = _Brain()
    siris.calendar = SimpleNamespace(events_between=lambda a, b: [e for e in events if len(e["start"]) == 10 or a <= datetime.fromisoformat(e["start"]) <= b])
    siris.state.set(prep.DONE_KEY, {})
    return siris


def test_a_card_before_the_meeting_has_what_matches(client: TestClient) -> None:
    _clear_feed()
    now = datetime(2026, 12, 21, 3, 0, tzinfo=UTC)
    siris = _siris_with([_meeting(now - timedelta(days=7)), _meeting(now + timedelta(minutes=20))])
    assert prep.check(siris, now) == ["Harbour weekly meeting"]
    assert prep.check(siris, now + timedelta(minutes=5)) == []   # once
    card = next(i for i in siris.attention.list() if i["source"] == prep.SOURCE)
    assert "Send Sam the drawings (due 2026-12-23)" in card["body"] and "Harbour Bridge Project" in card["body"]
    assert "Sam Lee" in card["body"] and "Last time" in card["body"] and "Room 4" in card["body"]
    assert "Pasta" not in card["body"] and "salt" not in card["body"] and "Me" not in card["body"].split()
    prep.check(siris, now + timedelta(hours=4))
    assert not [i for i in siris.attention.list() if i["source"] == prep.SOURCE]   # over


def test_no_card_without_something_to_say(client: TestClient) -> None:
    now = datetime(2026, 12, 21, 3, 0, tzinfo=UTC)
    soon = now + timedelta(minutes=20)
    nothing = {**_meeting(soon, "Dentist"), "attendees": []}
    all_day = {"summary": "Harbour day", "start": date(2026, 12, 21).isoformat(), "end": "2026-12-22"}
    assert prep.check(_siris_with([nothing, all_day, _meeting(soon, "Harbour shift", hours=8), _meeting(now + timedelta(hours=3))]), now) == []


# ---- one weekly summary ----

def test_the_week_is_one_card(client: TestClient) -> None:
    _clear_feed()
    siris = SirisAI(settings=Settings(_env_file=None))
    siris.audit.record("notify", {"title": "x"}, result={"ok": True}, trigger="proactive check: server down")
    now = datetime.now(UTC) + timedelta(minutes=1)
    week_review.log(siris, "learned", "Zebra Note, Garden", now)
    siris.attention.raise_item("audit:weekly:old", "alert", "SirisAI's week", source="audit-weekly")
    reliability.weekly(siris, now)
    cards = [i for i in siris.attention.list() if i["source"] in ("reliability", "audit-weekly")]
    assert len(cards) == 1
    body = cards[0]["body"]
    assert "What it did" in body and "Held for your OK" in body and "What it learned" in body and "Zebra Note" in body
    job = next(j for j in daily_jobs.JOBS if j.name == "audit_weekly")
    assert job.hour(siris) is None
    assert job.hour(SirisAI(settings=Settings(_env_file=None, reliability_hour_local=None))) == 18


# ---- small gaps ----

def test_unifi_lists_go_past_the_first_page() -> None:
    from app.unifi.client import UniFiClient

    every = [{"id": f"c{i}", "name": f"d{i}"} for i in range(450)]

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/sites"):
            return httpx.Response(200, json={"data": [{"id": "s", "internalReference": "default", "name": "Default"}]})
        at, size = int(request.url.params.get("offset", 0)), int(request.url.params.get("limit", 25))
        return httpx.Response(200, json={"data": every[at:at + size], "totalCount": len(every)})

    unifi = UniFiClient("http://u", "k", transport=httpx.MockTransport(answer))
    assert len(unifi.list_clients()) == 450


@pytest.mark.parametrize("which", ["radarr", "sonarr"])
def test_the_calendar_starts_from_today_here(which: str, monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib

    module = importlib.import_module(f"app.{which}.client")

    class Morning(datetime):
        @classmethod
        def now(cls, tz=None):  # noqa: ANN001, ANN206
            return datetime(2026, 12, 20, 21, 0, tzinfo=UTC).astimezone(tz) if tz else datetime(2026, 12, 20, 21, 0)

    monkeypatch.setattr("app.radarr.client.datetime", Morning)   # Sonarr uses the same days
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.params["start"])
        return httpx.Response(200, json=[])

    cls = getattr(module, f"{which.capitalize()}Client")
    cls("http://x", "k", timezone="Australia/Melbourne", transport=httpx.MockTransport(answer)).calendar()
    assert asked[0] == "2026-12-20T13:00:00Z"   # midnight on the 21st in Melbourne


def test_the_main_loop_is_known_without_the_scheduler() -> None:
    with TestClient(app):
        get_siris()
        assert scheduler.MAIN_LOOP is not None and scheduler.MAIN_LOOP.is_running()


# ---- 4.66.1: found by the first run of the weekly fault tests ----

def test_a_blank_name_and_a_nas_or_ear_that_sends_nothing(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.people import service
    from app.synology.client import SynologyClient
    from app.voice.openai_compatible import OpenAICompatibleSTTClient

    siris = SirisAI(settings=Settings(_env_file=None))
    assert isinstance(siris.tools.get("people_upcoming").run(name="  "), list)
    with pytest.raises(ValueError):
        service.last_seen(siris, " ")
    nas = SynologyClient("http://nas", "u", "p", transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"success": True, "data": None})))
    with pytest.raises(RuntimeError, match="no session"):
        nas.login()
    assert nas.get_system_status()["model"] is None and nas.get_storage_info() == {"volumes": [], "disks": []} and nas.get_backup_tasks() == []
    ear = OpenAICompatibleSTTClient("http://ear", "m")
    ear._client = httpx.AsyncClient(base_url="http://ear", transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"text": None})))
    assert asyncio.run(ear.transcribe(b"x")) == ""


def test_a_date_that_doesnt_exist_is_refused_everywhere(client: TestClient) -> None:
    """4.66.2: from the weekly fault tests. Any other ValueError is still a fault of SirisAI's own."""
    for answer in (client.put("/siris/hub/v1/health/tags", json={"date": "2026-02-30", "tags": {}}), client.get("/siris/hub/v1/health/tags?date=2026-13-01")):
        assert answer.status_code == 422 and answer.json()["detail"] == "There's no such date or time."
