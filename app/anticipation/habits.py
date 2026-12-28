"""Habit mining: notice the things you do by hand at the same time most days
and offer to automate them.

From the Home Assistant logbook over the last SIRISAI_HABIT_LOOKBACK_DAYS
(14, or as far back as Home Assistant remembers: ten days unless it's been
told otherwise): every manual change to a light, switch, fan, media player,
cover, climate or input_boolean is grouped by entity, new state, and weekday
vs weekend. What an automation or script did isn't by hand, and nor is what
SirisAI did without being asked. For each group, the busiest 40-minute window
of the day is found; if it holds that change on at least 60% of the days (and
at least SIRISAI_HABIT_MIN_DAYS of them, 3 at the weekend), it's a habit:
"You turn on Kitchen light around 07:10 on weekdays (8 of 10)".

NEXT_VERSION: it had only ever been given one day to look at (see
HomeAssistantClient.get_logbook), so it never found any. With the real days:

- each look's days are kept for four weeks, so a habit has more to show for
  itself than the week Home Assistant remembers;
- something switched all day long lands in some window most days by luck, so a
  habit also has to be more than chance would give (`_luck`);
- things changed together are one suggestion, and the same thing at the same
  time on weekdays and weekends is one for every day;
- something an automation already does then isn't suggested;
- at most MOST_AT_ONCE new ones come from each weekly look, the steadiest first.

Each suggestion carries a ready-made Home Assistant automation (time
trigger, weekday condition, the same service calls). Accepting creates it;
dismissing remembers not to suggest it again. Suggestions are kept in
app_state, keyed by entity + state + day type.
"""

import logging
from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from math import comb, exp
from statistics import median
from typing import TYPE_CHECKING, Any

from app.core import clock

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

STATE_KEY = "habit_suggestions"
SEEN_KEY = "habits:seen"       # {"days": what `collect` gives, "names"}: Home Assistant forgets before there's enough to go by
KEPT_TIMES = 2                 # times SIRISAI_HABIT_LOOKBACK_DAYS
LOOKED_KEY = "habits:looked"   # {at, days, changes, found}: whether it has anything to learn from
MOST_AT_ONCE = 2
_DOMAINS = {"light", "switch", "fan", "media_player", "cover", "climate", "input_boolean"}
_SERVICE_FOR_STATE = {"on": "turn_on", "off": "turn_off", "open": "open_cover", "closed": "close_cover", "playing": "media_play", "heat": "turn_on", "cool": "turn_on"}
_WINDOW_MINUTES = 40
_AWAKE_MINUTES = 15 * 60
_WEEKDAYS = ["mon", "tue", "wed", "thu", "fri"]
_WEEKEND = ["sat", "sun"]
_MIN_WEEKEND = 3
_LUCK = 0.02          # how likely it may be to come from chance alone
_TOGETHER = 3         # minutes apart, on the days they share
_EVERY_DAY = 20       # minutes between the weekday time and the weekend one
_OWN_SECONDS = 90
_PER_REQUEST = 50

Own = list[tuple[set[str], datetime]]


def _automated(entry: dict[str, Any]) -> bool:
    return entry.get("context_event_type") == "automation_triggered" or entry.get("context_domain") in ("automation", "script")


