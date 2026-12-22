"""Model server watch (4.47.0): the GPU, the models, and the context size.

Three things broke Ollama on 4 Dec 2026, and SirisAI noticed none of them (Hermes did):

- **The GPU went.** An automatic NVIDIA driver update without a reboot ("driver/library
  version mismatch") left Docker unable to give containers the GPU, and Ollama came back on
  the CPU. Now, when Ollama has models loaded and none of them is on the GPU, or the server
  hosting Ollama (matched to SIRISAI_SSH_HOSTS by address, or SIRISAI_GPU_SERVER) says so in
  `nvidia-smi`, one urgent card explains it -- "an NVIDIA update is waiting for a reboot"
  when that's the cause -- with a reboot to approve (ssh_power, which always asks).
  A pending NVIDIA update is also a line in Sunday's report, so you can pick a time.
- **The models went.** The container reset with an empty model folder. Each model SirisAI
  is set to use (chat, fast, vision, embeddings) is checked against Ollama's list; a missing
  one is a card, and **Pull it** downloads it (with your OK).
- **The context didn't match.** SirisAI asked for an 8,192-token context while Ollama was set
  to 16,000, so Ollama loaded llama3.1 twice and pushed the other models off the GPU.
  SIRISAI_OLLAMA_NUM_CTX=-1 (the default now) matches the server: SirisAI reads the context
  Ollama uses for the chat model and sends none of its own, so every app shares one loaded
  copy. Only if the server's is under MIN_CONTEXT (8,192; too small for a tool turn) does
  SirisAI ask for 8,192, and the setup check says to raise OLLAMA_CONTEXT_LENGTH. A number
  still forces one.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import httpx

from app.hub.attention import action, raise_confirmation, register_action

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)
SOURCE = "model_server"
CTX_KEY = "model_server:context"
MIN_CONTEXT = 8192
_MISMATCH = re.compile(r"driver/library version mismatch|failed to initialize nvml|couldn't communicate with the nvidia driver|no devices were found", re.I)
_NVIDIA_PKG = re.compile(r"nvidia|libnvidia", re.I)


def _base(siris: "SirisAI") -> str | None:
    s = siris.settings
    return s.ollama_base_url.rstrip("/") if (s.llm_provider or "") == "ollama" and s.ollama_base_url else None


def wanted_models(siris: "SirisAI") -> list[str]:
    """The Ollama models SirisAI is set to use."""
    s = siris.settings
    out = []
    if (s.llm_provider or "") == "ollama":
        out.append(s.ollama_model)
    if (s.fast_llm_provider or "") == "ollama":
        out.append(s.fast_llm_ollama_model)
    if (s.embedding_provider or "") == "ollama" and s.embedding_model:
        out.append(s.embedding_model)
    vision_url = (getattr(s, "vision_base_url", "") or s.ollama_base_url or "").rstrip("/")
    if getattr(s, "vision_model", "") and vision_url == (s.ollama_base_url or "").rstrip("/"):
        out.append(s.vision_model)
    return [m for m in dict.fromkeys(m.strip() for m in out if m and m.strip())]


def _same(a: str, b: str) -> bool:
    """llama3.1 and llama3.1:latest are the same model."""
    norm = lambda n: n if ":" in n else f"{n}:latest"  # noqa: E731
    return norm(a.strip().lower()) == norm(b.strip().lower())


def missing_models(siris: "SirisAI", client: httpx.Client | None = None) -> list[str]:
    base = _base(siris)
    if base is None:
        return []
    c = client or httpx.Client(timeout=8.0)
    have = [m.get("name") or m.get("model") or "" for m in c.get(f"{base}/api/tags").json().get("models") or []]
    return [m for m in wanted_models(siris) if not any(_same(m, h) for h in have)]


def server_context(siris: "SirisAI", client: httpx.Client | None = None) -> int | None:
    """The context Ollama uses for the chat model when SirisAI doesn't ask for one."""
    base = _base(siris)
    if base is None:
        return None
    c = client or httpx.Client(timeout=8.0)
    for m in c.get(f"{base}/api/ps").json().get("models") or []:
        if _same(m.get("name") or m.get("model") or "", siris.settings.ollama_model) and m.get("context_length"):
            return int(m["context_length"])
    return None


def effective_num_ctx(siris: "SirisAI") -> int | None:
    """What SirisAI asks Ollama for: a set number, or (-1) whatever Ollama last said it uses, or nothing."""
    n = siris.settings.ollama_num_ctx
    if n is None or n == 0:
        return None
    if n > 0:
        return n
    server = (siris.state.get(CTX_KEY) or {}).get("context")
    return MIN_CONTEXT if server and server < MIN_CONTEXT else None


def known_context(siris: "SirisAI") -> int | None:
    """4.69: how many tokens the model reads at once: what SirisAI asks for, else what Ollama last said it uses."""
    return effective_num_ctx(siris) or (siris.state.get(CTX_KEY) or {}).get("context")


def _ssh_host(siris: "SirisAI") -> str | None:
    if siris.ssh_client is None:
        return None
    chosen = (siris.settings.gpu_server or "").strip().lower()
    host = (urlsplit(siris.settings.ollama_base_url or "").hostname or "").lower()
    for h in siris.ssh_client.hosts:
        if chosen and h.name == chosen:
            return h.name
        if not chosen and host and h.host.lower() == host:
            return h.name
    return None


