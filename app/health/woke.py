"""What woke you up (NEXT_VERSION, Brad's pick): the times you woke, against the bedroom's sensors in Home Assistant.

- **The wake-ups** are each night's times awake for 5 minutes or more (auto_export.wake_spells), sent by the iPhone app.
- **The sensors:** a temperature, any that measure sound, and any that see movement (motion, presence, a door). The
  bedroom's own are found by name, until you choose. Which ones is kept per person.
- **Each night is read once**, the morning after (Home Assistant forgets after about 10 days), and the answer kept here:
  - temperature: the average of the night, and what it was at each wake-up;
  - noise and movement: was there any in the WINDOW before you woke? A noise is LOUDER dB over the night's usual, or a sound
    sensor going on. Whatever happens after you wake is you, so it isn't counted, nor is the first QUIET minutes asleep.
- **What it says** is always against the rest of the night, or your unbroken nights: a noise before 5 of 9 wake-ups means
  little if the room is noisy half the time. It takes ENOUGH wake-ups (or nights) before it says anything, and it's a
  pattern, not proof.

Kept in state, `health_woke:<user>`: {"sensors": {...} or None, "nights": {day: {start, end, wakes, read}}}.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta
from statistics import mean, median
from typing import TYPE_CHECKING, Any

from app.core import clock

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

STATE = "health_woke"
KINDS = ("temperature", "noise", "movement")
WINDOW = timedelta(minutes=5)
QUIET = timedelta(minutes=20)
LOUDER = 10.0
WARM_C, COLD_C = 22.0, 16.0
ENOUGH = 4
KEEP_NIGHTS = 120
LOOK_BACK = 9  # days Home Assistant still has, by default
OVER = 60  # days weighed
ON = {"on", "open", "detected", "playing"}
_ELSEWHERE = ("guest", "spare", "kid", "nursery", "bedroom 2", "bedroom 3", "bedroom_2", "bedroom_3", "second")
_NOT_ROOM = ("cpu", "chip", "processor", "device temp", "device_temp", "plug", "outdoor", "outside", "battery", "setpoint", "target")
_CLASSES = {"motion": "movement", "occupancy": "movement", "presence": "movement", "moving": "movement", "vibration": "movement", "door": "movement",
            "sound": "noise", "sound_pressure": "noise", "temperature": "temperature"}


def _key() -> str:
    from app.core.user_context import get_current_user_id

    return f"{STATE}:{get_current_user_id()}"


def _load(siris: "SirisAI") -> dict[str, Any]:
    kept = siris.state.get(_key()) or {}
    return {"sensors": kept.get("sensors"), "nights": kept.get("nights") or {}}


# -- the wake-ups ---------------------------------------------------------------------------------------------------


def keep(siris: "SirisAI", found: dict[str, dict[str, Any]]) -> int:
    """Each night's wake-ups from an import. A night sent again is only read again if its wake-ups changed."""
    if not found:
        return 0
    kept = _load(siris)
    nights, changed = kept["nights"], 0
    home = clock.get_zone(siris.settings.timezone)
    for day, night in found.items():
        start = datetime.fromisoformat(night["start"])
        if start.tzinfo is None or start.utcoffset() != start.astimezone(home).utcoffset():
            continue  # asleep in another time zone: not in this bedroom
        old = nights.get(day)
        if old and all(old.get(k) == night[k] for k in ("start", "end", "wakes")):
            continue
        nights[day] = {**night, "read": None}
        # Home Assistant has forgotten an old night, so what was read then stands.
        if old and old.get("read") and _too_old(day):
            nights[day]["read"] = old["read"] if old["wakes"] == night["wakes"] else None
        changed += 1
    if changed:
        for day in sorted(nights)[:-KEEP_NIGHTS]:
            nights.pop(day)
        siris.state.set(_key(), kept)
    return changed


def _too_old(day: str) -> bool:
    return date.fromisoformat(day) < datetime.now(UTC).date() - timedelta(days=LOOK_BACK)


# -- the sensors ----------------------------------------------------------------------------------------------------


