"""Undo by saying so (SirisAI 5.0): "undo that", "take that back".

Every action that can be put back is written to a short journal as it
runs, with the calls that would reverse it:

- a light, switch, fan or media player turned on or off, dimmed, or a
  thermostat set: back to the state it was in just before (read from Home
  Assistant first);
- a scene or protocol: the protocol's own undo;
- a reminder set: cancelled;
- an automation created: deleted (which asks first, like any deletion);
- a document filed: removed from the document inbox;
- a setting changed: put back.

`undo_last` (the tool, and "undo that" as a quick command) reverses the
newest entry of whoever's asking, from the last UNDO_HOURS (2). The
reversing calls go through the normal checks, so anything that needs
confirming still asks. Nothing is ever undone into something less safe:
the reverse of locking a door, closing the garage or arming the alarm is
never run (that's on purpose, and you're told so).
"""

from __future__ import annotations

import copy
import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core.user_context import get_current_user_id

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

MOST_AT_ONCE = 40
KEY = "undo:journal"
KEEP = 30
UNDO_HOURS = 2
# Reverse calls that would make the house less secure: never run by undo.
UNSAFE = {("lock", "unlock"), ("lock", "open"), ("cover", "open_cover"), ("cover", "open"), ("alarm_control_panel", "alarm_disarm"),
          ("valve", "open_valve")}
_ON_OFF = {"light", "switch", "fan", "media_player", "input_boolean", "climate", "humidifier"}


def capture(siris: "SirisAI", name: str, arguments: dict[str, Any]) -> Any:
    """What's needed to reverse this call, read just before it runs."""
    if name == "home_assistant_media_control":   # 4.119.0: how loud it was
        client = getattr(siris.tools.get(name), "_client", None)
        try:
            return next((copy.deepcopy(s) for s in client.list_states(domain="media_player") if s["entity_id"] == arguments.get("player")), None) if client is not None else None
        except Exception:  # noqa: BLE001
            return None
    if name != "home_assistant_call_service":
        return None
    entity = arguments.get("entity_id")
    tool = siris.tools.get("home_assistant_call_service")
    client = getattr(tool, "_client", None)
    if isinstance(entity, list) or entity == "all":   # 4.87.0: a room's lights, or all of them
        domain = str(arguments.get("domain") or "")
        try:
            states = client.list_states(domain=domain) if client is not None and domain else []
        except Exception:  # noqa: BLE001
            return None
        return [copy.deepcopy(s) for s in states if entity == "all" or s["entity_id"] in entity][:MOST_AT_ONCE] or None
    if not isinstance(entity, str) or "." not in entity or entity == "none":
        return None
    try:
        state = client.get_state_or_none(entity) if client is not None else None
        return copy.deepcopy(state)
    except Exception:  # noqa: BLE001 - no undo is better than no action
        return None


def _reverse_several(arguments: dict[str, Any], result: Any, prior: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]] | None:
    """Each one back to how it was; the ones that were already that way are left alone."""
    service = str(arguments.get("service") or "")
    wanted = service.removeprefix("turn_")
    steps: list[dict[str, Any]] = []
    for s in prior:
        if s.get("state") in ("unavailable", "unknown") or (s.get("state") == wanted and not arguments.get("service_data")):
            continue
        one = _reverse_service_call({**arguments, "entity_id": s["entity_id"]}, None, s)
        if one is not None:
            steps += one[1]
    if not steps:
        return None
    words = {"turn_on": "turned on", "turn_off": "turned off"}.get(service, service.replace("_", " "))
    pct = (arguments.get("service_data") or {}).get("brightness_pct")
    names = [(s.get("attributes") or {}).get("friendly_name") or s["entity_id"].split(".", 1)[-1].replace("_", " ") for s in prior]
    what = "all the lights" if arguments.get("entity_id") == "all" else ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "")
    return f"{f'set to {pct}%' if pct is not None else words} {what}", steps


