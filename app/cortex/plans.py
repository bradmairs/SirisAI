"""Everything SirisAI has been asked to do that hasn't happened yet, in one list (4.95.0).

There are three kinds, kept in three places: once at a time (app/cortex/later.py), once when something happens
(app/cortex/whenever.py), and every time, which is a Home Assistant automation. "What's planned?" reads them all, "stop
turning off the lounge lights every night" finds the one that's meant, and SirisOS lists them with a button for each
(GET /siris/hub/v1/planned).

Only the automations SirisAI made are listed. Which those are comes from its own log, so ones made before this version
are found too, and is kept from then on, since the log is trimmed. One that's been deleted in Home Assistant drops off.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.clarify import Question
    from app.cortex.quick import QuickPlan

logger = logging.getLogger(__name__)

KEY = "plans:every"   # [{"id": the automation's, "what": its name, "at": when it was made}]
MOST = 100
_GONE = frozenset({"unavailable", "unknown"})


def _made(siris: "SirisAI") -> list[dict[str, Any]]:
    """The automations it made, oldest first; the ones it deleted left out."""
    kept = {e["id"]: e for e in siris.state.get(KEY) or []}
    before = dict(kept)
    for entry in reversed(siris.audit.find_recent("home_assistant_create_automation", limit=MOST)):
        made = entry.get("result")
        if isinstance(made, dict) and made.get("automation_id") and str(made["automation_id"]) not in kept:
            kept[str(made["automation_id"])] = {"id": str(made["automation_id"]), "what": str(entry["arguments"].get("alias") or "An automation")[:200], "at": f"{entry['created_at']}+00:00"}
    for entry in siris.audit.find_recent("home_assistant_delete_automation", limit=MOST):
        if entry.get("result") is not None:
            kept.pop(str(entry["arguments"].get("automation_id")), None)
    if kept != before:
        siris.state.set(KEY, list(kept.values())[-MOST:])
    return list(kept.values())


def every(siris: "SirisAI") -> list[dict[str, Any]]:
    """What it does every time: {id, entity_id, what, on, broken, last_ran}. [] when Home Assistant can't be asked."""
    made = _made(siris)
    client = getattr(siris.tools.get("home_assistant_create_automation"), "_client", None)
    if not made or client is None:
        return []
    try:
        there = {str((s.get("attributes") or {}).get("id")): s for s in client.list_states() if str(s.get("entity_id", "")).startswith("automation.")}
    except Exception:  # noqa: BLE001
        logger.info("Couldn't read the automations", exc_info=True)
        return []
    from app.cortex import schedules

    out, skipped = [], schedules.skipping(siris)
    for e in made:
        state = there.get(e["id"])
        if state is None:
            continue
        attributes = state.get("attributes") or {}
        out.append({"id": e["id"], "entity_id": state["entity_id"], "what": str(attributes.get("friendly_name") or e["what"]), "on": state.get("state") == "on",
                    "broken": state.get("state") in _GONE, "last_ran": attributes.get("last_triggered"),
                    "skip": (skipped.get(e["id"]) or {}).get("day")})
    return out


def everything(siris: "SirisAI") -> list[dict[str, Any]]:
    """{id, kind: once | when | every, what, when, at, until, on, broken, last_ran}, in the order they come."""
    from app.cortex import ask_again, away, later, schedules, whenever

    zone, now = clock.get_zone(siris.settings.timezone), datetime.now(UTC)
    blank = {"when": None, "at": None, "until": None, "on": True, "broken": False, "last_ran": None}
    return [
        *({**blank, "id": f"once:{e['id']}", "kind": "once", "what": _capital(e["what"]), "at": e["at"], "when": "as soon as it can be done" if e.get("tries") else later.said_when(datetime.fromisoformat(e["at"]), now, zone)} for e in later.waiting(siris)),
        *({**blank, "id": f"once:{e['id']}", "kind": "once", "what": _capital(e["what"]), "when": "once Home Assistant is back"} for e in away.waiting(siris)),
        *({**blank, "id": f"once:{e['id']}", "kind": "once", "what": f"Answer \"{e['what'][:80]}\"", "when": "once my model is back"} for e in ask_again.waiting(siris)),
        *({**blank, "id": f"when:{e['id']}", "kind": "when", "what": _capital(e["do"]) if e["steps"] else f"Tell you: {e['tell'].removeprefix('Reminder: ')}", "when": f"when {e['when']}", "until": e["until"]}
          for e in whenever.waiting(siris)),
        *({**blank, "id": f"every:{e['id']}", "kind": "every", "what": e["what"], "on": e["on"], "broken": e["broken"], "last_ran": e["last_ran"],
            "when": f"skipping {schedules._said_day(date.fromisoformat(e['skip']), now.astimezone(zone).date())}" if e["skip"] else None} for e in every(siris)),  # noqa: SLF001
    ]


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def _small(text: str) -> str:
    return text[:1].lower() + text[1:]


