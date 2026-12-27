"""House status (milestone 73): answers "is everything okay at home?" --
the original brainstormed framing was "doors, windows, alarms, appliances
and unusual conditions," but "appliances" and "unusual conditions" have
no concrete, already-existing signal to check here (this codebase has no
appliance-power-draw sensor wired up anywhere, and "unusual" for a home
-- as opposed to a server -- isn't something any existing tool measures).
Scoped to what Home Assistant already exposes and this skill can check
honestly: doors/windows left open, locks left unlocked, and the alarm
panel's arm state.

Composes existing tools only, same shape as `ServerHealthSkill`/
`PresenceSkill` -- no new client, no new settings. "Door"/"window"/
"garage" detection is entity_id substring matching (binary_sensor's own
device_class isn't in `home_assistant_list_entities`'s trimmed
entity_id+state shape), the same heuristic style
`docker_resolve_container`/`home_assistant_resolve_entity` (milestone 66)
already use rather than inventing a stricter classification scheme this
milestone doesn't need. Since 4.89.1 the kind of sensor is used when Home
Assistant gives one, things are named as you'd say them, and a lock or door
that isn't answering is listed in `cant_tell` rather than taken as shut. A binary_sensor's "on" state means the condition
is detected (Home Assistant's own convention) -- open, not closed.
"""

from typing import TYPE_CHECKING, Any

from app.skills.base import Skill

if TYPE_CHECKING:
    from app.core.siris import SirisAI

_OPENING_KEYWORDS = ("door", "window", "garage")
_OPENING_TYPES = ("door", "window", "garage_door", "opening")


def _name(entity: dict[str, Any]) -> str:
    return entity.get("name") or entity["entity_id"]


def _is_opening(sensor: dict[str, Any]) -> bool:
    if sensor.get("type"):
        return sensor["type"] in _OPENING_TYPES
    return any(keyword in sensor["entity_id"].lower() for keyword in _OPENING_KEYWORDS)


class HouseStatusSkill(Skill):
    name = "house_status_check"
    description = (
        "Answer 'is everything okay at home?' -- checks Home Assistant for doors/windows left "
        "open, locks left unlocked, and the alarm panel's arm state. Read-only."
    )
    parameters = {"type": "object", "properties": {}, "required": []}

    def run(self, siris: "SirisAI", **kwargs: Any) -> Any:
        if siris.tools.get("home_assistant_list_entities") is None:
            return {"checked": False, "reason": "Home Assistant is not configured."}

        binary_sensors = siris.run_tool(
            "home_assistant_list_entities", {"domain": "binary_sensor"}
        )
        openings = [s for s in binary_sensors if _is_opening(s)]
        open_openings = [_name(s) for s in openings if s["state"] == "on"]

        locks = siris.run_tool("home_assistant_list_entities", {"domain": "lock"})
        unlocked_locks = [_name(entity) for entity in locks if entity["state"] == "unlocked"]
        cant_tell = [_name(e) for e in [*locks, *openings] if e["state"] in ("unavailable", "unknown", "jammed")]

        alarm_panels = siris.run_tool(
            "home_assistant_list_entities", {"domain": "alarm_control_panel"}
        )

        warnings: list[str] = []
        if open_openings:
            warnings.append(f"Open: {', '.join(open_openings)}")
        if unlocked_locks:
            warnings.append(f"Unlocked: {', '.join(unlocked_locks)}")
        if cant_tell:
            warnings.append(f"Not answering: {', '.join(cant_tell)}")

        return {
            "checked": True,
            "open_openings": open_openings,
            "unlocked_locks": unlocked_locks,
            "alarm_panels": alarm_panels,
            "warnings": warnings,
            "all_secure": not warnings and not cant_tell,
            **({"cant_tell": cant_tell} if cant_tell else {}),
            "watched": {"openings": len(openings), "locks": len(locks)},   # NEXT_VERSION: with no lock to ask, nothing is known to be locked
        }
