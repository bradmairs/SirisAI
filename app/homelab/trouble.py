"""Downloads that stay stuck, and a NAS that isn't well, told without being asked (NEXT_VERSION).

Looked at every half hour. A stalled download often starts again by itself, so it gets three hours before it's a card,
and one card is all it gets: say "Got it" and that download isn't raised again. More than three stuck at once is one card, because
it's one cause (a full disk, a download program that's off). The NAS is looked at every three hours: a volume that isn't
healthy or is over 90% full, a drive that's failing, wearing out or full of bad sectors, and running too hot. A card goes
away by itself when what it's about does (the NAS's after two good looks, so one that comes and goes is one card), and
trouble that comes back another time is a new card. Failed backups are the security check's (app/skills/builtin/security.py).

What can't be read is never taken for fine: with Radarr off, the cards about its downloads stay as they are.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.hub.attention import ACKNOWLEDGE, action, register_action

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

DOWNLOADS, NAS = "downloads", "nas"   # the sources of the cards
SINCE_KEY = "downloads:stuck"   # {download: when it was first seen stuck}
NAS_KEY = "nas:looked"
NAS_SEEN = "nas:wrong"   # {what: {"since", "last", "said", "severity"}}
_CLEARED = "It isn't stuck any more"
PATIENCE = timedelta(hours=3)
NAS_EVERY = timedelta(hours=3)
MANY = 3
FULL = 0.9
_WELL = ("normal", "healthy", "ok", "safe", "not_use", "background", "scrubbing", "online")   # a spare drive, or a check going on, is no trouble
_AS_GOOD, _BY_HAND = "as good or better", "by hand"


def again(problem: str) -> bool:
    """Another copy is worth looking for. Not when the one that's here is as good, or it only needs a person."""
    return _AS_GOOD not in problem and _BY_HAND not in problem


def _name(row: dict[str, Any]) -> str:
    return str(row.get("name") or str(row.get("id") or "a drive").replace("_", " "))


def nas_wrong(found: dict[str, Any]) -> list[dict[str, str]]:
    """[{"what": "drive"..., "said": "Drive 2 has too many bad sectors", "severity"}] for one look at the NAS."""
    out = []
    storage = found.get("storage") or {}
    for d in [*(storage.get("volumes") or []), *(storage.get("disks") or [])]:
        status = str(d.get("status") or "").lower()
        if status and status not in _WELL:
            out.append({"what": f"status:{d.get('id')}", "said": f"{_name(d)} says {d['status']}", "severity": "urgent" if re.search(r"crash|degrad|fail|crit", status) else "attention"})
    for d in storage.get("disks") or []:
        if d.get("bad_sectors") or d.get("worn_out"):
            out.append({"what": f"drive:{d.get('id')}", "said": f"{_name(d)} {'has too many bad sectors' if d.get('bad_sectors') else 'is nearly worn out'}", "severity": "attention"})
    for v in storage.get("volumes") or []:
        try:
            used = float(v["size"]["used"]) / float(v["size"]["total"])
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            continue
        if used > FULL:
            out.append({"what": f"full:{v.get('id')}", "said": f"{_name(v)} is over 90% full", "severity": "attention"})
    if (found.get("system") or {}).get("too_hot"):
        out.append({"what": "hot", "said": "it's running too hot", "severity": "attention"})
    return out


def _queues(siris: "SirisAI") -> tuple[list[dict[str, Any]], bool]:
    """Every download, one row each, and whether everything that's set up answered."""
    from app.cortex.screens import loads

    rows, heard = [], True
    for app in ("radarr", "sonarr"):
        client = getattr(siris.tools.get(f"{app}_queue"), "_client", None)
        if client is None:
            continue
        try:
            rows += loads([{**r, "from": app} for r in client.queue()])
        except Exception:  # noqa: BLE001 - it's off, say: nothing is known about its downloads
            logger.info("%s didn't say what's downloading", app, exc_info=True)
            heard = False
    return rows, heard


def _key(row: dict[str, Any]) -> str:
    return f"{row['from']}:{row.get('download_id') or row.get('id')}"


