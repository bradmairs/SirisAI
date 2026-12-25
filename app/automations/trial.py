"""A trial run before something goes live (NEXT_VERSION): what it would have done over the past week.

An automation runs by itself from the moment you approve it, so the approval now also says how often it would have run:
"In the past 7 days it would have run 23 times, most recently Tue at 9:14 pm." The triggers and conditions are replayed
over Home Assistant's own history. Nothing is run or changed.

What history can answer: a device changing state (with "for"), a reading crossing a number, a time of day, a repeating
schedule, sunrise and sunset, arriving at or leaving a zone. For anything else (a button event, a template) it says it
can't tell, rather than guess. For a routine it says how many times a week, and which steps would stop and ask.
"""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

DAYS = 7
OFTEN = 100   # a week: more than about 14 a day is worth a second look
WAIT = 12.0
_IN_WORDS = {"home_assistant_create_automation", "home_assistant_call_service", "create_routine", "run_protocol", "ssh_power"}
Points = list[tuple[datetime, str]]
_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class CantTell(ValueError):
    pass


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [] if value is None else [value]


def _span(value: Any) -> timedelta:
    """"00:05:00", 300, "-00:30:00" or {"minutes": 5}."""
    if value in (None, ""):
        return timedelta()
    if isinstance(value, dict):
        try:
            return timedelta(**{k: float(v) for k, v in value.items()})
        except (TypeError, ValueError) as exc:
            raise CantTell("how long to wait isn't a plain time") from exc
    text = str(value).strip()
    if re.fullmatch(r"-?\d+(?:\.\d+)?", text):
        return timedelta(seconds=float(text))
    m = re.fullmatch(r"([+-]?)(\d{1,2}):(\d{2})(?::(\d{2}))?", text)
    if not m:
        raise CantTell("how long to wait isn't a plain time")
    span = timedelta(hours=int(m.group(2)), minutes=int(m.group(3)), seconds=int(m.group(4) or 0))
    return -span if m.group(1) == "-" else span