def said(rows: list[dict[str, Any]]) -> str:
    """For "what's planned?"."""
    from app.cortex.instant import _join

    if not rows:
        return "Nothing's planned. You can say things like \"turn the heater off at 10\" or \"tell me when the washing machine finishes\"."
    out = []
    if once := [r for r in rows if r["kind"] == "once"]:
        out.append(f"I'll {_join([_small(r['what']) + ' ' + r['when'] for r in once[:6]])}{f', and {len(once) - 6} more' if len(once) > 6 else ''}.")
    if when := [r for r in rows if r["kind"] == "when"]:
        out.append(f"{'Also, ' if once else ''}I'm waiting to {_join([_small(r['what']) + ' ' + r['when'] for r in when[:6]])}{f', and {len(when) - 6} more' if len(when) > 6 else ''}.")
    if standing := [r for r in rows if r["kind"] == "every"]:
        names = [_small(r["what"]) + (f" ({r['when']})" if r["when"] else "" if r["on"] else " (which isn't working)" if r["broken"] else " (turned off)") for r in standing[:6]]
        out.append(f"Home Assistant is set to {_join(names)}{f', and {len(standing) - 6} more' if len(standing) > 6 else ''}.")
    return " ".join(out)


def _reminded(siris: "SirisAI") -> str:
    """The next reminders, so "nothing's planned" isn't said over one that is (NEXT_VERSION)."""
    from app.cortex import jot, later
    from app.cortex.instant import _join

    zone, now = clock.get_zone(siris.settings.timezone), datetime.now(UTC)
    rows = [r for r in siris.reminders.list_pending() if not jot._is_timer(r) and jot._due(r) > now]  # noqa: SLF001
    if not rows:
        return ""

    def when(at: datetime) -> str:
        there = at.astimezone(zone)
        return later.said_when(at, now, zone) if (there.date() - now.astimezone(zone).date()).days < 7 else f"on {there:%-d %B}"

    return (f"Nothing's planned. You have {'a reminder' if len(rows) == 1 else f'{len(rows)} reminders'}, though: "
            f"{_join([r['message'] + ' ' + when(jot._due(r)) for r in rows[:3]])}{f', and {len(rows) - 3} more' if len(rows) > 3 else ''}.")  # noqa: SLF001


def said_now(siris: "SirisAI") -> str:
    """And when Home Assistant can't be asked, that the standing ones are missing from it (4.128.0)."""
    rows = everything(siris)
    if _made(siris) and not any(r["kind"] == "every" for r in rows):
        client = getattr(siris.tools.get("home_assistant_create_automation"), "_client", None)
        try:
            client.list_states()   # type: ignore[union-attr]
        except Exception:  # noqa: BLE001
            return f"{said(rows) + ' ' if rows else ''}Home Assistant isn't answering, so I can't see {'the things it does every time' if rows else 'what is set up there'}."
    return (not rows and _reminded(siris)) or said(rows)


def remove(siris: "SirisAI", which: str, trigger: str) -> dict[str, Any] | None:
    """Take one off by its id here, as tapped in SirisOS. None when it's gone already."""
    from app.cortex import schedules

    row = next((r for r in everything(siris) if r["id"] == which), None)
    if row is None:
        return None
    kind, _, own = which.partition(":")
    if kind == "every":
        schedules.forget_skip(siris, own)
        siris.run_tool("home_assistant_delete_automation", {"automation_id": own}, confirmed=True, trigger=trigger)
    else:
        siris.run_tool("cancel_planned_action", {"which": own}, trigger=trigger)
    return row


def switch(siris: "SirisAI", which: str, on: bool, trigger: str) -> dict[str, Any] | None:
    """Pause something that happens every time, or start it again."""
    entity = next((e["entity_id"] for e in every(siris) if f"every:{e['id']}" == which), None)
    if entity is None:
        return None
    from app.cortex import schedules

    schedules.forget_skip(siris, which.partition(":")[2])   # 4.103.0: what's tapped stands
    siris.run_tool("home_assistant_call_service", {"domain": "automation", "service": "turn_on" if on else "turn_off", "entity_id": entity}, confirmed=True, trigger=trigger)
    row = next((r for r in everything(siris) if r["id"] == which), None)
    return {**row, "on": on} if row else None


# ---- from the words ----

_STOP = re.compile(r"^(?P<verb>stop|cancel|delete|remove|forget(?: about)?|don't|do not|never mind|get rid of)(?: (?:the|that|my))?(?P<named> (?:automation|rule|plan|timer|schedule)(?: (?:that|which|to|for|about))?)? (?P<rest>.+)$", re.I)
_TIMES = re.compile(r"\b(?:every|each|any ?more|automation|automatically|always|whenever)\b", re.I)
_SMALL_WORDS = frozenset("the a an my to that which it and of in for about automation rule plan timer schedule schedules time times every each day days night nights evening morning at when whenever any more anymore "
                         "automatically always me us i please up".split())
_STEMS = {"turning": "turn", "turns": "turn", "turned": "turn", "switching": "turn", "switch": "turn", "switches": "turn", "putting": "turn", "telling": "tell", "tells": "tell", "opening": "open", "closing": "close",
          "shutting": "close", "shut": "close", "dimming": "dim", "setting": "set", "playing": "play", "reminding": "tell", "remind": "tell", "gets": "get", "getting": "get", "finishes": "finish", "leaves": "leave",
          "lights": "light", "lamps": "lamp", "blinds": "blind"}
