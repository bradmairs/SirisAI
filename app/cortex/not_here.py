"""What this house doesn't have, said plainly (4.105.2).

"When did the front door last open?" with no sensor on any door, "did anyone come to the door?" with no camera or
doorbell, "arm the alarm" with no alarm: none of the answers written for those fit, so the question went to the model,
which made something up ("the front door last opened at 11:51", "the alarm is already armed"). Each of these is only
said when Home Assistant answered and has nothing of that kind; a house that has one never gets here.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from app.cortex import comforts, devices, everyday, house_history, phones, premises
from app.cortex.instant import Instant, _rx

if TYPE_CHECKING:
    from app.core.siris import SirisAI

_OPENS = re.compile(r"\b(?:doors?|windows?|gates?|garage|blinds?|curtains?|shutters?)\b", re.I)
_OUTSIDE = re.compile(r"^(?:driveway|street|road|garden|(?:front|back) ?yard|yard|porch|carport|gate|front|back|verge|footpath|outside|(?:front|back) (?:door|garden|gate))$", re.I)
_SEEN = re.compile(r"\b(?:cars?|trucks?|vans?|person|people|someone|somebody|anyone|anybody|dogs?|cats?|parcels?|packages?|courier)\b", re.I)
_WHO_THERE = _rx(r"who(?:'s| is) (?:at|outside) (?:the |my )?(?:front )?door")
_START_VACUUM = re.compile(devices._VACUUM.pattern, re.I)  # noqa: SLF001


def _states(siris: "SirisAI") -> list[dict[str, Any]]:
    from app.cortex import clarify

    return clarify.states(siris) if getattr(siris, "_home_assistant_client", None) is not None else []


def _any(states: list[dict[str, Any]], domain: str) -> bool:
    return any(s["entity_id"].startswith(f"{domain}.") for s in states)


def _says(text: str) -> Instant:
    return Instant([], lambda: text)


def _camera(siris: "SirisAI", states: list[dict[str, Any]]) -> bool:
    return any(siris.tools.get(t) is not None for t in ("camera_summary", "frigate_look_at_camera", "frigate_list_cameras")) or _any(states, "camera")


def _visitors(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import recap

    states = _states(siris)
    if not states or _camera(siris, states) or any(recap._kind(s) == "bell" for s in states):  # noqa: SLF001
        return None
    return _says("I can't tell: there's no door camera or doorbell connected.")


def _outside(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    states = _states(siris)
    if not states or _camera(siris, states):
        return None
    named = m.groupdict()
    if "c" in named and not (_OUTSIDE.match((named["c"] or "").strip()) and _SEEN.search(named.get("what") or "")):
        return None
    return _says("I can't tell: there are no cameras connected.")


def _opened(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """A door's or window's past or present, where none has a sensor."""
    from app.cortex import instant

    states, names = _states(siris), m.groupdict()
    name = next((v for k, v in names.items() if k.startswith("name") and v), "")
    said = next((v for k, v in names.items() if k.startswith(("state", "did")) and v), "")
    if not states or not _OPENS.search(name) or re.search(r"\b(?:light|lamp)s?\b", name, re.I) or not re.search(r"open|clos|shut|lock", said, re.I):
        return None
    if any(s["entity_id"].split(".", 1)[0] in ("cover", "lock") or (s.get("attributes") or {}).get("device_class") in instant._OPENINGS for s in states):  # noqa: SLF001
        return None
    return _says(f"I can't tell: the {re.sub(r'^(?:the|my) ', '', name.strip(), flags=re.I)} has no sensor in Home Assistant.")


def _none_of(domain: str, word: str, text: str) -> Any:
    def build(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
        from app.cortex import clarify

        states = _states(siris)
        ones = [s for s in states if s["entity_id"].split(".", 1)[0] in (domain, "switch", "climate", "input_boolean", "script", "scene")]   # one worked through a plug, say
        if not states or _any(states, domain) or any(re.search(rf"\b{word}", f"{clarify.label(s)} {s['entity_id'].replace('_', ' ')}", re.I) for s in ones):
            return None
        return _says(text)
    return build


def _message(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"Tell Sam I'm running late", to someone whose phone can't be reached."""
    if siris.tools.get("phone_message") is None:
        return None
    from app.household import phones as phones_

    verb, who, rest = (m.group("verb") or "text").lower(), phones._group(m, "who") or "", phones._group(m, "rest") or ""  # noqa: SLF001
    if verb in ("ask", "remind") or who.lower() in phones._NOBODY or phones.said(verb, rest) is None or phones_.phone(siris, who) is not None:  # noqa: SLF001
        return None
    if verb == "tell" and not re.match(r"^ (?:that )?(?:i|i'm|i'll|i've|we|we're|we'll|we've|dinner|it's|to|the)\b", rest, re.I) or not _known(siris, who):
        return None
    name = who.capitalize()
    return _says(f"I can't reach {name}'s phone, so I haven't sent anything. It needs the Home Assistant app, with {name} set up as a person there.")


