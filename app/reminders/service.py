"""Reminders and timers (see app/db/models.py's Reminder).

`parse_when` turns what a person says ("in 10 minutes" is handled by the
tool; "19:00", "7:30pm", or a full ISO date-time here) into a UTC moment,
in SirisAI's configured timezone.
"""

import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.core.clock import get_zone
from app.db.models import Reminder
from app.reminders import repeat

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
_CLOCK_RE = re.compile(r"^\s*(\d{1,2})(?::(\d{2}))?\s*([ap]m)?\s*$", re.IGNORECASE)


def parse_when(text: str, tz_name: str, now: datetime | None = None) -> datetime:
    """A moment in UTC. A bare clock time ("19:00", "7:30pm") means its next
    occurrence -- today if still ahead, otherwise tomorrow. A full ISO
    date-time without a zone is read in `tz_name`. Raises ValueError."""
    zone = get_zone(tz_name)
    local_now = (now or datetime.now(UTC)).astimezone(zone)
    match = _CLOCK_RE.match(text)
    if match:
        hour, minute, meridiem = int(match.group(1)), int(match.group(2) or 0), (match.group(3) or "").lower()
        if meridiem == "pm" and hour < 12:
            hour += 12
        elif meridiem == "am" and hour == 12:
            hour = 0
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError(f"'{text}' isn't a valid time of day.")
        due = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if due <= local_now:
            due += timedelta(days=1)
        return due.astimezone(UTC)
    try:
        parsed = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(
            f"Couldn't read '{text}' as a time. Use a clock time like '19:00' or a date-time like '2026-09-27T07:30'."
        ) from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=zone)
    return parsed.astimezone(UTC)