_BARE = frozenset({"turn", "on", "off", "tell", "set", "get", "home", "you", "do", "that", "this", "it", "open", "close"})


def _words(text: str) -> set[str]:
    return {_STEMS.get(w, w) for w in re.findall(r"[a-z0-9']+", text.lower().replace("\u2019", "'"))} - _SMALL_WORDS


def find(siris: "SirisAI", text: str) -> list[dict[str, Any]]:
    """The ones these words fit: "turning off the lounge lights"."""
    wanted = _words(text)
    if not wanted - _BARE:
        return []
    return [r for r in everything(siris) if wanted <= _words(f"{r['what']} {r['when'] or ''}")
            or (r["kind"] == "every" and "light" in wanted and wanted - {"light"} <= _words(r["what"]) and wanted - {"light"} - _BARE)]   # "lounge lights" are named one by one


_STOP_THAT = re.compile(r"^(?:cancel|stop|delete|remove|forget|scrap) (?:it|that|that one|this)$", re.I)


def _just_said(siris: "SirisAI", conversation_id: str | None) -> dict[str, Any] | None:
    """4.105.2: what "cancel that" is about, straight after a plan was made, or read out when it's the only one. It said "Okay."
    and left it waiting."""
    from app.cortex import corrected

    before = corrected._before(siris, conversation_id, datetime.now(UTC)) if conversation_id else None  # noqa: SLF001
    if before is None or not before[1]:
        return None
    rows = everything(siris)
    if before[1][0] == "planned_actions":
        return rows[0] if len(rows) == 1 else None
    if before[1][0] not in ("when_happens", "do_later"):
        return None
    made = next((m for m in reversed(siris.conversation.get_messages(str(conversation_id))) if m["role"] == "tool"), {})
    try:
        own = json.loads(made.get("content") or "{}").get("id")
    except (ValueError, AttributeError):
        return None
    return next((r for r in rows if own is not None and r["kind"] != "every" and r["id"].partition(":")[2] == str(own)), None)


def plan(siris: "SirisAI", text: str, conversation_id: str | None = None) -> "QuickPlan | Question | None":
    """"Cancel the heater timer", "stop turning off the lounge lights every night", "don't turn the heater off"."""
    from app.cortex.clarify import Option, Question
    from app.cortex.quick import QuickPlan

    def step(r: dict[str, Any]) -> tuple[str, dict[str, Any], str | None]:
        kind, _, own = r["id"].partition(":")
        return ("home_assistant_delete_automation", {"automation_id": own, "name": r["what"]}, f"Done, that's gone: {_small(r['what'])}.") if kind == "every" else ("cancel_planned_action", {"which": own}, None)

    m = _STOP.match(text)
    if m is None or siris.tools.get("cancel_planned_action") is None:
        return None
    if _STOP_THAT.match(text):
        it = _just_said(siris, conversation_id)
        return QuickPlan(*step(it)) if it is not None else None
    verb, named = m.group("verb").lower(), bool(m.group("named"))
    found = find(siris, m.group("rest"))
    if verb == "stop" and not named and not _TIMES.search(text):   # "stop the music" is now
        found = [r for r in found if re.match(r"(?!playing)\w+ing\b", m.group("rest"), re.I)]
    if verb in ("don't", "do not"):
        found = [r for r in found if r["kind"] != "every" or _TIMES.search(text)]

    if not found or len(found) > 5:
        return None
    if len(found) == 1:
        return QuickPlan(*step(found[0]))
    options = [Option(_small(r["what"]) + (f" {r['when']}" if r["when"] else ""), *step(r)) for r in found]
    return Question(options, text=f"Which one: {', '.join(o.label for o in options[:-1])}, or {options[-1].label}?")


# ---- still working ----

def check(siris: "SirisAI") -> list[str]:
    """Every hour: say when something it set up in Home Assistant has stopped working (a device renamed or removed)."""
    client = getattr(siris.tools.get("home_assistant_create_automation"), "_client", None)
    if client is None or not client.list_states():   # raises when Home Assistant's away: nothing is known
        return []
    now = [e for e in every(siris) if e["broken"]]
    before = set(siris.state.get(f"{KEY}:broken") or [])
    siris.state.set(f"{KEY}:broken", [e["id"] for e in now])
    broken = [e for e in now if e["id"] in before]   # twice in a row: Home Assistant may only be starting up
    siris.attention.sync("standing", [{
        "key": f"standing:{e['id']}", "kind": "alert", "severity": "attention", "title": f"This has stopped working: {_small(e['what'])}"[:200],
        "body": "Home Assistant can't run it any more, usually because something in it was renamed or removed. Ask me to set it up again, and I'll take this one off."} for e in broken], outcome="Working again")
    return [e["what"] for e in broken]


__all__ = ["check", "every", "everything", "find", "plan", "remove", "said", "switch"]
