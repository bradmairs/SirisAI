"""4.47.0: the model server watch (GPU, models, context), container setup drift, and the Obsidian relay retired."""

from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.siris import get_siris
from app.hub.attention import act


def _ollama(ps: list[dict[str, Any]], tags: list[str], pulled: list[str] | None = None) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": ps})
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": t} for t in tags]})
        if request.url.path == "/api/pull":
            (pulled if pulled is not None else []).append(request.read().decode())
            return httpx.Response(200, json={"status": "success"})
        return httpx.Response(404)

    return httpx.Client(base_url="http://ollama:11434", transport=httpx.MockTransport(handler))


@pytest.fixture
def siris(client: TestClient, monkeypatch: Any) -> Any:
    s = get_siris()
    for k, v in {"llm_provider": "ollama", "ollama_base_url": "http://192.168.0.100:11434", "ollama_model": "llama3.1:8b",
                 "embedding_provider": "ollama", "embedding_model": "nomic-embed-text", "vision_model": "qwen3.5:4b",
                 "vision_base_url": "", "fast_llm_provider": "none"}.items():
        monkeypatch.setattr(s.settings, k, v)
    return s


# -- models --------------------------------------------------------------------------------

def test_missing_models_are_found_and_pulled(siris: Any, monkeypatch: Any) -> None:
    from app.upkeep import model_server

    assert model_server.wanted_models(siris) == ["llama3.1:8b", "nomic-embed-text", "qwen3.5:4b"]
    c = _ollama([], ["llama3.1:8b", "nomic-embed-text:latest"])
    assert model_server.missing_models(siris, c) == ["qwen3.5:4b"]      # nomic-embed-text is nomic-embed-text:latest
    monkeypatch.setattr(model_server, "gpu_state", lambda s: {"checked": False})
    model_server.check(siris, client=_ollama([{"name": "llama3.1:8b", "size": 6, "size_vram": 6, "context_length": 16000}],
                                             ["llama3.1:8b", "nomic-embed-text"]))
    item = next(i for i in siris.attention.list("open") if i["key"] == "model_server:missing:qwen3.5:4b")
    pulled: list[str] = []
    fake = _ollama([], [], pulled)
    monkeypatch.setattr(model_server.httpx, "Client", lambda *a, **k: fake)
    act(siris, item["id"], "pull")
    assert '"model": "qwen3.5:4b"' in pulled[0] or '"model":"qwen3.5:4b"' in pulled[0]


# -- context -------------------------------------------------------------------------------

def test_the_context_matches_the_server(siris: Any, monkeypatch: Any) -> None:
    from app.llm.ollama import OllamaClient
    from app.upkeep import model_server, setup_check

    monkeypatch.setattr(model_server, "gpu_state", lambda s: {"checked": False})
    chat = OllamaClient("http://192.168.0.100:11434", "llama3.1:8b", num_ctx=8192)
    monkeypatch.setattr(siris, "llm", chat)
    monkeypatch.setattr(siris.settings, "ollama_num_ctx", -1)
    ps = [{"name": "llama3.1:8b", "size": 6, "size_vram": 6, "context_length": 16000}]
    assert model_server.check(siris, client=_ollama(ps, ["llama3.1:8b", "nomic-embed-text", "qwen3.5:4b"]))["context"] == 16000
    assert chat.num_ctx is None                       # sends none: Ollama's 16000, one shared copy
    model_server.check(siris, client=_ollama([{**ps[0], "context_length": 4096}], ["llama3.1:8b", "nomic-embed-text", "qwen3.5:4b"]))
    assert chat.num_ctx == 8192                       # too small for a tool turn: ask for 8192
    assert any("only 4096 tokens" in p for p in setup_check.report(siris)["problems"])
    siris.state.set(model_server.CTX_KEY, {"context": 16000})
    monkeypatch.setattr(siris.settings, "ollama_num_ctx", 8192)
    assert model_server.effective_num_ctx(siris) == 8192
    assert any("Ollama loads the chat model a second time" in p for p in setup_check.report(siris)["problems"])
    siris.state.delete(model_server.CTX_KEY)


# -- the GPU -------------------------------------------------------------------------------

class _Ssh:
    def __init__(self, stdout: str = "", stderr: str = "", code: int = 0) -> None:
        from app.ssh.client import SshHost

        self.hosts = [SshHost(name="server", user="brad", host="192.168.0.100", port=22)]
        self.out = {"stdout": stdout, "stderr": stderr, "exit_code": code}
        self.ran: list[str] = []

    def run(self, name: str, command: str, timeout: float | None = None) -> dict[str, Any]:
        self.ran.append(command)
        if command.startswith("echo '##pm'"):
            return {"stdout": "##pm\napt\nnvidia-utils-595/noble 595.120 amd64 [upgradable]\n##reboot\nyes\nnvidia-dkms-595-open\nlinux-image\n##last\n",
                    "exit_code": 0}
        return self.out


