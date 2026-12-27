"""Did the device do what it was asked? (NEXT_VERSION)

Home Assistant says yes to a command even when the device never hears it. The check that followed only knew "on" and
"off", so a heater that was turned on (its state is "heat") or a TV ("playing") counted as a failure, and a light sent to
30% that stayed at 80% counted as done. Here is what each command should lead to, for each kind of device, and in words
what's so instead.

`look` answers with one of:
    so     it's done
    moving a blind on its way, a lock turning, a TV starting, an air conditioner that reports back once a minute: nothing
           wrong yet, looked at again later
    not    it answered, and it's something else
    gone   the device isn't answering at all
"""

from __future__ import annotations

from typing import Any

GONE = frozenset({"unavailable", "unknown", "none", ""})
_ONOFF = frozenset("light switch fan input_boolean humidifier siren remote automation group".split())
_AWAKE = frozenset("on idle playing paused buffering standby".split())
_ASLEEP = frozenset({"off", "standby"})
# What a blind, a gate or a lock ends up as, and what it says on the way there.
_ENDS = {
    "open_cover": ("open", "opening"), "close_cover": ("closed", "closing"), "open_valve": ("open", "opening"), "close_valve": ("closed", "closing"),
    "lock": ("locked", "locking"), "unlock": ("unlocked", "unlocking"),
    "alarm_arm_away": ("armed_away", "arming"), "alarm_arm_home": ("armed_home", "arming"), "alarm_arm_night": ("armed_night", "arming"),
    "alarm_arm_vacation": ("armed_vacation", "arming"), "alarm_disarm": ("disarmed", "disarming"),
}
# Asked for twice, these come to the same thing as once. Nothing that moves or secures something is here: a garage door
# that stopped for something under it mustn't be sent down again by itself.
_AGAIN = {
    "light": {"turn_on", "turn_off"}, "switch": {"turn_on", "turn_off"}, "input_boolean": {"turn_on", "turn_off"}, "humidifier": {"turn_on", "turn_off"},
    "fan": {"turn_on", "turn_off", "set_percentage"}, "climate": {"turn_on", "turn_off", "set_temperature", "set_hvac_mode"},
    "media_player": {"turn_off", "volume_set"},
}


def label(state: dict[str, Any] | None, entity_id: str) -> str:
    return str(((state or {}).get("attributes") or {}).get("friendly_name") or entity_id.split(".", 1)[-1].replace("_", " "))


def _number(value: Any) -> float | None:
    try:
        return None if value is None or isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        return None


def level(state: dict[str, Any] | None) -> int | None:
    """A light's brightness as a percentage."""
    raw = _number(((state or {}).get("attributes") or {}).get("brightness"))
    return None if raw is None else round(raw / 255 * 100)


def checkable(domain: str, service: str, data: dict[str, Any] | None = None) -> bool:
    """There's one right answer to look for. A slow fade or a flash isn't there yet, and that's the idea."""
    data = data or {}
    if {"transition", "flash"} & set(data):
        return False
    if service in _ENDS:
        return domain in ("cover", "valve", "lock", "alarm_control_panel")
    if service in ("turn_on", "turn_off"):
        return domain in _ONOFF or domain in ("climate", "media_player", "homeassistant")
    return (domain, service) in {("climate", "set_temperature"), ("climate", "set_hvac_mode"), ("fan", "set_percentage"), ("media_player", "volume_set"),
                                 ("cover", "set_cover_position")}


def repeatable(domain: str, service: str, data: dict[str, Any] | None = None) -> bool:
    """Safe to send once more. "10% brighter" isn't: it would go up twice."""
    return service in _AGAIN.get(domain, set()) and not any("step" in str(k) for k in data or {}) and "flash" not in (data or {})