def _reverse_service_call(arguments: dict[str, Any], result: Any, prior: dict[str, Any] | None) -> tuple[str, list[dict[str, Any]]] | None:
    domain, service = str(arguments.get("domain") or ""), str(arguments.get("service") or "")
    entity = arguments.get("entity_id")
    if isinstance(result, dict) and result.get("resolved_entity_id"):
        entity = result["resolved_entity_id"]
    if not isinstance(entity, str) or prior is None:
        return None
    name = (prior.get("attributes") or {}).get("friendly_name") or entity.split(".", 1)[-1].replace("_", " ")
    attrs = prior.get("attributes") or {}
    was = prior.get("state")
    if domain == "climate" and service == "set_temperature" and attrs.get("temperature") is not None:
        return (f"set {name} to {arguments.get('service_data', {}).get('temperature')}°",
                [{"tool": "home_assistant_call_service", "arguments": {"domain": "climate", "service": "set_temperature", "entity_id": entity,
                                                                      "service_data": {"temperature": attrs["temperature"]}}}])
    if domain in ("lock", "cover", "alarm_control_panel", "valve"):
        inverse = {"lock": "unlock", "unlock": "lock", "close_cover": "open_cover", "open_cover": "close_cover",
                   "close_valve": "open_valve", "open_valve": "close_valve"}.get(service)
        if domain == "alarm_control_panel" and service.startswith("alarm_arm"):
            inverse = "alarm_disarm"
        if inverse is None or (domain, inverse) in UNSAFE:
            return (f"{service.replace('_', ' ')} {name}", [{"unsafe": f"I won't undo {service.replace('_', ' ')} on {name}: that would leave the house less secure."}])
        return (f"{service.replace('_', ' ')} {name}", [{"tool": "home_assistant_call_service",
                                                      "arguments": {"domain": domain, "service": inverse, "entity_id": entity}}])
    if domain in _ON_OFF and service in ("turn_on", "turn_off", "toggle") and was in ("on", "off", "playing", "paused", "idle", "heat", "cool", "auto"):
        back = "turn_off" if was == "off" else "turn_on"
        data: dict[str, Any] = {}
        if domain == "light" and was == "on" and isinstance(attrs.get("brightness"), (int, float)):
            data["brightness"] = int(attrs["brightness"])
            # 4.105.0: "undo that" left a lamp turned blue still blue.
            if attrs.get("color_mode") == "color_temp" and attrs.get("color_temp_kelvin"):
                data["color_temp_kelvin"] = attrs["color_temp_kelvin"]
            elif attrs.get("color_mode") in ("hs", "xy", "rgb", "rgbw", "rgbww") and attrs.get("hs_color"):
                data["hs_color"] = list(attrs["hs_color"])
        step: dict[str, Any] = {"domain": domain, "service": back, "entity_id": entity}
        if data:
            step["service_data"] = data
        words = {"turn_on": "turned on", "turn_off": "turned off", "toggle": "toggled"}[service]
        if (arguments.get("service_data") or {}).get("brightness_pct") is not None:
            words = f"set to {arguments['service_data']['brightness_pct']}%"
        return f"{words} {name}", [{"tool": "home_assistant_call_service", "arguments": step}]
    return None


def _reverse_media(arguments: dict[str, Any], prior: Any) -> tuple[str, list[dict[str, Any]]] | None:
    if not isinstance(prior, dict):
        return None
    attrs, action, was = prior.get("attributes") or {}, arguments.get("action"), prior.get("state")
    name = attrs.get("friendly_name") or prior["entity_id"].split(".", 1)[-1].replace("_", " ")
    back: dict[str, Any] | None = None
    if action == "volume" and isinstance(attrs.get("volume_level"), (int, float)):
        back = {"action": "volume", "volume_percent": round(attrs["volume_level"] * 100)}
    elif action in ("pause", "stop") and was == "playing":
        back = {"action": "play"}
    elif action == "play" and was == "paused":
        back = {"action": "pause"}
    elif action in ("mute", "unmute"):
        back = {"action": "unmute" if action == "mute" else "mute"}
    elif action == "off" and was not in ("off", None, "unavailable"):
        back = {"action": "on"}
    elif action == "on" and was == "off":
        back = {"action": "off"}
    words = {"volume": "changed the volume of", "pause": "paused", "stop": "stopped", "play": "started", "mute": "muted", "unmute": "unmuted", "off": "turned off", "on": "turned on"}
    return (f"{words[str(action)]} {name}", [{"tool": "home_assistant_media_control", "arguments": {"player": prior["entity_id"], **back}}]) if back else None


# Asked for in the chat and can't be put back: said so, rather than undoing whatever came before it (4.119.0).
_CANT = {"docker_restart_container": "restarted {name}", "docker_update_containers": "updated {containers}", "email_send_reply": "sent an email", "email_send": "sent an email", "ssh_power": "restarted or shut down a server",
         "announce": "said something out loud", "phone_message": "sent a message"}


