"""When to leave (4.85.0): "Leave by 8:40 am for Dentist: 25 minutes, traffic is heavy".

Off until you choose a traffic service, because it has to be told where you're starting and where you're going.
SIRISAI_LEAVE_BY=waze asks Home Assistant's own Waze Travel Time integration, which needs no key; Waze then sees the
two places and nothing else (not the event's name, and not who you are).

For an event with a street address, the drive is looked up about three hours before, again from 45 minutes before you'd
have to go, and every ten minutes until it's said, SIRISAI_LEAVE_BY_NOTICE_MINUTES (15) before it's time.
SIRISAI_LEAVE_BY_EXTRA_MINUTES (5) is added for parking and shoes.

Where you start is the Home Assistant zone you're in (home, or work): a saved place, never your live location. When
you're out somewhere else, nothing is asked or said.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock
from app.meetings.prep import _when

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

SOURCE = "leave_by"
KEY = "leave_by:events"
AHEAD = timedelta(hours=3)
CLOSER = timedelta(minutes=45)
AGAIN = timedelta(minutes=9)
NEARBY = 4   # minutes: next door needs no warning
_ONLINE = re.compile(r"https?://|\b(?:zoom|teams|google meet|webex|online|phone|call|video)\b", re.I)
_STREET = re.compile(r"\b\d+[a-z]?(?:[/\-]\d+)?\s+(?:[A-Za-z'.]+\s+){1,4}?(?:st|street|rd|road|ave|avenue|dr|drive|ln|lane|ct|court|pl|place|pde|parade|hwy|highway|"
                     r"blvd|boulevard|cres|crescent|tce|terrace|way|close|cl|grove|gr|circuit|cct|esplanade|esp|quay|square|sq|walk|mall)\b", re.I)


def address(location: Any) -> str | None:
    """The event's place when it's somewhere to drive to."""
    text = " ".join(str(location or "").replace("\n", ", ").split())
    if not text or _ONLINE.search(text) or not _STREET.search(text):
        return None
    return text[:200]


def _told(siris: "SirisAI", event: dict[str, Any]) -> str | None:
    """Its location is a place you've told SirisAI about ("Gym"), not a street (NEXT_VERSION)."""
    from app.household import places

    where = " ".join(str(event.get("location") or "").split())
    row = places.known(siris).get(places.plain(where)) if where else None
    return (row["address"] or f"{row['lat']:.5f},{row['lon']:.5f}") if row else None


def _start(siris: "SirisAI") -> str | None:
    """The coordinates of the zone you're in, or None."""
    from app.hub import homewatch

    here = homewatch.whereabouts(siris)
    if not here.zone or here.zone == "not_home" or here.driving:
        return None
    for s in siris._home_assistant_client.list_states():  # noqa: SLF001
        entity = str(s.get("entity_id", ""))
        attrs = s.get("attributes") or {}
        if entity.startswith("zone.") and (here.zone == "home" and entity == "zone.home" or here.zone == attrs.get("friendly_name")):
            if attrs.get("latitude") is not None and attrs.get("longitude") is not None:
                return f"{float(attrs['latitude']):.5f},{float(attrs['longitude']):.5f}"
    return None


def drive(siris: "SirisAI", start: str, to: str, realtime: bool = True) -> float | None:
    """Minutes by car, from Waze through Home Assistant."""
    answer = siris._home_assistant_client.ask_service("waze_travel_time", "get_travel_times", {  # noqa: SLF001
        "origin": start, "destination": to, "region": siris.settings.leave_by_region, "realtime": realtime, "units": "metric"})
    times = [float(r["duration"]) for r in answer.get("routes") or [] if r.get("duration") is not None]
    return min(times) if times else None


def _say(when: datetime, zone: Any) -> str:
    return f"{when.astimezone(zone):%-I:%M %p}".replace("AM", "am").replace("PM", "pm")


