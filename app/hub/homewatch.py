"""What SirisOS watches at home, and where you are (4.36, for SirisOS 12.12).

- **watch**: the Home Assistant sensors worth watching for something not right: power (W), fridge and freezer
  temperatures (named so), doors, windows and the garage, water leak sensors and water flow. SirisOS learns what's
  normal for each and says when one breaks the pattern.
- **whereabouts**: the zone your person entity is in (home, Work, Gym...) and whether your phone's activity sensor
  says you're driving, so SirisOS's Home can lead with what fits. 4.41: with the person's latitude and longitude, for
  SirisOS's places you've been; and appliances' own state sensors (the washing's done). SIRISAI_WHEREABOUTS_PERSON picks the person
  (4.56: or SirisOS does, with ?person= from the `people` listed)
  (the first person.* otherwise) and SIRISAI_WHEREABOUTS_ACTIVITY the activity sensor (the first sensor.*_activity).
"""

from __future__ import annotations

import os
import re
from typing import TYPE_CHECKING, Any

from app.hub import compose
from app.hub import contract as c

if TYPE_CHECKING:
    from app.core.siris import SirisAI

COLD = re.compile(r"\b(fridge|freezer|refrigerator|chiller|cool ?room)\b", re.I)
DOOR_CLASSES = {"door", "window", "garage_door", "opening"}
APPLIANCE = re.compile(r"\b(washer|washing|dryer|dishwasher|laundry)", re.I)
APPLIANCE_STATE = re.compile(r"(state|status|run|operation|cycle|job|progress|machine)", re.I)
MAX_SENSORS = 150
ME_KEY = "home:me"   # the person SirisOS follows


def me(siris: "SirisAI", people: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Which of Home Assistant's people "I" is: the one picked in SirisOS, else the setting, else the only one."""
    by_id = {p["entity_id"]: p for p in people}
    return by_id.get(str(siris.state.get(ME_KEY) or "")) or by_id.get(os.getenv("SIRISAI_WHEREABOUTS_PERSON", "").strip()) or (people[0] if len(people) == 1 else None)


def _ha(siris: "SirisAI") -> Any:
    return getattr(siris, "_home_assistant_client", None)


def kind_of(state: dict[str, Any]) -> str | None:
    eid = str(state.get("entity_id") or "")
    attrs = state.get("attributes") or {}
    dc, unit = attrs.get("device_class"), str(attrs.get("unit_of_measurement") or "")
    name = f"{attrs.get('friendly_name') or ''} {eid}"
    if eid.startswith("binary_sensor."):
        if dc in DOOR_CLASSES:
            return "door"
        if dc == "moisture":
            return "leak"
        return None
    if not eid.startswith("sensor."):
        return None
    if dc == "power" or unit in ("W", "kW"):
        return "power"
    if dc == "temperature" and COLD.search(name):
        return "cold"
    if unit in ("L/min", "l/min", "gal/min") or (dc == "volume_flow_rate"):
        return "water"
    # 4.41: a washer's, dryer's or dishwasher's own state (e.g. LG ThinQ's sensor.washer_run_state, SmartThings'
    # sensor.dishwasher_machine_state), for SirisOS's "the washing's done". Not its energy or time-left numbers.
    if APPLIANCE.search(name) and APPLIANCE_STATE.search(eid) and not unit and dc not in ("energy", "timestamp", "duration"):
        return "appliance"
    return None


def watch(siris: "SirisAI") -> c.HomeWatch:
    if compose._guest(siris)[0]:  # noqa: SLF001
        return c.HomeWatch(guest_mode=True)
    ha = _ha(siris)
    if ha is None:
        return c.HomeWatch(available=False)
    try:
        states = ha.list_states()
    except Exception:  # noqa: BLE001
        return c.HomeWatch(available=False)
    out = []
    for s in states:
        kind = kind_of(s)
        if not kind:
            continue
        attrs = s.get("attributes") or {}
        out.append(c.WatchedSensor(kind=kind, entity_id=s["entity_id"], name=attrs.get("friendly_name"), state=str(s.get("state")),
                                   unit=attrs.get("unit_of_measurement"), device_class=attrs.get("device_class"),
                                   updated=s.get("last_updated"), changed=s.get("last_changed")))
        if len(out) >= MAX_SENSORS:
            break
    return c.HomeWatch(sensors=out)


def whereabouts(siris: "SirisAI", who: str | None = None) -> c.Whereabouts:
    """`who` (4.56) is the person SirisOS picked; one Home Assistant doesn't have is ignored."""
    if compose._guest(siris)[0]:  # noqa: SLF001
        return c.Whereabouts(guest_mode=True)
    ha = _ha(siris)
    if ha is None:
        return c.Whereabouts(available=False)
    try:
        states = ha.list_states()
    except Exception:  # noqa: BLE001
        return c.Whereabouts(available=False)
    people = [s for s in states if str(s.get("entity_id", "")).startswith("person.")]
    by_id = {s["entity_id"]: s for s in people}
    person = by_id.get(who or "") or by_id.get(os.getenv("SIRISAI_WHEREABOUTS_PERSON", "").strip()) or (people[0] if people else None)
    if who and who in by_id and siris.state.get(ME_KEY) != who:   # NEXT_VERSION: "when I get home" is about them
        siris.state.set(ME_KEY, who)
    act_id = os.getenv("SIRISAI_WHEREABOUTS_ACTIVITY", "").strip()
    acts = [s for s in states if re.fullmatch(r"sensor\.\w+_activity", str(s.get("entity_id", "")))]
    act = next((s for s in acts if s["entity_id"] == act_id), acts[0] if acts else None)
    zone = str(person.get("state")) if person and person.get("state") not in (None, "unknown", "unavailable") else None
    driving = (str(act.get("state")).lower() == "automotive") if act and act.get("state") not in (None, "unknown", "unavailable") else None
    attrs = (person or {}).get("attributes") or {}

    def num(key: str) -> float | None:
        try:
            return float(attrs[key]) if attrs.get(key) is not None else None
        except (TypeError, ValueError):
            return None

    zones = sorted({str((s.get("attributes") or {}).get("friendly_name") or s["entity_id"].split(".", 1)[1])
                    for s in states if str(s.get("entity_id", "")).startswith("zone.") and s["entity_id"] != "zone.home"})
    return c.Whereabouts(person=person["entity_id"] if person else None, zone=zone, driving=driving, zones=zones,
                         people=[c.HAPerson(id=s["entity_id"], name=str((s.get("attributes") or {}).get("friendly_name") or s["entity_id"].split(".", 1)[1])) for s in people],
                         since=person.get("last_changed") if person else None,
                         latitude=num("latitude"), longitude=num("longitude"), accuracy_m=num("gps_accuracy"))
