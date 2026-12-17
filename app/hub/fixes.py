"""Fix it (4.37.0): a problem in the feed offers to fix itself, not just "Got it".

Brad's Needs You cards said what broke ("Engineering Reviewer is degraded: ollama unavailable", "tool choice got
worse ... ConnectError") and offered only Got it, so every fix meant opening a terminal. Now a card about a problem
SirisAI knows how to look at gets **Fix it**:

- **A service that isn't answering** (any integration rediscovery knows: Ollama, Home Assistant, Plex, Hermes...,
  named in the card, or the chat model behind a ConnectError): check whether it answers now; if not, restart its
  container (stopped or not) and wait for it to answer; if it still doesn't, look for it at a new address on this
  server (app/upkeep/rediscover.py), switching when it's the same service here and otherwise offering the address.
- **A watched container that's down** (self-healing gave up): restart it and check it stays up.

Each try says what it did, step by step. Fixed: the card closes with what fixed it, and anything that depended on the
service runs again (the tool-choice check). Not fixed: the card stays, with what was tried and the last log lines,
and **Ask SirisAI** (SirisOS opens a chat with the problem, where SirisAI can look further with its tools, each risky
step asking first).

A card with no recipe gets **Ask SirisAI** straight away. SirisOS's own cards (an app down or degraded) are fixed
through POST /siris/hub/v1/fix, the same recipes.

The tap is the approval: a restart from Fix it runs confirmed, under a trigger naming the card, so it's in the audit
log. A restart is tried at most FIX_BUDGET times a day per container (known_fixes' ledger), so a container in a crash
loop isn't restarted forever.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Callable

from app.hub.attention import action

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

SETTLE_SECONDS = 30.0
FIX_BUDGET = 4  # restarts a day per container from Fix it

# Words that point at a service beyond its own name (the chat model is Ollama's).
ALIASES: dict[str, tuple[str, ...]] = {
    "Ollama": ("ollama", "chat model", "llm", "language model", "tool choice", "tool-choice"),
    "Home Assistant": ("home assistant", "homeassistant", "hass"),
}
_BROKEN = re.compile(r"\b(down|degraded|unavailable|unreachable|not answering|isn't answering|doesn't answer|connecterror|"
                     r"connection (?:refused|reset|error)|timed? ?out|timeout|failed|failing|stopped|crash|exited|unhealthy|"
                     r"got worse|can't reach|couldn't reach|no response)\b", re.I)


def _fields() -> dict[str, tuple[str, tuple[str, ...]]]:
    from app.upkeep.rediscover import FIELDS

    return FIELDS


def service_in(text: str, chat_on_ollama: bool = True) -> str | None:
    """The integration a card is about ("Ollama" for "ollama unavailable", or for the chat model when it runs on
    Ollama)."""
    low = text.lower()
    for name, (_, words) in _fields().items():
        aliases = ALIASES.get(name, ()) if (name != "Ollama" or chat_on_ollama) else ()
        if name.lower() in low or any(re.search(rf"\b{re.escape(w)}\b", low) for w in (*words, *aliases)):
            return name
    return None


def container_in(siris: "SirisAI", text: str) -> str | None:
    """A container named in the card ("SirisAI: plex needs you", "watched container 'plex' is down")."""
    found = containers_in(siris, text)
    return found[0] if found else None


def containers_in(siris: "SirisAI", text: str) -> list[str]:
    """4.48.1: every container the card names, longest name first then in the card's order. A health check lists each
    exited container on one card ("Container 'radarr' is exited; Container 'sonarr' is exited"), and Fix it restarted
    only the first it found: the card closed as fixed and came back at the next check for the others."""
    docker = getattr(siris, "_docker_client", None)
    if docker is None:
        return []
    try:
        names = [c["name"] for c in docker.addresses()]
    except Exception:  # noqa: BLE001
        return []
    low = text.lower()
    hits: list[tuple[int, str]] = []
    for n in sorted(names, key=len, reverse=True):
        m = re.search(rf"(?<![\w-]){re.escape(n.lower())}(?![\w-])", low) if len(n) > 2 else None
        if m and n not in (h for _, h in hits):
            hits.append((m.start(), n))
    return [n for _, n in sorted(hits)]


def plan_for(siris: "SirisAI", title: str, body: str) -> dict[str, Any] | None:
    """What Fix it would do for a card, or None when it isn't about something broken SirisAI can look at."""
    text = f"{title}\n{body}"
    if not _BROKEN.search(text):
        return None
    on_ollama = siris.settings.llm_provider == "ollama"
    # 4.45.0: what the title names comes first, then the body. Before, a service named anywhere beat a container, so
    # a card about Homarr that mentioned Obsidian in passing offered to fix Obsidian.
    # 4.45.0 also: a line that says what failed ("Rolled back or failed: homarr") comes before the rest of the body,
    # which can list services that are fine ("Updated: mealie, obsidian").
    failing = "\n".join(line for line in body.splitlines() if _BROKEN.search(line))
    # 4.48.1: a health check's "Container 'radarr' is exited; Container 'sonarr' is exited" is about those containers,
    # every one of them. Radarr and Sonarr are services too, so it was taken as "fix Radarr": one restarted, the card
    # closed as fixed, and it came back at the next check for the rest.
    named = [m.group(1) for m in EXITED.finditer(body)]
    if named:
        known = {n.lower(): n for n in containers_in(siris, body)}
        containers = list(dict.fromkeys(known[n.lower()] for n in named if n.lower() in known))
        if len(containers) > 1:
            return {"container": containers[0], "containers": containers,
                    "says": f"Restart {_and(containers)} and check they stay up."}
        if containers:
            return {"container": containers[0], "says": f"Restart {containers[0]} and check it stays up."}
    for part in (title, failing, body):
        service = service_in(part, on_ollama)
        if service:
            return {"service": service, "says": f"Check {service}, restart it if it isn't answering, and look for it at a new address if that doesn't work."}
        containers = containers_in(siris, part)
        if len(containers) > 1:
            return {"container": containers[0], "containers": containers,
                    "says": f"Restart {_and(containers)} and check they stay up."}
        if containers:
            return {"container": containers[0], "says": f"Restart {containers[0]} and check it stays up."}
    return None


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


