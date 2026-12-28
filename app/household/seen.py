"""Which of Frigate's detections haven't been dealt with yet, for the intruder check and the door (NEXT_VERSION).

An event is listed once Frigate is sure of it, but dated from when it first saw something. So one can turn up dated
before the last one dealt with: a person at the back door that took ten seconds to be sure of, behind one at the front.
Going only by the newest time, it was never looked at. The last few minutes are kept by id instead.
"""

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

LATE = timedelta(minutes=3)


def when(event: dict[str, Any] | str) -> datetime:
    at = datetime.fromisoformat(event if isinstance(event, str) else event["start_time"])
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def new(siris: "SirisAI", key: str, events: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]] | None:
    """The new ones, oldest first; None the first time, when everything there is old."""
    events = sorted((e for e in events if e.get("start_time")), key=lambda e: e["start_time"])
    cursor = siris.state.get(key)
    newest = max([e["start_time"] for e in events] + ([cursor] if cursor else []), default=now.isoformat())
    dealt = siris.state.get(f"{key}:ids")
    siris.state.set(key, newest)
    back = when(newest) - LATE
    siris.state.set(f"{key}:ids", [e.get("id") for e in events if when(e) >= back])
    if cursor is None:
        return None
    since = when(cursor)
    return [e for e in events if (at := when(e)) > since
            or dealt is not None and e.get("id") and e["id"] not in dealt and at >= since - LATE]