def reverse(name: str, arguments: dict[str, Any], result: Any, prior: Any) -> tuple[str, list[dict[str, Any]]] | None:
    """(what was done, the steps that undo it) or None when it can't be undone."""
    if name == "home_assistant_call_service":
        return _reverse_several(arguments, result, prior) if isinstance(prior, list) else _reverse_service_call(arguments, result, prior)
    if name in ("set_reminder", "reminder_to_apple") and isinstance(result, dict) and str(result.get("id")).startswith("sirisos:"):   # 4.116.0
        title = str((result.get("title") if name == "reminder_to_apple" else None) or result.get("message") or "")
        way: list[dict[str, Any]] = [{"tool": "task_delete", "arguments": {"task": title, "id": result["id"]}}] if result.get("added") and name == "set_reminder" else [
            {"unsafe": "It was on your list before that, or came from me, so I won't delete it. Say \"delete the reminder\" with its name if you want it gone."}]
        return f"put a reminder in Apple Reminders: {title}"[:120], way
    if name == "change_reminder" and isinstance(result, dict) and str(result.get("id")).startswith("sirisos:"):
        was = result.get("was") or {}
        return (f"moved {was['message']}"[:120], [{"tool": "task_move", "arguments": {"task": was["message"], "id": result["id"], "due": was["due"], "time": was["time"], "back": True}}]) if was.get("due") and was.get("time") else None
    if name in ("set_reminder", "snooze_reminder") and isinstance(result, dict) and result.get("id") is not None:
        back = [{"tool": "set_reminder", "arguments": {"message": r["message"], "at": f"{r['due_at']}+00:00", "here": True}} for r in result.get("instead_of") or []]
        return (f"set a reminder: {result.get('message', '')}"[:120], [{"tool": "cancel_reminder", "arguments": {"reminder_id": result["id"]}}, *back])
    if name in ("cancel_reminder", "change_reminder") and isinstance(result, dict) and isinstance(result.get("was"), dict):   # 4.90.0
        was = result["was"]
        ends = [{"tool": "cancel_reminder", "arguments": {"reminder_id": i}} for i in (result.get("id"), result.get("next_id")) if i and (name == "change_reminder" or i == result.get("next_id"))]
        return (f"{'cancelled' if name == 'cancel_reminder' else 'changed'} a reminder: {was['message']}"[:120],
                [{"tool": "set_reminder", "arguments": {"message": was["message"], "at": f"{was['due_at']}+00:00", "here": True, **({"repeat": was["repeats"]} if was.get("repeats") else {})}}, *ends])
    if name.startswith("calendar_") and isinstance(result, dict):   # 4.91.0
        title, was = result.get("summary") or arguments.get("summary"), result.get("was") or {}
        if name == "calendar_create_event" and result.get("start"):
            return f"added {title} to your calendar"[:120], [{"tool": "calendar_remove_event", "arguments": {"summary": title, "start": result["start"]}}]
        if name == "calendar_move_event" and result.get("moved"):
            return f"moved {title}"[:120], [{"tool": "calendar_move_event", "arguments": {"summary": title, "start": result["start"], "new_start": was["start"]}}]
        if name == "calendar_remove_event" and result.get("removed") and was.get("end"):
            return f"took {title} off your calendar"[:120], [{"tool": "calendar_create_event", "arguments": {k: v for k, v in was.items() if v}}]
        return None
    if name == "task_add" and isinstance(result, dict) and result.get("id") and not result.get("already"):
        return f"added {result.get('title', '')}"[:120], [{"tool": "task_delete", "arguments": {"task": result["title"], "id": result["id"]}}]
    if name == "task_done" and isinstance(result, dict):   # 4.115.0: it can't untick one
        return f"ticked off {result.get('title', '')}"[:120], [{"unsafe": "I can't untick a task. SirisOS can: it's on its Changes page, with Undo."}]
    if name == "task_delete" and isinstance(result, dict) and result.get("deleted"):   # 4.117.0
        if not result.get("plain"):   # notes, another list or an unusual repeat: adding it again would lose them
            return f"deleted {result['title']}"[:120], [{"unsafe": "It had more to it than I can put back. SirisOS can: it's on its Changes page, with Undo."}]
        kept = {k: v for k, v in (result.get("was") or {}).items() if v and v != "none"}
        return f"deleted {result['title']}"[:120], [{"tool": "task_add", "arguments": {"title": result["title"], "due": "none", **kept, "back": True}}]
    if name == "task_move" and isinstance(result, dict) and isinstance(result.get("was"), dict):
        was = result["was"]
        if not was.get("due") or not was.get("time") and result.get("time"):
            return f"moved {result.get('title', '')}"[:120], [{"unsafe": "I can't take a day or time off a task. SirisOS can: it's on its Changes page, with Undo."}]
        return (f"moved {result.get('title', '')}"[:120],
                [{"tool": name, "arguments": {"task": result["title"], "id": result["id"], "due": was["due"], "back": True, **({"time": was["time"]} if was.get("time") else {})}}])
    if name == "home_assistant_create_automation" and isinstance(result, dict) and result.get("automation_id"):
        return (f"added the automation \"{arguments.get('alias', '')}\"",
                [{"tool": "home_assistant_delete_automation", "arguments": {"automation_id": result["automation_id"]}}])
    if name == "schedule_change" and isinstance(result, dict) and (result.get("skipped") or result.get("changed")):   # 4.103.0
        back = {"skip": "unskip", "pause": "resume", "resume": "pause"}[arguments["action"]]
        return (f"{'skipped' if back == 'unskip' else 'paused' if back == 'resume' else 'started'}: {result.get('what', '')}"[:120],
                [{"tool": name, "arguments": {"action": back, "automation_id": arguments["automation_id"]}}])
    if name == "schedule_move" and isinstance(result, dict) and result.get("was"):
        return (f"moved: {result.get('what', '')}"[:120], [{"tool": name, "arguments": {"automation_id": arguments["automation_id"], "at": result["was"]}}])
    if name in ("do_later", "when_happens") and isinstance(result, dict) and result.get("id") is not None:   # 4.85.0
        return (f"planned to {result.get('what', '')}"[:120], [{"tool": "cancel_planned_action", "arguments": {"which": str(result["id"])}}])
    if name == "teach_phrase" and isinstance(result, dict) and result.get("phrase"):   # 4.98.0
        was = result.get("was")
        return (f"learned \"{result['phrase']}\""[:120], [{"tool": "teach_phrase", "arguments": {"phrase": was["phrase"], "means": was["means"], "is_name": was["name"]}}
                                                         if was else {"tool": "forget_phrase", "arguments": {"phrase": result["phrase"]}}])
    if name == "forget_phrase" and isinstance(result, dict) and result.get("was"):
        was = result["was"]
        return f"forgot \"{was['phrase']}\""[:120], [{"tool": "teach_phrase", "arguments": {"phrase": was["phrase"], "means": was["means"], "is_name": was["name"]}}]
    if name == "keep_count" and isinstance(result, dict) and result.get("forgot"):
        return f"cleared the count of {result['forgot']}"[:120], [{"tool": name, "arguments": {"action": "restore"}}]
    if name == "keep_count" and isinstance(result, dict) and result.get("id"):   # 4.134.0
        if arguments.get("action") == "change":
            return "changed a count", [{"tool": name, "arguments": {"action": "change", "number": result["was"]}}]
        return f"counted {result['n']:g} {result['what']}"[:120], [{"tool": name, "arguments": {"action": "remove", "id": result["id"]}}]
    if name == "did_it" and isinstance(result, dict) and result.get("id"):   # 4.100.0
        return f"noted you {result['what']}"[:120], [{"tool": "did_it", "arguments": {"remove": result["id"]}}]
    if name == "health_log" and isinstance(result, dict) and result.get("logged") in ("water", "caffeine", "alcohol") and (result.get("amount") or 0) > 0:
        return f"logged {result['logged']}", [{"tool": "health_log", "arguments": {"kind": result["logged"], "amount": -float(result["amount"])}}]
    if name == "lend" and isinstance(result, dict) and result.get("what"):
        return f"noted who has the {result['what']}"[:120], [{"tool": "returned", "arguments": {"what": result["what"], "who": result["who"]}}]
    if name == "returned" and isinstance(result, dict) and result.get("returned"):
        r = result["returned"]
        return f"noted the {r['what']} was returned"[:120], [{"tool": "lend", "arguments": {"what": r["what"], "who": r["who"], "borrowed": r["borrowed"]}}]
    if name == "timer_control" and isinstance(result, dict):   # 4.106.0
        if result.get("paused"):
            return "paused a timer", [{"tool": name, "arguments": {"action": "resume", "reminder_id": result["paused"]}}]
        if result.get("resumed"):
            return "started a paused timer", [{"tool": name, "arguments": {"action": "pause", "reminder_id": result["id"]}}]
        return ("cancelled every timer", [{"tool": "set_reminder", "arguments": w} for w in result["was"]]) if result.get("was") else None
    if name == "be_quiet" and isinstance(result, dict) and result.get("until"):
        return "went quiet for a while", [{"tool": "be_quiet", "arguments": {"minutes": 0}}]
    if name == "home_assistant_add_todo_item" and arguments.get("item") and isinstance(result, dict) and result.get("list"):   # 4.99.0
        if result.get("already_on_it"):
            return None
        if result.get("changed"):   # not the thing before it, which "undo that" would reach otherwise
            return f"changed {result['was']} on the list"[:120], [{"unsafe": f"I can't change that back by myself: it was {result['was']}, and it's {result['changed']} now."[:200]}]
        return f"added {arguments['item']} to the list"[:120], [{"tool": "home_assistant_complete_todo_item", "arguments": {"item": arguments["item"], "list_name": result["list"]}}]
    if name == "home_assistant_complete_todo_item" and isinstance(result, dict) and result.get("completed"):   # 4.119.0
        return f"ticked off {result['completed']}"[:120], [{"tool": "home_assistant_add_todo_item", "arguments": {"item": result["completed"], "list_name": result["list"]}}]
    if name == "shopping_trip" and isinstance(result, dict) and result.get("list") and (gone := result.get("ticked") or result.get("removed")):   # NEXT_VERSION
        return f"took {len(gone)} thing{'s' if len(gone) != 1 else ''} off the shopping list", [{"tool": "home_assistant_add_todo_item", "arguments": {"item": i, "list_name": result["list"]}} for i in gone]
    if name == "home_assistant_clear_todo_list" and isinstance(result, dict) and result.get("ticked_off"):
        return f"cleared {len(result['ticked_off'])} things off the list", [{"tool": "home_assistant_add_todo_item", "arguments": {"item": i, "list_name": result["list"]}} for i in result["ticked_off"]]
    if name == "home_assistant_media_control":
        return _reverse_media(arguments, prior)
    if name == "music_play" and isinstance(result, dict) and result.get("entity_id"):
        return f"played {result.get('playing')}"[:120], [{"tool": "home_assistant_media_control", "arguments": {"player": result["entity_id"], "action": "pause"}}]
    if name == "remember" and isinstance(result, dict) and result.get("id") and result.get("content") == arguments.get("content"):
        return f"remembered: {result['content']}"[:120], [{"tool": "delete_memory", "arguments": {"memory_id": result["id"]}}]
    if name in ("run_protocol", "run_scene"):
        return (f"ran {arguments.get('name') or arguments.get('scene_id') or 'a scene'}", [{"protocol_undo": True}])
    return None


