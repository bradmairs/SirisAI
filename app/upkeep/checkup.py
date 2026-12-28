"""One answer to "is anything wrong?" (4.118.0).

"Any problems?" read the inbox, "is anything broken?" the server, "what isn't responding?" Home Assistant, so with Pi-hole
stopped one said "nothing needs you" and another named it. This looks at all of it at once: what's waiting for you, the
internet, the server and its containers, your other servers, the services SirisAI uses, the things in the house and the
backups. Each part has a few seconds and is said to be unchecked when it doesn't answer, never to be fine.
"""

from __future__ import annotations

import contextvars
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from app.core import clock

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

LONGEST = 12.0   # seconds, for all of them together
Found = tuple[list[str], str]   # (what's wrong, what to say when nothing is)
_STOPPED = re.compile(r"^Container '(?P<name>[^']+)' is (?P<how>\w+)")


def _allowed(siris: "SirisAI", tool: str, hidden: set[str]) -> bool:
    return siris.tools.get(tool) is not None and tool not in hidden


def _n(n: int, one: str) -> str:
    return f"{n} {one}{'' if n == 1 else 's'}"


def _internet(siris: "SirisAI") -> Found:
    from app.homelab import internet

    found = internet.summary(siris, 1)
    if since := found["down_now_since"]:
        at = datetime.fromisoformat(since).astimezone(clock.get_zone(siris.settings.timezone))
        return [f"the internet has been down since {at:%-I:%M %p}".replace("AM", "am").replace("PM", "pm")], ""
    if not internet.targets(siris):
        return [], ""   # nothing to look with: it isn't said to be fine
    if not internet.online(siris):
        return ["the internet isn't answering"], ""
    if found["drops"] >= 3:
        return [f"the internet dropped out {found['drops']} times in the last day"], ""
    return [], "the internet"


def _server(siris: "SirisAI") -> Found:
    skill = siris.tools.get("server_health_check")
    found = skill.run()   # type: ignore[union-attr]
    wrong = []
    for warning in found.get("warnings") or []:
        m = _STOPPED.match(str(warning))
        wrong.append(f"{m.group('name')} {'keeps restarting' if m.group('how') == 'restarting' else 'has stopped'}" if m and " is running as " not in str(warning) else str(warning).rstrip("."))
    boxes = [c for c in found.get("docker_containers") or [] if isinstance(c, dict)]
    wrong += [f"{str((c.get('names') or [c.get('id')])[0]).lstrip('/')} is running but fails its own health check" for c in boxes if "unhealthy" in str(c.get("status") or "").lower()]
    going = sum(c.get("state") == "running" for c in boxes)
    return wrong, "the server" + (f" and its {_n(going, 'container')}" if going else "")


def _machines(siris: "SirisAI") -> Found:
    found = siris.tools.get("ssh_server_health").run()   # type: ignore[union-attr]
    rows = [r for r in (found if isinstance(found, list) else found.get("servers") or [found]) if isinstance(r, dict)]
    wrong = []
    for r in rows:
        name = r.get("server") or "a server"
        if r.get("error"):
            wrong.append(f"{name} isn't answering")
        elif r.get("warnings"):
            wrong.append(f"{name}: {', '.join(str(w) for w in r['warnings'][:3])}")
    return wrong, _n(len(rows), "server") if rows else ""


def _services(siris: "SirisAI") -> Found:
    from app.core.health import check_integrations

    rows = check_integrations(siris.settings, timeout=3.0, second_brain=siris.second_brain)
    return [f"I can't reach {r['name']}" for r in rows if not r["ok"]], f"the {_n(len(rows), 'service')} I use" if rows else ""


def _things(siris: "SirisAI") -> Found:
    from app.cortex import clarify, worked

    states = [s for s in clarify.states(siris) if s["entity_id"].split(".", 1)[0] in worked._CONTROLLED]  # noqa: SLF001
    if not states:
        return [], ""
    gone = sorted({clarify.label(s) for s in clarify.one_each([s for s in states if s.get("state") == "unavailable"])}, key=str.lower)
    if len(gone) > 4:
        return [f"{len(gone)} things in the house aren't responding, such as the {gone[0]} and the {gone[1]}"], ""
    return [f"the {name} isn't responding" for name in gone], "everything in the house"


