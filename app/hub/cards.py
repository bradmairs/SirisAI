"""Fewer cards: which kinds you act on, and which you wave away (4.67).

Every kind of card (its source) is counted over the last 60 days: how many there were, how many you did something with,
said "Got it" to or dismissed, and how many sat for three days without an answer. A kind that came up at least five
times, that you never acted on and mostly dismissed or left, isn't earning its place: it's suggested for turning off, on
the checks page (/checks) and in one card a month.

A kind that's turned off isn't lost. Its cards go in the weekly summary instead, in a line, and it can be turned back on
at any time. What's urgent and what's waiting for your OK is always a card, whatever its kind, and a few kinds can't be
turned off at all: things you asked to be told, and the house's own alarms.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from app.db.models import AttentionItem, Outcome
from app.hub.attention import QUIET, action, register_action

if TYPE_CHECKING:
    from app.core.siris import SirisAI

LOG_KEY = "cards:answered"   # [[when, source, did]]
KEEP = 1500
DAYS = 60
LEFT_AFTER = timedelta(days=3)
ENOUGH = 5
MOSTLY = 0.6
SOURCE = "card_trim"
CARD = "upkeep:card_trim"
# Things you asked to be told, the house's own alarms, and the summary the rest go in.
_ALWAYS = frozenset({"prices", "later", "today", "watch", "watches", "intruder_check", "self-healing", "house", "door", "approvals", "reliability", "manual", "capture", "chat", "siris", SOURCE})
_ALWAYS_LIKE = re.compile(r"remind|timer|security|intruder|leak|smoke|flood|planner|weekly reliability", re.I)
NAMES = {
    "health": "Health", "updater": "SirisAI updates", "updates": "Container updates", "sirisos": "SirisOS", "away": "Away mode", "audit": "What SirisAI did",
    "actions": "Things it did for you", "upkeep": "Upkeep", "things": "Receipts and warranties", "speed": "Speed", "reliability": "Weekly summary",
    "notify": "Notifications", "models": "Models", "internet": "Internet", "house": "House alarms", "house-health": "Monthly house list", "home_assistant": "Home Assistant", "habits": "Habit suggestions",
    "followup": "Follow-ups", "missed": "Devices that miss what they're asked", "door": "Front door", "documents": "Letters and documents", "devices": "New devices", "cameras": "Cameras", "briefing": "Briefings",
    "watching": "What to watch", "triage": "Morning email", "tool_trim": "Unused tools", "tool_fixes": "Tool fixes", "rediscover": "From your notes",
    "note_disagreement": "Notes that disagree", "brain_question": "One question a day", "brain_which_note": "Which note has the answer", "brain_person": "Adding to a person's note", "brain_project": "Is a project finished or on hold", "model_server": "The model server", "memory_tidy": "Memory tidying", "learning": "What it learned",
    "known_fixes": "Known fixes", "issues": "Bugs to file", "goals": "Goals", "drift": "Setup changes", "career": "Career", "capability_review": "Things it can't do yet",
    "brain": "Second brain", "energy": "Energy", "reminders": "Reminders", "watches": "Things you asked to be told", "people": "Birthdays and people", "bills": "Bills",
    "downloads": "Stuck downloads", "nas": "The NAS",
    "today": "Today", "email_events": "Events from email", "leave_by": "When to leave", "prices": "Price drops", "waiting": "Emails without a reply", "week": "The week ahead", "errands": "Things it looked into", "later": "Things for later", "standing": "Things it does every time",
}


def name(source: str) -> str:
    return NAMES.get(source) or source.replace("_", " ").replace("-", " ").strip().capitalize() or "Other"


def always(source: str) -> bool:
    return source in _ALWAYS or bool(_ALWAYS_LIKE.search(source))


def quiet(siris: "SirisAI") -> set[str]:
    return {s.strip() for s in (getattr(siris.settings, "quiet_cards", "") or "").split(",") if s.strip() and not always(s.strip())}


def answered(siris: "SirisAI", item: dict[str, Any], action_id: str) -> None:
    did = {"acknowledge": "seen", "dismiss": "dismissed", "decline": "dismissed", "not_now": "dismissed", "skip": "dismissed"}.get(action_id, "acted")
    log = list(siris.state.get(LOG_KEY) or [])
    siris.state.set(LOG_KEY, [*log, [datetime.now(UTC).isoformat(), item["source"], did]][-KEEP:])


def report(siris: "SirisAI", days: int = DAYS, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    since = now - timedelta(days=days)
    naive = since.astimezone(UTC).replace(tzinfo=None)
    with siris.attention._session_factory() as session:  # noqa: SLF001
        rows = session.execute(select(AttentionItem.source, AttentionItem.status, AttentionItem.outcome, AttentionItem.created_at, AttentionItem.severity, AttentionItem.kind)
                               .where(AttentionItem.created_at >= naive)).all()
        # Before 4.67 only some answers were written down, as outcomes.
        accepted = Counter(s.removeprefix("attention:") for s in session.scalars(
            select(Outcome.subject).where(Outcome.signal == "accepted", Outcome.subject.like("attention:%"), Outcome.created_at >= naive)))
    acted = Counter(source for at, source, did in siris.state.get(LOG_KEY) or [] if did == "acted" and at >= since.isoformat())
    off = quiet(siris)
    kinds: dict[str, dict[str, Any]] = {}
    late = (now - LEFT_AFTER).astimezone(UTC).replace(tzinfo=None)
    for source, status, outcome, created, severity, kind in rows:
        if kind in ("confirm", "waiting") or severity == "urgent":
            continue   # always a card, so nothing to weigh up
        k = kinds.setdefault(source, {"source": source, "name": name(source), "raised": 0, "acted": 0, "seen": 0, "dismissed": 0, "left": 0, "went": 0})
        k["raised"] += 1
        if status == "dismissed":
            k["dismissed"] += not str(outcome or "").startswith("Expired")
        elif status == "done":
            k["seen" if outcome == "Acknowledged" else "went"] += 1
        elif status == "open" and created < late:
            k["left"] += 1
    for source, k in kinds.items():
        k["acted"] = min(k["raised"], max(acted[source], accepted[source]))
        k["went"] = max(0, k["went"] - k["acted"])   # closed by itself: it was over
        k["off"], k["always"] = source in off, always(source)
        k["suggested"] = (not k["off"] and not k["always"] and k["raised"] >= ENOUGH and not k["acted"]
                          and k["dismissed"] + k["left"] >= MOSTLY * k["raised"])
    for source in off - set(kinds):
        kinds[source] = {"source": source, "name": name(source), "raised": 0, "acted": 0, "seen": 0, "dismissed": 0, "left": 0, "went": 0,
                         "off": True, "always": False, "suggested": False}
    rows_out = sorted(kinds.values(), key=lambda k: (not k["suggested"], k["off"], -k["raised"], k["name"]))
    return {"days": days, "total": sum(k["raised"] for k in rows_out), "acted": sum(k["acted"] for k in rows_out), "kinds": rows_out}


def choose(siris: "SirisAI", off: list[str], on: list[str]) -> dict[str, Any]:
    from app.core import settings_overrides

    stuck = sorted(s for s in off if always(s))
    if stuck:
        raise ValueError(f"{name(stuck[0])} can't be turned off.")
    bad = [s for s in off if "," in s or not s.strip() or len(s) > 60]
    if bad:
        raise ValueError("That isn't a kind of card.")
    before = quiet(siris)
    after = (before | set(off)) - set(on)
    if after != before:
        settings_overrides.update(siris, {"quiet_cards": ", ".join(sorted(after))})
        for source in after - before:
            siris.attention.hush(source)
    return report(siris)


def propose(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any] | None:
    """Monthly: the kinds you don't use, to turn off with one tap."""
    kinds = [k for k in report(siris, now=now)["kinds"] if k["suggested"]]
    if not kinds:
        return None
    lines = [f"{k['name']}: {k['raised']} cards, {k['dismissed']} dismissed, {k['left']} left unanswered" for k in kinds[:8]]
    return siris.attention.raise_item(
        CARD, "suggestion", f"{len(kinds)} kind{'s' if len(kinds) != 1 else ''} of card you don't use", source=SOURCE, severity="info",
        body="You haven't acted on any of these in 60 days. Turned off, they go in the weekly summary instead; anything urgent is still a card.\n" + "\n".join(lines),
        actions=[action("turn_off", "Turn them off", "primary"), action("dismiss", "Keep them")], payload={"sources": [k["source"] for k in kinds]})


