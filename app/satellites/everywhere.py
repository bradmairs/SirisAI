"""An announcement in every room, or one (NEXT_VERSION).

SirisAI's own satellites (app/satellites/service.py) and Home Assistant's (`assist_satellite.announce`). A room whose
satellite is off doesn't stop the others: it's named in the answer.
"""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

import httpx

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)


def _plain(room: str) -> str:
    return " ".join(w for w in re.sub(r"[_\-]+", " ", room.lower()).split() if w not in ("the", "my", "our", "satellite", "voice", "assist", "room"))


def rooms(siris: "SirisAI") -> dict[str, dict[str, Any]]:
    """Every room something can be said in: its plain name to how."""
    found: dict[str, dict[str, Any]] = {}
    client = getattr(siris, "_home_assistant_client", None)
    if client is not None:
        try:
            for s in client.list_states(domain="assist_satellite"):
                if s.get("state") not in ("unavailable", "unknown"):
                    name = str((s.get("attributes") or {}).get("friendly_name") or s["entity_id"].split(".", 1)[1])
                    found[_plain(name) or name.lower()] = {"room": _plain(name) or name, "entity_id": s["entity_id"]}
        except Exception:  # noqa: BLE001 - SirisAI's own are still there
            logger.info("Couldn't list Home Assistant's voice satellites", exc_info=True)
    if siris.tools.get("speak_in_current_room") is not None:
        for s in siris.satellites.list_satellites():
            found[_plain(s["room"]) or s["room"].lower()] = {"room": " ".join(re.sub(r"[_\-]+", " ", s["room"]).split()), "url": s["callback_url"]}
    return found


def announce(siris: "SirisAI", message: str, room: str | None = None, transport: httpx.BaseTransport | None = None) -> dict[str, Any]:
    message = " ".join(message.split())
    if not message:
        raise ValueError("What should I say?")
    places = rooms(siris)
    if room:
        if _plain(room) not in places:
            raise ValueError(f"There's no voice satellite in the {_plain(room) or room}." + (f" I can speak in: {', '.join(sorted(p['room'] for p in places.values()))}." if places else ""))
        places = {_plain(room): places[_plain(room)]}
    if not places:
        raise ValueError("There's no voice satellite to say it on.")
    speaker: Any = siris.tools.get("speak_in_current_room")
    audio = speaker._speech(message) if any("url" in p for p in places.values()) else b""  # noqa: SLF001
    home: Any = getattr(siris, "_home_assistant_client", None)

    def say(place: dict[str, Any]) -> bool:
        try:
            if "url" in place:
                with httpx.Client(transport=transport) as client:
                    client.post(f"{place['url'].rstrip('/')}/play", content=audio, headers={"Content-Type": "audio/mpeg"}, timeout=15.0).raise_for_status()
            else:
                home.call_service("assist_satellite", "announce", place["entity_id"], message=message)
            return True
        except Exception:  # noqa: BLE001 - one that's off doesn't stop the others
            logger.info("Announcing in the %s failed", place["room"], exc_info=True)
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:   # together, not one room after another
        heard = list(pool.map(say, places.values()))
    said = [p["room"] for p, ok in zip(places.values(), heard, strict=True) if ok]
    missed = [p["room"] for p, ok in zip(places.values(), heard, strict=True) if not ok]
    if not said:
        raise RuntimeError(f"I couldn't reach the voice satellite in the {' or the '.join(missed)}.")
    where = f"in the {said[0]}" if len(said) == 1 else f"in {len(said)} rooms"
    return {"said": message, "rooms": said, "missed": missed, "message": f"Done, I said it {where}." + (f" I couldn't reach the {' or the '.join(missed)}." if missed else "")}


__all__ = ["announce", "rooms"]