def _kind(state: dict[str, Any]) -> str | None:
    eid, attrs = state["entity_id"], state.get("attributes") or {}
    if not eid.startswith(("sensor.", "binary_sensor.")):
        return None
    unit = str(attrs.get("unit_of_measurement") or "")
    if eid.startswith("sensor.") and unit.lower().startswith("db") and not unit.lower().startswith("dbm"):
        return "noise"
    kind = _CLASSES.get(str(attrs.get("device_class") or ""))
    if kind == "temperature" and not eid.startswith("sensor."):
        return None
    if kind == "movement" and not eid.startswith("binary_sensor."):
        return None
    return kind


def choices(siris: "SirisAI") -> dict[str, list[dict[str, str]]]:
    """What Home Assistant has of each kind, the bedroom's first."""
    out: dict[str, list[dict[str, str]]] = {k: [] for k in KINDS}
    for s in siris._home_assistant_client.list_states():  # type: ignore[union-attr]  # noqa: SLF001
        if kind := _kind(s):
            out[kind].append({"id": s["entity_id"], "name": str((s.get("attributes") or {}).get("friendly_name") or s["entity_id"])})
    for rows in out.values():
        rows.sort(key=lambda r: ("bedroom" not in f"{r['id']} {r['name']}".lower(), r["name"].lower()))
    return out


def _guess(siris: "SirisAI", found: dict[str, list[dict[str, str]]]) -> dict[str, list[str]]:
    def bedroom(row: dict[str, str]) -> bool:
        text = f"{row['id']} {row['name']}".lower()
        return "bedroom" in text and not any(w in text for w in _ELSEWHERE)

    temps = [r["id"] for r in found["temperature"] if bedroom(r) and not any(w in f"{r['id']} {r['name']}".lower() for w in _NOT_ROOM)]
    set_one = siris.settings.health_bedroom_temperature_entity
    return {"temperature": [set_one] if set_one else temps[:1], "noise": [r["id"] for r in found["noise"] if bedroom(r)][:3],
            "movement": [r["id"] for r in found["movement"] if bedroom(r)][:3]}


def save_sensors(siris: "SirisAI", chosen: dict[str, list[str]]) -> None:
    """Yours from now on. The nights Home Assistant still has are read again with them."""
    found = choices(siris)
    clean: dict[str, list[str]] = {}
    for kind in KINDS:
        known = {r["id"] for r in found[kind]}
        wanted = list(dict.fromkeys(chosen.get(kind) or []))
        if any(w not in known for w in wanted):
            raise ValueError("Pick sensors Home Assistant has.")
        if len(wanted) > (1 if kind == "temperature" else 5):
            raise ValueError("One temperature sensor, and up to 5 of the others.")
        clean[kind] = wanted
    kept = _load(siris)
    kept["sensors"] = clean
    for day, night in kept["nights"].items():
        if not _too_old(day):
            night["read"] = None
    siris.state.set(_key(), kept)


# -- reading a night ------------------------------------------------------------------------------------------------


def _numbers(points: list[tuple[datetime, str]]) -> list[tuple[datetime, float]]:
    out = []
    for at, value in points:
        try:
            out.append((at, float(value)))
        except ValueError:
            continue
    return out


def _at(points: list[tuple[datetime, float]], when: datetime) -> float | None:
    before = [v for t, v in points if t <= when]
    return before[-1] if before else None


def _events(points: list[tuple[datetime, str]], start: datetime, end: datetime) -> list[datetime]:
    """The moments something was heard or moved: a sensor turning on, or a level LOUDER over the night's usual."""
    levels = [(t, v) for t, v in _numbers(points) if start <= t <= end]
    if levels:
        usual = median(v for _, v in levels)
        return [t for t, v in levels if v >= usual + LOUDER]
    out, was = [], ""
    for t, value in points:
        if value in ON and was not in ON and start <= t <= end:
            out.append(t)
        was = value
    return out


def _known(points: list[tuple[datetime, str]]) -> bool:
    return any(v not in ("unknown", "unavailable", "None", "") for _, v in points)