def check(siris: "SirisAI", now: datetime | None = None) -> list[str]:
    if siris.settings.leave_by != "waze" or getattr(siris, "calendar", None) is None or getattr(siris, "_home_assistant_client", None) is None:
        return []
    now = now or datetime.now(UTC)
    known = {k: v for k, v in (siris.state.get(KEY) or {}).items() if datetime.fromisoformat(v["start"]) > now - timedelta(hours=1)}
    notice, extra = timedelta(minutes=siris.settings.leave_by_notice_minutes), timedelta(minutes=siris.settings.leave_by_extra_minutes)
    zone = clock.get_zone(siris.settings.timezone)
    said, start_from = [], None
    for event in siris.calendar.events_between(now, now + AHEAD):
        starts, to = _when(event.get("start")), address(event.get("location")) or _told(siris, event)
        if starts is None or to is None or not now < starts <= now + AHEAD:
            continue
        key = f"{starts.astimezone(UTC):%Y%m%dT%H%M}:{to.lower()[:80]}"
        entry = known.setdefault(key, {"start": starts.isoformat()})
        if entry.get("done"):
            continue
        minutes = entry.get("minutes")
        if minutes is not None:
            go = starts - timedelta(minutes=minutes) - extra
            last = datetime.fromisoformat(entry["asked"])
            if now < go - max(CLOSER, notice) or now - last < AGAIN:
                continue
        elif entry.get("asked") and now - datetime.fromisoformat(entry["asked"]) < AGAIN * 3:
            continue
        start_from = start_from or _start(siris)
        if start_from is None:
            break
        entry["asked"] = now.isoformat()
        try:
            minutes = drive(siris, start_from, to)
        except Exception as exc:  # noqa: BLE001
            entry["failed"] = entry.get("failed", 0) + 1
            logger.info("Waze couldn't be asked: %s", exc)
            if entry["failed"] == 2:
                siris.attention.raise_item(f"{SOURCE}:broken", "alert", "Can't work out when to leave", source=SOURCE, severity="info",
                                           body="Home Assistant's Waze Travel Time integration didn't answer. In Home Assistant: Settings, Devices & services, "
                                                f"Add integration, Waze Travel Time. ({str(exc)[:150]})")
            continue
        if minutes is None:
            continue
        siris.attention.resolve_key(f"{SOURCE}:broken", "It answers again")
        entry["minutes"] = minutes
        go = starts - timedelta(minutes=minutes) - extra
        if minutes <= NEARBY:
            entry["done"] = True
            continue
        if now < go - notice - timedelta(minutes=2):
            continue
        entry["done"] = True
        heavy = ""
        try:
            usual = drive(siris, start_from, to, realtime=False)
            if usual and minutes >= usual * 1.25 and minutes - usual >= 5:
                heavy = f", {minutes - usual:.0f} more than usual with the traffic"
        except Exception:  # noqa: BLE001 - only a comparison
            pass
        title = " ".join(str(event.get("summary") or "your next event").split())[:80]
        text = f"{f'Leave by {_say(go, zone)}' if go > now else 'Leave now'} for {title} at {_say(starts, zone)}: about {minutes:.0f} minutes' drive{heavy}."
        siris.attention.raise_item(f"{SOURCE}:{key}", "alert", text[:200], source=SOURCE, severity="attention", body=f"To {to}")
        if siris.tools.get("notify") is not None:
            try:
                siris.run_tool("notify", {"title": "Time to go soon" if go > now else "Time to go", "message": text, "priority": "high"}, trigger="leave by: an event with an address is coming up")
            except Exception:  # noqa: BLE001 - it's in the feed either way
                logger.info("Couldn't push when to leave", exc_info=True)
        said.append(text)
    siris.state.set(KEY, known)
    for item in siris.attention.list(limit=300):   # over once the event has started
        entry = known.get(item["key"].removeprefix(f"{SOURCE}:")) if item["source"] == SOURCE else None
        if item["source"] == SOURCE and not item["key"].endswith(":broken") and (entry is None or datetime.fromisoformat(entry["start"]) <= now):
            siris.attention.close(item["id"], "done", "It's started")
    return said
