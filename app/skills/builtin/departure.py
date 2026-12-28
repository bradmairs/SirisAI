"""Heads-up when you leave: anything left open, what's coming up, and
whether you'll want an umbrella -- in one push, at the moment it's useful.

Runs on request ("I'm heading out" in chat, or an iOS Shortcut calling
/siris/ask or the tool endpoint), and automatically when the house empties only
with SIRISAI_DEPARTURE_ON_LEAVE=true (off since 4.43.0: it arrived after you'd left). It gathers:

- Home Assistant: open covers (garage doors, gates), unlocked locks, lights
  left on, media still playing.
- The next calendar event in SIRISAI_DEPARTURE_EVENT_WINDOW_HOURS (3), from
  CalDAV or Home Assistant calendars.
- Today's rain chance from the forecast (warned at 50%+).

With something left open, the push carries a one-tap "Run Away protocol"
button (milestone 109) when SIRISAI_PUBLIC_BASE_URL is set. Travel time is
not included -- no maps integration here.
"""

import json
import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock
from app.skills.base import Skill

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)
_NOTHING_ON = "nothing's coming up soon"


def _left_open(siris: "SirisAI") -> list[str]:
    from app.cortex import clarify

    client = siris._home_assistant_client
    if client is None:
        return []
    states = client.list_states()
    name = lambda s: (s.get("attributes") or {}).get("friendly_name") or s["entity_id"]  # noqa: E731
    found = []
    covers = [name(s) for s in states if s["entity_id"].startswith("cover.") and s.get("state") in ("open", "opening")
              and (s.get("attributes") or {}).get("device_class") in ("garage", "gate", "door", None)]
    if covers:
        found.append(f"{', '.join(covers)} {'is' if len(covers) == 1 else 'are'} open")
    locks = [name(s) for s in states if s["entity_id"].startswith("lock.") and s.get("state") == "unlocked"]
    if locks:
        found.append(f"{', '.join(locks)} {'is' if len(locks) == 1 else 'are'} unlocked")
    silent = [name(s) for s in states if s["entity_id"].startswith("lock.") and s.get("state") in ("unavailable", "unknown", "jammed")]
    if silent:   # 4.89.1
        found.append(f"{', '.join(silent)} {'isn' if len(silent) == 1 else 'aren'}'t answering, so check {'it' if len(silent) == 1 else 'them'}")
    lights = [name(s) for s in clarify.lit(states)]
    if lights:
        found.append(f"{len(lights)} light{'s' if len(lights) != 1 else ''} on ({', '.join(lights[:4])})")
    media = [name(s) for s in states if s["entity_id"].startswith("media_player.") and s.get("state") == "playing"]
    if media:
        found.append(f"{', '.join(media)} still playing")
    return found