def read_night(night: dict[str, Any], sensors: dict[str, list[str]], history: dict[str, list[tuple[datetime, str]]]) -> dict[str, Any] | None:
    """One night's sensors: None when Home Assistant had nothing for any of them."""
    start, end = datetime.fromisoformat(night["start"]), datetime.fromisoformat(night["end"])
    wakes = [datetime.fromisoformat(w["at"]) for w in night["wakes"]]
    spells = [(a, a + timedelta(minutes=w["minutes"])) for a, w in zip(wakes, night["wakes"])]
    out: dict[str, Any] = {}
    temps = [(t, v) for eid in sensors["temperature"] for t, v in _numbers(history.get(eid) or []) if -10 <= v <= 50]
    if temps:
        inside = [v for t, v in temps if start <= t <= end] or [v for v in [_at(temps, start)] if v is not None]
        if inside:
            out["temperature"] = {"mean": round(mean(inside), 1), "at": [None if (v := _at(temps, w)) is None else round(v, 1) for w in wakes]}
    for kind in ("noise", "movement"):
        heard = [points for eid in sensors[kind] if _known(points := history.get(eid) or [])]
        if not heard:
            continue
        times = sorted(t for points in heard for t in _events(points, start, end))
        # The rest of the night, in windows of the same length while you were asleep: how often it happens anyway.
        asleep, busy, at = 0, 0, start + QUIET
        while at + WINDOW <= end:
            if not any(a < at + WINDOW + WINDOW and b + QUIET > at for a, b in spells):
                asleep += 1
                busy += any(at <= t < at + WINDOW for t in times)
            at += WINDOW
        out[kind] = {"before": [any(w - WINDOW <= t < w for t in times) for w in wakes], "asleep": asleep, "busy": busy}
    return out or None


def refresh(siris: "SirisAI") -> int:
    """Read the nights not read yet, while Home Assistant still has them. Returns how many were."""
    ha = getattr(siris, "_home_assistant_client", None)
    kept = _load(siris)
    waiting = sorted(d for d, n in kept["nights"].items() if n.get("read") is None and not _too_old(d))
    if ha is None or not waiting:
        return 0
    sensors = kept["sensors"] or _guess(siris, choices(siris))
    ids = [e for k in KINDS for e in sensors[k]]
    if not ids:
        return 0
    done = {}
    for day in waiting:
        night = kept["nights"][day]
        start, end = datetime.fromisoformat(night["start"]), datetime.fromisoformat(night["end"])
        history = ha.get_history_many(ids, (start - WINDOW).astimezone(UTC), end.astimezone(UTC))
        if (read := read_night(night, sensors, history)) is not None:
            done[day] = read
    if done:
        kept = _load(siris)  # an import may have come in while Home Assistant was answering
        for day, read in done.items():
            now = kept["nights"].get(day)
            if now and len(now["wakes"]) == len((read.get("temperature") or {}).get("at") or next((read[k]["before"] for k in ("noise", "movement") if k in read), [])):
                now["read"] = read
        siris.state.set(_key(), kept)
    return len(done)


def morning(siris: "SirisAI") -> dict[str, Any]:
    try:
        return {"nights": refresh(siris)}
    except Exception as exc:  # noqa: BLE001 - Home Assistant away: tomorrow's check, or opening the page, tries again
        logger.warning("Reading the bedroom's sensors for last night failed: %s", exc)
        return {"error": type(exc).__name__}


# -- what it says ---------------------------------------------------------------------------------------------------


def _share(n: int, of: int) -> str:
    """How often something happens in ordinary five-minute stretches, in words."""
    if not n:
        return "never otherwise happens while you're asleep"
    return f"happens in 1 in {max(1, round(of / n))} five-minute stretches of the rest of the night"


def _temperature(nights: list[dict[str, Any]]) -> dict[str, Any] | None:
    known = [n for n in nights if (n["read"] or {}).get("temperature")]
    broken, whole = [n for n in known if n["wakes"]], [n for n in known if not n["wakes"]]
    if not broken:
        return None

    def temp(n: dict[str, Any]) -> float:
        at = [v for v in n["read"]["temperature"]["at"] if v is not None]
        return max(at) if at else n["read"]["temperature"]["mean"]

    def low(n: dict[str, Any]) -> float:
        at = [v for v in n["read"]["temperature"]["at"] if v is not None]
        return min(at) if at else n["read"]["temperature"]["mean"]

    out = None
    for word, limit, over in (("over", WARM_C, lambda n: temp(n) > WARM_C), ("under", COLD_C, lambda n: low(n) < COLD_C)):
        hits, others = sum(map(over, broken)), sum(map(over, whole))
        text = f"On {hits} of your last {len(broken)} broken nights, the room was {word} {limit:g}° when you woke"
        text += f". On unbroken nights it was {others} of {len(whole)}." if whole else "."
        likely = (len(broken) >= ENOUGH and len(whole) >= ENOUGH and hits >= 3 and hits / len(broken) >= 0.5
                  and hits / len(broken) - others / len(whole) >= 0.25)
        row = {"kind": "temperature", "title": "Too warm" if word == "over" else "Too cold", "likely": likely, "hits": hits, "of": len(broken), "text": text}
        if out is None or (row["likely"], row["hits"]) > (out["likely"], out["hits"]):
            out = row
    return {**out, "enough": len(broken) >= ENOUGH and len(whole) >= ENOUGH} if out else None


