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
                {"name": "plex", "image": "plexinc/pms-docker", "state": "exited", "ips": [], "ports": [], "published": []},
                {"name": "homarr", "image": "ghcr.io/homarr-labs/homarr", "state": "exited", "ips": [], "ports": [], "published": []}]


@pytest.fixture(autouse=True)
def _empty(client: TestClient):
    with SessionLocal() as session:
        session.query(AttentionItem).delete()
        session.commit()
    s = SirisAI(settings=Settings())
    s.state.delete(known_fixes.STATE_KEY)
    s.state.delete(fixes.LEARNED_KEY)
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


# -- 4.38.0: Fix it learns ---------------------------------------------------------------------------------------------

def test_a_fix_that_worked_is_tried_by_itself_next_time(monkeypatch: pytest.MonkeyPatch) -> None:
    up = {"ollama": False, "after": True}
    siris, restart = _siris(up, monkeypatch)
    siris.settings.auto_fix_known = True
    item = siris.attention.raise_item("a", "alert", "Engineering Reviewer is degraded", source="hub", body="ollama unavailable",
                                      actions=fixes.actions_for(siris, "Engineering Reviewer is degraded", "ollama unavailable", "alert"))
    assert fixes.auto_fix(siris, item) is None          # never fixed before: it waits for a tap
    attention.act(siris, item["id"], "fix")
    assert "restarted ollama" in fixes.learned(siris)["Ollama"]["how"]
    up["ollama"] = False   # it stops answering again
    again = siris.attention.raise_item("b", "alert", "Engineering Reviewer is degraded", source="hub", body="ollama unavailable again",
                                       actions=fixes.actions_for(siris, "Engineering Reviewer is degraded", "ollama unavailable", "alert"))
    fixes.auto_fix(siris, again, wait=True)
    assert restart.calls == ["ollama", "ollama"] and siris.attention.get(again["id"])["status"] == "done"
    told = next(i for i in siris.attention.list() if i["source"] == "fix-it")
    assert told["title"] == "Fixed by itself: Ollama" and told["severity"] == "info"
    siris.settings.auto_fix_known = False   # SIRISAI_AUTO_FIX_KNOWN=false goes back to asking
    third = siris.attention.raise_item("c", "alert", "Engineering Reviewer is degraded", source="hub", body="ollama unavailable",
                                       actions=fixes.actions_for(siris, "Engineering Reviewer is degraded", "ollama unavailable", "alert"))
    assert fixes.auto_fix(siris, third) is None


def test_the_same_fix_three_times_in_a_week_says_it_keeps_breaking() -> None:
    siris = SirisAI(settings=Settings())
    plan = {"service": "Ollama"}
    fixes.remember(siris, plan, {"fixed": False, "steps": [], "message": "Tried: restarted ollama.\\nLast log lines:\\nfatal: out of memory"})
    for _ in range(3):
        fixes.remember(siris, plan, {"fixed": True, "steps": ["restarted ollama"], "message": "ok"})
    card = next(i for i in siris.attention.list() if i["key"].startswith("fix_it:keeps:Ollama"))
    assert card["title"] == "Ollama keeps breaking" and "3 times" in card["body"] and "runs out of memory" in card["body"]
    assert [a["id"] for a in card["actions"]] == ["ask", "acknowledge"]


