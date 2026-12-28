"""Bedtime check: what to do before bed, and what tomorrow looks like.

For "I'm heading to bed", "goodnight", "wind down": looks at what's still on or
open around the house and at tomorrow morning, and offers suggestions. It
never acts on its own -- it reports, and the user (or SirisAI, when asked)
does the turning off.

Composes existing tools only, best-effort per source: a failing calendar or
forecast doesn't stop the rest.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core.clock import get_zone
from app.skills.base import Skill

if TYPE_CHECKING:
    from app.core.siris import SirisAI

_MAX_LISTED = 6
_KINDS = {"light": "the lights", "switch": "the lights", "media_player": "what's playing", "lock": "the locks", "cover": "the garage and blinds"}
logger = logging.getLogger(__name__)


def _label(entity: dict[str, Any]) -> str:
    return entity.get("name") or entity["entity_id"]


class BedtimeCheckSkill(Skill):
    name = "bedtime_check"
    description = (
        "Use when the user says they're going to bed, goodnight, or asks what to do before bed. Lists lights still "
        "on, unlocked locks, open covers and doors/windows, and media still playing, plus tomorrow's first calendar "
        "event, tomorrow's weather and reminders due tomorrow morning, with suggestions. Read-only: it doesn't turn "
        "anything off."
    )
    parameters = {"type": "object", "properties": {}, "required": []}

    def run(self, siris: "SirisAI", **kwargs: Any) -> Any:
        from app.cortex import clarify

        result: dict[str, Any] = {"checked": False}
        suggestions: list[str] = []

        if siris.tools.get("home_assistant_list_entities") is not None:
            # 4.89.1: what couldn't be asked is said. It used to count as nothing on and nothing unlocked.
            missed: list[str] = []
            plugs: list[str] = []   # lights on a switch: "the lights" is said once when neither could be read
            lights_on = clarify.lit([*self._states(siris, "light", "on", missed), *self._states(siris, "switch", "on", plugs)])
            missed += [k for k in plugs if k not in missed]
            media_on = self._states(siris, "media_player", "playing", missed)
            unlocked = self._states(siris, "lock", "unlocked", missed)
            covers_open = self._states(siris, "cover", "open", missed)
            result["lights_on"] = [_label(e) for e in lights_on]
            result["media_playing"] = [_label(e) for e in media_on]
            result["unlocked"] = [_label(e) for e in unlocked]
            result["covers_open"] = [_label(e) for e in covers_open]
            if siris.tools.get("house_status_check") is not None:
                try:
                    house = siris.run_tool("house_status_check", {})
                    result["house_warnings"] = house.get("warnings", [])
                    result["locks"] = (house.get("watched") or {}).get("locks", 1)
                except Exception:  # noqa: BLE001
                    logger.info("The bedtime check couldn't read the doors and windows", exc_info=True)
                    missed.append("the doors and windows")
            result["checked"] = len(missed) < 4
            if missed:
                result["couldnt_check"] = missed
                suggestions.append(f"Home Assistant didn't answer about {', '.join(missed)}: check those yourself.")
            if lights_on:
                names = ", ".join(_label(e) for e in lights_on[:_MAX_LISTED])
                suggestions.append(f"Turn off {len(lights_on)} light(s): {names}.")
            if media_on:
                suggestions.append(f"Pause or turn off: {', '.join(_label(e) for e in media_on)}.")
            if unlocked:
                suggestions.append(f"Lock: {', '.join(_label(e) for e in unlocked)}.")
            if covers_open:
                suggestions.append(f"Close: {', '.join(_label(e) for e in covers_open)} (a garage door, if that's one).")
            for warning in result.get("house_warnings", []):
                suggestions.append(warning)

        tomorrow = self._tomorrow(siris)
        result["tomorrow"] = tomorrow
        if tomorrow.get("first_event"):
            suggestions.append(f"First thing tomorrow: {tomorrow['first_event']}.")
        if tomorrow.get("weather"):
            suggestions.append(f"Tomorrow's weather: {tomorrow['weather']}.")
        for reminder in tomorrow.get("reminders", []):
            suggestions.append(f"Reminder tomorrow: {reminder}.")

        result["suggestions"] = suggestions
        result["all_clear"] = result["checked"] and not result.get("couldnt_check") and not any(
            result.get(k) for k in ("lights_on", "media_playing", "unlocked", "covers_open", "house_warnings")
        )
        return result

    @staticmethod
    def _states(siris: "SirisAI", domain: str, wanted: str, missed: list[str]) -> list[dict[str, Any]]:
        try:
            entities = siris.run_tool("home_assistant_list_entities", {"domain": domain})
        except Exception:  # noqa: BLE001
            logger.info("The bedtime check couldn't read %s", domain, exc_info=True)
            missed.append(_KINDS[domain])
            return []
        return [e for e in entities if e.get("state") == wanted]

    @staticmethod
    def _tomorrow(siris: "SirisAI") -> dict[str, Any]:
        out: dict[str, Any] = {}
        zone = get_zone(siris.settings.timezone)
        tomorrow = (datetime.now(zone) + timedelta(days=1)).date()

        # Your connected calendars (Gmail, iCloud) first; Home Assistant's only without them.
        source = None
        if siris.tools.get("calendar_upcoming_events") is not None:
            source = ("calendar_upcoming_events", {"days_ahead": 2})
        elif siris.tools.get("home_assistant_get_calendar_events") is not None:
            source = ("home_assistant_get_calendar_events", {"days": 2})
        if source is not None:
            try:
                events = [
                    {**e, "all_day": e.get("all_day", len(str(e.get("start") or "")) <= 10)}
                    for e in siris.run_tool(*source)
                ]
                dated = [e for e in events if str(e.get("start", "")).startswith(tomorrow.isoformat())]
                timed = sorted((e for e in dated if not e.get("all_day")), key=lambda e: e["start"])
                first = (timed or dated)[0] if dated else None
                if first:
                    when = "all day" if first.get("all_day") else str(first["start"])[11:16]
                    out["first_event"] = f"{first['summary']} ({when})"
            except Exception:  # noqa: BLE001
                logger.info("The bedtime check couldn't read the calendar", exc_info=True)

        if siris.tools.get("weather_forecast") is not None:
            try:
                days = siris.run_tool("weather_forecast", {"days": 2})
                if len(days) > 1:
                    d = days[1]
                    out["weather"] = (
                        f"{d['conditions']}, {d['low_c']}-{d['high_c']}°C, {d['rain_chance_percent']}% chance of rain"
                    )
            except Exception:  # noqa: BLE001
                logger.info("The bedtime check couldn't read the forecast", exc_info=True)

        try:
            end = datetime.combine(tomorrow, datetime.min.time(), tzinfo=zone).replace(hour=10).astimezone(UTC)
            from app.cortex import jot
            from app.reminders import apple

            due = [r for r in apple.every(siris) if not jot._is_timer(r) and datetime.fromisoformat(r["due_at"]).replace(tzinfo=UTC) <= end]
            out["reminders"] = [r["message"] for r in due][:5]
        except Exception:  # noqa: BLE001
            logger.info("The bedtime check couldn't read the reminders", exc_info=True)
        return out
