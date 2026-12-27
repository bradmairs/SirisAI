"""What happened at home over a while (4.95.0).

"What happened while I was out?", "what happened last night?": who came and went, which doors opened and for how long,
the doorbell, what SirisAI did by itself, what's new in the inbox, and what's still open. All of it from Home
Assistant's history and SirisAI's own log, worked out here; a model would have to read hundreds of rows. "While I was
out" is the last time the person SirisOS follows was away.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.cortex.house_history import _length, _span, _when, client
from app.cortex.instant import Instant, _clock, _day, _join, _Miss, _now, _rx, _some

if TYPE_CHECKING:
    from app.core.siris import SirisAI

SHORTEST_OUT = timedelta(minutes=10)
LOOK_BACK = timedelta(days=5)
MOST = 60   # things whose history is read
_DOORS = {"door", "window", "garage_door", "opening", "garage", "gate"}
_ALARMS = {"smoke", "gas", "moisture", "carbon_monoxide"}
_BELL = re.compile(r"door ?bell|visitor|\bbell\b", re.I)
_QUIET_SOURCES = frozenset({"health", "bills", "goals", "brain_question", "later", "today", "week"})   # yours, not the house's
_NOT_DONE = re.compile(r"^(?:notify|remember|speak|brain_|calendar_|email_|health_)")


def _kind(state: dict[str, Any]) -> str | None:
    entity, more = str(state.get("entity_id", "")), state.get("attributes") or {}
    domain, device = entity.split(".", 1)[0], more.get("device_class")
    if domain == "person":
        return "person"
    if domain == "lock":
        return "lock"
    if (domain == "cover" and device in ("garage", "door", "gate")) or (domain == "binary_sensor" and device in _DOORS):
        return "door"
    if domain == "binary_sensor" and device in _ALARMS:
        return "alarm"
    if domain in ("binary_sensor", "event") and _BELL.search(f"{entity.replace('_', ' ')} {more.get('friendly_name') or ''}"):
        return "bell"
    return None


def look_back(siris: "SirisAI", start: datetime, end: datetime) -> dict[str, Any]:
    """What happened between the two, as data."""
    from app.audit import autonomy
    from app.cortex import clarify

    ha = client(siris)
    kinds = [(s, k) for s in ha.list_states() if (k := _kind(s))]
    order = {"person": 0, "alarm": 1, "door": 2, "bell": 3, "lock": 4}
    kinds = sorted(kinds, key=lambda p: order[p[1]])[:MOST]
    history = ha.get_history_many([s["entity_id"] for s, _ in kinds], start, end)
    out: dict[str, Any] = {"from": start.isoformat(), "to": end.isoformat(), "people": [], "doors": [], "bell": [], "alarms": [], "locks": [], "did": [], "inbox": [], "open_now": [], "watches_doors": any(k == "door" for _, k in kinds)}
    for state, kind in kinds:
        entity, name = state["entity_id"], clarify.label(state)
        changes: list[tuple[datetime, str]] = []
        for at, s in sorted(history.get(entity, []), key=lambda p: p[0]):
            if s.lower() not in ("unavailable", "unknown", "") and (not changes or changes[-1][1] != s):
                changes.append((at, s))
        moved = [(at, was, s) for (_, was), (at, s) in zip(changes, changes[1:], strict=False) if start < at <= end]
        if kind == "person":
            came = [{"at": at.isoformat(), "what": "got home" if s == "home" else "left"} for at, was, s in moved if "home" in (was, s)]
            if came:
                out["people"].append({"id": entity, "name": name, "moves": came})
        elif kind == "door":
            opened = [at for at, _, s in moved if s in ("on", "open", "opening")]
            if opened:
                spent = sum(((changes[i + 1][0] if i + 1 < len(changes) else end) - max(at, start)).total_seconds() / 60 for i, (at, s) in enumerate(changes) if s in ("on", "open", "opening"))
                out["doors"].append({"name": name, "times": len(opened), "last": opened[-1].isoformat(), "minutes_open": round(spent)})
            if state.get("state") in ("on", "open"):
                out["open_now"].append(name)
        elif kind == "lock":
            undone = [at for at, _, s in moved if s == "unlocked"]
            if undone:
                out["locks"].append({"name": name, "times": len(undone), "last": undone[-1].isoformat()})
            if state.get("state") == "unlocked":
                out["open_now"].append(f"{name} (unlocked)")
        elif rung := [at.isoformat() for at, _, s in moved if s not in ("off", "idle")]:
            if kind == "bell":
                out["bell"] += rung
            else:
                out["alarms"].append({"name": name, "at": rung[0]})
    # A camera and a button can both say it.
    bells = sorted(datetime.fromisoformat(b) for b in out["bell"])
    out["bell"] = [b.isoformat() for i, b in enumerate(bells) if not i or b - bells[i - 1] > timedelta(minutes=1)]
    now = datetime.now(UTC)
    for item in autonomy.timeline(siris, hours=max(0.1, (now - start).total_seconds() / 3600), now=now)["items"]:
        if item["outcome"] == "done" and not _NOT_DONE.match(item["tool"]) and datetime.fromisoformat(item["time"]) <= end and item["what"] not in out["did"]:
            out["did"].append(item["what"])
    for card in siris.attention.list("open", limit=100):
        at = datetime.fromisoformat(card["created_at"].replace("Z", "+00:00"))
        if start <= (at if at.tzinfo else at.replace(tzinfo=UTC)) <= end and card.get("severity") in ("attention", "urgent") and card["source"] not in _QUIET_SOURCES:
            out["inbox"].append(card["title"])
    return out


def last_out(siris: "SirisAI", now: datetime) -> tuple[datetime, datetime] | None:
    """When "I" last left, and got back (or now)."""
    from app.cortex import clarify
    from app.hub import homewatch

    person = homewatch.me(siris, [s for s in clarify.states(siris) if s["entity_id"].startswith("person.")])
    if person is None:
        return None
    raw = client(siris).get_history_many([person["entity_id"]], now - LOOK_BACK, now).get(person["entity_id"], [])
    spells: list[list[datetime]] = []
    was: str | None = None
    for at, s in sorted(raw, key=lambda p: p[0]):
        if s.lower() in ("unavailable", "unknown", ""):
            continue
        if s != "home" and was == "home":
            spells.append([at, now])
        elif s == "home" and was not in (None, "home") and spells:
            spells[-1][1] = at
        was = s
    long = [s for s in spells if s[1] - s[0] >= SHORTEST_OUT]
    return (long[-1][0], long[-1][1]) if long else None


_HAPPENED = _rx(r"what(?:'s| has| did i miss| went on)?(?: ?happened| happen| been happening|)(?: at home| in the house| around the house)? (?P<period>while (?:i|we) (?:was|were|'ve been|have been|am|'m) (?:out|away|gone|at work|at the \w+)|while i've been (?:out|away|gone|at work)|"
                r"since (?:i|we) (?:left|went out)|today|this morning|last night|overnight|yesterday)(?: at home| at the house)?"
                r"|did anything happen (?:at home )?(?P<period2>while (?:i|we) (?:was|were) (?:out|away|gone|at work)|since (?:i|we) left|today|this morning|last night|overnight|yesterday)(?: at home)?"
                r"|did any(?:one|body) come (?:to the (?:door|house) |over |by |home )?(?P<period3>while (?:i|we) (?:was|were) (?:out|away|gone|at work)|today|this morning|last night|overnight|yesterday)")


def _recap(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify
    from app.hub import homewatch

    period = (m.group("period") or m.group("period2") or m.group("period3")).lower()
    now = _now(siris)
    mine = None
    if period.startswith(("while", "since")):
        out = last_out(siris, now.astimezone(UTC))
        if out is None:
            return None
        start, end = (t.astimezone(now.tzinfo) for t in out)
        person = homewatch.me(siris, [s for s in clarify.states(siris) if s["entity_id"].startswith("person.")])
        mine = person["entity_id"] if person else None
        day = "" if start.date() == now.date() else f" {_day(start.date(), now.date())}"
        lead = f"Since you left at {_clock(start)}{day}" if end >= now - timedelta(minutes=1) else f"While you were out{day} ({_clock(start)} to {_clock(end)})"
    else:
        start, end, words = _span(siris, period)
        lead = words[0].upper() + words[1:]
    if end <= start:
        return None

    def say(found: Any) -> str:
        if not isinstance(found, dict) or "doors" not in found:
            raise _Miss
        at = lambda iso: _when(siris, iso).split("at ")[-1]   # noqa: E731 - the day is in the lead
        bits = [f"{a['name']} went off at {at(a['at'])}" for a in found["alarms"]]
        for p in found["people"]:
            if p["id"] != mine:
                bits.append(f"{p['name']} {_join([f'{x['what']} at {at(x['at'])}' for x in p['moves'][-4:]])}")
        if found["bell"]:
            bits.append(f"the doorbell rang {'at ' + _some([at(b) for b in found['bell']], 4)}")
        for d in sorted(found["doors"], key=lambda d: -d["times"])[:4]:
            often = "once, at" if d["times"] == 1 else f"{'twice' if d['times'] == 2 else str(d['times']) + ' times'}, last at"
            bits.append(f"the {d['name']} opened {often} {at(d['last'])}" + (f" (open for {_length(d['minutes_open'])})" if d["minutes_open"] >= 15 else ""))
        for k in found["locks"][:3]:
            bits.append(f"the {k['name']} was unlocked at {at(k['last'])}")
        text = f"{lead}: {'; '.join(bits)}." if bits else f"{lead}: nothing much. Nobody came or went{", and no doors opened" if found.get("watches_doors", True) else ""}."
        if found["did"]:
            text += f" I did {'one thing' if len(found['did']) == 1 else f'{len(found['did'])} things'}: {_some([d[:1].lower() + d[1:] for d in found['did']], 3)}."
        if found["inbox"]:
            text += f" New in your inbox: {_some(found['inbox'], 3)}."
        if found["open_now"]:
            text += f" Open now: {_some(found['open_now'], 4)}."
        return text

    return Instant([("home_recap", {"start": start.astimezone(UTC).isoformat(timespec="minutes"), "end": end.astimezone(UTC).isoformat(timespec="seconds")})], say)


SHAPES = [("happened", _HAPPENED, _recap)]

__all__ = ["SHAPES", "last_out", "look_back"]
