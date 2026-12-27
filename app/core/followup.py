"""Following up an action that didn't take (6.38).

Every tool with a `verify()` (Home Assistant's service calls: lights,
switches, locks, covers, climate...) is checked right after it runs. One
whose check fails is looked at again after FIRST_SECONDS (30): a device
asleep on Zigbee or a slow cover often catches up. If it hasn't, and asking
twice is harmless (a light, a heater: never a garage door or a lock), it's
sent once more, to just the devices that missed it (NEXT_VERSION). At
AGAIN_SECONDS (120) anything still not so is said, in the attention feed and
on your phone. Protocols, schedules and things left for later run through the
same tools, so they're followed up too.

Something newer you asked of the same device ends the follow-up, and so does
someone using the switch on the wall. Kept in memory: a restart drops pending
checks rather than reporting stale ones.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)
FIRST_SECONDS = 30.0
AGAIN_SECONDS = 120.0
MAX_PENDING = 50
AWAY_FOR = 900.0   # Home Assistant itself not answering: wait this long before giving up on the check
TOLD_KEY = "followup:told"
TELL_AGAIN = timedelta(days=7)   # a lamp that's been unplugged for a month isn't news every night; a heater that's still on is
TRIGGER = "followup: it didn't work the first time"
_lock = threading.Lock()
_pending: list[dict[str, Any]] = []


def later(name: str, arguments: dict[str, Any], result: Any, detail: str, trigger: str | None, now: float | None = None,
          missed: tuple[str, ...] = (), pending: bool = False) -> None:
    now = time.monotonic() if now is None else now
    with _lock:
        _pending[:] = [p for p in _pending if not (p["name"] == name and p["arguments"] == arguments)][-(MAX_PENDING - 1):]
        _pending.append({"name": name, "arguments": arguments, "result": result, "detail": detail, "trigger": trigger, "missed": tuple(missed),
                         "moving": pending, "due": now + FIRST_SECONDS, "tries": 0, "since": now, "at": datetime.now(UTC)})


def pending() -> list[dict[str, Any]]:
    with _lock:
        return [dict(p) for p in _pending]


def clear() -> None:
    with _lock:
        _pending.clear()


def devices(arguments: dict[str, Any], result: Any) -> set[str]:
    """What a home command was sent to."""
    found = result if isinstance(result, dict) else {}
    to = found.get("resolved_entity_id") or found.get("player") or arguments.get("entity_id") or []
    if to == "all":
        return {f"{arguments.get('domain')}.*"}
    return {to} if isinstance(to, str) else {str(e) for e in to}


def newer(entities: set[str]) -> None:
    """Something else has just been asked of these devices: what was asked before no longer matters."""
    with _lock:
        kept = []
        for p in _pending:
            left = tuple(e for e in p["missed"] if e not in entities and f"{e.split('.', 1)[0]}.*" not in entities)
            if left or not p["missed"]:
                kept.append({**p, "missed": left})
        _pending[:] = kept


def _what(name: str, arguments: dict[str, Any]) -> str:
    from app.voice.confirmations import describe_call

    try:
        return describe_call(name, arguments)
    except Exception:  # noqa: BLE001
        return name.replace("_", " ")


def _wait(item: dict[str, Any], due: float) -> None:
    item["due"] = due
    with _lock:
        _pending.append(item)


def _once_more(siris: "SirisAI", tool: Any, item: dict[str, Any]) -> str:
    """"sent", "left" (someone has used it since) or "no" (not something to send twice)."""
    again = getattr(tool, "again", None)
    if again is None or not item["missed"]:
        return "no"
    try:
        did, sent = again(item["arguments"], item["missed"], item["at"])
    except Exception as exc:  # noqa: BLE001
        logger.info("Sending %s once more failed: %s", item["name"], exc)
        return "sent"   # it was tried; whether it worked is looked at next
    if did == "sent":
        siris.audit.record(item["name"], sent, result={"sent_again": True}, trigger=TRIGGER)
    return str(did)


def check(siris: "SirisAI", now: float | None = None) -> list[dict[str, Any]]:
    """Re-check the actions that are due; returns the ones given up on (reported)."""
    now = time.monotonic() if now is None else now
    with _lock:
        due = [p for p in _pending if p["due"] <= now]
        _pending[:] = [p for p in _pending if p["due"] > now]
    reported = []
    for item in due:
        tool = siris.tools.get(item["name"])
        if tool is None:
            continue
        try:
            verification = tool.verify(item["arguments"], item["result"])
        except Exception as exc:  # noqa: BLE001 - can't check: say nothing rather than guess
            logger.info("Follow-up of %s couldn't check: %s", item["name"], exc)
            if item["missed"] and now - item["since"] < AWAY_FOR:   # Home Assistant is away: look when it's back
                _wait(item, now + 60)
            continue
        if verification.verified:
            _worked(siris, item, item["missed"])
            continue
        if item["missed"]:
            still = tuple(e for e in verification.missed if e in item["missed"])
            _worked(siris, item, tuple(e for e in item["missed"] if e not in still))
            if not still:
                continue
            item["missed"] = still
        item["tries"] += 1
        if item["tries"] < 2:
            did = _once_more(siris, tool, item)
            if did == "left":
                continue
            item["again"] = did == "sent"
            _wait(item, now + (AGAIN_SECONDS - FIRST_SECONDS))
            continue
        _tell(siris, item, verification.detail)
        reported.append({**item, "detail": verification.detail})
    return reported


def _worked(siris: "SirisAI", item: dict[str, Any], entities: tuple[str, ...]) -> None:
    if entities and not item["moving"]:
        from app.household import missed

        missed.second_go(siris, entities)


def _tell(siris: "SirisAI", item: dict[str, Any], detail: str) -> None:
    what = _what(item["name"], item["arguments"])
    siris.attention.raise_item(
        f"followup:{item['name']}:{hash(str(item['arguments'])) & 0xFFFFFFFF:x}", "alert",
        f"That didn't happen: {what}"[:200], source="followup", severity="attention",
        body=f"{detail} Checked again {int(AGAIN_SECONDS / 60)} minutes later. The device may be offline or "
             f"out of reach. (Asked by {item['trigger'] or 'you'}.)",
    )
    if not item["missed"] or siris.tools.get("notify") is None:
        return
    now = datetime.now(UTC)
    told = {e: at for e, at in (siris.state.get(TOLD_KEY) or {}).items() if now - datetime.fromisoformat(at) < TELL_AGAIN}
    if all(e in told and e.startswith("light.") for e in item["missed"]):
        return
    siris.state.set(TOLD_KEY, {**told, **{e: now.isoformat() for e in item["missed"]}})
    try:
        siris.run_tool("notify", {"title": "That didn't happen", "message": f"{detail}{' I tried twice.' if item.get('again') else ''}"}, trigger="followup: it still hasn't happened")
    except Exception:  # noqa: BLE001 - it's in the feed either way
        logger.info("Couldn't push that something didn't happen", exc_info=True)