def gpu_state(siris: "SirisAI") -> dict[str, Any]:
    """What nvidia-smi says on the server hosting Ollama (when SirisAI can reach it over SSH)."""
    name = _ssh_host(siris)
    if name is None:
        return {"checked": False}
    try:
        out = siris.ssh_client.run(name, "nvidia-smi", timeout=20)
    except Exception as exc:  # noqa: BLE001 - the server being down is the breakage watch's to say
        return {"checked": False, "error": str(exc)[:200]}
    text = f"{out.get('stdout') or ''}\n{out.get('stderr') or ''}"
    return {"checked": True, "server": name, "ok": out.get("exit_code") == 0 and not _MISMATCH.search(text),
            "mismatch": bool(_MISMATCH.search(text)), "detail": text.strip()[-300:]}


def nvidia_updates(siris: "SirisAI") -> dict[str, list[str]]:
    """NVIDIA packages installed and waiting for a reboot (reboot-required.pkgs), and ones waiting to install."""
    try:
        from app.servers import checks

        name = _ssh_host(siris)
        if name is None:
            return {"waiting_reboot": [], "to_install": []}
        out = siris.ssh_client.run(name, checks.updates_command(), timeout=40)
        parsed = checks.parse_updates(out.get("stdout") or "")
    except Exception:  # noqa: BLE001
        return {"waiting_reboot": [], "to_install": []}
    return {
        "waiting_reboot": [p for p in parsed.get("reboot_because") or [] if _NVIDIA_PKG.search(p)],
        "to_install": [p for p in parsed.get("packages") or [] if _NVIDIA_PKG.search(p)],
    }


def check(siris: "SirisAI", now: datetime | None = None, client: httpx.Client | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    base = _base(siris)
    out: dict[str, Any] = {"gpu": None, "missing": [], "context": None}
    if base is None:
        return out
    c = client or httpx.Client(timeout=8.0)
    try:
        loaded = c.get(f"{base}/api/ps").json().get("models") or []
    except Exception:  # noqa: BLE001 - Ollama down: the breakage watch and Fix it handle that
        return out

    # 1. The GPU
    on_cpu = bool(loaded) and all(not (m.get("size_vram") or 0) for m in loaded)
    gpu = gpu_state(siris)
    out["gpu"] = {"all_on_cpu": on_cpu, **gpu}
    if on_cpu or (gpu.get("checked") and not gpu.get("ok")):
        reason = ("An NVIDIA driver update is waiting for a reboot: the new driver doesn't match the one still loaded, "
                  "so Docker can't give containers the GPU." if gpu.get("mismatch") else
                  "nvidia-smi on the server doesn't answer properly." if gpu.get("checked") else
                  "Every loaded model is in system RAM, not on the GPU.")
        body = (f"{reason} Ollama is running on the CPU: replies are slow and the models take the server's memory.\n"
                f"{gpu.get('detail', '')}".strip())
        if gpu.get("server"):
            raise_confirmation(siris, f"model server watch: the GPU on {gpu['server']} isn't available. {reason}",
                               "ssh_power", {"action": "reboot", "servers": gpu["server"]})
        from app.upkeep.alerts import raise_alert

        raise_alert(siris, f"{SOURCE}:gpu", "The GPU isn't available to Ollama", body, severity="urgent", push=True)
    else:
        siris.attention.resolve_key(f"upkeep:{SOURCE}:gpu", "The GPU is back")

    # 2. The models
    try:
        out["missing"] = missing_models(siris, c)
    except Exception:  # noqa: BLE001
        out["missing"] = []
    for model in out["missing"]:
        siris.attention.raise_item(
            f"{SOURCE}:missing:{model}", "alert", f"Ollama doesn't have {model}", source=SOURCE, severity="attention",
            body=f"SirisAI is set to use {model}, but Ollama's model list doesn't have it (the container may have been "
                 "reset or its model folder lost). Pull it downloads it again.",
            actions=[action("pull", "Pull it", "primary"), action("dismiss", "Not now")], payload={"model": model},
        )

    # 3. The context
    ctx = None
    try:
        ctx = server_context(siris, c)
    except Exception:  # noqa: BLE001
        pass
    if ctx:
        siris.state.set(CTX_KEY, {"context": ctx, "at": now.isoformat()})
        out["context"] = ctx
        _apply_context(siris)
    return out


def _apply_context(siris: "SirisAI") -> None:
    """Follow the server's context in the running clients (SIRISAI_OLLAMA_NUM_CTX=-1)."""
    if siris.settings.ollama_num_ctx != -1:
        return
    want = effective_num_ctx(siris)
    for client in (siris.llm, getattr(siris.model_router, "_fast", None)):
        for obj in (client, getattr(client, "inner", None), getattr(client, "_inner", None)):
            if obj is not None and hasattr(obj, "num_ctx"):
                obj.num_ctx = want
                obj.window = known_context(siris)


def _pull(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
    base = _base(siris)
    if base is None:
        raise RuntimeError("Ollama isn't SirisAI's model server.")
    model = payload["model"]
    with httpx.Client(timeout=3600.0) as c:
        r = c.post(f"{base}/api/pull", json={"model": model, "stream": False})
        r.raise_for_status()
    return {"pulled": model, "status": r.json().get("status")}, f"Pulled {model}"


def report_lines(siris: "SirisAI") -> list[str]:
    """For Sunday's report: NVIDIA updates waiting for a reboot, or about to install."""
    found = nvidia_updates(siris)
    lines = []
    if found["waiting_reboot"]:
        lines.append(f"An NVIDIA driver update is installed and waiting for a reboot ({', '.join(found['waiting_reboot'][:4])}): "
                     "reboot when it suits you. Until then, anything that restarts a GPU container loses the GPU.")
    if found["to_install"]:
        lines.append(f"NVIDIA updates are available ({', '.join(found['to_install'][:4])}): if they install by themselves, "
                     "reboot straight after.")
    return lines


register_action(SOURCE, "pull", _pull)
