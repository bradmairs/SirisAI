"""Quiet for a while (NEXT_VERSION): "don't disturb me for an hour".

Until then notifications are held as they are overnight (app/notify/routing.py) and nobody's announced at the door or
told things out loud. Reminders and anything urgent still come through. When it ends, what was held comes in one message.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)
KEY = "quiet:until"
LONGEST = timedelta(hours=36)
CATEGORY = "quiet for a while"


def until(siris: "SirisAI", now: datetime | None = None) -> datetime | None:
    state = getattr(siris, "state", None)
    kept = state.get(KEY) if state is not None else None
    at = datetime.fromisoformat(kept) if kept else None
    return at if at is not None and at > (now or datetime.now(UTC)) else None


def start(siris: "SirisAI", length: timedelta, now: datetime | None = None) -> dict[str, Any]:
    from app.cortex.later import said_when
    from app.core import clock

    now = now or datetime.now(UTC)
    at = now + min(length, LONGEST)
    siris.state.set(KEY, at.isoformat())
    said = said_when(at, now, clock.get_zone(siris.settings.timezone))
    return {"until": at.isoformat(), "message": f"Okay, quiet until {said.removeprefix('at ')}. Reminders and anything urgent will still come through."}


def stop(siris: "SirisAI") -> dict[str, Any]:
    was = until(siris) is not None
    siris.state.set(KEY, datetime.now(UTC).isoformat() if was else None)   # the check below passes on what was held
    return {"until": None, "message": "Okay, you'll hear from me as usual." if was else "I wasn't holding anything back."}


def check(siris: "SirisAI", now: datetime | None = None) -> str | None:
    """Every minute while there's an end to wait for: once it's over, say what was held."""
    from app.notify import routing

    if not siris.state.get(KEY) or until(siris, now) is not None:
        return None
    siris.state.set(KEY, None)
    if routing.in_quiet_hours(siris, now):
        return None   # the night's now: the morning briefing reads them
    held = siris.pending_notifications.take(CATEGORY)
    if not held or siris.tools.get("notify") is None:
        return None
    text = "\n".join(f"- {h['message']}" for h in held[:10]) + (f"\nand {len(held) - 10} more" if len(held) > 10 else "")
    try:
        siris.run_tool("notify", {"title": "While it was quiet", "message": text}, trigger="quiet time ended")
    except Exception:  # noqa: BLE001 - kept for the briefing instead
        logger.info("Couldn't send what was held", exc_info=True)
        for h in held:
            siris.pending_notifications.queue(h["message"], h["severity"], CATEGORY)
        return None
    return text


__all__ = ["CATEGORY", "KEY", "check", "start", "stop", "until"]
