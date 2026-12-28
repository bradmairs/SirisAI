"""What was sent lately (4.113.0): "what was that notification?", "why did I get that?". Every push passes through
app/notify/routing.py, which notes it here with where it went; the last thirty are kept, without anything secret."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

KEY = "notify:sent"
MOST = 30


def note(siris: "SirisAI", title: str | None, message: str, where: str, now: datetime | None = None) -> None:
    from app.core import secrets_guard

    row = {"at": (now or datetime.now(UTC)).astimezone(UTC).isoformat(timespec="seconds"), "title": secrets_guard.redact(title or "")[:120], "message": secrets_guard.redact(message or "")[:400], "where": where}
    siris.state.set(KEY, [*(siris.state.get(KEY) or []), row][-MOST:])


def lately(siris: "SirisAI", hours: float = 48, now: datetime | None = None) -> list[dict[str, Any]]:
    """Newest first."""
    cut = (now or datetime.now(UTC)) - timedelta(hours=hours)
    return [r for r in reversed(siris.state.get(KEY) or []) if datetime.fromisoformat(r["at"]) >= cut]
