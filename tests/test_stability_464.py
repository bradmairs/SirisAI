"""4.64.0: what the stability sweep of 21 December 2026 found."""

import asyncio
import json
import subprocess
import textwrap
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core import plain_errors, scheduler, tool_args
from app.core.siris import SirisAI, get_siris
from app.home_assistant.client import HomeAssistantClient
from app.main import create_app
from app.radarr.client import RadarrClient
from app.second_brain.client import SecondBrainClient, SecondBrainError
from app.skills.builtin.daily_briefing import DailyBriefingSkill, _at, _todays
from app.sonarr.client import SonarrClient
from app.tautulli.client import TautulliClient

# The parts of the real engine the warm worker needs: a command line, notes on disk, and a parser per note.
ENGINE = textwrap.dedent('''
    import argparse, json, os, pathlib, sys, time
    VAULT = pathlib.Path(__file__).resolve().parent.parent
    _EMBEDDER = None

    class Note:
        def __init__(self, path):
            self.path = path
            self.text = path.read_text()

    def main(argv=None):
        args = sys.argv[1:] if argv is None else argv
        word = args[-1]
        if word == "slow":
            time.sleep(30)
        if word == "boom":
            raise RuntimeError("no")
        notes = [n for n in sorted((VAULT / "notes").glob("*.md")) if word in n.read_text()]
        print(json.dumps([{"title": n.stem, "pid": os.getpid()} for n in notes]))
        return 0

    if __name__ == "__main__":
        sys.exit(main())
''')


@pytest.fixture
def brain(tmp_path: Path):
    (tmp_path / "tools").mkdir()
    (tmp_path / "notes").mkdir()
    (tmp_path / "tools" / "brain.py").write_text(ENGINE)
    (tmp_path / "notes" / "Plex.md").write_text("plex server")
    client = SecondBrainClient(str(tmp_path), keep_warm=True, timeout=5)
    yield client
    client.close()


def _add(brain: SecondBrainClient, name: str, text: str) -> None:
    (brain.path / "notes" / f"{name}.md").write_text(text)


def test_the_engine_stays_loaded_and_sees_new_notes(brain: SecondBrainClient) -> None:
    first = brain.search("plex")
    _add(brain, "Radarr", "for plex")
    second = brain.search("plex")
    assert [n["title"] for n in second] == ["Plex", "Radarr"]
    assert first[0]["pid"] == second[0]["pid"]   # one process answered both


def test_the_warm_engine_survives_dying_and_new_code(brain: SecondBrainClient) -> None:
    pid = brain.search("plex")[0]["pid"]
    brain._warm._proc.kill()
    after = brain.search("plex")[0]["pid"]
    assert after != pid
    brain.engine.write_text(ENGINE.replace("n.stem", "n.stem.upper()"))
    assert brain.search("plex")[0]["title"] == "PLEX"


def test_a_slow_or_failing_engine_is_a_clear_error(brain: SecondBrainClient) -> None:
    brain._timeout = 1.0
    with pytest.raises(SecondBrainError, match="took more than 1 s"):
        brain.search("slow")
    with pytest.raises(SecondBrainError):
        brain.search("boom")
    brain._timeout = 5.0
    assert brain.search("plex\0")   # a NUL byte can't be given to a program


def test_a_one_shot_timeout_is_the_same_error(brain: SecondBrainClient) -> None:
    def late(*_a: Any, **_k: Any) -> Any:
        raise subprocess.TimeoutExpired("brain.py", 5)

    cold = SecondBrainClient(str(brain.path), runner=late, timeout=5)
    with pytest.raises(SecondBrainError, match="took more than 5 s"):
        cold.search("plex")


# -- jobs share the app's loop ---------------------------------------------------------