EXITED = re.compile(r"container '([^']+)' is (?:exited|dead|stopped)", re.I)


def actions_for(siris: "SirisAI", title: str, body: str, kind: str) -> list[dict[str, Any]] | None:
    """Fix it (or Ask SirisAI) and Got it for a problem card; None to leave its actions as they are."""
    if kind not in ("alert", "notice"):
        return None
    plan = plan_for(siris, title, body)
    if plan:
        out = [action("fix", "Fix it", "primary", confirm=plan["says"]), action("acknowledge", "Got it")]
        if "container" in plan and EXITED.search(body):
            # 4.48.1: a container stopped on purpose comes back in every health check; one tap stops tracking it.
            names = plan.get("containers") or [plan["container"]]
            out.insert(1, action("untrack", "Stop tracking " + ("them" if len(names) > 1 else "it"),
                                 confirm=f"Stop watching {_and(names)}: no more warnings, restarts or updates for "
                                         + ("them" if len(names) > 1 else "it") + ". Say \"track " + names[0] + "\" to undo."))
        return out
    if kind == "alert" and _BROKEN.search(f"{title}\n{body}"):
        return [action("ask", "Ask SirisAI", "primary"), action("acknowledge", "Got it")]
    return None


def ask_prompt(title: str, body: str) -> str:
    return (f"Something needs fixing: \"{title}\". {body.strip()[:600]}\n\nFind out what's wrong with your tools and fix it; "
            "ask me before anything risky.")


# -- doing it --------------------------------------------------------------------------------------------------------


def _wait(check: Callable[[], bool], seconds: float) -> bool:
    end = time.monotonic() + seconds
    while True:
        if check():
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(1.5)


def _budget_ok(siris: "SirisAI", container: str) -> bool:
    from app.upkeep import known_fixes

    what = f"fix-it:{container}"
    now = datetime.now(UTC)
    if known_fixes._tries(siris, what, known_fixes.timedelta(days=1), now) >= FIX_BUDGET:  # noqa: SLF001
        return False
    known_fixes._record(siris, what, now)  # noqa: SLF001
    return True


def _restart(siris: "SirisAI", container: str, trigger: str, steps: list[str]) -> bool:
    if not _budget_ok(siris, container):
        steps.append(f"{container} has been restarted {FIX_BUDGET} times today from Fix it, so it wasn't restarted again")
        return False
    try:
        siris.run_tool("docker_restart_container", {"container": container}, confirmed=True, trigger=trigger)
    except Exception as exc:  # noqa: BLE001
        steps.append(f"restarting {container} failed: {str(exc)[:160]}")
        return False
    steps.append(f"restarted {container}")
    return True


def _logs(siris: "SirisAI", container: str, trigger: str) -> str:
    try:
        out = siris.run_tool("docker_get_container_logs", {"container": container, "tail": 8}, trigger=trigger)
    except Exception:  # noqa: BLE001
        return ""
    lines = out.get("lines", []) if isinstance(out, dict) else str(out).splitlines()
    return "\n".join(lines[-8:])


