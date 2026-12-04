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
from datetime import UTC, datetime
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
    docker = getattr(siris, "_docker_client", None)
    if docker is None:
        return None
    try:
        names = [c["name"] for c in docker.addresses()]
    except Exception:  # noqa: BLE001
        return None
    low = text.lower()
    return next((n for n in sorted(names, key=len, reverse=True) if len(n) > 2 and re.search(rf"(?<![\w-]){re.escape(n.lower())}(?![\w-])", low)), None)


def plan_for(siris: "SirisAI", title: str, body: str) -> dict[str, Any] | None:
    """What Fix it would do for a card, or None when it isn't about something broken SirisAI can look at."""
    text = f"{title}\n{body}"
    if not _BROKEN.search(text):
        return None
    service = service_in(text, siris.settings.llm_provider == "ollama")
    if service:
        return {"service": service, "says": f"Check {service}, restart it if it isn't answering, and look for it at a new address if that doesn't work."}
    container = container_in(siris, text)
    if container:
        return {"container": container, "says": f"Restart {container} and check it stays up."}
    return None


def actions_for(siris: "SirisAI", title: str, body: str, kind: str) -> list[dict[str, Any]] | None:
    """Fix it (or Ask SirisAI) and Got it for a problem card; None to leave its actions as they are."""
    if kind not in ("alert", "notice"):
        return None
    plan = plan_for(siris, title, body)
    if plan:
        return [action("fix", "Fix it", "primary", confirm=plan["says"]), action("acknowledge", "Got it")]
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


def fix_service(siris: "SirisAI", service: str, trigger: str, settle: float = SETTLE_SECONDS) -> dict[str, Any]:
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


def fix(siris: "SirisAI", title: str, body: str, trigger: str) -> dict[str, Any]:
    """Try the fix for a problem; {fixed, steps, message, ask?}."""
    plan = plan_for(siris, title, body)
    if plan is None:
        return {"fixed": False, "steps": [], "message": "SirisAI doesn't know a fix for this one yet.", "ask": ask_prompt(title, body)}
    out = fix_service(siris, plan["service"], trigger) if "service" in plan else fix_container(siris, plan["container"], trigger)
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
