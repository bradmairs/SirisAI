"""When Home Assistant isn't there (4.107.0).

"Turn the heater off" while Home Assistant restarts went to the model, which couldn't reach it either and took its time
saying so. Now it's said at once, with an offer: "Shall I do it when it's back?" What you said is kept, read again once Home
Assistant has finished starting, and done; then you're told. It's kept for half an hour: after that, what you wanted then
may not be what you want now.

Only something plainly about the house is answered here. Everything else still goes the usual way.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import httpx

from app.core import outcome, patience

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)
KEY = "away:asked"
KEEP = timedelta(minutes=30)
SETTLE = timedelta(minutes=4)   # it's back, but some devices take longer than it does
MOST = 10
_THING = r"(?:the |my |all )[\w' \-]+"
_DO = re.compile(rf"^(?:(?:turn|switch) (?:on|off) .+|(?:turn|switch) {_THING} (?:on|off)|(?:dim|brighten) .+|(?:open|close|shut|lock) {_THING}|(?:set|turn|put) {_THING} (?:to|up|down|at).*|start the vacuum.*|vacuum .+)$", re.I)
_ASK = re.compile(rf"^(?:is|are) {_THING} (?:on|off|open|closed|shut|locked|unlocked)$|^(?:what(?:'s| is)(?: still| left)? on(?: in .+)?|is anything (?:still |left )?on|what lights are on|which lights are on|is the house locked(?: up)?)$", re.I)
# 4.131.0: said only once it's known not to have answered, so they cost nothing the rest of the time.
_ASK_MORE = re.compile(rf"^(?:who(?:'s| is)(?: at)? home|is (?:anyone|anybody|someone) (?:at )?home|is {_THING} (?:at )?home|(?:what(?:'s| is) the temperature|how (?:hot|warm|cold|humid) is it)(?: in(?:side)?(?: .+)?)?|"
                       rf"what(?:'s| is) playing(?: .+)?|(?:is|are) .+ (?:warmer|hotter|colder|cooler) than .+|what(?:'s| is) {_THING} (?:set to|at)|did i (?:leave|lock|close|shut|turn) .+|is {_THING} (?:done|finished|running|charging))$", re.I)
_LIST = re.compile(r"^(?:add|put|take|remove|tick) .+ (?:to|on|onto|off|from) (?:the |my |our )?(?:[\w' \-]+ )?list$", re.I)
_NOT_THE_HOUSE = re.compile(r"\b(?:timers?|alarm|reminders?|schedules?|automations?|guest mode|notifications?|calendar|protocol|when|if|every|tasks?|goals?|server|container|plex)\b", re.I)


def _unreachable(siris: "SirisAI", exc: BaseException) -> bool:
    """It was Home Assistant that didn't answer, and not something else it was asked with."""
    client = getattr(siris, "_home_assistant_client", None)
    if client is None or not isinstance(exc, (httpx.TransportError, httpx.HTTPStatusError)):
        return False
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code not in (502, 503, 504):
        return False
    try:
        return str(exc.request.url).startswith(str(client._client.base_url).rstrip("/"))  # noqa: SLF001
    except RuntimeError:   # no request on it
        return False


def _plain(text: str) -> str:
    from app.cortex import here, spoken

    return spoken.command(here.fill(spoken.tidy(text)))


def looks(siris: "SirisAI", text: str) -> BaseException | None:
    """For something about the house that nothing could make sense of: is that because Home Assistant isn't there?"""
    client = getattr(siris, "_home_assistant_client", None)
    plain = _plain(text)
    if client is None or not siris.settings.quick_commands or _NOT_THE_HOUSE.search(plain) or not (_DO.match(plain) or _ASK.match(plain)):
        return None
    try:
        client.running()
    except httpx.HTTPError as exc:
        return exc
    except Exception:  # noqa: BLE001
        return None
    return None


def silent(siris: "SirisAI") -> BaseException | None:
    """Home Assistant was asked for this very message, and hasn't answered (4.131.0)."""
    said = getattr(getattr(siris, "_home_assistant_client", None), "silent", None)
    return said() if callable(said) else None


def who_is_silent(siris: "SirisAI") -> str | None:
    """What was asked for this message and hasn't answered, by name (4.131.0)."""
    names = patience.names()
    return f"{', '.join(names[:-1])} and {names[-1]}" if len(names) > 1 else names[0] if names else None


def cannot_tell(quiet: str) -> str:
    return f"I can't tell: {quiet} {'aren' if ' and ' in quiet else 'isn'}'t answering. Try again in a few minutes."


def answer(siris: "SirisAI", conversation_id: str, text: str, exc: BaseException) -> str | None:
    from app.cortex import offer
    from app.cortex.quick import QuickPlan

    if not _unreachable(siris, exc):
        return None
    plain = _plain(text)
    if _LIST.match(plain):
        return "Home Assistant isn't answering, so I can't get to its lists now. Try again in a few minutes."
    if _NOT_THE_HOUSE.search(plain):
        return None
    if _ASK.match(plain) or _ASK_MORE.match(plain):
        return "I can't tell: Home Assistant isn't answering. It may be restarting, so try again in a few minutes."
    if not _DO.match(plain) or "home_assistant_call_service" in siris.restricted_tool_names_to_exclude() | siris._guest_hidden_tools():  # noqa: SLF001
        return None
    if siris.tools.get("do_when_back") is None or re.match(r"^unlock\b", plain, re.I):
        return "Home Assistant isn't answering, so I can't do that. It may be restarting."
    offer.make(siris, conversation_id, [QuickPlan("do_when_back", {"request": plain}, None)])
    return "Home Assistant isn't answering, so I can't do that now. It may be restarting. Shall I do it when it's back?"


