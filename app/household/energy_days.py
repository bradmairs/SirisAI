"""Each day's power, kept (NEXT_VERSION).

Home Assistant forgets after ten days unless it's been told otherwise. So "last week against the week before" had three
days of the week before to go by and said "130% more" every Monday, "this month" began ten days ago, and "what each
device costs over 30 days" was a third of it. Each day's use is now written down here once it's over: per meter, in all,
and what it cost. What Home Assistant still has is read from there, and the days before that from here.

`usage` gives both together, with how far back it really goes; nobody should compare with days there are no readings for.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock

if TYPE_CHECKING:
    from app.core.siris import SirisAI

KEY = "energy:days"      # {"meter": the house's meter, "names": {entity: name}, "days": {day: {"kwh", "cost", "by": {entity: kwh}}}}
KEEP_DAYS = 400
READ_BACK = 9            # days looked at each night, so a server that was off for a week catches up
NEAR = timedelta(hours=12)

Series = dict[str, list[tuple[datetime, float]]]


def _load(siris: "SirisAI") -> dict[str, Any]:
    kept = siris.state.get(KEY) or {}
    if kept.get("meter") != (siris.settings.energy_meter_entity_id or ""):
        kept = {}   # a different meter's days don't compare
    return {"meter": siris.settings.energy_meter_entity_id or "", "names": kept.get("names") or {}, "days": kept.get("days") or {}}


def _midnight(siris: "SirisAI", day: date) -> datetime:
    return datetime.combine(day, time(0), clock.get_zone(siris.settings.timezone)).astimezone(UTC)


def _day(siris: "SirisAI", at: datetime) -> date:
    return at.astimezone(clock.get_zone(siris.settings.timezone)).date()


def first_reading(siris: "SirisAI", meters: list[dict[str, Any]], series: Series) -> datetime | None:
    total = siris.settings.energy_meter_entity_id
    return min((points[0][0] for e in ([total] if total else [m["entity_id"] for m in meters]) if (points := series.get(e))), default=None)


def measure(siris: "SirisAI", meters: list[dict[str, Any]], series: Series, start: datetime, end: datetime) -> dict[str, Any]:
    """{kwh, cost, by: {entity: kwh}} from the readings themselves."""
    from app.household import energy

    total, price = siris.settings.energy_meter_entity_id, siris.settings.energy_price_entity_id
    used = {m["entity_id"]: [(t, d * m["scale"]) for t, d in energy.deltas(series.get(m["entity_id"], []), start, end)] for m in meters}
    if total and total not in used:
        used[total] = energy.deltas(series.get(total, []), start, end)
    whole = used[total] if total else [d for rows in used.values() for d in rows]
    kwh = sum(d for _, d in whole)
    prices = series.get(price, []) if price else []
    cost: float | None = None
    if prices:
        cost = sum(d * (energy._price_at(prices, t) or 0) for t, d in whole)  # noqa: SLF001
    elif siris.settings.energy_flat_rate > 0:
        cost = kwh * siris.settings.energy_flat_rate
    return {"kwh": kwh, "cost": cost, "by": {e: sum(d for _, d in rows) for e, rows in used.items() if e != total}}


def _add(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    return {"kwh": a["kwh"] + b["kwh"], "cost": None if a["cost"] is None or b["cost"] is None else a["cost"] + b["cost"],
            "by": {e: a["by"].get(e, 0) + b["by"].get(e, 0) for e in {*a["by"], *b["by"]}}}


def usage(siris: "SirisAI", meters: list[dict[str, Any]], series: Series, start: datetime, end: datetime) -> dict[str, Any]:
    """What was used between the two, and `since`: from when that's known (None when nothing is)."""
    first = first_reading(siris, meters, series)
    if first is not None and first <= start + NEAR:
        return {**measure(siris, meters, series, start, end), "since": start}
    kept = _load(siris)["days"]
    read_from = min(end, _midnight(siris, _day(siris, first) + timedelta(days=1))) if first is not None else end
    day = _day(siris, read_from) - timedelta(days=1)
    out = {"kwh": 0.0, "cost": 0.0, "by": {}}
    since = None
    while (row := kept.get(day.isoformat())) is not None and (ends := _midnight(siris, day + timedelta(days=1))) > start:
        begins = _midnight(siris, day)
        share = min(1.0, (ends - start) / (ends - begins))   # "7 days ago" is in the middle of a day
        row = {"kwh": row["kwh"] * share, "cost": None if row["cost"] is None else row["cost"] * share, "by": {e: v * share for e, v in row["by"].items()}}
        out, since = _add(out, row), max(start, begins)
        day -= timedelta(days=1)
    if first is None or first >= end:
        return {**out, "cost": out["cost"] if since else None, "since": since}
    if since is None:   # nothing kept: all the readings there are, the part of a day at the start as well
        return {**measure(siris, meters, series, start, end), "since": max(start, first)}
    return {**_add(out, measure(siris, meters, series, read_from, end)), "since": since}


def keep(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any]:
    """Write down each day that's over and isn't written yet. Returns the days added."""
    from app.household import energy

    now = now or datetime.now(UTC)
    client = getattr(siris, "_home_assistant_client", None)
    if client is None:
        return {"added": []}
    today, kept = _day(siris, now), _load(siris)
    wanted = [d for n in range(1, READ_BACK + 1) if (d := today - timedelta(days=n)).isoformat() not in kept["days"]]
    meters = energy.sensors(siris)["energy"]
    if not wanted or not meters:
        return {"added": []}
    ids = list(dict.fromkeys([m["entity_id"] for m in meters] + [x for x in (siris.settings.energy_meter_entity_id, siris.settings.energy_price_entity_id) if x]))
    series = {k: energy._numbers(v) for k, v in client.get_history_many(ids, _midnight(siris, wanted[-1]) - timedelta(hours=6), now).items()}  # noqa: SLF001
    first, added = first_reading(siris, meters, series), []
    for day in wanted:
        if first is None or first > _midnight(siris, day) + timedelta(hours=1):
            continue   # Home Assistant doesn't have the whole of it
        got = measure(siris, meters, series, _midnight(siris, day), _midnight(siris, day + timedelta(days=1)))
        kept["days"][day.isoformat()] = {"kwh": round(got["kwh"], 3), "cost": None if got["cost"] is None else round(got["cost"], 3),
                                         "by": {e: round(v, 3) for e, v in got["by"].items() if v >= 0.001}}
        added.append(day.isoformat())
    if added:
        kept["names"] |= {m["entity_id"]: m["name"] for m in meters}
        kept["days"] = {d: kept["days"][d] for d in sorted(kept["days"])[-KEEP_DAYS:]}
        siris.state.set(KEY, kept)
    return {"added": sorted(added)}


def kept_days(siris: "SirisAI") -> list[str]:
    return sorted(_load(siris)["days"])