class _Ollama(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"   # keeps connections open, which is what broke

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        body = json.dumps({"message": {"role": "assistant", "content": "[]"}, "done": True}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_a: Any) -> None:
        pass


def test_jobs_use_the_model_on_the_apps_loop(monkeypatch: Any) -> None:
    """Each job started a loop of its own on the shared model client, so every other call failed with
    "Event loop is closed": drafts, memory suggestions and tool-choice scores went missing."""
    from app.llm.ollama import OllamaClient
    from app.triage import morning

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Ollama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    monkeypatch.setattr(scheduler, "MAIN_LOOP", loop)

    class _Siris:
        llm = OllamaClient(f"http://127.0.0.1:{server.server_port}", "m")

        class settings:
            llm_provider, triage_signature = "ollama", "Brad"

    mail = {"from": "a@b.c", "subject": "Hi", "body": "Hello"}
    try:
        assert [morning._draft(_Siris(), mail) for _ in range(6)] == ["[]"] * 6   # type: ignore[arg-type]
    finally:
        asyncio.run_coroutine_threadsafe(_Siris.llm.aclose(), loop).result(5)
        loop.call_soon_threadsafe(loop.stop)
        server.shutdown()


def test_nothing_else_starts_a_loop_of_its_own() -> None:
    found = [str(p) for p in Path("app").rglob("*.py") if "asyncio.run(" in p.read_text(encoding="utf-8")]
    assert found == [str(Path("app/core/scheduler.py"))], "use scheduler.run_on_main_loop"


def test_a_stuck_job_is_said(monkeypatch: Any, client: TestClient) -> None:
    from app.upkeep import breakage

    now = datetime.now(UTC)
    job = {"name": "email_check", "running": True, "slow": True, "last_start": (now - timedelta(hours=3)).isoformat()}
    monkeypatch.setattr(scheduler, "job_status", lambda: [job])
    assert breakage.find(get_siris(), now)["stuck:email_check"]["title"] == "The email check job is stuck"
    job["last_start"] = (now - timedelta(minutes=30)).isoformat()
    assert "stuck:email_check" not in breakage.find(get_siris(), now)


# -- errors in plain words ---------------------------------------------------------------


def _status(code: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "http://10.0.0.2/secret")
    return httpx.HTTPStatusError(f"{code} for http://10.0.0.2/secret", request=request, response=httpx.Response(code, request=request))


@pytest.mark.parametrize(("exc", "words"), [
    (_status(401), "Plex refused SirisAI's key"),
    (_status(404), "doesn't exist"),
    (_status(503), "a problem of its own"),
    (httpx.ReadTimeout("x"), "took too long"),
    (httpx.ConnectError("x"), "isn't answering"),
    (json.JSONDecodeError("Expecting value", "", 0), "isn't data"),
    (KeyError("id"), "couldn't read"),
    (ValueError("Which film do you mean?"), "Which film do you mean?"),
    (LookupError("No film called that."), "No film called that."),
])
def test_an_integrations_failure_in_plain_words(exc: Exception, words: str) -> None:
    said = plain_errors.say(exc, "plex_search")
    assert words in said and "10.0.0.2" not in said


def test_a_failed_service_is_not_a_bare_500(client: TestClient, monkeypatch: Any) -> None:
    class _Frigate:
        def list_cameras(self) -> list[dict]:
            raise _status(500)

    siris = get_siris()
    monkeypatch.setattr(siris, "_frigate_client", _Frigate())
    assert client.get("/siris/cameras").status_code == 502

    other = create_app()

    @other.get("/fails")
    def fails() -> None:
        raise httpx.ConnectError("refused")

    answer = TestClient(other).get("/fails")
    assert answer.status_code == 502 and "isn't answering" in answer.json()["detail"]


def test_bad_requests_are_told_so(client: TestClient) -> None:
    assert client.post("/siris/health/gym/session", content=b"not json").status_code == 422
    assert client.delete(f"/siris/memory/{10**20}").status_code == 422
    schema = {"type": "object", "properties": {"id": {"type": "integer"}}}
    assert tool_args.problems({"id": 10**20}, schema) == ["'id' is far too big"]
    assert tool_args.problems({"id": 1_790_000_000_000}, schema) == []


def test_a_made_up_document_id_is_helpful(client: TestClient) -> None:
    siris = get_siris()
    assert "Search with a query" in siris.run_tool("documents_search", {"id": 987654})["error"]
    assert isinstance(siris.run_tool("documents_search", {"id": 987654, "query": "rego"}), list)


# -- odd answers from the services ---------------------------------------------------------


def _reply(body: Any, seen: list[httpx.Request] | None = None) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(200, json=body)

    return httpx.MockTransport(handle)


def test_tautulli_refusing_is_not_nothing_watched() -> None:
    client = TautulliClient("http://t", "k3y", transport=_reply({"response": {"result": "error", "message": "Invalid apikey k3y", "data": {}}}))
    with pytest.raises(RuntimeError, match="Invalid apikey <key>"):
        client.recent_history()


@pytest.mark.parametrize("make", [RadarrClient, SonarrClient])
def test_the_whole_download_queue_is_read(make: Any) -> None:
    seen: list[httpx.Request] = []
    assert make("http://r", "k", transport=_reply({"records": None}, seen)).queue() == []
    assert int(seen[-1].url.params["pageSize"]) >= 200   # the default is 10


def test_an_entity_with_nothing_in_it_doesnt_break_the_list() -> None:
    client = HomeAssistantClient("http://ha", "t", transport=_reply([
        {"entity_id": "light.a", "state": None, "attributes": None}, {"entity_id": "light.b", "state": "on", "attributes": {"x": 1}}]))
    assert [(s["state"], s["attributes"]) for s in client.list_states("light")] == [("unknown", {}), ("on", {"x": 1})]


# -- the daily brief ------------------------------------------------------------------------


def test_todays_events_are_todays(monkeypatch: Any) -> None:
    from app.core import clock

    zone = clock.get_zone("Australia/Melbourne")
    monkeypatch.setattr(clock, "now_local", lambda *_a, **_k: datetime(2026, 12, 21, 7, 0, tzinfo=zone))
    events = [
        {"summary": "Standup", "start": "2026-12-20T22:30:00Z"},           # 9:30 this morning here
        {"summary": "Flight", "start": "2026-12-22T06:00:00+11:00"},       # tomorrow
        {"summary": "Leave", "start": "2026-12-21"},
        {"summary": "Bins", "start": "2026-12-22"},
    ]
    kept = _todays(events, "Australia/Melbourne")
    assert kept is not None and [(e["summary"], _at(e)) for e in kept] == [("Standup", "09:30"), ("Leave", "all day")]
    assert _todays({"error": "no calendar"}, "Australia/Melbourne") is None


def test_a_failed_brief_keeps_its_notifications(client: TestClient, monkeypatch: Any) -> None:
    siris: SirisAI = get_siris()
    siris.pending_notifications.clear()
    siris.pending_notifications.queue("The dryer finished", "info", "home")

    def fail(*_a: Any) -> str:
        raise RuntimeError("no")

    skill = DailyBriefingSkill()
    with monkeypatch.context() as m:
        m.setattr(skill, "_compose_summary", fail)
        with pytest.raises(RuntimeError):
            skill.run(siris)
    assert len(siris.pending_notifications.list_pending()) == 1
    assert "The dryer finished" in skill.run(siris)["queued_notifications"]
    assert siris.pending_notifications.list_pending() == []


def test_a_training_plan_without_a_calendar(client: TestClient, monkeypatch: Any) -> None:
    from app.health import training_plan

    class _S:
        tools = {"calendar_upcoming_events": object()}

        def run_tool(self, *_a: Any) -> Any:
            return {"error": "not set up"}

    assert training_plan._events(_S()) == []   # type: ignore[arg-type]
