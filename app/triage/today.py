"""One "Today" card (4.85.0): the day in one place instead of a card each.

From SIRISAI_TRIAGE_HOUR_LOCAL (6am; 7am with the triage turned off) there's one card with, in this order: what's wrong, events that clash, today's
events, bills, parcels arriving, emails that need a reply, birthdays and reminders. While it stands for the day, the
cards it covers (bills, email replies, birthdays) are kept aside instead of shown one by one; "Show each one" brings
them back with their own buttons. Urgent cards and anything waiting for your OK are never folded in.

It keeps itself current through the day. Once you've tapped "Got it" it stays away, unless something new turns up among
the cards it covers: then it comes back with only that. SIRISAI_TODAY_CARD=false goes back to a card each.

Amounts are left out: a hosted model can be asked "what needs me?", and money stays at home.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock
from app.hub.attention import action, register_action

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

SOURCE = "today"
KEY = "today:card"   # {"day", "each", "said": [keys]}
NO_TRIAGE_HOUR = 6   # morning triage turned off: the card never came at all, though it has a setting of its own
FOLDED = ("bills", "people", "triage")
FRESH = timedelta(hours=20)   # an email reply from yesterday's look isn't today's: it may have been answered since
BILL_DAYS = 3
ARRIVING = {"OutForDelivery", "AvailableForPickup", "DeliveryFailure", "Exception"}


def folding(siris: "SirisAI") -> set[str]:
    """The sources whose cards are kept aside at the moment."""
    if not getattr(siris.settings, "today_card", False):
        return set()
    state = siris.state.get(KEY) or {}
    today = datetime.now(UTC).astimezone(clock.get_zone(siris.settings.timezone)).date().isoformat()
    return set(FOLDED) if state.get("day") == today and not state.get("each") else set()


def _clock(value: Any, zone: Any) -> str:
    text = str(value or "")
    if len(text) <= 10:
        return "All day"
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        return "All day"
    when = when.astimezone(zone) if when.tzinfo else when
    return f"{when:%-I:%M %p}".replace("AM", "am").replace("PM", "pm")


def _no_money(text: str) -> str:
    return re.sub(r", (?=from )", " ", " ".join(re.sub(r"(?:,? (?:of|for|then|to|from))? ?[A-Z]{0,3}[$€£]\d[\d,]*(?:\.\d+)?", "", text).split()))


def gather(siris: "SirisAI", now: datetime) -> list[tuple[str, str]]:
    """[(key, line)], most important first. A part that fails is left out."""
    from app.triage.morning import _overlaps

    zone = clock.get_zone(siris.settings.timezone)
    local = now.astimezone(zone)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    out: list[tuple[str, str]] = []

    def part(call: Any) -> None:
        try:
            out.extend(call())
        except Exception:  # noqa: BLE001
            logger.info("Part of the Today card couldn't be read", exc_info=True)

    def wrong() -> list[tuple[str, str]]:
        cards = [i for i in siris.attention.list(limit=300) if i["source"] not in (*FOLDED, SOURCE) and i["kind"] != "confirm"
                 and i["severity"] in ("urgent", "attention") and i["kind"] != "suggestion"]
        lines = [(f"wrong:{i['id']}", i["title"]) for i in cards[:3]]
        if len(cards) > 3:
            lines.append(("wrong:more", f"And {len(cards) - 3} more that need a look"))
        waiting = sum(1 for i in siris.attention.list(limit=300) if i["kind"] == "confirm")
        return lines + ([("confirm", f"{waiting} waiting for your OK")] if waiting else [])

    def day() -> list[tuple[str, str]]:
        calendar = getattr(siris, "calendar", None)
        if calendar is None:
            return []
        try:
            events = calendar.events_between(start.astimezone(UTC), (start + timedelta(days=1)).astimezone(UTC))
        except Exception:  # noqa: BLE001 - NEXT_VERSION: said, or the day looks empty
            logger.info("The Today card couldn't read the calendar", exc_info=True)
            return [("unread:calendar", "I couldn't read your calendar, so today's events aren't here")]
        lines = [(f"clash:{a}:{b}", f"Clash: {a} and {b}") for a, b in _overlaps(events)[:3]]
        for e in events[:8]:
            lines.append((f"event:{e.get('start')}:{e.get('summary')}", f"{_clock(e.get('start'), zone)}: {str(e.get('summary') or 'an event')[:100]}"))
        return lines

    def bills() -> list[tuple[str, str]]:
        from app.bills import service

        soon = (local.date() + timedelta(days=BILL_DAYS)).isoformat()
        return [(f"bills:bill:{b['id']}", _no_money(b["label"])) for b in service.upcoming(siris, now=now)
                if b["kind"] == "price_rise" or (b["due_date"] and b["due_date"] <= soon)][:6]

    def parcels() -> list[tuple[str, str]]:
        return [(f"parcel:{p['id']}:{p['status']}", f"{p['label']}: {p['status_text']}") for p in siris.parcels.active()
                if p["status"] in ARRIVING or str(p.get("eta") or "")[:10] == local.date().isoformat()][:5]

    def folded(source: str, prefix: str = "") -> list[tuple[str, str]]:
        cards = siris.attention.held(source)
        since = now - (FRESH if prefix else timedelta(days=30))
        return [(f"{source}:{i['key']}", i["title"]) for i in cards
                if i["key"].startswith(prefix) and datetime.fromisoformat(i["created_at"]) >= since][:6]

    def due() -> list[tuple[str, str]]:
        end = (start + timedelta(days=1)).astimezone(UTC)
        lines = []
        for r in siris.reminders.list_pending():
            when = datetime.fromisoformat(str(r["due_at"]))
            when = when if when.tzinfo else when.replace(tzinfo=UTC)
            if now <= when < end:
                lines.append((f"reminder:{r['id']}", f"{_clock(when.isoformat(), zone)}: {r['message'][:120]} (reminder)"))
        return lines[:5]

    part(wrong)
    part(day)
    part(bills)
    part(parcels)
    part(lambda: folded("triage", "triage:email:"))
    part(lambda: folded("people"))
    part(due)
    return out


def check(siris: "SirisAI", now: datetime | None = None, start: bool = False) -> str | None:
    """Make today's card, or bring it up to date. `start` is the morning triage having just finished."""
    now = now or datetime.now(UTC)
    state = dict(siris.state.get(KEY) or {})
    if not siris.settings.today_card:
        if state:   # turned off: what was kept aside comes back
            siris.state.delete(KEY)
            _show(siris)
            siris.attention.supersede(SOURCE, "", "Turned off")
        return None
    local = now.astimezone(clock.get_zone(siris.settings.timezone))
    day, key = local.date().isoformat(), f"today:{local.date().isoformat()}"
    hour = siris.settings.triage_hour_local
    hour = NO_TRIAGE_HOUR if hour is None else hour
    if state.get("day") != day:
        # The triage starts it, so its emails are in; without one (a restart, say) it starts an hour later.
        if not (start or local.hour > hour):
            return None
        state = {"day": day, "each": False, "said": []}
        siris.state.set(KEY, state)
        siris.attention.supersede(SOURCE, key, "Yesterday's")
        for source in FOLDED:
            siris.attention.hush(source)
    if state.get("each"):
        return None
    entries = gather(siris, now)
    card = next((i for i in siris.attention.list(limit=300) if i["key"] == key), None)
    if card is None and state["said"]:   # you've seen it: only what's new among the cards kept aside
        entries = [e for e in entries if e[0].split(":", 1)[0] in FOLDED and e[0] not in state["said"]]
    if not entries:
        return None
    body = "\n".join(line for _, line in entries)
    if card is None or card["body"] != body:
        held = any(e[0].split(":", 1)[0] in FOLDED for e in entries)
        siris.attention.raise_item(
            key, "notice", f"Today, {local:%A %-d %B}" if not state["said"] or card else "New today", source=SOURCE,
            severity="attention" if any(e[0].startswith(("clash", "wrong")) for e in entries) else "info", body=body,
            actions=[action("acknowledge", "Got it", "primary"), *([action("each", "Show each one")] if held else [])])
    siris.state.set(KEY, {**state, "said": sorted({*state["said"], *(k for k, _ in entries)})})
    return body


def _show(siris: "SirisAI") -> int:
    return sum(siris.attention.show(source) for source in FOLDED)


def _each(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
    siris.state.set(KEY, {**(siris.state.get(KEY) or {}), "each": True})
    return {"shown": _show(siris)}, "Shown one by one"


register_action(SOURCE, "each", _each)
