"""Which devices don't do as they're asked (NEXT_VERSION).

Every home command is checked after it's sent. The count for each device is kept for four weeks: how often it was asked,
how often it missed, and how often the second go worked. A lamp at the edge of the Zigbee network, or a plug with poor
Wi-Fi, shows up long before you'd put it down to more than bad luck.
"""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.plugins.base import ToolVerification

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)
KEY = "missed:devices"   # {entity: {day: [asked, missed, second go worked]}}
KEEP_DAYS = 28
WORTH_SAYING, SHARE = 3, 0.25   # at least this many misses in a week, and this much of what it was asked
_lock = threading.Lock()


def _add(siris: "SirisAI", rows: list[tuple[str, int, int, int]], now: datetime | None) -> None:
    now = now or datetime.now(UTC)
    day, first = now.date().isoformat(), (now - timedelta(days=KEEP_DAYS)).date().isoformat()
    with _lock:
        kept = dict(siris.state.get(KEY) or {})
        for entity, *more in rows:
            days = {d: c for d, c in (kept.get(entity) or {}).items() if d >= first}
            was = days.get(day) or [0, 0, 0]
            days[day] = [a + b for a, b in zip(was, more, strict=True)]
            kept[entity] = days
        siris.state.set(KEY, {e: d for e, d in kept.items() if d and max(d) >= first})


def note(siris: "SirisAI", arguments: dict[str, Any], result: Any, check: ToolVerification, now: datetime | None = None) -> None:
    """After a command. "All the lights" is left out: it isn't said which were asked."""
    from app.core import followup

    asked = {e for e in followup.devices(arguments, result) if "." in e and not e.endswith(".*")}
    if asked and not check.pending:
        _add(siris, [(e, 1, int(e in check.missed), 0) for e in sorted(asked)], now)


def second_go(siris: "SirisAI", entities: tuple[str, ...], now: datetime | None = None) -> None:
    if entities:
        _add(siris, [(e, 0, 0, 1) for e in entities], now)


def report(siris: "SirisAI", days: int = KEEP_DAYS, now: datetime | None = None) -> list[dict[str, Any]]:
    """[{entity_id, name, asked, missed, second_go, responding}], the least reliable first. Only those that missed something."""
    from app.cortex import clarify

    first = ((now or datetime.now(UTC)) - timedelta(days=days)).date().isoformat()
    try:
        names = {s["entity_id"]: s for s in clarify.states(siris)}
    except Exception:  # noqa: BLE001 - the counts are here either way
        names = {}
    out = []
    for entity, by_day in (siris.state.get(KEY) or {}).items():
        asked, missed, worked = (sum(c[i] for d, c in by_day.items() if d >= first) for i in range(3))
        if missed:
            state = names.get(entity)
            out.append({"entity_id": entity, "name": clarify.label(state) if state else entity.split(".", 1)[-1].replace("_", " "), "asked": asked, "missed": missed,
                        "second_go": min(worked, missed), "responding": None if state is None else state.get("state") not in ("unavailable", "unknown")})
    return sorted(out, key=lambda r: (-r["missed"] / max(r["asked"], 1), -r["missed"], r["name"]))


def line(row: dict[str, Any]) -> str:
    worked = f" The second go worked {'once' if row['second_go'] == 1 else 'every time' if row['second_go'] == row['missed'] else str(row['second_go']) + ' times'}." if row["second_go"] else ""
    return f"The {row['name']} missed {row['missed']} of {row['asked']}.{worked}{' It isn’t responding now.' if row['responding'] is False else ''}".replace("’", "'")


def weekly(siris: "SirisAI", now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or datetime.now(UTC)
    bad = [r for r in report(siris, 7, now) if r["missed"] >= WORTH_SAYING and r["missed"] / max(r["asked"], 1) >= SHARE]
    wanted = [{"key": f"missed:{r['entity_id']}:{now:%Y-%m}", "kind": "suggestion", "severity": "info", "title": f"The {r['name']} keeps missing what it's asked",
               "body": f"{line(r)} That's in the last week. Check its power or battery, and whether it's too far from the hub, the router or the next Zigbee device."} for r in bad[:3]]
    siris.attention.sync("missed", wanted, outcome="Doing as it's asked again")
    return bad


__all__ = ["line", "note", "report", "second_go", "weekly"]
