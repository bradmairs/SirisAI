"""Places you go (NEXT_VERSION): "the airport is at Tullamarine", then "when should I leave to get to the airport by 5?".

A place is a zone saved in Home Assistant, one you've told SirisAI, or a town by its name. Towns are found with Open-Meteo,
which the weather comes from already: it's given the town's name and nothing else. As in app/meetings/leave.py, Waze is only
asked when you've turned it on, and only from a place that's saved.
"""

from __future__ import annotations

import re
import threading
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

KEY = "places:own"       # {plain name: {name, where, lat, lon, address}}
ASKED_KEY = "places:asked"   # {name, at}: "where's the airport?" was asked
ASKED_FOR = timedelta(minutes=5)
MOST = 100
_lock = threading.RLock()


def plain(name: str) -> str:
    return re.sub(r"^(?:the|my|our) ", "", " ".join(name.lower().replace("\u2019", "'").split())).strip(" .,?!")


def known(siris: "SirisAI") -> dict[str, dict[str, Any]]:
    return dict(siris.state.get(KEY) or {})


def _find(siris: "SirisAI", town: str) -> dict[str, Any] | None:
    client = getattr(siris, "_weather_client", None)
    return client.find_place(town) if client is not None else None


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
    parts = [p.strip() for p in where.split(",") if p.strip()]
    tries = [where] if not street else [re.sub(r"\b(?:vic|nsw|qld|sa|wa|tas|nt|act)\b|\b\d{4}\b", "", p, flags=re.I).strip() for p in reversed(parts[1:])]
    if street and len(parts) == 1:   # "12 Smith Street Geelong"
        m = leave._STREET.search(where)  # noqa: SLF001
        tries = [where[m.end():].strip()] if m else []
    there = next((t for part in tries if part and (t := _find(siris, part))), None)
    if there is None:
        raise ValueError(f"I couldn't find {where}. Say the suburb or town it's in" + (", after the street." if street else "."))
    row = _row(re.sub(r"^(?:the|my|our) ", "", name, flags=re.I), there, where if street else None)
    with _lock:
        rows = known(siris)
        if plain(name) not in rows and len(rows) >= MOST:
            raise ValueError(f"I keep {MOST} places at most. Forget one first.")
        rows[plain(name)] = row
        siris.state.set(KEY, rows)
        siris.state.set(ASKED_KEY, None)
    return {**row, "message": f"Okay, {said(row['name'])} is {'at' if street else 'in'} {row['where']}."}


def forget(siris: "SirisAI", name: str) -> dict[str, Any]:
    with _lock:
        rows = known(siris)
        if rows.pop(plain(name), None) is None:
            raise ValueError(f"I don't have a place called {plain(name)}.")
        siris.state.set(KEY, rows)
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
    there = _find(siris, name)
    wanted = plain(name.split(",")[0])
    if there is None or plain(there["name"]) != wanted:
        return None
    return _row(there["name"], there)


def ask(siris: "SirisAI", name: str) -> None:
    siris.state.set(ASKED_KEY, {"name": name, "at": datetime.now(UTC).isoformat()})


def asked(siris: "SirisAI") -> str | None:
    now = siris.state.get(ASKED_KEY)
    return now["name"] if now and datetime.now(UTC) - datetime.fromisoformat(now["at"]) <= ASKED_FOR else None