def fix_service(siris: "SirisAI", service: str, trigger: str, settle: float | None = None) -> dict[str, Any]:
    settle = SETTLE_SECONDS if settle is None else settle
    from app.upkeep import rediscover

    field, words = _fields()[service]
    url = getattr(siris.settings, field, "") or ""
    steps: list[str] = []
    if not url:
        return {"fixed": False, "steps": [f"{service} isn't set up in SirisAI"], "message": f"{service} isn't set up in SirisAI, so there's nothing to restart."}
    answers = lambda: rediscover._answers(url)  # noqa: E731, SLF001
    if answers():
        return {"fixed": True, "steps": [f"{service} answers at {url}"], "message": f"{service} answers again at {url}: it was a passing outage."}
    steps.append(f"{service} doesn't answer at {url}")
    docker = getattr(siris, "_docker_client", None)
    containers: list[dict[str, Any]] = []
    if docker is not None:
        try:
            containers = docker.addresses()
        except Exception:  # noqa: BLE001
            steps.append("couldn't list the containers")
    found = rediscover._matching(containers, words)  # noqa: SLF001
    logs = ""
    if found:
        name = found[0]["name"]
        if _restart(siris, name, trigger, steps):
            if _wait(answers, settle):
                steps.append(f"{service} answers again")
                return {"fixed": True, "steps": steps, "message": f"{service} wasn't answering. Restarted {name}, and it answers again."}
            steps.append(f"{service} still doesn't answer after the restart")
            logs = _logs(siris, name, trigger)
    elif docker is not None:
        steps.append(f"no {service} container on this server (it may run on another machine)")
    try:
        result = rediscover.check(siris)
    except Exception as exc:  # noqa: BLE001
        result = {}
        steps.append(f"looking for it elsewhere failed: {str(exc)[:120]}")
    moved = next((m for m in result.get("moved", []) if m["name"] == service), None)
    if moved and moved.get("switched"):
        steps.append(f"found it at {moved['new']} and switched to it")
        return {"fixed": True, "steps": steps, "message": f"{service} had moved: it answers at {moved['new']}, and SirisAI uses that now."}
    if moved:
        steps.append(f"it answers at {moved['new']}: a card asks to switch")
        return {"fixed": False, "steps": steps, "message": f"{service} answers at {moved['new']}. Tap Use it on the \"{service} seems to have moved\" card to switch."}
    if answers():
        steps.append(f"{service} answers again")
        return {"fixed": True, "steps": steps, "message": f"{service} answers again."}
    message = f"Tried: {'; '.join(steps)}. It still isn't answering."
    if logs:
        message += f"\nLast log lines:\n{logs}"
    return {"fixed": False, "steps": steps, "message": message}


def fix_container(siris: "SirisAI", container: str, trigger: str) -> dict[str, Any]:
    from app.remediation.runner import _still_up_after_settling

    steps: list[str] = []
    if not _restart(siris, container, trigger, steps):
        return {"fixed": False, "steps": steps, "message": f"Tried: {'; '.join(steps)}."}
    try:
        up, detail = _still_up_after_settling(siris, container)
    except Exception as exc:  # noqa: BLE001
        up, detail = False, str(exc)[:160]
    steps.append(f"after settling: {detail}")
    if up:
        return {"fixed": True, "steps": steps, "message": f"Restarted {container}; it's running ({detail})."}
    logs = _logs(siris, container, trigger)
    return {"fixed": False, "steps": steps, "message": f"Restarted {container}, but it's {detail}." + (f"\nLast log lines:\n{logs}" if logs else "")}


def fix_containers(siris: "SirisAI", names: list[str], trigger: str) -> dict[str, Any]:
    """4.48.1: each container on the card; fixed only when every one of them is running."""
    results = [(n, fix_container(siris, n, trigger)) for n in names]
    steps = [step for _, r in results for step in r["steps"]]
    bad = [n for n, r in results if not r["fixed"]]
    if not bad:
        return {"fixed": True, "steps": steps, "message": f"Restarted {_and(names)}; all running."}
    good = [n for n in names if n not in bad]
    message = (f"Restarted {_and(good)}; they're running. " if good else "") + " ".join(r["message"] for n, r in results if n in bad)
    return {"fixed": False, "steps": steps, "message": message.strip()}


