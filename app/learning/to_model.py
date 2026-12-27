"""What still had to go to the model (NEXT_VERSION).

An everyday question answered without the model takes a moment; one that isn't takes seconds, and a small model gets more
of them wrong. Which ones those are at home is something only this SirisAI knows, so it keeps count: the words, how
often, how long it took and which tools were used. The checks page lists them, the most waited for first, with a button
to copy the list, so the next version can answer them straight away.

Kept on this machine only, for five weeks; never for guests, children or the nightly tests, and never sent anywhere.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.learning.stumbles import _plain, _yours

if TYPE_CHECKING:
    from app.core.siris import SirisAI

KEY = "to_model"
KEEP = timedelta(days=35)
MOST = 300
LONGEST = 140   # longer than this is a talk, not an everyday question
WITHOUT = {"quick", "learn", "why", "dig"}


def every(siris: "SirisAI", now: datetime | None = None, days: int | None = None) -> list[dict[str, Any]]:
    """The most time spent waiting first."""
    since = (now or datetime.now(UTC)) - (timedelta(days=days) if days else KEEP)
    rows = [r for r in siris.state.get(KEY) or [] if datetime.fromisoformat(r["at"]) >= since]
    return sorted(rows, key=lambda r: (-r["ms"], r["said"]))


def note(siris: "SirisAI", said: str, path: str, ms: float, tools: list[str], now: datetime | None = None) -> None:
    from app.core import guest, secrets_guard

    said = " ".join((said or "").split())
    if path in WITHOUT or not _yours() or guest.is_on(siris) or not 4 <= len(_plain(said)) or len(said) > LONGEST:
        return
    said = secrets_guard.redact(said)
    now = now or datetime.now(UTC)
    rows = [r for r in siris.state.get(KEY) or [] if datetime.fromisoformat(r["at"]) >= now - KEEP]
    had = next((r for r in rows if _plain(r["said"]) == _plain(said)), None)
    rows = [r for r in rows if r is not had]
    rows.append({"said": said, "at": now.isoformat(), "times": (had["times"] if had else 0) + 1, "ms": round((had["ms"] if had else 0) + ms),   # ms: altogether
                 "tools": list(dict.fromkeys(tools))[:4]})
    siris.state.set(KEY, rows[-MOST:])


def drop(siris: "SirisAI", said: str = "") -> bool:
    """One, or all of them."""
    rows = list(siris.state.get(KEY) or [])
    kept = [r for r in rows if _plain(r["said"]) != _plain(said)] if said else []
    siris.state.set(KEY, kept)
    return len(kept) < len(rows)


def told(siris: "SirisAI", now: datetime | None = None, days: int = 7) -> str:
    rows = every(siris, now, days)
    if not rows:
        return "Nothing that I've kept: everything short was answered without the model."
    n = sum(r["times"] for r in rows)
    first = [f"\"{r['said'].rstrip(' .!?')}\" ({r['ms'] / r['times'] / 1000:.0f} seconds{f', {r["times"]} times' if r['times'] > 1 else ''})" for r in rows[:3]]
    listed = first[0] if len(first) == 1 else f"{', '.join(first[:-1])} and {first[-1]}"
    return f"{n} question{'s' if n != 1 else ''} in the last {days} days went to the model. The longest waits: {listed}. The whole list is on the checks page, with a button to copy it."


__all__ = ["drop", "every", "note", "told"]
