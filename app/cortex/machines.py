"""The servers, the containers and SirisAI itself, without the model (4.108.0).

"Which containers are down?", "how long has the server been up?", "how much memory is free?", "why is the server slow?",
"is everything ok with the server?", "what version are you?", "which model are you using?", "what's new in you?".
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _clock, _count, _join, _Miss, _now, _rows, _rx, _some
from app.cortex.mine import _asks

if TYPE_CHECKING:
    from app.core.siris import SirisAI

_BOX = r"(?:the |my |our )?(?P<name>(?:home |main )?(?:server|servers|homelab|machine|box|computer|nas|pi|raspberry pi|[\w\-]+ server|[\w\-]+))"

# ---- containers ----

_DOWN = _rx(r"(?:which|what|are any|are there any)(?: of (?:the|my))?(?: docker)? containers?(?: that)?(?: are| is)?(?: currently)? (?P<how>down|stopped|not running|off|exited|dead|crashed|unhealthy|restarting|failing|broken)(?: (?:right now|now|at the moment))?"
            r"|(?:are|is) (?:all|everything|every one)(?: of)?(?: (?:the|my))?(?: (?:docker )?containers?)?(?: in docker)? (?P<ok>running|up|healthy|ok(?:ay)?)|(?:are|how are) (?:the|my) (?:docker )?containers(?: (?:all )?(?P<ok2>running|up|healthy|ok(?:ay)?|doing|going))?"
            r"|(?:which|what) (?:docker )?containers are (?P<run>running)"
            r"|how many (?:docker )?containers (?:are (?:running|up|there)|do i have|have i got)")


def _down(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "docker_list_containers") or not re.search(r"container|docker", m.group(0), re.I):
        return None   # "is everything ok?" is about more than Docker

    def say(found: Any) -> str:
        every = _rows(found)
        if not every:
            raise _Miss

        def name(r: dict[str, Any]) -> str:
            return str((r.get("names") or [r.get("id") or "one"])[0]).lstrip("/")

        up = [r for r in every if r.get("state") == "running"]
        sick = [name(r) for r in up if "unhealthy" in str(r.get("status") or "").lower()]
        loops = [name(r) for r in every if r.get("state") == "restarting"]
        failed: list[str] = []
        stopped: list[str] = []
        for r in every:
            if r.get("state") not in ("running", "restarting"):
                code = re.search(r"exited \((\d+)\)", str(r.get("status") or ""), re.I)
                (failed if code and code.group(1) not in ("0", "137", "143") else stopped).append(name(r))
        if m.group("run"):   # 4.121.0
            off = len(every) - len(up)
            return f"{len(up)} running: {_some(sorted(map(name, up)), 12)}." + (f" {off} {'is' if off == 1 else 'are'} stopped." if off else "")
        if m.group(0).lower().startswith("how many"):
            return f"{_count(len(every), 'container')}, {'all' if len(up) == len(every) else len(up)} running."
        parts = [f"{_some(names, 6)} {'is' if len(names) == 1 else 'are'} {what}" for names, what in (
            (failed, "stopped with an error"), (loops, "restarting over and over"), (sick, "running but unhealthy"), (stopped, "stopped")) if names]
        if not parts:
            return f"None: all {len(every)} are running." if (m.group("how") or "") else f"Yes, all {len(every)} are running."
        text = "; ".join(parts)
        rest = len(every) - len(failed + loops + sick + stopped)
        return f"{text[0].upper()}{text[1:]}." + ("" if not rest else " The other one is fine." if rest == 1 else f" The other {rest} are fine.")

    return Instant([("docker_list_containers", {})], say)


# ---- the machine ----

_UP = _rx(rf"how long (?:has|have) {_BOX} been (?:up|on|running)(?: for)?|(?:when|what time) (?:was|did) {_BOX.replace('<name>', '<name2>')} (?:last )?(?:reboot(?:ed)?|restart(?:ed)?|start(?:ed)?(?: up)?)(?: last)?|what(?:'s| is) {_BOX.replace('<name>', '<name3>')}(?:'s)? uptime")
_MEMORY = _rx(rf"how much (?:memory|ram) (?:is (?:free|left|available|(?:being )?used|in use)|(?:is|does) {_BOX} (?:using|use|have(?: left| free)?)|(?:do i|have i) (?:have|got)(?: (?:left|free))?)(?: (?:on|in) {_BOX.replace('<name>', '<name2>')})?|(?:is|are) {_BOX.replace('<name>', '<name3>')} (?:running )?(?:out of|low on|short of) (?:memory|ram)")
_BUSY = _rx(rf"(?:how busy|how hard) is {_BOX}(?: working)?|is {_BOX.replace('<name>', '<name0>')} (?:busy|under load|working hard|struggling)(?: right now| now)?|why(?:'s| is| are) {_BOX.replace('<name>', '<name2>')} (?:so |running )?(?:slow|slowly|busy|lagging|loud|hot)(?: today| now)?|what(?:'s| is) (?:slowing(?: down)?|using) {_BOX.replace('<name>', '<name3>')}(?: down)?|what(?:'s| is) (?:the |my )?(?:server(?:'s)? )?cpu(?: usage| load| at)?")
_OK = _rx(rf"is (?:everything|anything|all) (?P<how>ok(?:ay)?|fine|good|well|wrong) (?:with|on) {_BOX}|(?:is|are) {_BOX.replace('<name>', '<name2>')} (?:doing |running )?(?:ok(?:ay)?|fine|healthy|well|good|happy)|how(?:'s| is| are) {_BOX.replace('<name>', '<name3>')} (?:doing|going|running|looking|coping)|(?:check|check on) {_BOX.replace('<name>', '<name4>')}")
_HERE = re.compile(r"^(?:home |main )?(?:server|servers|homelab|machine|box|computer)$", re.I)


def _named(m: re.Match[str]) -> str:
    return next((v for k, v in m.groupdict().items() if k.startswith("name") and v), "server").strip().lower()


def _which(siris: "SirisAI", name: str) -> tuple[str, dict[str, Any]] | None:
    """(the tool, its arguments): every server SirisAI can log in to, or the one named; or the machine it runs on."""
    if (tool := siris.tools.get("ssh_server_health")) is not None:
        hosts = [h.name for h in getattr(getattr(tool, "_client", None), "hosts", [])]
        fits = [h for h in hosts if h.lower() in (name, name.removesuffix(" server"))]
        if fits:
            return "ssh_server_health", {"server": fits[0]}
        if hosts and _HERE.match(name):
            return "ssh_server_health", {}
    return ("system_info", {}) if _HERE.match(name) and _asks(siris, "system_info") else None


def _machines(found: Any) -> list[dict[str, Any]]:
    """One shape, wherever it was read."""
    if isinstance(found, dict) and "cpu_percent" in found:
        memory = found.get("memory") or {}
        return [{"server": "", "up_since": found.get("booted_at"), "memory": {"total_mb": round(float(memory["total_gb"]) * 1000), "used_percent": memory.get("percent_used")} if memory.get("total_gb") else {},
                 "cpu": found["cpu_percent"], "warnings": [f"{p} is {round(d['percent_used'])}% full" for p, d in (found.get("disk") or {}).items() if (d.get("percent_used") or 0) >= 90]}]
    out = found if isinstance(found, list) else [found]
    if not out or any(not isinstance(r, dict) for r in out):
        raise _Miss
    return out


def _gone(r: dict[str, Any]) -> str:
    return f"I couldn't reach {r.get('server') or 'it'}"


def _up(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    asked = _which(siris, _named(m))
    if asked is None:
        return None

    def say(found: Any) -> str:
        parts = []
        for r in _machines(found):
            who = r.get("server") or "The server"
            if r.get("error"):
                parts.append(_gone(r))
            elif r.get("up"):
                parts.append(f"{who} has been up {r['up'].replace(',', '').strip()}")
            elif r.get("up_since"):
                at = datetime.fromisoformat(r["up_since"]).astimezone(_now(siris).tzinfo)
                days = (_now(siris) - at).days
                up = _count(days, "day") if days else _count(max(1, round((_now(siris) - at) / timedelta(hours=1))), "hour")
                parts.append(f"{who} last started {up} ago, on {at:%A %-d %B} at {_clock(at)}" if re.match(r"when|what time", m.group(0), re.I) else f"{who} has been up {up}, since {at:%A %-d %B} at {_clock(at)}")
        if not parts:
            raise _Miss
        return f"{'. '.join(parts)}."

    return Instant([asked], say)


def _gb(mb: float) -> str:
    return f"{mb / 1000:.0f} GB" if mb >= 10000 else f"{mb / 1000:.1f} GB"


def _memory(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    asked = _which(siris, _named(m))
    if asked is None:
        return None

    def say(found: Any) -> str:
        parts = []
        for r in _machines(found):
            who, mem = f"{r['server']} has " if r.get("server") else "", r.get("memory") or {}
            if r.get("error"):
                parts.append(_gone(r))
            elif mem.get("total_mb") and mem.get("used_percent") is not None:
                parts.append(f"{who}{_gb(mem['total_mb'] * (100 - mem['used_percent']) / 100)} free of {_gb(mem['total_mb'])} ({mem['used_percent']:.0f}% used)")
        if not parts:
            raise _Miss
        return f"{'. '.join(parts)}."

    return Instant([asked], say)


def _most(usage: Any, key: str, floor: float) -> list[dict[str, Any]]:
    if not isinstance(usage, list):
        return []
    return sorted((r for r in usage if isinstance(r, dict) and float(r.get(key) or 0) >= floor), key=lambda r: -float(r[key]))[:3]


def _busy(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    asked = _which(siris, _named(m))
    if asked is None:
        return None

    def say(found: Any, usage: Any = None) -> str:
        if found is None:
            raise _Miss
        parts, heavy = [], False
        for r in _machines(found):
            who = r.get("server") or "The server"
            if r.get("error"):
                parts.append(f"{_gone(r)}.")
                continue
            load = 100 * r["load"][1] / r["cpus"] if r.get("load") and r.get("cpus") else r.get("cpu")
            if load is None:
                raise _Miss
            heavy = heavy or load >= 80
            memory = (r.get("memory") or {}).get("used_percent")
            parts.append(f"{who} is {'flat out' if load >= 95 else 'busy' if load >= 60 else 'working a bit' if load >= 25 else 'hardly working'}: processor about {min(load, 999):.0f}%{f', memory {memory:.0f}%' if memory is not None else ''}.")
            if warnings := [w for w in r.get("warnings") or [] if not w.startswith(("load is", "memory is"))]:
                parts.append(f"Also: {_some(warnings, 3)}.")
        top = _most(usage, "cpu_percent", 10)
        if top:
            parts.append(f"The busiest container{'s are' if len(top) > 1 else ' is'} {_join([f'{r["name"]} ({float(r["cpu_percent"]):.0f}%)' for r in top])}.")
        elif not heavy and re.search(r"\bwhy\b", m.group(0), re.I):
            parts.append("Nothing there would make it slow right now.")
        return " ".join(parts)

    calls = [asked, ("docker_usage", {})] if _asks(siris, "docker_usage") else [asked]
    return Instant(calls, say, optional=True)


def _ok(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    asked = _which(siris, _named(m))
    if asked is None or not _asks(siris, "docker_list_containers") and asked[0] == "system_info":
        return None
    whole = _HERE.match(_named(m)) is not None

    def say(found: Any, containers: Any = None) -> str:
        if found is None:
            raise _Miss
        wrong, fine = [], []
        for r in _machines(found):
            who = r.get("server") or "the server"
            if r.get("error"):
                wrong.append(_gone(r))
            elif r.get("warnings"):
                wrong.append(f"{who}: {_some(r['warnings'], 3)}")
            else:
                worst = max((d["used_percent"] for d in r.get("disks") or []), default=None)
                mem = (r.get("memory") or {}).get("used_percent")
                fine.append(f"{who} is fine" + (f" ({', '.join(x for x in (f'up {r["up"]}' if r.get('up') else '', f'memory {mem:.0f}%' if mem is not None else '', f'fullest disk {worst}%' if worst is not None else '') if x)})" if mem is not None else ""))
        if isinstance(containers, list):
            bad = [str((c.get("names") or ["one"])[0]).lstrip("/") for c in containers if isinstance(c, dict) and (c.get("state") == "restarting" or "unhealthy" in str(c.get("status") or "").lower()
                   or re.search(r"exited \((?!0\)|137\)|143\))", str(c.get("status") or ""), re.I))]
            wrong += [f"{_some(bad, 5)} {'has' if len(bad) == 1 else 'have'} a problem in Docker"] if bad else []
            fine += [] if bad else [f"all {len(containers)} containers are all right" if all(c.get("state") == "running" for c in containers if isinstance(c, dict)) else "the containers are all right"]
        text = "; ".join(wrong or fine)
        return f"{'Not quite. ' if wrong else 'Yes: ' if not re.match(r'how|check', m.group(0), re.I) else ''}{text[0].upper() if wrong or re.match(r'how|check', m.group(0), re.I) else text[0]}{text[1:]}."

    calls = [asked, ("docker_list_containers", {})] if whole and _asks(siris, "docker_list_containers") else [asked]
    return Instant(calls, say, optional=True)


# ---- SirisAI itself ----

_VERSION = _rx(r"(?:what|which) version (?:are you(?: (?:on|running))?|of (?:siris ?ai|yourself) (?:is (?:this|running)|are you)|is (?:siris ?ai|this))|what(?:'s| is) your version(?: number)?|when were you (?:last )?updated|are you up to date|how long have you been (?:up|running|on)")
_NEW = _rx(r"what(?:'s| is| has|'s been)? (?:new|changed)(?: (?:in|with|about) (?:you|siris ?ai|this version|the (?:new|latest|last) (?:version|update)))|what(?:'s| is) in the (?:new|latest|last) (?:version|update)|what can you do (?:now )?that(?:'s| is) new|what did the (?:last|latest) update (?:do|change|add)")
_MODEL = _rx(r"(?:which|what)(?: (?:ai|language|llm))* models? (?:are you(?: (?:using|running|on))?|do you (?:use|run)|is (?:this|running|being used))|what (?:ai|llm) (?:are you|do you use|is this)|what are you running on")
_ALIVE = _rx(r"are you (?:working|online|up|there|awake|alive|ok(?:ay)?|still there|all right|alright|running|connected|healthy)|(?:is|are) (?:siris ?ai|you) (?:working|up|ok(?:ay)?|online|running|healthy)(?: properly| all right)?|you there")
_SPEED = _rx(r"how (?:fast|quick|slow) are you(?: (?:answering|running|today|lately))?|how long do you take to (?:answer|reply)|why are you (?:so |being )?slow(?: today| lately)?")


def _uptime(hours: float) -> str:
    return _count(round(hours / 24), "day") if hours >= 36 else _count(round(hours), "hour") if hours >= 1.5 else "less than two hours"


def _version(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "sirisai_health"):
        return None
    return Instant([("sirisai_health", {})], lambda found: f"I'm version {found['version']}, and I've been running for {_uptime(float(found.get('up_hours') or 0))}. Every restart, such as an update, starts that again.")


def changes(version: str, path: Path | None = None) -> list[str]:
    """The headlines for a version, from the changelog that ships with it."""
    path = path or Path(__file__).resolve().parents[2] / "CHANGELOG.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    m = re.search(rf"^## {re.escape(version)}\b[^\n]*\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    out = []
    for line in (m.group(1) if m else "").splitlines():
        if line.startswith("- "):
            bold = re.match(r"- \*\*(.+?)\*\*", line)
            first = re.split(r"(?<=[.!?]) ", line[2:].replace("**", ""), maxsplit=1)[0]
            out.append((bold.group(1) if bold and len(bold.group(1)) > 12 else first).strip().rstrip(".:,"))
    return out


def _new(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app import __version__

    lines = changes(__version__)
    if not lines:
        return None
    return Instant([], lambda: f"In {__version__}: {_some([x.replace('`', '') for x in lines], 6)}.".replace("..", "."))


def _model(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    name = str(getattr(siris.settings, "ollama_model", "") or "")
    if not name or getattr(siris.settings, "llm_provider", "ollama") != "ollama":
        return None
    return Instant([], lambda: f"I'm SirisAI, running {name} on your own Ollama server. Most everyday things, like lights, timers and questions about your own data, are answered without a model at all.")


def _alive(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "sirisai_health"):
        return Instant([], lambda: "Yes, I'm here.")

    def say(found: Any) -> str:
        problems = [str(p.get("text") or p.get("title") or "") if isinstance(p, dict) else str(p) for p in (found or {}).get("problems") or []] if isinstance(found, dict) else []
        problems = [p.rstrip(".") for p in problems if p]
        return f"I'm here, but not everything is right: {_some(problems, 3)}." if problems else "Yes, I'm here and all's well."

    return Instant([("sirisai_health", {})], say, optional=True)


def _speed(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "sirisai_health"):
        return None

    def say(found: Any) -> str:
        where = str(((found.get("replies") or {}).get("where") or {}).get("verdict") or "")
        if not where:
            raise _Miss
        return where

    return Instant([("sirisai_health", {})], say)


SHAPES = [("containers", _DOWN, _down), ("version", _VERSION, _version), ("new", _NEW, _new), ("model", _MODEL, _model), ("alive", _ALIVE, _alive), ("speed", _SPEED, _speed),
          ("uptime", _UP, _up), ("memory", _MEMORY, _memory), ("busy", _BUSY, _busy), ("ok", _OK, _ok)]

__all__ = ["SHAPES", "changes"]
