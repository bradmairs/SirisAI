"""Container setup drift (4.47.0): notice when an important container's setup changes.

When Ollama reset on 4 Dec 2026, its settings went with it -- the GPU (`runtime: nvidia`) and
the five memory settings -- and they only came back because Siris had them written down.
Now, for each container in SIRISAI_DRIFT_CONTAINERS (ollama, sirisai, sirisos, obsidian by
default; matched by name, so `sirisai-sirisai-1` counts as sirisai), SirisAI keeps a
known-good snapshot of what matters:

- the environment it was given (not the image's own defaults, which change with updates);
- the GPU (`runtime: nvidia` or a GPU device request), restart policy and network mode;
- its mounts (what's stored where) and published ports.

Every hour it compares. Anything **removed or changed** is a card with the old values, ready
to paste back into the compose file: "ollama lost runtime nvidia and LLAMA_ARG_CACHE_RAM=0
since yesterday". Values of settings whose names look like secrets are never stored or
shown, only whether they changed. **This is fine** takes the new setup as the snapshot.
Something only *added* is taken in quietly.
"""

from __future__ import annotations

import hashlib
import logging
import re
from typing import TYPE_CHECKING, Any

from app.hub.attention import action, register_action

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)
SOURCE = "drift"
KEY = "drift:baseline"
_SECRET = re.compile(r"(token|key|password|passwd|secret|credential|pin$|jwt|salt|cookie)", re.I)


def _env(items: list[str] | None) -> dict[str, str]:
    out = {}
    for item in items or []:
        k, _, v = item.partition("=")
        out[k] = v
    return out


def _value(name: str, value: str) -> str:
    return "sha:" + hashlib.sha256(value.encode()).hexdigest()[:12] if _SECRET.search(name) else value


def snapshot(info: dict[str, Any], image: dict[str, Any] | None = None) -> dict[str, Any]:
    """What matters about a container's setup, from `docker inspect` (secret values hashed)."""
    config, host = info.get("Config") or {}, info.get("HostConfig") or {}
    defaults = _env(((image or {}).get("Config") or {}).get("Env"))
    env = {k: _value(k, v) for k, v in _env(config.get("Env")).items() if defaults.get(k) != v}
    gpu = (host.get("Runtime") == "nvidia") or any(
        "gpu" in [c for caps in (r.get("Capabilities") or []) for c in caps] or r.get("Driver") == "nvidia"
        for r in host.get("DeviceRequests") or [])
    ports = sorted(f"{p}->{b.get('HostPort')}" for p, binds in (host.get("PortBindings") or {}).items() for b in binds or [])
    mounts = sorted(f"{m.get('Source') or m.get('Name')}:{m.get('Destination')}" for m in info.get("Mounts") or [])
    return {"env": env, "gpu": gpu, "runtime": host.get("Runtime") or "", "restart": (host.get("RestartPolicy") or {}).get("Name") or "",
            "network": host.get("NetworkMode") or "", "mounts": mounts, "ports": ports}


def differences(old: dict[str, Any], new: dict[str, Any]) -> tuple[list[str], list[str]]:
    """(what was lost or changed, what was only added), in words, with the old values."""
    lost, added = [], []
    if old.get("gpu") and not new.get("gpu"):
        lost.append("the GPU (runtime: nvidia / a GPU device request)")
    for k, v in old.get("env", {}).items():
        shown = "(a secret)" if v.startswith("sha:") else v
        if k not in new.get("env", {}):
            lost.append(f"{k}={shown}")
        elif new["env"][k] != v:
            lost.append(f"{k} changed (was {shown})")
    added += [f"{k}" for k in new.get("env", {}) if k not in old.get("env", {})]
    for what in ("mounts", "ports"):
        lost += [f"{what[:-1]} {m}" for m in old.get(what, []) if m not in new.get(what, [])]
        added += [f"{what[:-1]} {m}" for m in new.get(what, []) if m not in old.get(what, [])]
    for what in ("restart", "network"):
        if old.get(what) and new.get(what) != old.get(what):
            lost.append(f"{what} {new.get(what) or 'none'} (was {old[what]})")
    if new.get("gpu") and not old.get("gpu"):
        added.append("the GPU")
    return lost, added


def _containers(siris: "SirisAI") -> dict[str, str]:
    """watched name -> container name."""
    docker = getattr(siris, "_docker_client", None)
    wanted = [w.strip().lower() for w in (siris.settings.drift_containers or "").split(",") if w.strip()]
    if docker is None or not wanted:
        return {}
    names = [n for c in docker.list_containers(all_containers=True) for n in c["names"]]
    out = {}
    for w in wanted:
        exact = [n for n in names if n.lower() == w]
        loose = [n for n in names if re.search(rf"(^|[-_]){re.escape(w)}([-_]\d+)?$", n.lower())]
        found = exact or loose
        if found:
            out[w] = found[0]
    return out


def check(siris: "SirisAI") -> list[dict[str, Any]]:
    docker = getattr(siris, "_docker_client", None)
    if docker is None:
        return []
    baselines: dict[str, Any] = dict(siris.state.get(KEY) or {})
    changed = []
    for watched, name in _containers(siris).items():
        try:
            info = docker.inspect_container(name)
            image = docker.inspect_image(info.get("Image") or (info.get("Config") or {}).get("Image") or "")
        except Exception:  # noqa: BLE001 - a container that's gone is the breakage watch's to say
            continue
        now = snapshot(info, image)
        old = baselines.get(watched)
        if old is None:
            baselines[watched] = now
            continue
        lost, added = differences(old, now)
        if lost:
            body = (f"Compared with the last known-good setup of {name}, these are gone or changed:\n" + "\n".join(f"- {x}" for x in lost)
                    + ("\n\nAlso new: " + ", ".join(added) if added else "")
                    + "\n\nPut them back in its compose file (environment, runtime, volumes) and recreate it, or tap This is fine "
                      "if the change was on purpose.")
            siris.attention.raise_item(
                f"{SOURCE}:{watched}", "alert", f"{name} lost {lost[0]}" + (f" and {len(lost) - 1} more" if len(lost) > 1 else ""),
                source=SOURCE, severity="attention", body=body,
                actions=[action("accept", "This is fine", "secondary"), action("acknowledge", "Got it", "primary")],
                payload={"watched": watched, "current": now},
            )
            changed.append({"container": name, "lost": lost, "added": added})
        elif added:
            baselines[watched] = now   # only added: taken in quietly
    siris.state.set(KEY, baselines)
    return changed


def _accept(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
    baselines = dict(siris.state.get(KEY) or {})
    baselines[payload["watched"]] = payload["current"]
    siris.state.set(KEY, baselines)
    return None, "Taken as the new known-good setup"


register_action(SOURCE, "accept", _accept)
