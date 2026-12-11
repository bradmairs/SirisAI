"""Retire the Obsidian relay (4.47.0).

Obsidian's Local REST API listens only inside the obsidian container (127.0.0.1:27124) by
default, so SirisAI reaches it through a relay that shares that container's network
(`network_mode: container:obsidian`). That relay dies whenever Obsidian restarts -- a reboot,
a recreate -- and its restart policy can't bring it back; SirisAI has been restarting it
(4.30.0's known fixes). The real fix is one setting in Obsidian: Local REST API > bind to all
interfaces (binding host 0.0.0.0). Then SirisAI can talk to Obsidian directly.

Every six hours, while SirisAI still goes through the relay, this tries Obsidian directly --
the obsidian container by name and by its Docker address, on 27124 (HTTPS) and 27123 (HTTP)
-- and only counts an answer that says it's the Obsidian Local REST API. When one does, the
feed offers **Use it**: SirisAI switches to the direct address (a Settings override, live
without a restart), drops Obsidian from SIRISAI_INTEGRATION_COMPANIONS and stops the relay
container. Until then nothing changes.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import httpx

from app.hub.attention import action, register_action

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)
SOURCE = "obsidian_direct"
SIGNATURE = "obsidian local rest api"


def _obsidian(containers: list[dict[str, Any]]) -> dict[str, Any] | None:
    named = [c for c in containers if "obsidian" in c["name"].lower() and "relay" not in c["name"].lower() and c.get("state") == "running"]
    exact = [c for c in named if c["name"].lower() == "obsidian"]
    return (exact or named or [None])[0]


def _relays(siris: "SirisAI", containers: list[dict[str, Any]]) -> list[str]:
    configured = []
    for part in (siris.settings.integration_companions or "").split(";"):
        name, _, value = part.partition("=")
        if name.strip().lower() == "obsidian":
            configured += [v.strip() for v in value.split(",") if v.strip()]
    found = [c["name"] for c in containers if "obsidian" in c["name"].lower() and "relay" in c["name"].lower()]
    return list(dict.fromkeys(found + [c["name"] for c in containers if c["name"] in configured or any(c["name"].endswith(f"-{n}-1") for n in configured)]))


def is_obsidian(url: str, verify: bool = False) -> bool:
    try:
        r = httpx.get(url.rstrip("/") + "/", timeout=3.0, verify=verify)
    except Exception:
        return False
    return SIGNATURE in r.text.lower()


def candidates(obsidian: dict[str, Any] | None) -> list[str]:
    if obsidian is None:
        return []
    hosts = [obsidian["name"], *obsidian.get("ips", [])]
    return [f"https://{h}:27124" for h in hosts] + [f"http://{h}:27123" for h in hosts]


def check(siris: "SirisAI") -> dict[str, Any] | None:
    s = siris.settings
    docker = getattr(siris, "_docker_client", None)
    if not s.obsidian_api_key or docker is None:
        return None
    try:
        containers = docker.addresses()
    except Exception:  # noqa: BLE001
        return None
    relays = _relays(siris, containers)
    current = s.obsidian_base_url.rstrip("/")
    obsidian = _obsidian(containers)
    if not relays or obsidian is None:
        return None   # no relay in the picture: nothing to retire
    if (urlsplit(current).hostname or "") in [obsidian["name"], *obsidian.get("ips", [])]:
        return None   # already direct
    found = next((u for u in candidates(obsidian) if is_obsidian(u, s.obsidian_verify_ssl)), None)
    if found is None:
        return {"direct": None, "relays": relays}
    siris.attention.raise_item(
        f"{SOURCE}:{found}", "suggestion", "Obsidian can be reached directly now", source=SOURCE, severity="info",
        body=(f"Obsidian's Local REST API answers at {found}, so SirisAI no longer needs the relay ({', '.join(relays)}), "
              f"which stops whenever Obsidian restarts. Use it switches SirisAI from {current} to {found} and stops the relay."),
        actions=[action("use", "Use it", "primary"), action("dismiss", "Not now")],
        payload={"old": current, "new": found, "relays": relays}, reopen=False,
    )
    return {"direct": found, "relays": relays}


def _use(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
    from app.core import settings_overrides
    from app.upkeep import rediscover, week_review

    companions = "; ".join(p.strip() for p in (siris.settings.integration_companions or "").split(";")
                           if p.strip() and p.partition("=")[0].strip().lower() != "obsidian")
    settings_overrides.update(siris, {"obsidian_base_url": payload["new"], "integration_companions": companions})
    switched = rediscover.switch(siris, payload["old"], payload["new"])
    stopped = []
    docker = getattr(siris, "_docker_client", None)
    for relay in payload.get("relays") or []:
        try:
            docker.stop(relay)
            stopped.append(relay)
        except Exception:  # noqa: BLE001 - already stopped is fine
            logger.info("Stopping %s failed", relay, exc_info=True)
    week_review.log(siris, "moved", f"Obsidian, directly at {payload['new']} (relay retired)")
    return {"switched_clients": switched, "stopped": stopped}, "SirisAI talks to Obsidian directly now"


register_action(SOURCE, "use", _use)