def test_the_gpu_gone_is_one_urgent_card_with_a_reboot_to_approve(siris: Any, monkeypatch: Any) -> None:
    from app.upkeep import model_server

    pushed: list[tuple[str, str]] = []
    monkeypatch.setattr("app.upkeep.alerts.raise_alert", lambda s, key, title, body, **kw: pushed.append((title, body, kw.get("severity"))))
    monkeypatch.setattr(siris, "ssh_client", _Ssh(stderr="Failed to initialize NVML: Driver/library version mismatch", code=18))
    on_cpu = [{"name": "llama3.1:8b", "size": 6_000_000_000, "size_vram": 0}]
    out = model_server.check(siris, client=_ollama(on_cpu, ["llama3.1:8b", "nomic-embed-text", "qwen3.5:4b"]))
    assert out["gpu"]["all_on_cpu"] and out["gpu"]["mismatch"]
    assert pushed[0][0] == "The GPU isn't available to Ollama" and "waiting for a reboot" in pushed[0][1] and pushed[0][2] == "urgent"
    reboot = next(i for i in siris.attention.list("open") if i["kind"] == "confirm" and "isn't available" in i["body"])
    assert siris.attention._payload(reboot["id"]) ["tool"] == "ssh_power"
    assert siris.attention._payload(reboot["id"])["arguments"] == {"action": "reboot", "servers": "server"}
    lines = model_server.report_lines(siris)
    assert "installed and waiting for a reboot (nvidia-dkms-595-open)" in lines[0] and "nvidia-utils-595" in lines[1]


def test_a_healthy_gpu_raises_nothing(siris: Any, monkeypatch: Any) -> None:
    from app.upkeep import known_fixes, model_server

    pushed: list[str] = []
    monkeypatch.setattr("app.upkeep.alerts.raise_alert", lambda s, key, title, body, **kw: pushed.append(title))
    monkeypatch.setattr(siris, "ssh_client", _Ssh(stdout="| NVIDIA GeForce RTX 3060 | 5900MiB / 12288MiB |"))
    ok = [{"name": "llama3.1:8b", "size": 6, "size_vram": 6, "context_length": 16000}]
    model_server.check(siris, client=_ollama(ok, ["llama3.1:8b", "nomic-embed-text", "qwen3.5:4b"]))
    assert pushed == []
    # The GPU reload fix leaves a GPU that's gone altogether to this watch.
    monkeypatch.setattr(known_fixes, "ollama_models", lambda base, c=None: [{"name": "llama3.1:8b", "size": 6, "size_vram": 0}])
    assert known_fixes.gpu_fit(siris, client=_ollama([], [])) == []


# -- drift ---------------------------------------------------------------------------------

def _inspect(env: list[str], runtime: str = "nvidia", mounts: list[tuple[str, str]] | None = None) -> dict[str, Any]:
    return {"Image": "sha256:abc", "Config": {"Env": env, "Image": "ollama/ollama:latest"},
            "HostConfig": {"Runtime": runtime, "RestartPolicy": {"Name": "unless-stopped"}, "NetworkMode": "bridge",
                           "PortBindings": {"11434/tcp": [{"HostPort": "11434"}]}},
            "Mounts": [{"Source": s, "Destination": d} for s, d in (mounts if mounts is not None else [("/home/brad/Docker/Ollama", "/root/.ollama")])]}


def test_drift_snapshot_and_differences() -> None:
    from app.upkeep import drift

    image = {"Config": {"Env": ["PATH=/usr/bin", "OLLAMA_HOST=0.0.0.0:11434"]}}
    good = drift.snapshot(_inspect(["PATH=/usr/bin", "OLLAMA_HOST=0.0.0.0:11434", "LLAMA_ARG_CACHE_RAM=0", "OLLAMA_KEEP_ALIVE=-1",
                                    "API_TOKEN=abcdef"]), image)
    assert good["env"] == {"LLAMA_ARG_CACHE_RAM": "0", "OLLAMA_KEEP_ALIVE": "-1", "API_TOKEN": good["env"]["API_TOKEN"]}
    assert good["env"]["API_TOKEN"].startswith("sha:") and good["gpu"]
    reset = drift.snapshot(_inspect(["PATH=/usr/bin", "OLLAMA_HOST=0.0.0.0:11434", "OLLAMA_KEEP_ALIVE=-1", "API_TOKEN=changed1"],
                                    runtime="runc", mounts=[]), image)
    lost, added = drift.differences(good, reset)
    assert lost[0].startswith("the GPU") and "LLAMA_ARG_CACHE_RAM=0" in lost and "API_TOKEN changed (was (a secret))" in lost
    assert "mount /home/brad/Docker/Ollama:/root/.ollama" in lost and added == []