def _next_event(siris: "SirisAI", now: datetime, missed: list[str]) -> str | None:
    window = timedelta(hours=siris.settings.departure_event_window_hours)
    events: list[dict[str, Any]] = []
    if siris.tools.get("calendar_upcoming_events") is not None:
        try:
            events = siris.tools.get("calendar_upcoming_events").run(days_ahead=1)  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001 - said, not taken for an empty calendar
            logger.info("The departure check couldn't read the calendar", exc_info=True)
            missed.append("your calendar")
    upcoming = []
    for event in events:
        start = event.get("start")
        if not isinstance(start, str) or "T" not in start:
            continue  # all-day events aren't "leaving for" anything
        when = datetime.fromisoformat(start.replace("Z", "+00:00"))
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        if now <= when <= now + window:
            upcoming.append((when, event.get("summary") or "an event"))
    if not upcoming:
        return None
    when, summary = min(upcoming)
    minutes = int((when - now).total_seconds() // 60)
    local = when.astimezone(clock.get_zone(siris.settings.timezone)).strftime("%H:%M")
    return f"'{summary}' at {local} starts in {minutes} min"


def _rain(siris: "SirisAI", missed: list[str]) -> str | None:
    tool = siris.tools.get("weather_forecast")
    if tool is None:
        return None
    try:
        today = tool.run(days=1)[0]
    except Exception:  # noqa: BLE001
        logger.info("The departure check couldn't read the forecast", exc_info=True)
        missed.append("the forecast")
        return None
    chance = today.get("rain_chance_percent")
    if chance is not None and chance >= 50:
        return f"{chance}% chance of rain today ({today.get('conditions')}) -- take an umbrella"
    return None


class DepartureCheckSkill(Skill):
    name = "departure_check"
    description = (
        "Heads-up for someone leaving home: doors/garage left open, locks unlocked, lights or media left on, the "
        "next calendar event, and whether rain is expected. Use for 'I'm heading out' / 'I'm leaving'."
    )
    parameters = {
        "type": "object",
        "properties": {"notify": {"type": "boolean", "description": "Also send it as a push notification."}},
        "required": [],
    }

    def run(self, siris: "SirisAI", notify: bool = False, now: datetime | None = None, **kwargs: Any) -> Any:
        now = now or datetime.now(UTC)
        left_open = _left_open(siris)
        missed: list[str] = []
        event = _next_event(siris, now, missed)
        rain = _rain(siris, missed)
        car_line = None
        if siris.tools.get("car_status") is not None:
            try:
                car = siris.tools.get("car_status").run()  # type: ignore[union-attr]
                if car.get("low_battery"):
                    car_line = f"{car['name'][0].upper()}{car['name'][1:]} is at {car['battery']:.0f}% and not plugged in"
            except Exception:
                car_line = None
        parts = []
        if left_open:
            parts.append("Before you go: " + "; ".join(left_open) + ".")
        if event:
            parts.append(f"Coming up: {event}.")
        if rain:
            parts.append(rain[0].upper() + rain[1:] + ".")
        if car_line:
            parts.append(car_line + ".")
        shuts = parts or siris._home_assistant_client is None or any(   # 4.90.2: nothing to ask isn't closed up
            s["entity_id"].startswith(("lock.", "cover.")) for s in siris._home_assistant_client.list_states())
        summary = " ".join(parts) or (f"All good -- {'everything' if shuts else 'nothing'}'s {'closed up' if shuts else 'left on'} and {_NOTHING_ON}." if siris._home_assistant_client is not None
                                      else "Nothing's coming up soon. I can't see the house: Home Assistant isn't set up.")
        if missed:   # NEXT_VERSION: nothing read isn't nothing on
            summary = f"{summary.replace(f' and {_NOTHING_ON}', '') if 'your calendar' in missed else summary} I couldn't check {' or '.join(missed)}."
        result = {"summary": summary, "left_open": left_open, "next_event": event, "rain": rain, "car": car_line, "notified": False}

        if notify and siris.tools.get("notify") is not None:
            actions = None
            from app.protocols import service as protocol_service

            away = (siris.tools.get("run_protocol") is not None and left_open and siris.settings.public_base_url
                    and protocol_service.get_protocol(siris, "away") is not None and protocol_service.is_active(siris, "away"))  # 5.1
            if away:
                from app.notify.confirmation import push_headers

                path, body = "/siris/tools/run_protocol/run", json.dumps({"arguments": {"name": "away"}, "confirmed": True})
                actions = [{
                    "action": "http",
                    "label": "Run Away protocol",
                    "url": f"{siris.settings.public_base_url.rstrip('/')}{path}",
                    "method": "POST",
                    "headers": push_headers(siris, path, body),  # 6.68: a token for this one tap, not the key
                    "body": body,
                }]
            siris.run_tool(
                "notify",
                {"title": "SirisAI: heading out", "message": summary, "priority": "high" if left_open else "default", "actions": actions},
                trigger="departure_check: heads-up on leaving",
                evidence=result,
            )
            result["notified"] = True
        return result