def look(entity_id: str, service: str, data: dict[str, Any] | None, state: dict[str, Any] | None) -> tuple[str, str]:
    """(so, moving, not or gone; what's so, in words)."""
    data = data or {}
    kind, name = entity_id.split(".", 1)[0], label(state, entity_id)
    now = str((state or {}).get("state") or "").lower()
    attrs = (state or {}).get("attributes") or {}
    if now in GONE:
        if kind == "media_player" and service == "turn_off":   # a TV that's off often leaves the network
            return "so", f"the {name} is off"
        return "gone", f"the {name} isn't responding"
    if service in _ENDS:
        end, between = _ENDS[service]
        if now == end or service == "open_cover" and (_number(attrs.get("current_position")) or 0) >= 95:
            return "so", f"the {name} is {end.replace('_', ' ')}"
        if now == between or now == "pending":
            return "moving", f"the {name} is still {now}"
        return "not", f"the {name} is {'jammed' if now == 'jammed' else 'still ' + now.replace('_', ' ')}"
    if service == "turn_off":
        if now == "off" or kind == "media_player" and now in _ASLEEP:
            return "so", f"the {name} is off"
        return "not", f"the {name} is still on"
    if service in ("turn_on", "set_percentage") and kind in ("light", "fan") or service == "turn_on":
        if service == "set_percentage" and _number(data.get("percentage")) == 0:
            return ("so", f"the {name} is off") if now == "off" else ("not", f"the {name} is still on")
        if kind == "media_player":
            return ("so", f"the {name} is on") if now in _AWAKE - _ASLEEP else ("moving", f"the {name} isn't on yet")
        if now == "off":
            return "not", f"the {name} is still off"
        wanted, got = _wanted_level(data), level(state)
        if kind == "light" and not attrs.get("entity_id") and not attrs.get("is_hue_group") and wanted is not None and got is not None and abs(wanted - got) > 7:
            return "not", f"the {name} is at {got}%, not {wanted:g}%"
        speed, has = _number(data.get("percentage")), _number(attrs.get("percentage"))
        if kind == "fan" and speed is not None and has is not None and abs(speed - has) > max(10.0, _number(attrs.get("percentage_step")) or 0):
            return "not", f"the {name} is at {has:g}%, not {speed:g}%"
        return "so", f"the {name} is on"
    if service == "set_temperature":
        wanted, has = _number(data.get("temperature")), _number(attrs.get("temperature"))
        if wanted is None or has is None:   # a range, or a heater that's off and shows no target
            return "so", f"the {name} is set"
        return ("so", f"the {name} is set to {has:g}°") if abs(wanted - has) <= 0.5 else ("moving", f"the {name} is still set to {has:g}°, not {wanted:g}°")
    if service == "set_hvac_mode":
        mode = str(data.get("hvac_mode") or "").lower()
        return ("so", f"the {name} is on {now}") if now == mode else ("moving", f"the {name} is on {now.replace('_', ' ')}, not {mode.replace('_', ' ')}")
    if service == "volume_set":
        wanted, has = _number(data.get("volume_level")), _number(attrs.get("volume_level"))
        if wanted is None or has is None or abs(wanted - has) <= 0.06:
            return "so", f"the {name} is set"
        return "moving", f"the {name}'s volume is still {has * 100:.0f}%"
    if service == "set_cover_position":
        wanted, has = _number(data.get("position")), _number(attrs.get("current_position"))
        if now in ("opening", "closing"):
            return "moving", f"the {name} is still {now}"
        return ("so", f"the {name} is set") if wanted is None or has is None or abs(wanted - has) <= 5 else ("not", f"the {name} is {has:g}% open, not {wanted:g}%")
    return "so", f"the {name} is {now}"


def _wanted_level(data: dict[str, Any]) -> float | None:
    if (pct := _number(data.get("brightness_pct"))) is not None:
        return pct
    raw = _number(data.get("brightness"))
    return None if raw is None else round(raw / 255 * 100)


def together(words: list[str], most: int = 4) -> str:
    """"The Lamp isn't responding", or "the Lamp and the Strip aren't responding", then the rest."""
    silent = [w.removesuffix(" isn't responding") for w in words if w.endswith(" isn't responding")]
    others = [w for w in words if not w.endswith(" isn't responding")]
    out = []
    if silent:
        shown = silent[:most]
        more = f" and {len(silent) - most} more" if len(silent) > most else ""
        names = shown[0] if len(shown) == 1 else f"{', '.join(shown[:-1])}{', ' if more else ' and '}{shown[-1]}"
        out.append(f"{names}{more} {'isn' if len(silent) == 1 else 'aren'}'t responding")
    out += others[:most]
    if len(others) > most:
        out.append(f"{len(others) - most} more didn't change")
    return ", and ".join(out)


__all__ = ["GONE", "checkable", "label", "level", "look", "repeatable", "together"]