def record(siris: "SirisAI", name: str, arguments: dict[str, Any], result: Any, prior: Any, trigger: str | None) -> None:
    if name == "undo_last" or (trigger or "").startswith("undo:"):
        return
    try:
        found = reverse(name, arguments, result, prior)
    except Exception:  # noqa: BLE001
        logger.debug("Working out an undo failed", exc_info=True)
        return
    if found is None and name in _CANT and (trigger or "").startswith("chat") and not (isinstance(result, dict) and result.get("error")):
        did = _CANT[name].format_map({"name": "it", "containers": "it", "query": "something", **{k: v for k, v in arguments.items() if isinstance(v, str) and v}})
        found = did[:120], [{"unsafe": f"I can't undo that one: I {did}."[:200]}]
    if found is None:
        return
    add(siris, found[0], found[1])


def add(siris: "SirisAI", label: str, steps: list[dict[str, Any]]) -> None:
    journal = list(siris.state.get(KEY) or [])
    journal.append({"at": datetime.now(UTC).isoformat(), "user": get_current_user_id(), "label": label, "steps": steps})
    siris.state.set(KEY, journal[-KEEP:])


def last(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any] | None:
    now = now or datetime.now(UTC)
    user = get_current_user_id()
    for entry in reversed(siris.state.get(KEY) or []):
        if entry.get("user") == user and datetime.fromisoformat(entry["at"]) >= now - timedelta(hours=UNDO_HOURS):
            return entry
    return None


