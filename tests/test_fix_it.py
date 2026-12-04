"""Fix it on problem cards (app/hub/fixes.py, 4.37.0)."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.siris import SirisAI, get_siris
from app.db.models import AttentionItem
from app.db.session import SessionLocal
from app.hub import attention, fixes
from app.main import app
from app.plugins.base import Tool, ToolPermission
from app.upkeep import known_fixes, rediscover


class Restart(Tool):
    name = "docker_restart_container"
    description = "fake"
    parameters = {"type": "object", "properties": {"container": {"type": "string"}}, "required": ["container"]}
    permission = ToolPermission.SAFE_ACTION

    def __init__(self, on_restart: Any = None) -> None:
        self.calls: list[str] = []
        self.on_restart = on_restart

    def run(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs["container"])
        if self.on_restart:
            self.on_restart()
        return {"container": kwargs["container"], "restarted": True}


class Logs(Tool):
    name = "docker_get_container_logs"
    description = "fake"
    parameters = {"type": "object", "properties": {}, "required": []}
    permission = ToolPermission.READ

    def run(self, **kwargs: Any) -> Any:
        return {"lines": ["Error: listen tcp 0.0.0.0:11434: bind: address already in use"]}


class Docker:
    def addresses(self) -> list[dict[str, Any]]:
        return [{"name": "ollama", "image": "ollama/ollama", "state": "running", "ips": ["172.18.0.5"], "ports": [11434], "published": [11434]},
                {"name": "plex", "image": "plexinc/pms-docker", "state": "exited", "ips": [], "ports": [], "published": []}]


@pytest.fixture(autouse=True)
def _empty(client: TestClient):
    with SessionLocal() as session:
        session.query(AttentionItem).delete()
        session.commit()
    s = SirisAI(settings=Settings())
    s.state.delete(known_fixes.STATE_KEY)
    yield


def _siris(up: dict[str, bool], monkeypatch: pytest.MonkeyPatch) -> tuple[SirisAI, Restart]:
    siris = SirisAI(settings=Settings(timezone="UTC", llm_provider="ollama", ollama_base_url="http://ollama:11434"))
    siris._docker_client = Docker()  # type: ignore[assignment]
    restart = Restart(on_restart=lambda: up.update(ollama=up.get("after", False)))
    siris.tools._tools[restart.name] = restart
    siris.tools._tools["docker_get_container_logs"] = Logs()
    monkeypatch.setattr(rediscover, "_answers", lambda url, timeout=2.0: up.get("ollama", False) if "11434" in url else False)
    monkeypatch.setattr(rediscover, "check", lambda s: {"down": ["Ollama"], "moved": [], "restarts": []})
    monkeypatch.setattr(fixes, "SETTLE_SECONDS", 0.0)
    monkeypatch.setattr(fixes, "_after", lambda *a: None)
    return siris, restart


def test_cards_about_a_broken_service_offer_fix_it() -> None:
    siris = SirisAI(settings=Settings(llm_provider="ollama"))
    assert fixes.service_in("Engineering Reviewer is degraded\nDeterministic checks only: ollama unavailable") == "Ollama"
    tool_choice = ("SirisAI: tool choice got worse", "Tool-choice accuracy fell from 88.8% to 0.0%. e.g. 'turn on the kitchen lights' -> error: ConnectError")
    assert fixes.plan_for(siris, *tool_choice)["service"] == "Ollama"
    cloud = SirisAI(settings=Settings(llm_provider="anthropic"))
    assert fixes.plan_for(cloud, *tool_choice) is None   # the chat model isn't Ollama's, so nothing to restart here
    assert fixes.plan_for(siris, "Your briefing for Friday is ready", "Sunny, 24 degrees.") is None   # not a problem
    acts = fixes.actions_for(siris, "Home Assistant isn't answering", "Connection refused", "alert")
    assert [a["id"] for a in acts] == ["fix", "acknowledge"] and "Home Assistant" in acts[0]["confirm"]
    assert [a["id"] for a in fixes.actions_for(siris, "Nightly backup failed", "rsync exit 23", "alert")] == ["ask", "acknowledge"]


def test_a_card_from_before_fix_it_offers_it_too() -> None:
    siris = SirisAI(settings=Settings(llm_provider="ollama"))
    siris.attention.raise_item("old", "alert", "SirisAI: tool choice got worse", source="siris",
                               body="Tool-choice accuracy fell from 88.8% to 0.0%. e.g. 'is the back door locked?' -> error: ConnectError")
    item = siris.attention.list()[0]
    assert [a["id"] for a in item["actions"]] == ["fix", "acknowledge"]
    assert [a["id"] for a in siris.attention.get(item["id"])["actions"]] == ["fix", "acknowledge"]


def test_fix_it_restarts_the_service_and_closes_the_card(monkeypatch: pytest.MonkeyPatch) -> None:
    siris, restart = _siris({"ollama": False, "after": True}, monkeypatch)
    item = siris.attention.raise_item("x", "alert", "Engineering Reviewer is degraded", source="hub", body="ollama unavailable")
    closed, result = attention.act(siris, item["id"], "fix")
    assert restart.calls == ["ollama"] and result["fixed"] is True
    assert closed["status"] == "done" and "Restarted ollama, and it answers again" in closed["outcome"]
    assert siris.attention.list() == []


def test_fix_it_that_doesnt_work_keeps_the_card_with_what_it_tried(monkeypatch: pytest.MonkeyPatch) -> None:
    siris, restart = _siris({"ollama": False, "after": False}, monkeypatch)
    item = siris.attention.raise_item("x", "alert", "SirisAI's chat model isn't answering", source="upkeep", body="ConnectError from Ollama")
    kept, result = attention.act(siris, item["id"], "fix")
    assert result["fixed"] is False and "address already in use" in result["message"] and "ask" in result
    assert kept["status"] == "open" and "Fix it tried" in kept["body"]
    assert [a["id"] for a in kept["actions"]] == ["ask", "fix", "acknowledge"]
    _, asked = attention.act(siris, kept["id"], "ask")
    assert "chat model isn't answering" in asked["ask"] and siris.attention.get(kept["id"])["status"] == "open"
    for _ in range(fixes.FIX_BUDGET):   # a crash loop isn't restarted forever
        attention.act(siris, kept["id"], "fix")
    assert len(restart.calls) == fixes.FIX_BUDGET


def test_already_answering_is_fixed_without_a_restart(monkeypatch: pytest.MonkeyPatch) -> None:
    siris, restart = _siris({"ollama": True}, monkeypatch)
    out = fixes.fix(siris, "Engineering Reviewer is degraded", "ollama unavailable", "test")
    assert out["fixed"] and restart.calls == [] and "passing outage" in out["message"]


def test_sirisos_cards_are_fixed_through_the_hub(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    siris, restart = _siris({"ollama": False, "after": True}, monkeypatch)
    app.dependency_overrides[get_siris] = lambda: siris
    try:
        body = client.post("/siris/hub/v1/fix", json={"title": "Engineering Reviewer is degraded", "body": "Deterministic checks only: ollama unavailable",
                                                       "app": "Engineering Reviewer"}).json()
    finally:
        app.dependency_overrides.pop(get_siris, None)
    assert body["fixed"] is True and restart.calls == ["ollama"] and body["steps"][0].startswith("Ollama doesn't answer")


def test_a_chat_model_outage_isnt_scored_as_worse_tool_choice(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.evals import tool_choice

    siris = SirisAI(settings=Settings(llm_provider="ollama", ollama_base_url="http://ollama:11434"))
    siris.state.set(tool_choice.HISTORY_KEY, [{"at": "x", "model": "ollama:m", "choice_accuracy": 88.8, "selection_accuracy": 90}])
    monkeypatch.setattr(tool_choice, "selection_report", lambda s: {"accuracy": 90, "failures": []})
    monkeypatch.setattr(tool_choice, "choice_report", lambda s: {"cases": 10, "errors": 10, "passed": 0, "accuracy": 0.0, "skipped": 0,
                                                                  "failures": [{"prompt": "p", "chosen": "error: ConnectError"}] * 10})
    out = tool_choice.run_and_record(siris)
    assert out["model_down"] and not out["regressed"]
    assert len(siris.state.get(tool_choice.HISTORY_KEY)) == 1   # not recorded as a score
    card = next(i for i in siris.attention.list() if i["key"] == "evals:model-down")
    assert "isn't answering" in card["title"] and "ConnectError" in card["body"] and card["actions"][0]["id"] == "fix"