def _at(entry: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(str(entry["when"]).replace("Z", "+00:00"))


def _luck(days: int, total: int, per_day: float) -> float:
    """How likely `days` of `total` in some 40-minute window is, for something changed `per_day` times at any old time."""
    p = 1 - exp(-per_day * _WINDOW_MINUTES / _AWAKE_MINUTES)
    tail = sum(comb(total, k) * p**k * (1 - p) ** (total - k) for k in range(days, total + 1))
    return tail * _AWAKE_MINUTES / _WINDOW_MINUTES


def _best(by_day: dict[date, list[int]]) -> dict[date, int]:
    """The window the most days fall in, the tightest of those: {day: the minute}."""
    best: dict[date, int] = {}
    for start in sorted({m for minutes in by_day.values() for m in minutes}):
        window = {d: min(hits) for d, minutes in by_day.items() if (hits := [m for m in minutes if 0 <= m - start <= _WINDOW_MINUTES])}
        if len(window) > len(best) or (len(window) == len(best) and max(window.values()) - min(window.values()) < max(best.values()) - min(best.values())):
            best = window
    return best


def _names(names: list[str]) -> str:
    if len(names) > 4:
        names = [*names[:3], f"{len(names) - 3} more"]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _habit(rows: list[dict[str, Any]], day_type: str, seen: int, total: int, at: int) -> dict[str, Any]:
    """One suggestion from the things that change together."""
    hhmm = f"{at // 60:02d}:{at % 60:02d}"
    first = rows[0]
    verb = _SERVICE_FOR_STATE[first["state"]].replace("_", " ").replace("media play", "start playing").replace(" cover", "")
    named = _names([r["name"] for r in rows])
    days = "every day" if day_type == "day" else f"on {day_type}s"
    services: dict[str, list[str]] = {}
    for r in rows:
        services.setdefault(f"{r['entity_id'].split('.', 1)[0]}.{_SERVICE_FOR_STATE[r['state']]}", []).append(r["entity_id"])
    return {
        "id": f"{first['entity_id']}|{first['state']}|{day_type}",
        "members": [f"{r['entity_id']}|{r['state']}|{d}" for r in rows for d in (("weekday", "weekend") if day_type == "day" else (day_type,))],
        "entity_id": first["entity_id"],
        "entity_ids": [r["entity_id"] for r in rows],
        "state": first["state"],
        "day_type": day_type,
        "time": hhmm,
        "days_seen": seen,
        "days_possible": total,
        "description": f"You {verb} {named} around {hhmm} {days} ({seen} of {total}).",
        "automation": {
            "alias": f"{named} {verb} at {hhmm} ({'every day' if day_type == 'day' else day_type + 's'})",
            "description": "Suggested by SirisAI from your habits.",
            "trigger": [{"platform": "time", "at": f"{hhmm}:00"}],
            "condition": [] if day_type == "day" else [{"condition": "time", "weekday": _WEEKDAYS if day_type == "weekday" else _WEEKEND}],
            "action": [{"service": s, "target": {"entity_id": ids[0] if len(ids) == 1 else ids}} for s, ids in services.items()],
        },
    }


def collect(logbook: list[dict[str, Any]], now: datetime, zone: Any, lookback_days: int, own: Own | None = None) -> tuple[dict[str, Any], dict[str, str]]:
    """({day: {"hand": {"entity|state": [minutes]}, "auto": the same}}, names) for the whole days there are. `own`: what
    SirisAI did without being asked, and when. A day with nothing at all isn't there: Home Assistant was off, or has
    forgotten it."""
    logbook = sorted((e for e in logbook if e.get("when")), key=_at)
    start, end = (now - timedelta(days=lookback_days)).astimezone(zone).date(), now.astimezone(zone).date()
    if logbook and (oldest := _at(logbook[0]).astimezone(zone).date()) > start:
        start = oldest + timedelta(days=1)   # only part of that one is left
    unasked: dict[str, list[datetime]] = defaultdict(list)
    for ids, at in own or []:
        for entity in ids:
            unasked[entity].append(at)
    out: dict[str, Any] = {}
    names: dict[str, str] = {}
    was: dict[str, str] = {}   # what each was before it dropped out
    away: set[str] = set()
    for entry in logbook:
        entity, state, when = entry.get("entity_id"), entry.get("state"), _at(entry)
        local = when.astimezone(zone)
        counts = start <= local.date() < end
        if counts:
            day = out.setdefault(local.date().isoformat(), {"hand": {}, "auto": {}})
        if not entity or not state or entity.split(".", 1)[0] not in _DOMAINS:
            continue
        if state in ("unavailable", "unknown"):
            away.add(entity)
            continue
        back, before = entity in away, was.get(entity)
        away.discard(entity)
        was[entity] = state
        if not counts or state not in _SERVICE_FOR_STATE or (back and before in (None, state)):
            continue   # it came back as it was: nobody touched it
        by_hand = not _automated(entry) and not any(abs((when - at).total_seconds()) <= _OWN_SECONDS for at in unasked.get(entity, ()))
        names[entity] = entry.get("name") or names.get(entity) or entity
        day["hand" if by_hand else "auto"].setdefault(f"{entity}|{state}", []).append(local.hour * 60 + local.minute)
    return out, names


def find(days: dict[str, Any], names: dict[str, str], min_days: int, groups: dict[str, set[str]] | None = None) -> list[dict[str, Any]]:
    """The habits in what `collect` gathered. `groups`: a light group and the lights in it."""
    by_hand: dict[tuple[str, str], dict[date, list[int]]] = defaultdict(dict)
    done_for_you: dict[tuple[str, str], list[list[int]]] = defaultdict(list)
    totals = {"weekday": 0, "weekend": 0}
    for iso, row in days.items():
        day = date.fromisoformat(iso)
        day_type = "weekday" if day.weekday() < 5 else "weekend"
        totals[day_type] += 1
        for what, minutes in row["hand"].items():
            by_hand[(what, day_type)][day] = minutes
        for what, minutes in row["auto"].items():
            done_for_you[(what, day_type)].append(minutes)

    found: dict[str, list[dict[str, Any]]] = {"weekday": [], "weekend": []}
    for (what, day_type), by_day in by_hand.items():
        total = totals[day_type]
        needed = max(min_days if day_type == "weekday" else max(_MIN_WEEKEND, min_days // 2), round(total * 0.6))
        if len(by_day) < needed:
            continue
        best = _best(by_day)
        if len(best) < needed or _luck(len(best), total, sum(map(len, by_day.values())) / total) > _LUCK:
            continue
        at = int(median(best.values()))
        if sum(any(abs(m - at) <= _WINDOW_MINUTES for m in minutes) for minutes in done_for_you.get((what, day_type), [])) >= 2:
            continue   # an automation does it already
        entity, state = what.split("|")
        found[day_type].append({"entity_id": entity, "state": state, "name": names.get(entity) or entity, "at": at, "days": best})

    together = {day_type: _together(rows, groups or {}) for day_type, rows in found.items()}
    habits = []
    for rows in list(together["weekday"]):
        same = next((w for w in together["weekend"] if {(r["entity_id"], r["state"]) for r in w} == {(r["entity_id"], r["state"]) for r in rows}
                     and abs(w[0]["at"] - rows[0]["at"]) <= _EVERY_DAY), None)
        if same is not None:
            together["weekday"].remove(rows)
            together["weekend"].remove(same)
            both = [*rows[0]["days"].values(), *same[0]["days"].values()]
            habits.append(_habit(rows, "day", len(both), sum(totals.values()), int(median(both))))
    for day_type, sets in together.items():
        habits += [_habit(rows, day_type, len(rows[0]["days"]), totals[day_type], rows[0]["at"]) for rows in sets]
    return sorted(habits, key=lambda h: (-h["days_seen"] / h["days_possible"], -h["days_possible"], h["time"]))


def mine(logbook: list[dict[str, Any]], now: datetime, tz_name: str, lookback_days: int, min_days: int,
         own: Own | None = None, groups: dict[str, set[str]] | None = None) -> list[dict[str, Any]]:
    return find(*collect(logbook, now, clock.get_zone(tz_name), lookback_days, own), min_days, groups)


def _together(rows: list[dict[str, Any]], groups: dict[str, set[str]]) -> list[list[dict[str, Any]]]:
    """Things changed the same way within a few minutes of each other on the same days. A group stands for what's in it."""
    sets: list[list[dict[str, Any]]] = []
    for row in sorted(rows, key=lambda r: (-len(r["days"]), r["name"])):
        for other in sets:
            first = other[0]
            shared = set(first["days"]) & set(row["days"])
            if (_SERVICE_FOR_STATE[first["state"]] == _SERVICE_FOR_STATE[row["state"]] and len(shared) >= 0.7 * len(first["days"])
                    and median(abs(first["days"][d] - row["days"][d]) for d in shared) <= _TOGETHER):
                other.append(row)
                break
        else:
            sets.append([row])
    out = []
    for each in sets:
        inside = {m for r in each for m in groups.get(r["entity_id"], ())}
        out.append([r for r in each if r["entity_id"] not in inside] or each)
    return out


def _house(siris: "SirisAI", since: datetime) -> tuple[list[dict[str, Any]], dict[str, set[str]]]:
    """The logbook of the things a habit can be about, and the light groups."""
    client = siris._home_assistant_client
    assert client is not None
    try:
        states = client.list_states()
    except Exception:  # noqa: BLE001 - the whole logbook, then
        logger.info("Couldn't list what's in the house; reading the whole logbook", exc_info=True)
        return client.get_logbook(since=since), {}
    ids = [s["entity_id"] for s in states if s["entity_id"].split(".", 1)[0] in _DOMAINS]
    groups = {s["entity_id"]: set(inside) for s in states if isinstance(inside := (s.get("attributes") or {}).get("entity_id"), list)}
    out: list[dict[str, Any]] = []
    for i in range(0, len(ids), _PER_REQUEST):
        out += client.get_logbook(",".join(ids[i : i + _PER_REQUEST]), since)
    return out, groups


def _unasked(siris: "SirisAI", since: datetime) -> Own:
    """What SirisAI changed when nobody had just asked: Home Assistant puts that down to a person too."""
    asked = ("chat", "hub", "app:", "direct api", "approval")
    out: Own = []
    for entry in siris.audit.since(since, limit=20000):
        if entry["tool_name"] != "home_assistant_call_service" or entry["error"] or str(entry.get("trigger") or "chat").lower().startswith(asked):
            continue
        entity = (entry["arguments"] or {}).get("entity_id")
        ids = {str(e) for e in entity} if isinstance(entity, list) else set(str(entity or "").replace(" ", "").split(","))
        at = datetime.fromisoformat(entry["created_at"])
        out.append((ids, at if at.tzinfo else at.replace(tzinfo=UTC)))
    return out


def _covered(known: Iterable[dict[str, Any]]) -> set[str]:
    return {m for s in known for m in [s["id"], *(s.get("members") or [])]}


def refresh(siris: "SirisAI", now: datetime | None = None, most: int | None = MOST_AT_ONCE) -> list[dict[str, Any]]:
    """Mine the logbook and return only suggestions not seen before
    (new ones are stored as "suggested"), the steadiest `most` of them:
    the rest are found again at the next look."""
    if siris._home_assistant_client is None:
        return []
    now = now or datetime.now(UTC)
    days = siris.settings.habit_lookback_days
    since = now - timedelta(days=days)
    logbook, groups = _house(siris, since)
    got, names = collect(logbook, now, clock.get_zone(siris.settings.timezone), days, _unasked(siris, since))
    kept = siris.state.get(SEEN_KEY) or {}
    first = (now - timedelta(days=KEPT_TIMES * days)).date().isoformat()
    seen = {d: row for d, row in sorted({**(kept.get("days") or {}), **got}.items()) if d >= first}
    names = {**(kept.get("names") or {}), **names}
    siris.state.set(SEEN_KEY, {"days": seen, "names": names})
    found = find(seen, names, siris.settings.habit_min_days, groups)
    changes = sum(len(minutes) for row in seen.values() for how in ("hand", "auto") for minutes in row[how].values())
    siris.state.set(LOOKED_KEY, {"at": now.isoformat(), "changes": changes, "found": len(found), "days": len(seen)})
    known: dict[str, Any] = siris.state.get(STATE_KEY) or {}
    covered = _covered(known.values())
    fresh = []
    for habit in found:
        if covered & {habit["id"], *habit["members"]}:
            continue
        if most is not None and len(fresh) >= most:
            break
        known[habit["id"]] = {**habit, "status": "suggested", "suggested_at": now.isoformat()}
        fresh.append(known[habit["id"]])
    siris.state.set(STATE_KEY, known)
    return fresh


def suggestions(siris: "SirisAI", status: str | None = "suggested") -> list[dict[str, Any]]:
    known: dict[str, Any] = siris.state.get(STATE_KEY) or {}
    return [s for s in known.values() if status is None or s["status"] == status]


def set_status(siris: "SirisAI", suggestion_id: str, status: str, **extra: Any) -> dict[str, Any]:
    known: dict[str, Any] = siris.state.get(STATE_KEY) or {}
    if suggestion_id not in known:
        raise ValueError(f"Unknown habit suggestion: {suggestion_id}")
    known[suggestion_id].update(status=status, **extra)
    siris.state.set(STATE_KEY, known)
    if status in ("accepted", "dismissed") and getattr(siris, "outcomes", None) is not None:
        # The learning loop (app/learning/): whichever way it was answered --
        # a phone button, chat, or the attention feed -- it's counted once.
        siris.outcomes.record("attention:habits", status, key=f"habit:{suggestion_id}", source="habits", ref=f"habit:{suggestion_id}:{status}")
    return known[suggestion_id]