def fix(siris: "SirisAI", title: str, body: str, trigger: str) -> dict[str, Any]:
    """Try the fix for a problem; {fixed, steps, message, ask?}."""
    plan = plan_for(siris, title, body)
    if plan is None:
        return {"fixed": False, "steps": [], "message": "SirisAI doesn't know a fix for this one yet.", "ask": ask_prompt(title, body)}
    if "service" in plan:
        out = fix_service(siris, plan["service"], trigger)
    elif len(plan.get("containers") or []) > 1:
        out = fix_containers(siris, plan["containers"], trigger)
    else:
        out = fix_container(siris, plan["container"], trigger)
    remember(siris, plan, out)
    if out["fixed"]:
        _after(siris, plan, title)
    else:
        out["ask"] = ask_prompt(title, f"{body}\n\nAlready tried: {'; '.join(out['steps'])}.")
    return out


def _after(siris: "SirisAI", plan: dict[str, Any], title: str) -> None:
    """Run again what the outage spoiled: the tool-choice check, after the chat model is back."""
    if plan.get("service") == "Ollama" and "tool choice" in title.lower():
        def rerun() -> None:
            try:
                from app.evals import tool_choice

                tool_choice.run_and_record(siris, notify=True)
            except Exception:  # noqa: BLE001
                logger.warning("Re-running the tool-choice check after a fix failed", exc_info=True)

        threading.Thread(target=rerun, name="fix-it-recheck", daemon=True).start()


# -- the feed's actions ------------------------------------------------------------------------------------------------


