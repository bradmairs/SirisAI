"""Is this failure one that passes by itself? (NEXT_VERSION)

Home Assistant restarts for an update, the Wi-Fi drops for a minute, a power cut ends. Something left for later had one
try, so "turn the heater off at 11" during a restart left the heater on until you noticed. A failure that passes is tried
again; one that won't (a device that doesn't exist, a refused key) is told straight away.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import httpx

from app.home_assistant import came_true

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)
_NEVER_ARRIVED = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
CALL = "home_assistant_call_service"


def _causes(exc: BaseException) -> list[BaseException]:
    out: list[BaseException] = []
    here: BaseException | None = exc
    while here is not None and here not in out:
        out.append(here)
        here = here.__cause__ or here.__context__
    return out


def _twice_is_fine(tool: str, arguments: dict[str, Any]) -> bool:
    if tool == CALL:
        return came_true.repeatable(str(arguments.get("domain") or ""), str(arguments.get("service") or ""), arguments.get("service_data"))
    return tool == "home_assistant_media_control" and arguments.get("action") in ("off", "volume", "pause", "stop", "mute", "unmute")


def starting(siris: "SirisAI") -> bool:
    """Home Assistant answers before it's ready, and until then says a service like light.turn_off doesn't exist."""
    client = getattr(siris, "_home_assistant_client", None)
    try:
        return client is not None and client.running() is False
    except Exception:  # noqa: BLE001
        return False


def passes(siris: "SirisAI", exc: BaseException, tool: str, arguments: dict[str, Any]) -> bool:
    for e in _causes(exc):
        if isinstance(e, _NEVER_ARRIVED):
            return True
        if isinstance(e, httpx.TransportError):   # it may have arrived, with only the answer lost
            return _twice_is_fine(tool, arguments)
        if isinstance(e, httpx.HTTPStatusError):
            code = e.response.status_code
            if code in (502, 503, 504):
                return _twice_is_fine(tool, arguments)
            return code in (400, 404) and tool.startswith("home_assistant_") and starting(siris)
    return False


def turns_off(tool: str, arguments: dict[str, Any]) -> bool:
    """Better late than not at all: a heater, a light, a TV."""
    return tool == CALL and arguments.get("service") == "turn_off" or tool == "home_assistant_media_control" and arguments.get("action") == "off"


__all__ = ["passes", "starting", "turns_off"]