def lines(siris: "SirisAI", now: datetime | None = None, days: int = 7) -> list[str]:
    """What the turned-off kinds had to say this week, for the weekly summary."""
    since = ((now or datetime.now(UTC)) - timedelta(days=days)).astimezone(UTC).replace(tzinfo=None)
    with siris.attention._session_factory() as session:  # noqa: SLF001
        rows = session.execute(select(AttentionItem.source, AttentionItem.title).where(AttentionItem.status == QUIET, AttentionItem.updated_at >= since)
                               .order_by(AttentionItem.updated_at.desc())).all()
    by: dict[str, list[str]] = {}
    off = quiet(siris)
    for source, title in rows:
        if source not in off:   # 4.85.0: kept aside by the Today card, not turned off
            continue
        by.setdefault(source, []).append(str(title))
    return [f"{name(s)}: {'; '.join(titles[:3])}" + (f"; and {len(titles) - 3} more" if len(titles) > 3 else "") + "." for s, titles in sorted(by.items())]


def _turn_off(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
    sources = [s for s in payload.get("sources") or [] if not always(s)]
    choose(siris, sources, [])
    return {"off": sources}, f"Turned off {len(sources)} kinds of card"


register_action(SOURCE, "turn_off", _turn_off)

__all__ = ["answered", "choose", "lines", "name", "propose", "quiet", "report"]