def act(siris: "SirisAI", item: dict[str, Any], item_id: int, action_id: str, trigger: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Fix it / Ask SirisAI on a feed card. Fixed: closed with what fixed it. Not fixed: kept open, saying what was
    tried, with Ask SirisAI. Ask SirisAI leaves the card open and gives SirisOS the question to open a chat with."""
    if action_id == "ask":
        return item, {"ask": ask_prompt(item["title"], item["body"]), "message": "Opening a chat with SirisAI about this."}
    if action_id == "untrack":
        from app.homelab import tracking

        plan = plan_for(siris, item["title"], item["body"]) or {}
        names = plan.get("containers") or ([plan["container"]] if plan.get("container") else [])
        if not names:
            return item, {"fixed": False, "message": "Couldn't tell which container this is about."}
        for n in names:
            tracking.stop(siris, "container", n, why="Stop tracking on a health warning")
        message = f"Stopped tracking {_and(names)}."
        closed = siris.attention.close(item_id, "done", message)
        return closed or item, {"fixed": True, "steps": [message], "message": message}
    out = fix(siris, item["title"], item["body"], trigger)
    try:
        from app.upkeep import week_review

        week_review.log(siris, "fixed" if out["fixed"] else "unfixed", f"Fix it: {item['title']}")
    except Exception:  # noqa: BLE001
        pass
    if out["fixed"]:
        closed = siris.attention.close(item_id, "done", f"Fixed: {out['message']}")
        return closed or item, out
    tried = f"{item['body']}\n\nFix it tried ({datetime.now(UTC):%H:%M} UTC): {out['message']}".strip()
    payload = siris.attention._payload(item_id)  # noqa: SLF001
    kept = siris.attention.raise_item(item["key"], item["kind"], item["title"], source=item["source"], severity=item["severity"],
                                      body=tried[-2000:], link=item.get("link"), payload=payload,
                                      actions=[action("ask", "Ask SirisAI", "primary"), action("fix", "Try again"), action("acknowledge", "Got it")])
    return kept or item, out


# -- 4.38.0: Fix it learns ---------------------------------------------------------------------------------------------
#
# A fix that worked is remembered against what it fixed ("Ollama: restarted ollama"). The next card about the same
# thing is fixed by itself, straight away, within a budget (AUTO_BUDGET a day per thing, and only with
# SIRISAI_AUTO_FIX_KNOWN on), and a quiet card says it was. When the same thing needs fixing KEEPS_HAPPENING times in a
# week, a card says so, once a week, with the likely cause read from its logs.

LEARNED_KEY = "fix_it:learned"   # {target: {"fixes": [iso...], "how": str, "logs": [str...]}}
AUTO_BUDGET = 3
KEEPS_HAPPENING = 3

CAUSES = (
    (re.compile(r"out of memory|oom|killed|cannot allocate", re.I), "it runs out of memory: give the container more, or load a smaller model"),
    (re.compile(r"no space left|disk full|enospc", re.I), "the disk is full: free some space on the server"),
    (re.compile(r"address already in use|bind:", re.I), "something else holds its port: another copy may be running"),
    (re.compile(r"cuda|gpu|nvidia|driver", re.I), "the GPU or its driver: check nvidia-smi on the server"),
    (re.compile(r"permission denied", re.I), "it can't read or write its files: check the volume's permissions"),
    (re.compile(r"timed? ?out|connection refused|name or service not known|no route", re.I), "it can't reach something it needs on the network"),
)


def target_of(plan: dict[str, Any]) -> str:
    return plan.get("service") or plan.get("container") or ""


def learned(siris: "SirisAI") -> dict[str, Any]:
    return dict(siris.state.get(LEARNED_KEY) or {})


def remember(siris: "SirisAI", plan: dict[str, Any], out: dict[str, Any], now: datetime | None = None) -> None:
    """Keep what fixed it (and the logs of a try that didn't, for the likely cause)."""
    target = target_of(plan)
    if not target:
        return
    now = now or datetime.now(UTC)
    doc = learned(siris)
    entry = dict(doc.get(target) or {"fixes": [], "how": "", "logs": []})
    week_ago = (now - timedelta(days=7)).isoformat()
    if out.get("fixed"):
        entry["fixes"] = [t for t in entry.get("fixes", []) if t >= week_ago] + [now.isoformat()]
        entry["how"] = "; ".join(out.get("steps") or [])[:300]
    tail = (out.get("message") or "").split("Last log lines:", 1)
    if len(tail) == 2:
        entry["logs"] = [*entry.get("logs", []), tail[1].strip()[-600:]][-5:]
    doc[target] = entry
    siris.state.set(LEARNED_KEY, doc)
    if out.get("fixed") and len(entry["fixes"]) >= KEEPS_HAPPENING:
        _keeps_happening(siris, target, entry, now)


def likely_cause(logs: list[str]) -> str | None:
    text = "\n".join(logs)
    return next((why for pattern, why in CAUSES if pattern.search(text)), None)


def _keeps_happening(siris: "SirisAI", target: str, entry: dict[str, Any], now: datetime) -> None:
    from app.upkeep.alerts import raise_alert

    week = now.strftime("%G-W%V")
    cause = likely_cause(entry.get("logs") or [])
    body = (f"{target} needed fixing {len(entry['fixes'])} times in the last week ({entry.get('how') or 'restarted'}). "
            + (f"Likely cause: {cause}." if cause else "Its logs don't say why; Ask SirisAI to look at them with you."))
    try:
        siris.attention.raise_item(f"fix_it:keeps:{target}:{week}", "alert", f"{target} keeps breaking", source="upkeep", severity="attention",
                                   body=body, actions=[action("ask", "Ask SirisAI", "primary"), action("acknowledge", "Got it")], reopen=False)
    except Exception:  # noqa: BLE001
        raise_alert(siris, f"fix_it:keeps:{target}:{week}", f"{target} keeps breaking", body)
    try:
        from app.upkeep import week_review

        week_review.log(siris, "unfixed", f"{target} keeps breaking ({len(entry['fixes'])} fixes this week)" + (f": {cause}" if cause else ""))
    except Exception:  # noqa: BLE001
        pass


def auto_fix(siris: "SirisAI", item: dict[str, Any] | None, wait: bool = False) -> threading.Thread | None:
    """A card about something Fix it has fixed before: fix it by itself, in the background."""
    if not item or item.get("status") != "open" or not siris.settings.auto_fix_known:
        return None
    if not any(a.get("id") == "fix" for a in item.get("actions") or []):
        return None
    plan = plan_for(siris, item["title"], item["body"])
    target = target_of(plan or {})
    if not target or not (learned(siris).get(target) or {}).get("how"):
        return None
    from app.upkeep import known_fixes

    what = f"fix-it-auto:{target}"
    if not known_fixes.allowed(siris, what, budget=AUTO_BUDGET):
        return None
    known_fixes._record(siris, what, datetime.now(UTC))  # noqa: SLF001

    def go() -> None:
        try:
            _, out = act(siris, item, item["id"], "fix", f"fix it: learned, tried by itself on '{item['title']}'")
        except Exception:  # noqa: BLE001
            logger.warning("Fixing %r by itself failed", item["title"], exc_info=True)
            return
        if out.get("fixed"):
            siris.attention.raise_item(f"fix_it:auto:{item['id']}", "notice", f"Fixed by itself: {target}", source="fix-it", severity="info",
                                       body=f"{item['title']}. {out['message']} (Fix it worked for this before, so it was tried straight away.)",
                                       actions=[action("acknowledge", "Got it")])

    thread = threading.Thread(target=go, name="fix-it-auto", daemon=True)
    thread.start()
    if wait:
        thread.join(120)
    return thread
