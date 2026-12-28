"""Calendar events, remembered (4.80.2).

A calendar read took about 3 seconds: iCloud is asked who you are, which
calendars there are, then for each one's events. Health, trips, the day's
plan, the HUD and SirisOS's Home all wait for it, and mostly want the same
few weeks. So one wide window (WINDOW_BEFORE to WINDOW_AFTER around now) is
fetched and every question inside it is answered from that.

- Up to FRESH_SECONDS old: the answer, as it is.
- Up to STALE_SECONDS old: the answer straight away, and a refresh starts
  behind it, so a change made on your phone shows the next time you look.
- Older, or never read: it waits for the calendar, and an error is an error.
  A calendar that stops answering is never hidden for longer than that.

The scheduler's `calendar_warm` job keeps it warm, so the first look of the
morning is quick too. Adding, moving or removing an event forgets the window. Checking for a clash
and checking an event was saved ask the calendar itself (`CalendarSet.events_now`).
"""

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.core import patience

logger = logging.getLogger(__name__)

FRESH_SECONDS = 60.0
STALE_SECONDS = 900.0
FAILED_SECONDS = 10.0   # how long a read that failed isn't tried again
WINDOW_BEFORE = timedelta(days=35)
WINDOW_AFTER = timedelta(days=400)


class RememberedCalendar:
    """Any calendar source (iCloud, a feed), answering from the last read."""

    def __init__(self, source: Any, timezone: str = "UTC", clock: Callable[[], float] = time.monotonic) -> None:
        self.name = source.name
        self.live = source
        self._zone = ZoneInfo(timezone)
        self._clock = clock
        self._lock = threading.Lock()  # guards the fields below
        self._reading = threading.Lock()  # one read of the calendar at a time
        self._kept: tuple[float, datetime, datetime, list[dict[str, Any]]] | None = None
        self._forgotten = 0
        self._failed: tuple[float, Exception] | None = None   # 4.131.0

    def events_between(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        now = datetime.now(UTC)
        if self._aware(start) < now - WINDOW_BEFORE + timedelta(days=2) or self._aware(end) > now + WINDOW_AFTER - timedelta(days=2):
            return self.live.events_between(start, end)
        kept = self._kept
        age = self._clock() - kept[0] if kept else None
        if kept is None or age is None or age > STALE_SECONDS or not self._covers(kept, start, end):
            kept = self.refresh(newer_than=kept[0] if kept else None)
        elif age > FRESH_SECONDS:
            self._refresh_behind()
        return [dict(e) for e in kept[3] if self._overlaps(e, self._aware(start), self._aware(end))]

    def refresh(self, newer_than: float | None = None) -> tuple[float, datetime, datetime, list[dict[str, Any]]]:
        """Read the window now. Several askers at once share one read."""
        with self._reading:
            kept = self._kept
            if kept is not None and kept[0] != newer_than and self._clock() - kept[0] <= FRESH_SECONDS:
                return kept
            if self._failed is not None and self._clock() - self._failed[0] < FAILED_SECONDS:
                raise self._failed[1]   # the ones who waited behind that read, and the next question in the same breath
            before = self._forgotten
            started, now = self._clock(), datetime.now(UTC)
            first, last = now - WINDOW_BEFORE, now + WINDOW_AFTER
            try:
                fresh = (started, first, last, self.live.events_between(first, last))
            except Exception as exc:
                self._failed = (self._clock(), exc)
                if isinstance(exc, OSError):
                    patience.did_not_answer(self, str(exc), "your calendar")   # NEXT_VERSION
                raise
            self._failed = None
            with self._lock:
                if before == self._forgotten:  # an event added meanwhile isn't in this read
                    self._kept = fresh
            return fresh

    def forget(self) -> None:
        with self._lock:
            self._kept = None
            self._failed = None
            self._forgotten += 1

    def create_event(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            return self.live.create_event(*args, **kwargs)
        finally:
            self.forget()

    def move_event(self, *args: Any) -> dict[str, Any]:
        try:
            return self.live.move_event(*args)
        finally:
            self.forget()

    def delete_event(self, *args: Any) -> dict[str, Any]:
        try:
            return self.live.delete_event(*args)
        finally:
            self.forget()

    def _refresh_behind(self) -> None:
        if self._reading.locked():
            return

        def run() -> None:
            try:
                kept = self._kept
                self.refresh(newer_than=kept[0] if kept else None)
            except Exception as exc:  # noqa: BLE001 - the last answer still stands until STALE_SECONDS
                logger.warning("Calendar %s couldn't be refreshed: %s", self.name, exc)

        threading.Thread(target=run, name="calendar-refresh", daemon=True).start()

    def _covers(self, kept: tuple[float, datetime, datetime, Any], start: datetime, end: datetime) -> bool:
        return kept[1] <= self._aware(start) and self._aware(end) <= kept[2]

    def _aware(self, value: datetime) -> datetime:
        return value if value.tzinfo else value.replace(tzinfo=self._zone)

    def _moment(self, value: Any) -> datetime | None:
        try:
            if isinstance(value, str) and len(value) <= 10:
                d = date.fromisoformat(value)
                return datetime(d.year, d.month, d.day, tzinfo=self._zone)
            return self._aware(datetime.fromisoformat(str(value)))
        except ValueError:
            return None

    def _overlaps(self, event: dict[str, Any], start: datetime, end: datetime) -> bool:
        first = self._moment(event.get("start"))
        if first is None:
            return True  # no time SirisAI can read: shown, as before
        last = self._moment(event.get("end"))
        if last is None:
            all_day = len(str(event.get("start"))) <= 10
            last = first + timedelta(days=1) if all_day else first
        return first < end and (last > start or (first == last and first >= start))


def warm(siris: Any) -> None:
    """Keep every remembered calendar fresh (the `calendar_warm` job)."""
    calendar = getattr(siris, "calendar", None)
    if calendar is not None:
        calendar.warm()
