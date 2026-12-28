"""Timers on hold (4.106.0): "pause the timer", "resume the pasta timer", "cancel all my timers".

A timer is a reminder with a time on it, so pausing cancels that and keeps what was left of it in the state store, which
survives a restart. Resuming sets a new one for the time that was left. A paused timer never goes off by itself.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

KEY = "timers:paused"
KEEP = timedelta(days=2)   # a timer paused and forgotten
_lock = threading.RLock()


def name_of(message: str) -> str:
    """"Pasta timer finished" -> "pasta timer"; a plain one is "timer"."""
    import re

    return re.sub(r"\s*(?:finished|done|is up)?\W*$", "", message, flags=re.I).strip().lower() or "timer"


def running(siris: "SirisAI", now: datetime | None = None) -> list[dict[str, Any]]:
    from app.cortex import jot

    now = now or datetime.now(UTC)
    return [r for r in siris.reminders.list_pending() if jot._is_timer(r) and jot._due(r) > now]  # noqa: SLF001


def every(siris: "SirisAI", now: datetime | None = None) -> list[dict[str, Any]]:
    """[{id, message, seconds, at}], oldest first."""
    now = now or datetime.now(UTC)
    return [p for p in siris.state.get(KEY) or [] if now - datetime.fromisoformat(p["at"]) < KEEP]


def _the_one(rows: list[dict[str, Any]], wanted: int | None, none: str) -> dict[str, Any]:
    if wanted is not None:
        rows = [r for r in rows if r["id"] == wanted]
    if not rows:
        raise ValueError(none)
    if len(rows) > 1:
        raise ValueError("There are several: " + ", ".join(f"{name_of(r['message'])} (id {r['id']})" for r in rows) + ". Say which.")
    return rows[0]


def pause(siris: "SirisAI", reminder_id: int | None = None, now: datetime | None = None) -> dict[str, Any]:
    from app.cortex import jot

    now = now or datetime.now(UTC)
    with _lock:
        row = _the_one(running(siris, now), reminder_id, "There's no timer running.")
        left = jot._due(row) - now  # noqa: SLF001
        if not siris.reminders.cancel(row["id"]):
            raise ValueError("That timer has just gone off.")
        siris.state.set(KEY, [*every(siris, now), {"id": row["id"], "message": row["message"], "seconds": round(left.total_seconds()), "at": now.isoformat()}])
    return {"paused": row["id"], "message": f"Paused the {name_of(row['message'])} with {jot.spoken(left)} left."}


def resume(siris: "SirisAI", paused_id: int | None = None, now: datetime | None = None) -> dict[str, Any]:
    from app.cortex import jot

    now = now or datetime.now(UTC)
    with _lock:
        row = _the_one(every(siris, now), paused_id, "There's no paused timer.")
        left = timedelta(seconds=max(1, row["seconds"]))
        new = siris.reminders.create(row["message"], now + left)
        siris.state.set(KEY, [p for p in every(siris, now) if p["id"] != row["id"]])
    return {"id": new["id"], "resumed": row["id"], "message": f"The {name_of(row['message'])} is going again, with {jot.spoken(left)} left."}


def drop(siris: "SirisAI", paused_id: int, now: datetime | None = None) -> bool:
    with _lock:
        rows = every(siris, now)
        siris.state.set(KEY, [p for p in rows if p["id"] != paused_id])
        return any(p["id"] == paused_id for p in rows)


def cancel_all(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any]:
    with _lock:
        going, held = running(siris, now), every(siris, now)
        names = [name_of(r["message"]) for r in going if siris.reminders.cancel(r["id"])] + [name_of(p["message"]) for p in held]
        siris.state.set(KEY, [])
    was = [{"message": r["message"], "at": f"{r['due_at']}+00:00"} for r in going]
    if not names:
        return {"cancelled": 0, "message": "There's no timer running."}
    return {"cancelled": len(names), "was": was, "message": f"Okay, the {names[0]} is cancelled." if len(names) == 1 else f"Okay, {'both' if len(names) == 2 else f'all {len(names)}'} timers are cancelled: {', '.join(names[:-1])} and {names[-1]}."}


def said(siris: "SirisAI", what: str = "", now: datetime | None = None) -> str:
    """"The pasta timer is paused with 4 minutes left."; "" when none is."""
    from app.cortex import jot

    rows = every(siris, now)
    rows = jot._named(rows, what) or ([] if what else rows)  # noqa: SLF001
    return " ".join(f"The {name_of(p['message'])} is paused with {jot.spoken(timedelta(seconds=p['seconds']))} left." for p in rows)


__all__ = ["cancel_all", "drop", "every", "name_of", "pause", "resume", "running", "said"]