def history(siris: "SirisAI", now: datetime | None = None) -> list[dict[str, Any]]:
    """6.58: everything of yours that can still be undone, newest first, numbered (1 = the last)."""
    now = now or datetime.now(UTC)
    user = get_current_user_id()
    out = []
    for entry in reversed(siris.state.get(KEY) or []):
        at = datetime.fromisoformat(entry["at"])
        if entry.get("user") == user and at >= now - timedelta(hours=UNDO_HOURS):
            out.append({**entry, "number": len(out) + 1, "minutes_ago": round((now - at).total_seconds() / 60)})
    return out


def find(siris: "SirisAI", which: str | int | None, now: datetime | None = None) -> dict[str, Any] | None:
    """An entry by number (1 = the last), by "N minutes ago", or by words in what it did ("the lights")."""
    import re

    entries = history(siris, now)
    if not entries:
        return None
    if which in (None, "", 1, "1", "last", "that", "it"):
        return entries[0]
    text = str(which).strip().lower()
    if text.isdigit():
        n = int(text)
        return entries[n - 1] if 1 <= n <= len(entries) else None
    m = re.search(r"(\d+)\s*(?:min|minute)", text)
    if m:
        return min(entries, key=lambda e: abs(e["minutes_ago"] - int(m.group(1))))
    words = [w.rstrip("s") for w in re.findall(r"[a-z]+", text) if w not in {"the", "a", "my", "undo", "that", "ago", "from", "of"}]

    def about(e: dict[str, Any]) -> str:   # 4.105.0: "turned off the Kitchen" was a light, though it doesn't say so
        kinds = {str(x).split(".", 1)[0] for step in e["steps"] for x in (lambda v: v if isinstance(v, list) else [v])((step.get("arguments") or {}).get("entity_id") or "")}
        return f"{e['label'].lower()} {' '.join(kinds)}"

    hits = [e for e in entries if words and all(w in about(e) for w in words)]
    return hits[0] if hits else None


