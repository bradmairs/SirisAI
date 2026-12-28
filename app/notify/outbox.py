"""Alerts the phone never got (4.128.0).

A push was tried once. With the internet or ntfy down it went onto one card, which the next failure wrote over and the
next success closed, so what it said was gone. Now each one waits here and is tried again; once the phone can be reached
they arrive together, each with the time it was for. What's no use late ("time to go") isn't sent late.
"""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

KEY = "notify:outbox"
CARD = "notify:failed"
MOST = 40
KEPT_FOR = timedelta(days=3)
# No use once it's late. Anything else is worth knowing afterwards, with its time.
_SOON = {"time to go": timedelta(minutes=10), "time to go soon": timedelta(minutes=15), "sirisai: daily briefing": timedelta(hours=12)}
_WAITS = (1, 2, 5, 10, 15)   # minutes until the next try
_lock = threading.RLock()


def _fewer(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Over a long outage the ordinary ones go before the pressing ones, the oldest first (NEXT_VERSION)."""
    while len(rows) > MOST:
        low = min(r["level"] for r in rows)
        rows.remove(next(r for r in rows if r["level"] == low))
    return rows


def _state(siris: Any) -> dict[str, Any]:
    state = getattr(siris, "state", None)
    return dict((state.get(KEY) if state is not None else None) or {})


def _live(rows: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    return [r for r in rows if now - datetime.fromisoformat(r["at"]) <= _SOON.get((r["title"] or "").lower(), KEPT_FOR)]


def waiting(siris: Any, now: datetime | None = None) -> list[dict[str, Any]]:
    return _live(_state(siris).get("rows") or [], now or datetime.now(UTC))


def keep(siris: Any, title: str | None, message: str, priority: Any = None, why: str = "", now: datetime | None = None, buttons: bool = False) -> bool:
    """One that couldn't be sent. False when there's nowhere to keep it."""
    from app.core import secrets_guard
    from app.notify.client import _ntfy_priority

    if getattr(siris, "state", None) is None or not message:
        return False
    now = now or datetime.now(UTC)
    if buttons:   # they carry a key for one press, so they aren't kept
        message = f"{message}\n(Open SirisOS or SirisAI to answer.)"
    row = {"at": now.isoformat(timespec="seconds"), "title": secrets_guard.redact(title or "")[:120], "message": secrets_guard.redact(message)[:3000], "level": _ntfy_priority(priority) or 3}
    with _lock:
        got = _state(siris)
        rows = _live(got.get("rows") or [], now)
        if not any((r["title"], r["message"]) == (row["title"], row["message"]) for r in rows):   # tried again by whoever sent it
            rows.append(row)
        tries = int(got.get("tries") or 0)
        siris.state.set(KEY, {"rows": _fewer(rows), "tries": tries, "next": got.get("next") or (now + timedelta(minutes=_WAITS[0])).isoformat(), "why": why[:200] or got.get("why") or ""})
    _card(siris, now)
    return True


def _card(siris: Any, now: datetime) -> None:
    from app.core import clock

    rows, feed = waiting(siris, now), getattr(siris, "attention", None)
    if feed is None:
        return
    try:
        if not rows:
            feed.resolve_key(CARD, "Your phone can be reached again")
            return
        zone = clock.get_zone(siris.settings.timezone)
        body = "\n".join(f"- {_time(r, zone, now)}: {r['title'] + ': ' if r['title'] else ''}{r['message'][:200]}" for r in rows[-10:])
        feed.raise_item(CARD, "alert", f"{len(rows)} alert{'s' if len(rows) != 1 else ''} couldn't reach your phone", source="notify", severity="attention",
                        body=f"I'll keep trying and send {'them' if len(rows) != 1 else 'it'} when I can.\n{body}" + (f"\n\nntfy said: {why}" if (why := _state(siris).get("why")) else ""))
    except Exception:  # noqa: BLE001 - they're kept, card or no card
        logger.warning("The card about unsent alerts failed", exc_info=True)


def _time(row: dict[str, Any], zone: Any, now: datetime) -> str:
    at, today = datetime.fromisoformat(row["at"]).astimezone(zone), now.astimezone(zone)
    return at.strftime("%-I:%M %p" if at.date() == today.date() else "%a %-I:%M %p").replace("AM", "am").replace("PM", "pm")


def sent(siris: Any, title: str | None, message: str) -> None:
    """A push went through: that one needn't wait any more, and the others can go."""
    from app.core import secrets_guard

    with _lock:
        got = _state(siris)
        if not got.get("rows"):
            return
        title, message = secrets_guard.redact(title or "")[:120], secrets_guard.redact(message)[:3000]
        rows = [r for r in got["rows"] if (r["title"], r["message"]) != (title, message)]
        siris.state.set(KEY, {**got, "rows": rows, "next": datetime.now(UTC).isoformat()})
    flush(siris)


def _batches(rows: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """The pressing ones first, and long ones (a briefing) by themselves, so none is cut short."""
    out: list[list[dict[str, Any]]] = []
    for some in ([r for r in rows if r["level"] >= 4], [r for r in rows if r["level"] < 4]):
        out += [[r] for r in some if len(r["message"]) > 300]
        short = [r for r in some if len(r["message"]) <= 300]
        out += [short[i:i + 8] for i in range(0, len(short), 8)]
    return out


def _say(rows: list[dict[str, Any]], zone: Any, now: datetime) -> tuple[str | None, str]:
    if len(rows) == 1:
        return rows[0]["title"] or None, f"{rows[0]['message']}\n(From {_time(rows[0], zone, now)}: I couldn't reach your phone then.)"
    return "While I couldn't reach your phone", "\n".join(f"- {_time(r, zone, now)}: {r['title'] + ': ' if r['title'] else ''}{r['message']}" for r in rows)


def flush(siris: "SirisAI", now: datetime | None = None) -> int:
    """Try what's waiting, once it's time to. How many got through."""
    from app.core import clock

    client, now = getattr(siris, "_notify_client", None), now or datetime.now(UTC)
    with _lock:   # one at a time, so nothing's sent twice
        got = _state(siris)
        if not got.get("rows") or client is None or datetime.fromisoformat(got["next"]) > now:
            return 0
        rows = _live(got["rows"], now)
        gone, why = [], ""
        for batch in _batches(rows):
            title, text = _say(batch, clock.get_zone(siris.settings.timezone), now)
            try:
                client.send(text, title=title, priority="high" if batch[0]["level"] >= 4 else None)
            except Exception as exc:  # noqa: BLE001 - still can't: the rest won't either, unless it's this one that's refused
                why = str(exc)[:200]
                code = getattr(getattr(exc, "response", None), "status_code", None)
                if code in (400, 413):
                    continue
                break
            gone += batch
        left = [r for r in rows if r not in gone]
        tries = 0 if gone and not why else int(got.get("tries") or 0) + 1
        siris.state.set(KEY, {"rows": left, "tries": tries, "why": why, "next": (now + timedelta(minutes=_WAITS[min(tries, len(_WAITS) - 1)])).isoformat()} if left else None)
    _card(siris, now)
    return len(gone)


__all__ = ["KEY", "flush", "keep", "sent", "waiting"]