def _time(value: Any) -> time:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", str(value).strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise CantTell("its time comes from something else")
    return time(int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def _kind(t: dict[str, Any]) -> str:
    return str(t.get("platform") or t.get("trigger") or "")


def entities(arguments: dict[str, Any]) -> set[str]:
    """What has to be looked up in the history."""
    found: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for n in node:
                walk(n)
        elif isinstance(node, dict):
            if _kind(node) == "sun" or node.get("condition") == "sun":
                found.add("sun.sun")
            for key, value in node.items():
                if key == "entity_id":
                    found.update(str(v) for v in _list(value))
                elif isinstance(value, (dict, list)):
                    walk(value)

    walk(arguments.get("trigger"))
    walk(arguments.get("condition"))
    return found


class _Replay:
    def __init__(self, history: dict[str, Points], start: datetime, end: datetime, zone: Any, zones: dict[str, str]) -> None:
        self.history, self.start, self.end, self.zone, self.zones = history, start, end, zone, zones

    def points(self, entity: str) -> Points:
        found = self.history.get(entity)
        if not found:
            raise CantTell(f"there's no history for {entity.split('.', 1)[-1].replace('_', ' ')}")
        return found

    def changes(self, entity: str) -> list[tuple[datetime, str, str, datetime]]:
        """(when, from, to, until), leaving out coming back from being unavailable."""
        points = self.points(entity)
        out = []
        for i in range(1, len(points)):
            (_, before), (at, after) = points[i - 1], points[i]
            if before != after and "unavailable" not in (before, after) and "unknown" not in (before, after):
                out.append((at, before, after, points[i + 1][0] if i + 1 < len(points) else self.end))
        return out

    def at(self, entity: str, when: datetime) -> str | None:
        state = None
        for at, value in self.points(entity):
            if at > when:
                break
            state = value
        return state

    def days(self) -> list[Any]:
        first, last = self.start.astimezone(self.zone).date(), self.end.astimezone(self.zone).date()
        return [first + timedelta(days=i) for i in range((last - first).days + 1)]

    def _inside(self, when: datetime) -> bool:
        return self.start < when <= self.end

    @staticmethod
    def _crosses(t: dict[str, Any], value: str | None) -> bool:
        try:
            number = float(value)  # type: ignore[arg-type]
            above, below = (float(t[k]) if t.get(k) is not None else None for k in ("above", "below"))
        except ValueError:
            return False
        except TypeError:
            return False
        if above is None and below is None:
            raise CantTell("it has no number to compare with")
        return (above is None or number > above) and (below is None or number < below)

    def fires(self, t: dict[str, Any]) -> list[datetime]:
        kind = _kind(t)
        held = _span(t.get("for"))
        if t.get("attribute") or t.get("value_template"):
            raise CantTell("it watches a detail that history doesn't keep")
        if kind == "state":
            to, was = [[str(v).lower() if isinstance(v, bool) else str(v) for v in _list(t.get(k))] for k in ("to", "from")]
            to, was = [[{"true": "on", "false": "off"}.get(v, v) for v in vs] for vs in (to, was)]
            return [at + held for e in _list(t.get("entity_id")) for at, before, after, until in self.changes(e)
                    if (not to or after in to) and (not was or before in was) and until - at >= held and self._inside(at + held)]
        if kind == "numeric_state":
            out = []
            for e in _list(t.get("entity_id")):
                points, was_in = self.points(e), None
                for i, (at, value) in enumerate(points):
                    now_in = self._crosses(t, value)
                    if now_in and was_in is False:
                        # In all along until it next leaves
                        until = next((p for p, v in points[i + 1:] if not self._crosses(t, v)), self.end)
                        if until - at >= held and self._inside(at + held):
                            out.append(at + held)
                    was_in = now_in if value not in ("unavailable", "unknown") else was_in
            return out
        if kind == "time":
            days = {str(d).lower()[:3] for d in _list(t.get("weekday"))}
            whens = [datetime.combine(d, _time(at), tzinfo=self.zone).astimezone(UTC) for d in self.days() for at in _list(t.get("at"))
                     if not days or _WEEKDAYS[d.weekday()] in days]
            return [w for w in whens if self._inside(w)]
        if kind == "sun":
            to = "above_horizon" if t.get("event") == "sunrise" else "below_horizon"
            offset = _span(t.get("offset"))
            return [at + offset for at, _, after, _ in self.changes("sun.sun") if after == to and self._inside(at + offset)]
        if kind == "zone":
            zone = self.zones.get(str(t.get("zone")))
            if zone is None:
                raise CantTell("that zone isn't in Home Assistant")
            leaving = t.get("event") == "leave"
            return [at for e in _list(t.get("entity_id")) for at, before, after, _ in self.changes(e) if (before if leaving else after) == zone and self._inside(at)]
        if kind == "time_pattern":
            step = self._pattern(t)
            return [self.start + step * (i + 1) for i in range(min(int((self.end - self.start) / step), 200_000))]
        raise CantTell(f"a {kind.replace('_', ' ') or 'custom'} trigger isn't in the history")

    @staticmethod
    def _pattern(t: dict[str, Any]) -> timedelta:
        """"/5" minutes and the like; a plain number is once in the next unit up."""
        for unit, bigger in (("seconds", 60), ("minutes", 3600), ("hours", 86400)):
            value = t.get(unit)
            if value in (None, "*"):
                continue
            size = {"seconds": 1, "minutes": 60, "hours": 3600}[unit]
            text = str(value)
            if re.fullmatch(r"/[1-9]\d*", text):
                return timedelta(seconds=size * int(text[1:]))
            if text.isdigit():
                return timedelta(seconds=bigger)
        raise CantTell("its schedule is unusual")

    def holds(self, c: Any, when: datetime) -> bool:
        if not isinstance(c, dict):
            raise CantTell("one of its conditions is a template")
        for word in ("and", "or", "not"):
            if word in c and "condition" not in c:
                c = {"condition": word, "conditions": c[word]}
        kind = c.get("condition")
        inner = _list(c.get("conditions"))
        if kind == "and":
            return all(self.holds(i, when) for i in inner)
        if kind == "or":
            return any(self.holds(i, when) for i in inner)
        if kind == "not":
            return not any(self.holds(i, when) for i in inner)
        if c.get("attribute") or c.get("value_template") or c.get("for"):
            raise CantTell("one of its conditions looks at a detail that history doesn't keep")
        if kind == "state":
            wanted = [{"true": "on", "false": "off"}.get(str(s).lower(), str(s)) if isinstance(s, bool) else str(s) for s in _list(c.get("state"))]
            return all(self.at(e, when) in wanted for e in _list(c.get("entity_id")))
        if kind == "numeric_state":
            return all(self._crosses(c, self.at(e, when)) for e in _list(c.get("entity_id")))
        if kind == "time":
            local = when.astimezone(self.zone)
            days = {str(d).lower()[:3] for d in _list(c.get("weekday"))}
            if days and _WEEKDAYS[local.weekday()] not in days:
                return False
            after, before = (_time(c[k]) if c.get(k) else None for k in ("after", "before"))
            now = local.time()
            if after and before and after > before:   # over midnight
                return now >= after or now < before
            return (after is None or now >= after) and (before is None or now < before)
        if kind == "sun":
            if c.get("after_offset") or c.get("before_offset"):
                raise CantTell("one of its conditions is measured from sunset")
            up, local = self.at("sun.sun", when) == "above_horizon", when.astimezone(self.zone)
            morning = local.hour < 12
            # Home Assistant counts within the day: "after sunset" ends at midnight.
            tests = {("after", "sunrise"): up or not morning, ("after", "sunset"): not up and not morning,
                     ("before", "sunrise"): not up and morning, ("before", "sunset"): up or morning}
            parts = [tests[(k, str(c[k]))] for k in ("after", "before") if c.get(k) and (k, str(c[k])) in tests]
            if not parts:
                raise CantTell("one of its conditions is unusual")
            if c.get("after") == "sunset" and c.get("before") == "sunrise":
                return False   # never both on one day: the usual mistake
            return all(parts)
        raise CantTell("one of its conditions isn't in the history")


def replay(client: Any, arguments: dict[str, Any], zone: Any, now: datetime | None = None, days: int = DAYS) -> dict[str, Any]:
    """{"runs": [...]} over the past week, or {"cant": why}. Reads history only."""
    now = now or datetime.now(UTC)
    start = now - timedelta(days=days)
    triggers = [t for t in _list(arguments.get("trigger")) if isinstance(t, dict)]
    conditions = _list(arguments.get("condition"))
    wanted = entities(arguments)
    try:
        zones = {}
        if any(_kind(t) == "zone" for t in triggers):
            zones = {s["entity_id"]: "home" if s["entity_id"] == "zone.home" else str((s.get("attributes") or {}).get("friendly_name") or "") for s in client.list_states()
                     if str(s.get("entity_id", "")).startswith("zone.")}
            wanted = {e for e in wanted if not e.startswith("zone.")}
        history = client.get_history_many(sorted(wanted), start, now) if wanted else {}
        play = _Replay(history, start, now, zone, zones)
        fired = sorted({at for t in triggers for at in play.fires(t)})
        if not triggers:
            raise CantTell("it has no trigger")
        runs = [at for at in fired if all(play.holds(c, at) for c in conditions)] if len(fired) <= 20_000 else fired
        since = min((p[0][0] for p in history.values() if p), default=start)
        return {"days": days, "triggered": len(fired), "runs": runs, "short": since > start + timedelta(days=1)}
    except CantTell as exc:
        return {"cant": str(exc)}


def _when(at: datetime, zone: Any) -> str:
    return f"{at.astimezone(zone):%a at %-I:%M %p}".replace("AM", "am").replace("PM", "pm")


def say(result: dict[str, Any], zone: Any) -> str:
    if result.get("cant"):
        return f"I can't tell how often it would have run: {result['cant']}."
    runs, days = result["runs"], result["days"]
    if not runs:
        why = f" It was triggered {result['triggered']} times, but its conditions never held." if result["triggered"] else ""
        return f"In the past {days} days it wouldn't have run at all.{why}"
    count = "once" if len(runs) == 1 else f"{len(runs)} times"
    text = f"In the past {days} days it would have run {count}, {'' if len(runs) == 1 else 'most recently '}{_when(runs[-1], zone)}."
    return text + (" That's a lot: check it's what you want." if len(runs) > OFTEN else "")


def routine(siris: "SirisAI", arguments: dict[str, Any]) -> str:
    from app.plugins.base import ToolPermission

    try:
        minutes = int(arguments.get("interval_minutes") or 0)
    except (TypeError, ValueError):
        return ""
    names = [str(a) for a in _list(arguments.get("actions"))]
    if minutes <= 0 or not names:
        return ""
    times = max(1, DAYS * 1440 // minutes)
    asks = [n.replace("_", " ") for n in names if (tool := siris.tools.get(n)) is not None and tool.permission is ToolPermission.CONFIRM_REQUIRED and tool.needs_confirmation({})]
    missing = [n for n in names if siris.tools.get(n) is None]
    text = f"In a week it would run {'once' if times == 1 else f'{times} times'}: {', then '.join(n.replace('_', ' ') for n in names)}."
    if asks:
        text += f" It would stop and ask for your OK each time for {' and '.join(asks)}."
    if missing:
        text += f" There's no tool called {' or '.join(missing)}, so it can't be made like this."
    return text + (" That's a lot: check it's what you want." if times > OFTEN else "")


def line(siris: "SirisAI", tool_name: str, arguments: dict[str, Any]) -> str:
    """What to add to an approval; "" for everything that isn't a new automation or routine, or when it can't be read in time."""
    try:
        if tool_name == "create_routine":
            return routine(siris, arguments)
        client = getattr(siris, "_home_assistant_client", None)
        if tool_name != "home_assistant_create_automation" or client is None:
            return ""
        zone = clock.get_zone(siris.settings.timezone)
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="trial-run")
        try:
            return say(pool.submit(replay, client, arguments, zone).result(timeout=WAIT), zone)
        finally:
            pool.shutdown(wait=False)
    except Exception:  # noqa: BLE001 - never in the way of the approval
        logger.info("The trial run couldn't be done", exc_info=True)
        return ""


def describe(siris: "SirisAI", tool_name: str, arguments: dict[str, Any]) -> str | None:
    """The approval in plain words, with the trial run; None for a tool whose words wouldn't say what it does (an email's
    text, a command), so the client shows the call itself."""
    from app.voice.confirmations import describe_call

    if tool_name not in _IN_WORDS:
        return None
    what = describe_call(tool_name, arguments)
    tried = line(siris, tool_name, arguments)
    return f"{what.rstrip('.')}. {tried}" if tried else what