def _backups(siris: "SirisAI") -> Found:
    most = siris.settings.server_backup_max_age_hours or 48
    found = siris.tools.get("server_backups_check").run()   # type: ignore[union-attr]
    wrong = [f"I couldn't check the {name} backup" if r.get("error") else f"the {name} backup is {round(r['hours_old'] / 24)} days old" if r["hours_old"] >= 48 else f"the {name} backup is {round(r['hours_old'])} hours old"
             for name, r in found.items() if r.get("error") or r["hours_old"] > most]
    return wrong, "the backups" if found else ""


def _nas(siris: "SirisAI") -> Found:
    from app.homelab import trouble
    from app.security import backups

    found = siris.tools.get("synology_get_status").run()   # type: ignore[union-attr]
    wrong = [f"on the NAS, {w['said']}" for w in trouble.nas_wrong(found)]
    zone = clock.get_zone(siris.settings.timezone)
    rows = backups.evaluate(found.get("backup_tasks") or [], datetime.now(zone), siris.settings.backup_max_age_hours, zone)
    wrong += [f"the NAS backup {r['name']} needs a look ({r['problem']})" for r in rows if not r["ok"]]
    if found.get("backups_unread"):
        wrong.append("I can't see the NAS's backups")
    return wrong, "the NAS" + (" and its backups" if rows else "")


def _downloads(siris: "SirisAI") -> Found:
    from app.homelab import trouble

    rows, heard = trouble._queues(siris)  # noqa: SLF001
    late = trouble.overdue(siris, rows, datetime.now(UTC))
    if len(late) > trouble.MANY:
        return [f"{len(late)} downloads are stuck"], ""
    return [f"the download of {r['called']} is stuck ({r['problem']})" for r in late], "the downloads" if heard and rows else ""


def _waiting(siris: "SirisAI") -> list[str]:
    """What's in the inbox as a warning, not as something to read."""
    return [str(i["title"]).rstrip(". ") for i in siris.attention.list("open", limit=100) if i.get("kind") != "progress" and i.get("severity") in ("attention", "urgent")]


def look(siris: "SirisAI", longest: float = LONGEST) -> dict[str, Any]:
    """{"wrong": [...], "waiting": [...], "fine": [...], "unchecked": [...]}."""
    hidden = siris.restricted_tool_names_to_exclude() | siris._guest_hidden_tools()  # noqa: SLF001
    parts: list[tuple[str, Any]] = [("the internet", _internet)]
    if _allowed(siris, "server_health_check", hidden):
        parts.append(("the server", _server))
    if _allowed(siris, "ssh_server_health", hidden):
        parts.append(("your other servers", _machines))
    parts.append(("the services I use", _services))
    if getattr(siris, "_home_assistant_client", None) is not None:
        parts.append(("the house", _things))
    if siris.settings.server_backups and _allowed(siris, "server_backups_check", hidden):
        parts.append(("the backups", _backups))

    if _allowed(siris, "synology_get_status", hidden):
        parts.append(("the NAS", _nas))
    if _allowed(siris, "radarr_queue", hidden) or _allowed(siris, "sonarr_queue", hidden):
        parts.append(("the downloads", _downloads))

    pool = ThreadPoolExecutor(max_workers=len(parts), thread_name_prefix="checkup")
    began = time.monotonic()
    jobs = [(name, pool.submit(contextvars.copy_context().run, check, siris)) for name, check in parts]
    wait([job for _, job in jobs], timeout=longest)
    pool.shutdown(wait=False, cancel_futures=True)   # one that hangs isn't waited for
    out: dict[str, Any] = {"wrong": [], "waiting": [], "fine": [], "unchecked": []}
    for name, job in jobs:
        try:
            wrong, fine = job.result(timeout=0)
        except Exception:  # noqa: BLE001 - said as unchecked
            logger.info("The checkup couldn't look at %s", name, exc_info=True)
            out["unchecked"].append(name)
            continue
        out["wrong"] += [w for w in wrong if w not in out["wrong"]]
        if fine and not wrong:
            out["fine"].append(fine)
    named = " ".join(out["wrong"]).lower()
    # A card about something just named says it twice.
    out["waiting"] = [t for t in _waiting(siris) if not any(w in named for w in re.findall(r"[a-z0-9][a-z0-9\-_]{4,}", t.lower()) if w not in _PLAIN)]
    out["seconds"] = round(time.monotonic() - began, 1)
    return out


_PLAIN = frozenset("container server servers download downloads stuck internet stopped running house things backup backups isn't responding restarting exited unhealthy percent usage memory about after since there these which would could still every".split())


__all__ = ["look"]