def test_drift_check_raises_and_accepts(siris: Any, monkeypatch: Any) -> None:
    from app.upkeep import drift

    state = {"info": _inspect(["LLAMA_ARG_CACHE_RAM=0", "OLLAMA_KEEP_ALIVE=-1"])}

    class Docker:
        def list_containers(self, all_containers: bool = True) -> list[dict[str, Any]]:
            return [{"names": ["ollama"]}, {"names": ["sirisai-sirisai-1"]}, {"names": ["homarr"]}]

        def inspect_container(self, name: str) -> dict[str, Any]:
            return state["info"]

        def inspect_image(self, image: str) -> dict[str, Any]:
            return {"Config": {"Env": []}}

    monkeypatch.setattr(siris, "_docker_client", Docker())
    monkeypatch.setattr(siris.settings, "drift_containers", "ollama,sirisai,obsidian")
    siris.state.delete(drift.KEY)
    assert drift._containers(siris) == {"ollama": "ollama", "sirisai": "sirisai-sirisai-1"}
    assert drift.check(siris) == []                         # the first look is the known-good snapshot
    state["info"] = _inspect(["OLLAMA_KEEP_ALIVE=-1"], runtime="runc")
    changed = drift.check(siris)
    assert changed[0]["container"] == "ollama" and changed[0]["lost"][:2] == ["the GPU (runtime: nvidia / a GPU device request)", "LLAMA_ARG_CACHE_RAM=0"]
    item = next(i for i in siris.attention.list("open") if i["key"] == "drift:ollama")
    assert item["title"].startswith("ollama lost the GPU")
    act(siris, item["id"], "accept")
    assert drift.check(siris) == [] or all(c["container"] != "ollama" for c in drift.check(siris))
    siris.state.delete(drift.KEY)


# -- the Obsidian relay ----------------------------------------------------------------------

def test_obsidian_reached_directly_retires_the_relay(siris: Any, monkeypatch: Any) -> None:
    from app.core import settings_overrides
    from app.upkeep import obsidian_direct

    stopped: list[str] = []

    class Docker:
        def addresses(self) -> list[dict[str, Any]]:
            return [{"name": "obsidian", "image": "linuxserver/obsidian", "state": "running", "ips": ["172.20.0.9"], "ports": [], "published": []},
                    {"name": "sirisai-obsidian-relay-1", "image": "alpine/socat", "state": "running", "ips": [], "ports": [], "published": []}]

        def stop(self, name: str, timeout_seconds: int = 20) -> None:
            stopped.append(name)

    monkeypatch.setattr(siris, "_docker_client", Docker())
    monkeypatch.setattr(siris.settings, "obsidian_api_key", "k" * 10)
    monkeypatch.setattr(siris.settings, "obsidian_base_url", "http://sirisai-obsidian-relay-1:27123")
    monkeypatch.setattr(siris.settings, "integration_companions", "Obsidian=obsidian-relay; Hermes=hermes-gw")
    monkeypatch.setattr(obsidian_direct, "is_obsidian", lambda url, verify=False: False)
    assert obsidian_direct.check(siris) == {"direct": None, "relays": ["sirisai-obsidian-relay-1"]}   # not yet bound to all interfaces
    monkeypatch.setattr(obsidian_direct, "is_obsidian", lambda url, verify=False: url == "https://obsidian:27124")
    assert obsidian_direct.check(siris)["direct"] == "https://obsidian:27124"
    item = next(i for i in siris.attention.list("open") if i["source"] == "obsidian_direct")
    monkeypatch.setattr(settings_overrides, "path", lambda: __import__("pathlib").Path(__import__("tempfile").mkdtemp()) / "s.json")
    act(siris, item["id"], "use")
    assert siris.settings.obsidian_base_url == "https://obsidian:27124" and stopped == ["sirisai-obsidian-relay-1"]
    assert siris.settings.integration_companions == "Hermes=hermes-gw"
    monkeypatch.setattr(siris.settings, "obsidian_base_url", "https://obsidian:27124")
    assert obsidian_direct.check(siris) is None                 # already direct


def test_new_settings_are_on_the_settings_page() -> None:
    from app.core.settings_overrides import EDITABLE

    assert {"gpu_server", "drift_containers", "ollama_num_ctx"} <= set(EDITABLE)
    assert Settings().drift_containers == "ollama,sirisai,sirisos,obsidian"
