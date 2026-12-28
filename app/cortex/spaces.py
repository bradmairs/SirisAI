"""Who's in which room, by its motion and presence sensors (NEXT_VERSION).

"Is anyone upstairs?", "which rooms are empty?", "turn off the lights in empty rooms", "turn off the lights I'm not
using". A room counts as empty when none of its sensors has seen anyone for a quarter of an hour and nothing is playing
there. A room without a sensor is never called empty, and its lights are left alone and named.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import guest
from app.cortex.instant import Instant, _join, _rx, _some
from app.cortex.mine import _asks

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan

SENSES = {"motion", "occupancy", "presence"}
STILL = timedelta(minutes=15)   # someone reading on the sofa doesn't move much
_EMPTY = r"(?:in (?:any |all |the |all the )?(?:empty|unused|unoccupied) rooms|(?:that )?(?:i'm|we're|i am|we are|nobody's|no one's|nobody is|no one is) (?:not )?using|that (?:aren't|are not|isn't|is not) (?:being )?(?:used|needed)|(?:in (?:the )?rooms )?where (?:nobody|no ?one)(?:'s| is)|(?:in rooms )?with (?:nobody|no ?one) in(?: them| it)?|nobody needs)"
_OFF = re.compile(rf"^(?:turn|switch|shut) (?:off )?(?:all |any |all of )?(?:the |my )?(?:lights?|lamps) (?:off )?{_EMPTY}$|^(?:turn|switch) off (?:the )?(?:unused|unneeded) lights$", re.I)
_LIT = _rx(rf"(?:which|what) lights are (?:still )?on {_EMPTY}|(?:are|have) (?:there |i left |we left )?(?:any )?lights (?:left )?on {_EMPTY}")
_IN = _rx(r"(?:is|are) (?:there )?(?:anyone|anybody|someone|somebody|people) (?:still )?(?:in |on )?(?:the |my )?(?P<room>(?!home\b|at\b|there\b|here\b|awake\b|up$)[\w' ]+?)|is (?:the |my )?(?P<room2>[\w' ]+?) (?P<how>empty|occupied|in use|free|being used)|(?:is there|has there been|any) (?:any )?(?:motion|movement) (?:in |on )?(?:the |my )?(?P<room3>[\w' ]+?)")
_WHICH = _rx(r"(?:which|what) rooms? (?:is|are) (?P<how>empty|occupied|in use|being used|unused|people in|anyone in|someone in)|(?:which|what) rooms? (?:has|have) (?:people|someone|anyone|anybody) in(?: them| it)?|where(?:'s| is) (?:everyone|everybody) in the house|where in the house (?:is|are) (?:everyone|people|we)")


def _when(state: dict[str, Any]) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(state["last_changed"]).replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def _senses(states: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [s for s in states if s["entity_id"].startswith("binary_sensor.") and (s.get("attributes") or {}).get("device_class") in SENSES and s.get("state") in ("on", "off")]


def last_there(states: list[dict[str, Any]], ids: set[str], now: datetime) -> datetime | None:
    """When someone was last noticed among these: `now` when they are; None when nothing there can tell."""
    seen = [now if s["state"] == "on" else _when(s) for s in _senses(states) if s["entity_id"] in ids]
    known = [s for s in seen if s is not None]
    if not known:
        return None
    if any(s["entity_id"] in ids and s["entity_id"].startswith("media_player.") and s.get("state") == "playing" for s in states):
        return now
    return max(known)


def rooms(siris: "SirisAI", now: datetime | None = None) -> dict[str, datetime]:
    """{room: when someone was last noticed there}, for the rooms with a sensor."""
    from app.cortex import clarify, house_history

    now = now or datetime.now(UTC)
    states = clarify.states(siris)
    return {name: at for name, ids in house_history.rooms(siris).items() if (at := last_there(states, set(ids), now)) is not None}


def _dark(siris: "SirisAI", now: datetime) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """(lights on in empty rooms, those rooms, rooms lit that can't be told)."""
    from app.cortex import here

    seen, lit, empty, unknown = rooms(siris, now), [], [], []
    for name, found in here.by_room(siris, on_only=True).items():
        if not found:
            continue
        if name not in seen:
            unknown.append(name)
        elif now - seen[name] >= STILL:
            empty.append(name)
            lit += found
    return lit, empty, unknown


def _the(names: list[str]) -> str:
    return _join([f"the {n}" for n in names])


def command(siris: "SirisAI", text: str) -> "QuickPlan | None":
    from app.cortex.quick import QuickPlan

    if not _OFF.match(text) or siris.tools.get("home_assistant_call_service") is None:
        return None
    lit, empty, unknown = _dark(siris, datetime.now(UTC))
    if not lit:
        return None   # said by the shape below
    ids = list(dict.fromkeys(s["entity_id"] for s in lit))
    left = f" I left {_the(unknown)} alone, since nothing there can tell if it's empty." if unknown else ""
    return QuickPlan("home_assistant_call_service", {"domain": "light", "service": "turn_off", "entity_id": ids[0] if len(ids) == 1 else ids}, f"Done, the lights are off in {_the(empty)}.{left}")


def _none_lit(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "home_assistant_list_entities"):
        return None
    lit, empty, unknown = _dark(siris, datetime.now(UTC))
    if not rooms(siris):
        return Instant([], lambda: "I can't tell which rooms are empty. None of the rooms in Home Assistant has a motion or presence sensor I can read.")
    rest = f" I can't tell about {_the(unknown)}." if unknown else ""
    if not lit:
        return Instant([], lambda: f"No lights are on in empty rooms.{rest}")
    return Instant([], lambda: f"In {_the(empty)}.{rest}")


def _ago(at: datetime, now: datetime) -> str:
    from app.cortex.house_history import _length

    return f"{_length((now - at).total_seconds() / 60)} ago"


def _in_room(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify, here

    name = (m.group("room") or m.group("room2") or m.group("room3")).strip()
    if guest.is_on(siris) or not _asks(siris, "home_assistant_list_entities") or (ids := here.inside(siris, name)) is None:
        return None
    now = datetime.now(UTC)
    at = last_there(clarify.states(siris), ids, now)
    where = name if name.lower() in ("upstairs", "downstairs") else f"in the {name}"
    if at is None:
        return Instant([], lambda: f"I can't tell: there's no motion or presence sensor {where}.")
    here_now, free = now - at < timedelta(minutes=2), (m.group("how") or "").lower() in ("empty", "free")
    if here_now:
        return Instant([], lambda: f"{'No' if free else 'Yes'}, there's someone {where}.")
    lately = now - at < STILL
    lead = "Probably not" if lately and free else "Maybe" if lately else "Yes" if free else "No"
    return Instant([], lambda: f"{lead}: the last movement {where} was {_ago(at, now)}.")


def _which(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if guest.is_on(siris) or not _asks(siris, "home_assistant_list_entities"):
        return None
    now = datetime.now(UTC)
    seen = rooms(siris, now)
    if not seen:
        return Instant([], lambda: "I can't tell. None of the rooms in Home Assistant has a motion or presence sensor I can read.")
    used, empty = [r for r, at in seen.items() if now - at < STILL], [r for r, at in seen.items() if now - at >= STILL]
    if (m.group("how") or "").lower() in ("empty", "unused"):
        return Instant([], lambda: f"{_some(empty, 8)}: no movement for at least 15 minutes." if empty else "None of the ones I can tell about.")
    return Instant([], lambda: f"{_some(used, 8)}, by movement in the last 15 minutes." if used else "None of them: nothing has moved for 15 minutes.")


_CAN = _rx(r"what can (?:you|i) (?:do|control|turn on|ask for|say) in (?:the |my )?(?P<room>[\w' ]+?)|what(?:'s| is| do you have| have you got)(?: there)? (?:to control )?in (?:the |my )?(?P<room2>[\w' ]+?) (?:that )?(?:you|i) can (?:control|turn on|use)")
_KINDS = (("light", "lights"), ("media_player", "speakers and TVs"), ("climate", "heating and cooling"), ("fan", "fans"), ("cover", "blinds and doors"), ("switch", "switches"), ("vacuum", "vacuums"), ("lock", "locks"))


def _can(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify, here

    name = (m.group("room") or m.group("room2")).strip()
    if not _asks(siris, "home_assistant_call_service") or (ids := here.inside(siris, name)) is None:
        return None
    states = [s for s in clarify.states(siris) if s["entity_id"] in ids and s.get("state") != "unavailable" and not (s.get("attributes") or {}).get("entity_category")]
    parts = [f"{said}: {_some([clarify.label(s) for s in rows], 5)}" for kind, said in _KINDS if (rows := [s for s in states if s["entity_id"].startswith(f"{kind}.")])]
    if not parts:
        return Instant([], lambda: f"Home Assistant has nothing in the {name} that I can control.")
    return Instant([], lambda: f"In the {name}, {'; '.join(parts)}. Say \"turn off everything in the {name}\" for all of it.")


SHAPES = [("lights unused", re.compile(f"{_OFF.pattern}|{_LIT.pattern}", re.I), _none_lit), ("can in room", _CAN, _can), ("rooms in use", _WHICH, _which), ("in room", _IN, _in_room)]

__all__ = ["SHAPES", "command", "last_there", "rooms"]