def overdue(siris: "SirisAI", rows: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """The ones that have been stuck for a while, as far as has been noted."""
    since = siris.state.get(SINCE_KEY) or {}
    return [r for r in rows if r.get("problem") and (at := since.get(_key(r))) and now - datetime.fromisoformat(at) >= PATIENCE]


def _answered(siris: "SirisAI") -> set[str]:
    """The downloads a card was answered for. One that only started again by itself may be told about again."""
    from sqlalchemy import select

    from app.db.models import AttentionItem

    with siris.attention._session_factory() as session:  # noqa: SLF001
        rows = session.execute(select(AttentionItem.key, AttentionItem.outcome).where(AttentionItem.source == DOWNLOADS, AttentionItem.status.in_(("done", "dismissed")))).all()
    return {str(key).rpartition("@")[0] for key, outcome in rows if outcome != _CLEARED and "@" in str(key)}


def downloads(siris: "SirisAI", now: datetime) -> list[dict[str, Any]]:
    rows, heard = _queues(siris)
    since = dict(siris.state.get(SINCE_KEY) or {})
    stuck = {_key(r) for r in rows if r.get("problem")}
    kept = {k: at for k, at in since.items() if k in stuck or not heard} | {k: now.isoformat() for k in stuck if k not in since}
    if kept != since:
        siris.state.set(SINCE_KEY, kept)
    if not heard:
        return []
    late = overdue(siris, rows, now)
    done_with = _answered(siris) if late else set()
    if len(late) > MANY:
        lines = "\n".join(f"{r['called']}: {r['problem']}" for r in late[:12])
        cards = [{"key": f"downloads:many:{min(kept[_key(r)] for r in late)[:10]}", "kind": "alert", "title": f"{len(late)} downloads are stuck", "severity": "attention",
                  "body": f"{lines}\n\nThat many at once is usually one thing: the download program is off, or a disk is full.", "actions": [ACKNOWLEDGE]}]
    else:
        cards = []
        for r in late:
            if f"downloads:{_key(r)}" in done_with:
                continue
            find = again(r["problem"])
            hand = _BY_HAND in r["problem"]
            cards.append({
                "key": f"downloads:{_key(r)}@{kept[_key(r)][:16]}", "kind": "alert", "severity": "attention", "title": f"The download of {r['called']} is stuck",
                "body": f"{r['problem'][:1].upper()}{r['problem'][1:]}." + (f" Open {r['from'].capitalize()}'s Activity page to do that." if hand else ""),
                "actions": [ACKNOWLEDGE] if hand else [action("clear", "Find another copy" if find else "Remove it", "primary",
                                                               confirm=f"Remove the download of {r['called']}{' and look for another copy' if find else ''}?"), action("acknowledge", "Got it")],
                "payload": {"tool": f"{r['from']}_remove_queue_item", "arguments": {"queue_id": r.get("id"), "blocklist": find, "name": r["called"]}},
            })
    siris.attention.sync(DOWNLOADS, cards, outcome=_CLEARED)
    return late


def nas(siris: "SirisAI", now: datetime) -> list[dict[str, str]] | None:
    """None when it wasn't time, or it didn't answer."""
    tool = siris.tools.get("synology_get_status")
    last = siris.state.get(NAS_KEY)
    if tool is None or last and now - datetime.fromisoformat(last) < NAS_EVERY:
        return None
    siris.state.set(NAS_KEY, now.isoformat())
    try:
        wrong = nas_wrong(tool.run())
    except Exception:  # noqa: BLE001 - off or not letting it in: the service checks and the backup check say so
        logger.info("The NAS couldn't be looked at", exc_info=True)
        return None
    advice = {"full": "Free some space, or it will stop taking new files and backups.", "hot": "Check its fans and that nothing blocks the air around it.",
              "drive": "Copy anything that's only there, and plan to replace that drive.", "status": "Open Storage Manager on the NAS to see what it wants."}
    seen = {k: v for k, v in (siris.state.get(NAS_SEEN) or {}).items() if now - datetime.fromisoformat(v["last"]) < 2 * NAS_EVERY}
    for w in wrong:
        seen[w["what"]] = {"since": (seen.get(w["what"]) or {}).get("since") or now.isoformat(), "last": now.isoformat(), "said": w["said"], "severity": w["severity"]}
    siris.state.set(NAS_SEEN, seen)
    siris.attention.sync(NAS, [{"key": f"nas:{what}@{v['since'][:16]}", "kind": "alert", "title": f"NAS: {v['said']}", "severity": v["severity"],
                                "body": advice[what.split(":")[0]], "actions": [ACKNOWLEDGE]} for what, v in seen.items()], outcome="It's fine again")
    return wrong


def check(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    out: dict[str, Any] = {}
    if siris.tools.get("radarr_queue") is not None or siris.tools.get("sonarr_queue") is not None:
        out["stuck"] = [r["called"] for r in downloads(siris, now)]
    if (wrong := nas(siris, now)) is not None:
        out["nas"] = [w["said"] for w in wrong]
    return out


def _clear(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
    result = siris.run_tool(payload["tool"], payload["arguments"], confirmed=True, trigger=trigger)
    return result, "Removed" + (", and another copy is being looked for" if payload["arguments"].get("blocklist") else "")


register_action(DOWNLOADS, "clear", _clear)
