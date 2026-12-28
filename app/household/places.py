"""Places you go (4.129.0): "the airport is at Tullamarine", then "when should I leave to get to the airport by 5?".

A place is a zone saved in Home Assistant, one you've told SirisAI, or a town by its name. Towns are found with Open-Meteo,
which the weather comes from already: it's given the town's name and nothing else. As in app/meetings/leave.py, Waze is only
asked when you've turned it on, and only from a place that's saved.
"""

from __future__ import annotations

import re
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import httpx

from app.core import identity
from app.core.user_context import DEFAULT_USER_ID, get_current_user_id

if TYPE_CHECKING:
    from app.core.siris import SirisAI

KEY = "places:own"       # {plain name: {name, where, lat, lon, address}}
ASKED_KEY = "places:asked"   # {name, at}: "where's the airport?" was asked
ASKED_FOR = timedelta(minutes=5)
MOST = 100
_lock = threading.RLock()


def plain(name: str) -> str:
    return re.sub(r"^(?:the|my|our) ", "", " ".join(name.lower().replace("\u2019", "'").split())).strip(" .,?!")


def _mine(siris: "SirisAI") -> str | None:
    """Whose places these are, when it isn't the owner speaking (NEXT_VERSION): Sam's office isn't yours."""
    who = get_current_user_id()
    return None if who == DEFAULT_USER_ID or who.lower() in {o.lower() for o in identity.owners(siris.settings)} else f"{KEY}:{who.lower()}"


def known(siris: "SirisAI") -> dict[str, dict[str, Any]]:
    """The household's, with the speaker's own over them."""
    mine = _mine(siris)
    return {**(siris.state.get(KEY) or {}), **((siris.state.get(mine) or {}) if mine else {})}


_towns: dict[str, tuple[float, dict[str, Any] | None]] = {}   # towns don't move: a name is looked up once a day


def _find(siris: "SirisAI", town: str) -> dict[str, Any] | None:
    from app.weather.client import WeatherClient

    key = " ".join(town.lower().split())
    kept = _towns.get(key)
    if kept and time.monotonic() - kept[0] < 86400:
        return kept[1]
    client = getattr(siris, "_weather_client", None)
    own = client is None
    if own:   # no weather set up: Home Assistant knows where home is, for choosing the nearer of two
        at = _home(siris)
        if at is None:
            return None
        client = WeatherClient(siris.settings.weather_base_url, *at)
    assert client is not None
    try:
        found = client.find_place(town)
    finally:
        if own:
            client.close()
    if len(_towns) > 300:
        _towns.clear()
    _towns[key] = (time.monotonic(), found)
    return found


def _home(siris: "SirisAI") -> tuple[float, float] | None:
    from app.cortex import clarify

    home = next((s for s in clarify.states(siris) if s["entity_id"] == "zone.home"), None)
    attrs = (home or {}).get("attributes") or {}
    return (float(attrs["latitude"]), float(attrs["longitude"])) if attrs.get("latitude") is not None and attrs.get("longitude") is not None else None


_STATE = re.compile(r"\b(?:vic(?:toria)?|nsw|new south wales|qld|queensland|sa|south australia|wa|western australia|tas(?:mania)?|nt|act|australia)\b|\b\d{4,5}\b", re.I)


def _towns_in(where: str) -> list[str]:
    """The parts of an address that can be a town, the last first: only these are looked up, never the street."""
    from app.meetings import leave

    parts = [p.strip() for p in where.split(",") if p.strip()]
    if len(parts) == 1:   # "12 Smith Street Geelong"
        m = leave._STREET.search(where)  # noqa: SLF001
        parts = ["", where[m.end():]] if m else []
    out = [" ".join(_STATE.sub("", p).split()) for p in reversed(parts[1:]) if not leave._STREET.search(p)]  # noqa: SLF001
    return [p for p in out if re.fullmatch(r"[A-Za-z][A-Za-z.' \-]{2,40}", p)][:3]


def _row(name: str, there: dict[str, Any], address: str | None = None) -> dict[str, Any]:
    more = there.get("admin1") if there.get("admin1") != there["name"] else there.get("country")
    return {"name": name, "where": address or ", ".join(p for p in (there["name"], more) if p), "lat": float(there["latitude"]), "lon": float(there["longitude"]), "address": address}


def save(siris: "SirisAI", name: str, where: str) -> dict[str, Any]:
    """`where` is a town or suburb, or a street address that ends in one."""
    from app.meetings import leave

    name, where = " ".join(name.split()).strip(" .,")[:60], " ".join(where.split()).strip(" .,")[:200]
    if not plain(name) or not where:
        raise ValueError("Say what the place is called and where it is, like \"the gym is in Geelong\".")
    street = leave.address(where)
    tries = _towns_in(where) if street else [_in(where)]
    try:
        there = next((t for part in tries if part and (t := _find(siris, part))), None)
    except httpx.HTTPError:
        raise ValueError("I couldn't look that up: the town lookup (Open-Meteo) isn't answering. Tell me again in a minute.") from None
    if there is None:
        raise ValueError(f"I couldn't find {where}. Say the suburb or town it's in" + (", after the street." if street else "."))
    row = _row(re.sub(r"^(?:the|my|our) ", "", name, flags=re.I), there, where if street else None)
    with _lock:
        mine = _mine(siris)
        key = mine if mine and plain(name) in (siris.state.get(KEY) or {}) else KEY   # someone else's stays as they said it
        rows = dict(siris.state.get(key) or {})
        if plain(name) not in rows and len(rows) >= MOST:
            raise ValueError(f"I keep {MOST} places at most. Forget one first.")
        rows[plain(name)] = row
        siris.state.set(key, rows)
        siris.state.set(ASKED_KEY, None)
    return {**row, "message": f"Okay, {said(row['name'])} is {'at' if street else 'in'} {row['where']}."}