def needs_confirming(siris: "SirisAI", now: datetime | None = None, entry: dict[str, Any] | None = None) -> bool:
    """Whether any reversing call would ask first (deleting an automation, say)."""
    entry = entry if entry is not None else last(siris, now)
    if entry is None:
        return False
    from app.plugins.base import ToolPermission

    for step in entry["steps"]:
        tool = siris.tools.get(step.get("tool") or "")
        if tool is not None and tool.permission is ToolPermission.CONFIRM_REQUIRED and tool.needs_confirmation(step["arguments"]):
            return True
    return False


def undo_last(siris: "SirisAI", now: datetime | None = None, confirmed: bool = False, which: str | int | None = None) -> dict[str, Any]:
    entry = find(siris, which, now) if which not in (None, "") else last(siris, now)
    if entry is None:
        if which not in (None, ""):
            return {"undone": None, "message": f"I couldn't find '{which}' among what can still be undone (the last two hours)."}
        return {"undone": None, "message": "There's nothing of yours from the last two hours to undo."}
    entry = {k: v for k, v in entry.items() if k not in ("number", "minutes_ago")}
    journal = [e for e in siris.state.get(KEY) or [] if e != entry]
    siris.state.set(KEY, journal)
    done, refused = [], []
    for step in entry["steps"]:
        if "unsafe" in step:
            refused.append(step["unsafe"])
            continue
        if step.get("protocol_undo"):
            from app.protocols import service as protocols

            done.append(protocols.undo_last(siris, "undo: asked to undo the last protocol"))
            continue
        if step.get("document_id") is not None:
            from app.documents import service as documents

            documents.delete(siris, int(step["document_id"]))
            done.append({"document_removed": step["document_id"]})
            continue
        if step.get("setting_change") is not None:
            from app.core import settings_overrides

            done.append(settings_overrides.undo(siris, int(step["setting_change"])))
            continue
        try:
            result = siris.run_tool(step["tool"], step["arguments"], confirmed=confirmed, trigger=f"undo: putting back \"{entry['label']}\"")
        except Exception:
            if not done:   # 4.99.0: nothing was put back, so it can still be undone
                siris.state.set(KEY, [*journal, entry][-KEEP:])
                raise
            logger.info("Part of an undo failed", exc_info=True)
            refused.append(f"I couldn't put all of it back ({step['tool'].replace('_', ' ')}).")
            continue
        if isinstance(result, dict) and (result.get("moved") is False or result.get("removed") is False):   # the calendar wouldn't
            refused.append(str(result.get("message")))
            continue
        done.append(result)
    message = f"Undone: {entry['label']}." if done else ""
    if refused:
        message = (message + " " + " ".join(refused)).strip()
    if refused and not done and which in (None, "") and (before := last(siris, now)) is not None:   # 4.119.0
        message += f" Before that I {before['label']}: say \"undo that\" again for that one." if before["label"][:1].islower() else ""
    return {"undone": entry["label"], "message": message, "results": done}