def test_done_for_you_and_on_this_day(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core import undo

    siris = SirisAI(settings=Settings())
    fixes.remember(siris, {"service": "Ollama"}, {"fixed": True, "steps": ["restarted ollama"], "message": "ok"})
    undo.add(siris, "turned off light.study", [{"tool": "noop", "arguments": {}}])
    monkeypatch.setattr("app.audit.autonomy.timeline", lambda s, hours=24, now=None, include_reads=False: {
        "summary": f"In the last {hours:g} hours I took 1 action on my own.",
        "items": [{"time": undo.history(s)[0]["at"], "local_time": "12:00", "area": "home", "what": "turned off light.study", "why": "presence: nobody home", "outcome": "done"}]})

    class Brain:
        def on_this_day(self, limit: int = 5) -> list[dict]:
            return [{"title": "Authentik", "date": "2025-12-04", "when": "1 year ago", "text": "Set up Authentik."}]

    siris.second_brain = Brain()  # type: ignore[assignment]
    app.dependency_overrides[get_siris] = lambda: siris
    try:
        body = client.get("/siris/hub/v1/done-for-you?days=7").json()
        otd = client.get("/siris/hub/v1/on-this-day").json()
    finally:
        app.dependency_overrides.pop(get_siris, None)
    assert body["summary"] == "In the last 7 days I took 1 action on my own."
    assert body["items"][0]["undo"] == 1 and body["learned"] == [{"target": "Ollama", "how": "restarted ollama", "fixes_this_week": 1}]
    assert otd["notes"][0] == {"title": "Authentik", "when": "2025-12-04", "text": "Set up Authentik.", "ago": "1 year ago"}


def test_fix_it_goes_for_what_the_card_is_about() -> None:
    """4.45.0: a card about Homarr that mentions Obsidian in passing fixes Homarr, not Obsidian."""
    siris = SirisAI(settings=Settings(llm_provider="anthropic"))
    siris._docker_client = Docker()  # type: ignore[assignment]
    plan = fixes.plan_for(siris, "SirisAI: homarr needs you", "homarr has exited. Its Obsidian widget can't reach the vault.")
    assert plan == {"container": "homarr", "says": "Restart homarr and check it stays up."}
    update = ("Updated 4 of 5 containers; 1 rolled back",
              "Updated: mealie, sirisai-obsidian-relay-1, obsidian, searxng-valkey\n"
              "Rolled back or failed (see their own alerts): homarr\nWatching them for 10 minutes.")
    assert fixes.plan_for(siris, *update)["container"] == "homarr"  # the card Brad saw offered Obsidian
    assert fixes.plan_for(siris, "Engineering Reviewer is degraded", "Deterministic checks only: obsidian unavailable")["service"] == "Obsidian"


def test_a_card_naming_several_exited_containers_restarts_them_all_and_offers_stop_tracking(monkeypatch: pytest.MonkeyPatch) -> None:
    """4.48.1: "Container 'plex' is exited; Container 'homarr' is exited": Fix it restarted only the first it found, said
    fixed, and the card came back at the next health check for the other."""
    from app.homelab import tracking
    from app.remediation import runner

    siris = SirisAI(settings=Settings(timezone="UTC", llm_provider="anthropic"))
    siris._docker_client = Docker()  # type: ignore[assignment]
    restart = Restart()
    siris.tools._tools[restart.name] = restart
    siris.tools._tools["docker_get_container_logs"] = Logs()
    monkeypatch.setattr(runner, "_still_up_after_settling", lambda s, name: (True, "running"))
    body = ("Container 'plex' is exited (removed on purpose? say \"stop tracking plex\"); "
            "Container 'homarr' is exited (removed on purpose? say \"stop tracking homarr\")")
    plan = fixes.plan_for(siris, "SirisAI: urgent", body)
    assert plan["containers"] == ["plex", "homarr"] and plan["says"] == "Restart plex and homarr and check they stay up."
    out = fixes.fix(siris, "SirisAI: urgent", body, "test")
    assert out["fixed"] and sorted(restart.calls) == ["homarr", "plex"]

    actions = fixes.actions_for(siris, "SirisAI: urgent", body, "alert")
    assert [a["id"] for a in actions] == ["fix", "untrack", "acknowledge"] and actions[1]["label"] == "Stop tracking them"
    item = siris.attention.raise_item("test:exited", "alert", "SirisAI: urgent", source="proactive", body=body, actions=actions)
    closed, result = attention.act(siris, item["id"], "untrack")
    assert result["fixed"] and result["message"] == "Stopped tracking plex and homarr."
    assert closed["status"] == "done"
    assert not tracking.is_tracked(siris, "container", "plex") and not tracking.is_tracked(siris, "container", "homarr")
    tracking.resume(siris, "container", "plex")
    tracking.resume(siris, "container", "homarr")


def test_one_of_several_still_down_isnt_called_fixed(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.remediation import runner

    siris = SirisAI(settings=Settings(timezone="UTC", llm_provider="anthropic"))
    siris._docker_client = Docker()  # type: ignore[assignment]
    siris.tools._tools["docker_restart_container"] = Restart()
    siris.tools._tools["docker_get_container_logs"] = Logs()
    monkeypatch.setattr(runner, "_still_up_after_settling", lambda s, name: (name == "plex", "running" if name == "plex" else "exited"))
    out = fixes.fix_containers(siris, ["plex", "homarr"], "test")
    assert not out["fixed"] and out["message"].startswith("Restarted plex; they're running. Restarted homarr, but it's exited.")