def forget(siris: "SirisAI", name: str) -> dict[str, Any]:
    with _lock:
        mine = _mine(siris)
        key = mine if mine and plain(name) in (siris.state.get(mine) or {}) else KEY
        rows = dict(siris.state.get(key) or {})
        if rows.pop(plain(name), None) is None:
            raise ValueError(f"I don't have a place called {plain(name)}.")
        siris.state.set(key, rows)
    return {"message": f"Okay, I've forgotten where {said(plain(name))} is."}


def every(siris: "SirisAI") -> dict[str, Any]:
    rows = sorted(known(siris).values(), key=lambda r: r["name"].lower())
    return {"places": rows, "message": "; ".join(f"{said(r['name'])[0].upper()}{said(r['name'])[1:]} is {'at' if r['address'] else 'in'} {r['where']}" for r in rows) + "." if rows
            else "You haven't told me any. Say \"the gym is in Geelong\", and I also know the zones in Home Assistant."}


def said(name: str) -> str:
    """"the airport", but "Mum's"."""
    return name if name[:1].isupper() or "'s" in name else f"the {name}"


def resolve(siris: "SirisAI", name: str, look: bool = True) -> dict[str, Any] | None:
    """One you've saved, or a town of that name. {name, where, lat, lon, address}."""
    if own := known(siris).get(plain(name)):
        return {**own, "name": said(own["name"])}
    if not look or re.match(r"(?:the|my|our) ", name.strip(), re.I):
        return None
    name = _in(name)
    there = _find(siris, name)
    wanted = plain(name.split(",")[0])
    if there is None or plain(there["name"]) != wanted:
        return None
    more = there.get("admin1") or there.get("country")   # there are two: say which was meant
    return _row(f"{there['name']}, {more}" if there.get("alike") and more else there["name"], there)


def _in(name: str) -> str:
    """"Newcastle in England" -> "Newcastle, England"."""
    return re.sub(r"^([^,]+?) in ", r"\1, ", name.strip(), flags=re.I)


def for_event(siris: "SirisAI", event: dict[str, Any]) -> dict[str, Any] | None:
    """Where an event is, as getting_there.trip takes it (NEXT_VERSION): its street address, a place you've told it about,
    or the town its location ends with. `at` is None when only Waze could find it."""
    from app.household import getting_there
    from app.meetings import leave

    title = " ".join(str(event.get("summary") or "your next event").split())[:80]
    where = " ".join(str(event.get("location") or "").replace("\n", ", ").split())
    if where and leave._ONLINE.search(where) and not leave._STREET.search(where):  # noqa: SLF001
        return None
    own = known(siris)
    row = own.get(plain(where)) or own.get(plain(where.split(",")[0])) if where else None
    # "Dentist", and it knows where the dentist is: when the location says nothing, or only "Smile Clinic".
    named = own.get(plain(title)) or next((r for k, r in own.items() if len(k) > 2 and re.search(rf"\b{re.escape(k)}\b", title, re.I)), None)

    def told(r: dict[str, Any] | None) -> dict[str, Any] | None:
        return {"label": title, "at": (r["lat"], r["lon"]), "entity": None, "send": r["address"]} if r else None

    if row or not where:
        return told(row or named)
    street = leave.address(where)
    if not street and (zone := getting_there.place(clarify_states(siris), where)) is not None:
        return {"label": title, "at": getting_there._at(zone), "entity": zone["entity_id"], "send": None}  # noqa: SLF001
    try:
        there = next((t for part in _towns_in(where) if (t := _find(siris, part)) and plain(t["name"]) == plain(part)), None)
    except Exception:  # noqa: BLE001 - the lookup isn't answering: the street is still something Waze knows
        there = None
    if there is None and street is None:
        return told(named)
    return {"label": title, "at": (float(there["latitude"]), float(there["longitude"])) if there else None, "entity": None, "send": street}


def clarify_states(siris: "SirisAI") -> list[dict[str, Any]]:
    from app.cortex import clarify

    return clarify.states(siris)


def ask(siris: "SirisAI", name: str) -> None:
    siris.state.set(ASKED_KEY, {"name": name, "at": datetime.now(UTC).isoformat()})


def asked(siris: "SirisAI") -> str | None:
    now = siris.state.get(ASKED_KEY)
    return now["name"] if now and datetime.now(UTC) - datetime.fromisoformat(now["at"]) <= ASKED_FOR else None