class ReminderStore:
    def __init__(self, session_factory: sessionmaker, timezone: str = "UTC") -> None:
        self._session_factory = session_factory
        self.timezone = timezone

    def create(self, message: str, due_at_utc: datetime, repeat: str | None = None) -> dict[str, Any]:
        """`repeat`: a rule from app/reminders/repeat.py."""
        with self._session_factory() as session:
            row = Reminder(message=message, due_at=due_at_utc.astimezone(UTC).replace(tzinfo=None), repeat=repeat)
            session.add(row)
            session.commit()
            return self._serialize(row)

    def list_pending(self) -> list[dict[str, Any]]:
        with self._session_factory() as session:
            rows = session.scalars(select(Reminder).where(Reminder.status == "pending").order_by(Reminder.due_at)).all()
            return [self._serialize(r) for r in rows]

    def cancel(self, reminder_id: int) -> bool:
        with self._session_factory() as session:
            row = session.get(Reminder, reminder_id)
            if row is None or row.status != "pending":
                return False
            row.status = "cancelled"
            session.commit()
            return True

    def change(self, reminder_id: int, *, due_at_utc: datetime | None = None, message: str | None = None, rule: str | None = None,
               once: bool = False) -> dict[str, Any] | None:
        """4.90.0: the same reminder at another time. `rule`: what it repeats by from now on ("" for no more). `once`:
        only this time, so the next one of a repeating reminder is made now, from when this one was due; its id is `next_id`."""
        with self._session_factory() as session:
            row = session.get(Reminder, reminder_id)
            if row is None or row.status != "pending":
                return None
            coming = None
            if once and row.repeat:
                coming = self._next(session, row)
                row.repeat = None
            if rule is not None:
                row.repeat = rule or None
            if due_at_utc is not None:
                row.due_at, row.attempts = due_at_utc.astimezone(UTC).replace(tzinfo=None), 0
            row.message = message or row.message
            session.commit()
            return {**self._serialize(row), **({"next_id": coming.id} if coming is not None else {})}

    def get(self, reminder_id: int) -> dict[str, Any] | None:
        with self._session_factory() as session:
            row = session.get(Reminder, reminder_id)
            return self._serialize(row) if row is not None else None

    def _next(self, session: Any, row: Reminder) -> Reminder | None:
        """The one after a repeating reminder, made with whatever ends this one so there's always one waiting."""
        if not row.repeat:
            return None
        was = row.due_at.replace(tzinfo=UTC)
        try:
            at = repeat.following(row.repeat, max(was, datetime.now(UTC)), get_zone(self.timezone), was)
        except repeat.Finished:   # "until 6", and it's 6
            return None
        except ValueError:
            logger.exception("Reminder %s can't repeat", row.id)
            return None
        coming = Reminder(message=row.message, due_at=at.replace(tzinfo=None), repeat=row.repeat)
        session.add(coming)
        return coming

    def done(self, reminder_id: int) -> bool:
        """Ticked off before it was due: a repeating one still comes round next time."""
        with self._session_factory() as session:
            row = session.get(Reminder, reminder_id)
            if row is None or row.status != "pending":
                return False
            row.status = "cancelled"
            self._next(session, row)
            session.commit()
            return True

    def skip(self, reminder_id: int) -> dict[str, Any] | None:
        """Leave out the next one of a repeating reminder (NEXT_VERSION). Gives the one after it, or None if there isn't one."""
        with self._session_factory() as session:
            row = session.get(Reminder, reminder_id)
            if row is None or row.status != "pending" or (coming := self._next(session, row)) is None:
                return None
            row.status = "cancelled"
            session.commit()
            return self._serialize(coming)

    def last_sent(self, since_utc: datetime, reminder_id: int | None = None) -> dict[str, Any] | None:
        """The newest reminder that has gone off since then, or that one."""
        cutoff = since_utc.astimezone(UTC).replace(tzinfo=None)
        with self._session_factory() as session:
            asked = select(Reminder).where(Reminder.status == "sent", Reminder.delivered_at >= cutoff)
            if reminder_id is not None:
                asked = asked.where(Reminder.id == reminder_id)
            row = session.scalars(asked.order_by(Reminder.delivered_at.desc(), Reminder.id.desc()).limit(1)).first()
            return self._serialize(row) if row is not None else None

    def sent_between(self, start_utc: datetime, end_utc: datetime) -> list[dict[str, Any]]:
        """What went off in that time, oldest first, with when it did (4.106.0)."""
        first, end = (t.astimezone(UTC).replace(tzinfo=None) for t in (start_utc, end_utc))
        with self._session_factory() as session:
            rows = session.scalars(select(Reminder).where(Reminder.status == "sent", Reminder.delivered_at >= first, Reminder.delivered_at < end)
                                   .order_by(Reminder.delivered_at, Reminder.id)).all()
            return [{**self._serialize(r), "delivered_at": r.delivered_at.isoformat()} for r in rows if r.delivered_at is not None]

    def due(self, now_utc: datetime | None = None) -> list[dict[str, Any]]:
        cutoff = (now_utc or datetime.now(UTC)).astimezone(UTC).replace(tzinfo=None)
        with self._session_factory() as session:
            rows = session.scalars(
                select(Reminder).where(Reminder.status == "pending", Reminder.due_at <= cutoff).order_by(Reminder.due_at)
            ).all()
            return [self._serialize(r) for r in rows]

    def mark_sent(self, reminder_id: int) -> None:
        with self._session_factory() as session:
            row = session.get(Reminder, reminder_id)
            if row is not None:
                row.status = "sent"
                row.delivered_at = datetime.now(UTC).replace(tzinfo=None)
                self._next(session, row)
                session.commit()

    def record_failure(self, reminder_id: int) -> str:
        """Count a failed delivery; after MAX_ATTEMPTS the reminder is marked
        failed so a broken notifier can't retry it forever."""
        with self._session_factory() as session:
            row = session.get(Reminder, reminder_id)
            if row is None:
                return "gone"
            row.attempts += 1
            if row.attempts >= MAX_ATTEMPTS:
                row.status = "failed"
                self._next(session, row)   # one that couldn't be sent doesn't end the rest
            session.commit()
            return row.status

    @staticmethod
    def _serialize(row: Reminder) -> dict[str, Any]:
        return {
            "id": row.id,
            "message": row.message,
            "due_at": row.due_at.isoformat(),
            "status": row.status,
            "attempts": row.attempts,
            "created_at": row.created_at.isoformat(),
            **({"repeat": row.repeat, "repeats": repeat.words(row.repeat)} if row.repeat else {}),
        }