def waiting(siris: "SirisAI") -> list[dict[str, Any]]:
    return list(siris.state.get(KEY) or [])


def add(siris: "SirisAI", request: str, now: datetime | None = None) -> dict[str, Any]:
    from app.core.user_context import get_current_user_id
    from app.cortex import later

    now, request = now or datetime.now(UTC), " ".join(str(request).split())[:160]
    if not request:
        raise ValueError("Say what to do once Home Assistant is back.")
    with later._lock:  # noqa: SLF001
        items = [e for e in waiting(siris) if e["what"].lower() != request.lower()]
        if len(items) >= MOST:
            raise ValueError(f"There are already {MOST} things waiting for Home Assistant.")
        entry = {"id": (siris.state.get(f"{later.KEY}:last") or 0) + 1, "what": request, "asked": now.isoformat(), "user": get_current_user_id()}
        siris.state.set(f"{later.KEY}:last", entry["id"])
        siris.state.set(KEY, [*items, entry])
    return {"id": entry["id"], "what": request, "message": "Okay, I'll do it as soon as Home Assistant is back, if that's within half an hour, and tell you."}


def _drop(siris: "SirisAI", ids: set[int]) -> None:
    from app.cortex import later

    with later._lock:  # noqa: SLF001
        siris.state.set(KEY, [e for e in waiting(siris) if e["id"] not in ids])


def cancel(siris: "SirisAI", meant: Any) -> list[dict[str, Any]]:
    gone = [e for e in waiting(siris) if meant(e)]
    if gone:
        _drop(siris, {e["id"] for e in gone})
    return gone


def _plan(siris: "SirisAI", request: str) -> list[Any] | None:
    """What it comes to now: only things that need no OK of their own."""
    from app.cortex import later, quick

    planned = quick.plan(siris, request)
    steps = planned.steps if isinstance(planned, later.Several) else [planned] if isinstance(planned, quick.QuickPlan) else None
    if not steps or not all(s.tool in later.SWITCHING for s in steps):
        return None
    if [s for s in steps if s.tool == "home_assistant_call_service" and _silent(siris, s.arguments.get("entity_id"))]:
        return None
    return steps


def _silent(siris: "SirisAI", entity: Any) -> bool:
    client = siris._home_assistant_client  # noqa: SLF001
    return client is not None and isinstance(entity, str) and "." in entity and str((client.get_state_or_none(entity) or {}).get("state")) == "unavailable"


def check(siris: "SirisAI", now: datetime | None = None) -> list[dict[str, Any]]:
    from app.cortex.whenever import _say

    now = now or datetime.now(UTC)
    items = waiting(siris)
    over = [e for e in items if now - datetime.fromisoformat(e["asked"]) > KEEP]
    if over:
        _drop(siris, {e["id"] for e in over})
        for e in over:
            _say(siris, f"away:{e['id']}", f"I didn't {_lower(e['what'])}", "Home Assistant was away for more than half an hour, so I left it.")
    items = [e for e in items if e not in over]
    if not items:
        return []
    client = getattr(siris, "_home_assistant_client", None)
    try:
        if client is None or not client.running():
            return []
    except Exception:  # noqa: BLE001 - still away
        return []
    done = []
    for e in items:
        back = datetime.fromisoformat(e["back"]) if e.get("back") else now
        try:
            steps = _plan(siris, e["what"])
        except Exception as exc:  # noqa: BLE001
            logger.info("Reading what was asked while Home Assistant was away failed: %s", exc)
            steps = None
        if steps is None:
            if now - back < SETTLE:
                _keep_back(siris, e["id"], back)
                continue
            _drop(siris, {e["id"]})
            _say(siris, f"away:{e['id']}", f"I didn't {_lower(e['what'])}", "Home Assistant is back, but I couldn't do that by myself. Ask me again.")
            continue
        _drop(siris, {e["id"]})   # before it's done, so nothing is done twice
        why, said = None, []
        outcome.begin()
        for s in steps:
            try:
                siris.run_tool(s.tool, s.arguments, trigger="later: you asked while Home Assistant was away")
                check = outcome.take(s.tool)
                said.append(outcome.instead(s.reply or "", check) if check is not None else s.reply or "")
            except Exception as exc:  # noqa: BLE001
                from app.core import plain_errors

                why = plain_errors.say(exc, s.tool)
        if why:
            _say(siris, f"away:{e['id']}", f"I didn't {_lower(e['what'])}", why)
        else:
            _say(siris, f"away:{e['id']}", "Home Assistant is back", " ".join(s for s in said if s) or f"Done: {_lower(e['what'])}.", severity="info")
        done.append({"id": e["id"], "what": e["what"], "ok": why is None})
    return done


def _keep_back(siris: "SirisAI", which: int, back: datetime) -> None:
    from app.cortex import later

    with later._lock:  # noqa: SLF001
        siris.state.set(KEY, [{**e, "back": back.isoformat()} if e["id"] == which else e for e in waiting(siris)])


def _lower(text: str) -> str:
    return text[:1].lower() + text[1:]


__all__ = ["add", "answer", "cancel", "check", "waiting"]