def _containers(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """4.106.2: with no Docker connected, the model named a container that doesn't exist."""
    return _says("I can't see the containers: Docker isn't connected to SirisAI.") if siris.tools.get("docker_usage") is None else None


def _one_room(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not re.search(r"\b(?:vacuum|vac|hoover|robot)\b", m.group(0), re.I):   # "clean the kitchen" could be anybody's job
        return None
    return _none_of("vacuum", "vac", "There's no robot vacuum in Home Assistant, so I can't.")(siris, m)


def _known(siris: "SirisAI", who: str) -> bool:
    """Somebody, not a room or a speaker: a name SirisAI has been told of."""
    from app.people import service

    try:
        return any(who.lower() == str(p.get("name") or "").lower().split()[0] for p in service.everyone(siris) if p.get("name"))
    except Exception:  # noqa: BLE001 - no list of people: the model's, as before
        return False


def _no_backups(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if siris.settings.server_backups or siris.tools.get("server_backups_check") is not None:
        return None
    return _says("I'm not watching any backups yet. Add them in Settings, under Servers (Server backups to check), and I'll check them every day.")


SHAPES = [("no backups", everyday._BACKUPS, _no_backups), ("no door camera", premises._CAME, _visitors), ("no door camera", premises._LAST_CAME, _visitors), ("no door camera", premises._AT_DOOR, _visitors), ("no door camera", _WHO_THERE, _visitors),  # noqa: SLF001
          ("no cameras", premises._SAW, _outside), ("no cameras", premises._CAR, _outside), ("no cameras", premises._IS_THERE, _outside),  # noqa: SLF001
          ("no sensor", house_history._LEFT, _opened), ("no sensor", house_history._LAST, _opened), ("no sensor", house_history._LONG, _opened), ("no sensor", house_history._TOTAL, _opened), ("no sensor", house_history._DID_IT, _opened),  # noqa: SLF001
          ("no vacuum", _START_VACUUM, _none_of("vacuum", "vac", "There's no robot vacuum in Home Assistant, so I can't.")), ("no vacuum", devices._VACUUM_IS, _none_of("vacuum", "vac", "There's no robot vacuum in Home Assistant, so I can't tell.")),  # noqa: SLF001
          ("no vacuum", comforts._CLEAN, _one_room), ("no containers", comforts._USAGE, _containers),  # noqa: SLF001
          ("no fan", devices._FAN, _none_of("fan", "fan", "There's no fan in Home Assistant, so I can't.")),  # noqa: SLF001
          ("no alarm", devices._ARM, _none_of("alarm_control_panel", "alarm (?:panel|system)", "There's no house alarm in Home Assistant, so I can't arm it.")),  # noqa: SLF001
          ("no alarm", devices._ARMED, _none_of("alarm_control_panel", "alarm (?:panel|system)", "There's no house alarm in Home Assistant, so I can't tell.")),  # noqa: SLF001
          ("can't message", phones._TELL, _message)]  # noqa: SLF001

__all__ = ["SHAPES"]
