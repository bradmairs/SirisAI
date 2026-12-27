"""How far, and how long by car (4.105.0): "how long to get to work?", "when will Sam be home?", "how's the traffic?".

Places are the zones saved in Home Assistant. With "When to leave" set to waze (app/meetings/leave.py), a trip between two
saved places is looked up with today's traffic. As there, Waze is only ever given saved places: when someone is out
somewhere else, how long they'll take is worked out here from the distance, and said as a rough guess.
"""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

WINDING = 1.3   # roads against a straight line
CLOSE_KM = 0.3
_SPEEDS = ((5, 28), (20, 42), (60, 65))   # up to this many km by road, km/h on average
_WORK = re.compile(r"\b(?:work|office)\b", re.I)


def _at(state: dict[str, Any]) -> tuple[float, float] | None:
    attrs = state.get("attributes") or {}
    try:
        return float(attrs["latitude"]), float(attrs["longitude"])
    except (KeyError, TypeError, ValueError):
        return None


def km(a: tuple[float, float], b: tuple[float, float]) -> float:
    (la, lo), (lb, lp) = [(math.radians(x), math.radians(y)) for x, y in (a, b)]
    h = math.sin((lb - la) / 2) ** 2 + math.cos(la) * math.cos(lb) * math.sin((lp - lo) / 2) ** 2
    return 12742 * math.asin(min(1.0, math.sqrt(h)))


def guess(straight_km: float) -> int:
    """Minutes by car, roughly."""
    road = straight_km * WINDING
    speed = next((s for most, s in _SPEEDS if road <= most), 85)
    return max(1, round(road / speed * 60))


def zones(states: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [s for s in states if str(s.get("entity_id", "")).startswith("zone.") and _at(s) is not None]


def label(zone: dict[str, Any]) -> str:
    return "home" if zone["entity_id"] == "zone.home" else str((zone.get("attributes") or {}).get("friendly_name") or zone["entity_id"].split(".", 1)[1].replace("_", " "))


def place(states: list[dict[str, Any]], said: str) -> dict[str, Any] | None:
    """The saved place meant by "home", "work" or its name."""
    name = re.sub(r"^(?:the|my|our) ", "", said.strip().lower())
    every = zones(states)
    if name in ("home", "house", "my place"):
        return next((z for z in every if z["entity_id"] == "zone.home"), None)
    exact = [z for z in every if label(z).lower() == name]
    if not exact and name in ("work", "office"):
        exact = [z for z in every if _WORK.search(label(z))]
    return exact[0] if len(exact) == 1 else None


def trip(siris: "SirisAI", to: str = "home", who: str | None = None) -> dict[str, Any]:
    """From where someone is (you, with no name) to a saved place."""
    from app.household import phones
    from app.meetings import leave

    client = phones._client(siris)  # noqa: SLF001
    states = client.list_states()
    end = place(states, to)
    if end is None:
        known = [label(z) for z in zones(states)]
        raise ValueError(f"I only know the way to places saved as zones in Home Assistant: {', '.join(known) or 'there are none'}.")
    found = phones.person(siris, who)
    if found is None:
        raise ValueError("I don't know who that is." if who else "I don't know which person in Home Assistant you are.")
    one, is_me = found
    name, zone = phones._name(one), str(one.get("state") or "")  # noqa: SLF001
    out: dict[str, Any] = {"who": name, "you": is_me, "to": label(end), "there": False, "at": None, "km": None, "minutes": None, "usual_minutes": None, "traffic": False}
    start = next((z for z in zones(states) if zone == "home" and z["entity_id"] == "zone.home" or zone != "home" and zone.lower() == label(z).lower()), None)
    if start is not None:
        out["at"] = label(start)
        if start["entity_id"] == end["entity_id"]:
            return out | {"there": True, "km": 0}
    here = _at(start) if start is not None else _at(one) if zone not in ("unknown", "unavailable", "") else None
    if here is None:
        return out   # no location shared
    goal = _at(end)
    assert goal is not None
    out["km"] = round(km(here, goal), 1)
    if start is None and out["km"] <= CLOSE_KM:
        return out | {"there": True}
    if start is not None and siris.settings.leave_by == "waze":
        a, b = (f"{p[0]:.5f},{p[1]:.5f}" for p in (here, goal))
        try:
            minutes = leave.drive(siris, a, b)
            usual = leave.drive(siris, a, b, realtime=False) if minutes is not None else None
        except Exception:  # noqa: BLE001 - Waze not answering: the guess is still something
            minutes = usual = None
        if minutes is not None:
            return out | {"minutes": round(minutes), "usual_minutes": round(usual) if usual is not None else None, "traffic": True}
    return out | {"minutes": guess(out["km"])}
