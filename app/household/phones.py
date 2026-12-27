"""The household's phones, through Home Assistant's own app on them (4.105.0).

Each person in Home Assistant has the phones that track them. A phone with the Home Assistant app also has a
`notify.mobile_app_<phone>` service, which can show a message or ring it, and (when switched on in the app) a battery sensor.
"""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

RING_AGAIN = (4.0, 8.0)   # seconds after the first: one is easily missed
_PREFIX = "mobile_app_"
_NOT_A_PHONE = re.compile(r"ipad|tab(?:let)?\b|macbook|imac|mac_|watch|laptop|desktop")
# iOS plays a critical alert through silent mode; Android's alarm channel does the same. Each ignores the other's part.
_RING = {"push": {"sound": {"name": "default", "critical": 1, "volume": 1.0}}, "ttl": 0, "priority": "high", "channel": "alarm_stream"}


@dataclass
class Phone:
    entity_id: str   # the person
    name: str
    slug: str        # the app's name for the phone
    is_me: bool


def _client(siris: "SirisAI") -> Any:
    client = getattr(siris, "_home_assistant_client", None)
    if client is None:
        raise RuntimeError("Home Assistant isn't set up.")
    return client


def _name(person: dict[str, Any]) -> str:
    return str((person.get("attributes") or {}).get("friendly_name") or person["entity_id"].split(".", 1)[1].replace("_", " ").title())


def _pick(slugs: list[str]) -> str | None:
    """One of several: a phone before a tablet or a watch."""
    return min(slugs, key=lambda s: (bool(_NOT_A_PHONE.search(s)), "phone" not in s, s)) if slugs else None


def person(siris: "SirisAI", who: str | None = None) -> tuple[dict[str, Any], bool] | None:
    """(Home Assistant's person, whether that's you) for a name, or for you with none; None when it isn't plain."""
    from app.core.user_context import DEFAULT_USER_ID, get_current_user_id
    from app.hub import homewatch

    people = [s for s in _client(siris).list_states() if str(s.get("entity_id", "")).startswith("person.")]
    mine = homewatch.me(siris, people)
    user = get_current_user_id()
    if user and user != DEFAULT_USER_ID:   # someone else in the house asking: they are "me", or nobody is
        called = [p for p in people if user.lower() == (first := _name(p).lower().split()[0]) or len(first) > 2 and user.lower().startswith(first)]
        mine = called[0] if len(called) == 1 else None
    said = (who or "").strip().lower()
    if said in ("", "me", "my", "mine", "i"):
        return (mine, True) if mine is not None else None
    fits = [p for p in people if _name(p).lower() == said] or [p for p in people if _name(p).lower().split()[0] == said]
    return (fits[0], mine is not None and fits[0]["entity_id"] == mine["entity_id"]) if len(fits) == 1 else None


def phone(siris: "SirisAI", who: str | None = None) -> Phone | None:
    """The phone of that person that SirisAI can reach."""
    found = person(siris, who)
    if found is None:
        return None
    one, is_me = found
    slugs = [s.removeprefix(_PREFIX) for s in _client(siris).list_services().get("notify", []) if s.startswith(_PREFIX)]
    trackers = [str(t).split(".", 1)[-1] for t in (one.get("attributes") or {}).get("device_trackers") or []]
    first = re.sub(r"[^a-z0-9]", "", _name(one).lower().split()[0])
    slug = _pick([s for s in slugs if s in trackers]) or _pick([s for s in slugs if s.split("_")[0] in (first, f"{first}s")])
    return Phone(one["entity_id"], _name(one), slug, is_me) if slug else None


def _need(siris: "SirisAI", who: str | None) -> Phone:
    found = phone(siris, who)
    if found is None:
        whose = "your phone" if (who or "").strip().lower() in ("", "me", "my", "mine", "i") else f"{who}'s phone"
        raise ValueError(f"I can't reach {whose}. It needs the Home Assistant app, signed in as that person, with notifications allowed.")
    return found


def ring(siris: "SirisAI", who: str | None = None) -> dict[str, Any]:
    one, client = _need(siris, who), _client(siris)

    def once() -> None:
        client.call_service("notify", _PREFIX + one.slug, title="Here I am", message="Ringing so you can find me.", data=_RING)

    def again() -> None:
        try:
            once()
        except Exception:  # noqa: BLE001 - it has rung once already
            logger.debug("Ringing a phone again failed", exc_info=True)

    once()
    for seconds in RING_AGAIN:
        timer = threading.Timer(seconds, again)
        timer.daemon = True
        timer.start()
    return {"rang": one.slug, "name": one.name, "yours": one.is_me}


def message(siris: "SirisAI", who: str, text: str) -> dict[str, Any]:
    text = " ".join((text or "").split())
    if not text:
        raise ValueError("Say what the message is.")
    if len(text) > 500:
        raise ValueError("That's too long for a phone message (500 characters at most).")
    one, sender = _need(siris, who), person(siris)
    _client(siris).call_service("notify", _PREFIX + one.slug, title=f"From {_name(sender[0])}" if sender else "From home", message=text)
    return {"sent": text, "to": one.name}


def battery(siris: "SirisAI", who: str | None = None) -> dict[str, Any]:
    """{name, yours, percent, charging}; percent None when the phone doesn't share it."""
    found = person(siris, who)
    if found is None:
        raise ValueError("I don't know whose phone that is.")
    one = phone(siris, who)
    trackers = [str(t).split(".", 1)[-1] for t in (found[0].get("attributes") or {}).get("device_trackers") or []]
    states = {s["entity_id"]: s for s in _client(siris).list_states()}
    out: dict[str, Any] = {"name": _name(found[0]), "yours": found[1], "percent": None, "charging": None}
    for slug in [*([one.slug] if one else []), *trackers]:
        level, state = states.get(f"sensor.{slug}_battery_level"), states.get(f"sensor.{slug}_battery_state")
        try:
            out["percent"] = round(float(str((level or {}).get("state"))))
        except ValueError:
            continue
        said = str((state or {}).get("state") or "").lower()
        out["charging"] = None if said in ("", "unknown", "unavailable") else said in ("charging", "full")
        break
    return out
