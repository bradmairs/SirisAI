"""NEXT_VERSION: Hermes failing says so, a rebuild uses SirisAI's own updater when it's there, "Fix it" on another problem never
rebuilds SirisAI, and a server that turns the login down isn't called "not answering"."""

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import __version__
from app.core.config import Settings
from app.core.siris import SirisAI, get_siris
from app.cortex import guards
from app.hermes.client import HermesClient, HermesError
from app.plugins.builtin.hermes import RebuildAndRestartTool
from app.servers import watch
from app.ssh.client import SshError, SshHost
from app.upkeep import live_check, updates


def _hermes(answer: httpx.Response) -> HermesClient:
    return HermesClient("http://hermes:8642", "hermes", transport=httpx.MockTransport(lambda request: answer))


def _said(text: str, **more: object) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": text}, "finish_reason": more.pop("finish", "stop")}], **more})


@pytest.mark.parametrize("answer", [
    _said("OpenRouter didn't answer after 3 attempts", finish="error"),
    _said("OpenRouter didn't answer after 3 attempts", hermes={"failed": True}),
])
def test_a_failed_run_that_comes_back_as_a_200_is_a_failure(answer: httpx.Response) -> None:
    with pytest.raises(HermesError, match="couldn't do it: OpenRouter didn't answer"):
        _hermes(answer).run_task("rebuild")


def test_a_502_says_why_and_never_the_address() -> None:
    with pytest.raises(HermesError) as said:
        _hermes(httpx.Response(502, json={"error": {"message": "'str' object has no attribute 'get'"}})).run_task("rebuild")
    assert "error 502" in str(said.value) and "no attribute" in str(said.value) and "http" not in str(said.value)
    with pytest.raises(HermesError, match="errors.log"):
        _hermes(httpx.Response(502, text="Bad Gateway")).run_task("rebuild")


@pytest.fixture
def updating(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SirisAI:
    siris = SirisAI(settings=Settings(update_dir=str(tmp_path)))
    (tmp_path / "heartbeat").write_text(datetime.now(UTC).isoformat())
    monkeypatch.setattr(updates, "_baseline", lambda s: None)
    return siris


def _never(request: httpx.Request) -> httpx.Response:
    raise AssertionError("Hermes was asked")


def test_a_rebuild_goes_to_the_updater_when_its_running(updating: SirisAI, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    tool = RebuildAndRestartTool(HermesClient("http://hermes", "h", transport=httpx.MockTransport(_never)), updating)
    monkeypatch.setattr(updates, "latest_release", lambda s: {"version": "99.0.0"})
    assert tool.run()["requested"] is True
    assert json.loads((tmp_path / "request.json").read_text())["version"] == "99.0.0"
    assert "already on its way" in tool.run()["result"]
    (tmp_path / "request.json").unlink()
    monkeypatch.setattr(updates, "latest_release", lambda s: {"version": __version__})
    assert "already on the newest version" in tool.run()["result"] and not (tmp_path / "request.json").exists()


def test_without_the_updater_hermes_still_does_it(tmp_path: Path) -> None:
    siris = SirisAI(settings=Settings(update_dir=str(tmp_path)))
    assert RebuildAndRestartTool(_hermes(_said("Rebuilt.")), siris).run() == {"result": "Rebuilt."}


def test_a_rebuild_needs_asking_for() -> None:
    def refused(*talk: tuple[str, str]) -> bool:
        siris = SirisAI(settings=Settings(hermes_base_url="http://hermes"))
        return guards.refusal(siris, "rebuild_and_restart", [{"role": r, "content": t} for r, t in talk], None) is not None

    assert refused(("user", "192.168.0.83 isn't answering. Permission denied (publickey). Fix it"))
    assert not refused(("user", "Update yourself to the latest version"))
    assert not refused(("assistant", "4.79 is merged. Shall I rebuild now?"), ("user", "yes"))


def test_a_server_that_turns_the_login_down_isnt_called_down(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    siris = SirisAI(settings=Settings())

    class _Ssh:
        hosts = [SshHost("pi", "root", "10.0.0.9")]
        error = "Couldn't connect to pi (root@10.0.0.9): root@10.0.0.9: Permission denied (publickey,password)."

        def run(self, *args: object, **kwargs: object) -> None:
            raise SshError(self.error)

    ssh = _Ssh()
    monkeypatch.setattr(siris, "ssh_client", ssh)
    siris.state.delete(watch.STATE_KEY)

    def cards() -> list[dict]:
        return [i for i in siris.attention.list("open") if i["source"] == "servers"]

    watch.check_health(siris)
    assert cards() == []
    watch.check_health(siris)
    [card] = cards()
    assert card["title"] == "pi won't let SirisAI log in" and card["severity"] == "info" and "authorized keys" in card["body"]
    assert [a["id"] for a in card["actions"]] == ["acknowledge"]   # no Fix it: nothing SirisAI can run helps
    siris.attention.close(card["id"], "done", "Acknowledged")
    watch.check_health(siris)
    assert cards() == []   # said once
    ssh.error = "Couldn't connect to pi: Connection timed out"
    watch.check_health(siris)
    assert [c["title"] for c in cards()] == ["pi isn't answering"]
    siris.state.delete(watch.STATE_KEY)
    siris.attention.sync("servers", [])


def test_approving_something_hermes_cant_do_is_said_plainly(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    siris = get_siris()
    item = siris.attention.raise_item("t4781", "confirm", "Approve: rebuild and restart", source="approvals",
                                      actions=[{"id": "approve", "label": "Approve"}], payload={"tool": "rebuild_and_restart", "arguments": {}})

    def fails(*args: object, **kwargs: object) -> None:
        request = httpx.Request("POST", "http://10.0.0.2:8642/v1/chat/completions")
        raise httpx.HTTPStatusError("Server error '502 Bad Gateway' for url 'http://10.0.0.2:8642'", request=request, response=httpx.Response(502, request=request))

    monkeypatch.setattr(siris, "run_tool", fails)
    answer = client.post(f"/siris/hub/v1/attention/{item['id']}/act", json={"action": "approve"})
    assert answer.status_code == 502
    assert answer.json()["detail"] == "That didn't work: Hermes is having a problem of its own (error 502)."
    siris.attention.close(item["id"], "done", "test")


def test_the_service_test_asks_hermes_something(client: TestClient) -> None:
    siris = SirisAI(settings=Settings(hermes_base_url="http://hermes"))
    siris._hermes_client = _hermes(_said("No model", finish="error"))
    check = next(c for c in live_check._checks(siris) if c[0] == "Hermes")
    with pytest.raises(HermesError):
        check[2]()
    siris._hermes_client = _hermes(_said("OK"))
    assert check[2]() == "answered"