def _event(nights: list[dict[str, Any]], kind: str) -> dict[str, Any] | None:
    known = [n["read"][kind] for n in nights if (n["read"] or {}).get(kind)]
    before = [b for r in known for b in r["before"]]
    if not before:
        return None
    hits, asleep, busy = sum(before), sum(r["asleep"] for r in known), sum(r["busy"] for r in known)
    usual = busy / asleep if asleep else 1.0
    noun = "a noise" if kind == "noise" else "movement in the room"
    text = f"There was {noun} in the 5 minutes before {hits} of your last {len(before)} wake-ups. It {_share(busy, asleep)}."
    return {"kind": kind, "title": "Noise" if kind == "noise" else "Movement", "hits": hits, "of": len(before), "text": text,
            "likely": len(before) >= ENOUGH and hits >= 3 and hits / len(before) >= max(0.3, 2 * usual), "enough": len(before) >= ENOUGH}


def summary(kept: dict[str, Any], today: date) -> dict[str, Any]:
    since = (today - timedelta(days=OVER)).isoformat()
    days = {d: n for d, n in kept["nights"].items() if d >= since}
    nights = [days[d] for d in sorted(days)]
    causes = [r for r in (_temperature(nights), _event(nights, "noise"), _event(nights, "movement")) if r]
    causes.sort(key=lambda r: (not r["likely"], -r["hits"] / r["of"]))
    wakes = sum(len(n["wakes"]) for n in nights)
    read = sum(1 for n in nights if n["read"])
    likely = [r for r in causes if r["likely"]]
    if likely:
        text = "Most likely: " + " and ".join(r["title"].lower() for r in likely[:2]) + "."
    elif causes and all(r["enough"] for r in causes):
        text = "Nothing the bedroom's sensors saw stands out yet."
    elif read:
        text = "Still learning: it needs a few more broken nights, and some unbroken ones to compare."
    else:
        text = "Nothing read yet. Each morning, last night's wake-ups are checked against the bedroom's sensors."
    recent = [{"day": d, "wakes": [{**w, **_beside(days[d], i)} for i, w in enumerate(days[d]["wakes"])]} for d in sorted(days, reverse=True)[:7]]
    return {"text": text, "causes": causes, "nights": len(nights), "wakeups": wakes, "read": read, "recent": recent}


def _beside(night: dict[str, Any], i: int) -> dict[str, Any]:
    read = night["read"] or {}
    return {"temperature": (read.get("temperature") or {}).get("at", [None] * (i + 1))[i],
            **{k: read[k]["before"][i] if k in read else None for k in ("noise", "movement")}}


def page(siris: "SirisAI") -> dict[str, Any]:
    """The card: what goes with your wake-ups, the last week's, and the sensors looked at."""
    from app.health import overview

    out: dict[str, Any] = {"available": getattr(siris, "_home_assistant_client", None) is not None, "sensors": None, "choices": None, "chosen": False}
    if out["available"]:
        try:
            found = choices(siris)
            kept = _load(siris)
            out.update({"choices": found, "sensors": kept["sensors"] or _guess(siris, found), "chosen": kept["sensors"] is not None})
            refresh(siris)
        except Exception as exc:  # noqa: BLE001 - what's already known still shows
            logger.warning("Home Assistant didn't answer for what woke you: %s", exc)
            out["available"] = False
    return {**out, **summary(_load(siris), overview.today(siris))}
