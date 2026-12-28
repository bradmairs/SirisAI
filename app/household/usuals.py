"""What you usually buy, and what's probably running low (4.133.0).

It looks at the shopping list every quarter of an hour. Something that was on it and has been ticked off, or has gone, was
bought that day. After three times it knows about how often you buy it, so "what am I running low on?" can name the things
that are due and aren't on the list yet. Nothing is added by itself. It's kept on this machine, and never read from your bank.
"""

from __future__ import annotations

import re
import threading
from datetime import UTC, date, datetime, timedelta
from statistics import median
from typing import TYPE_CHECKING, Any

from app.core import clock

if TYPE_CHECKING:
    from app.core.siris import SirisAI

SEEN_KEY = "shopping:seen"       # {list, waiting: {key: [name, since]}, ticked: [key]}
BOUGHT_KEY = "shopping:bought"   # {key: {name, days: [the latest last], amounts: [[how many, unit], one for each day]}}
ENOUGH = 3          # times bought before it says how often
KEEP_DAYS = 12      # the latest times, for each
MOST = 300
OOPS = timedelta(minutes=20)   # taken off again this soon, it was a mistake and not a purchase
SHORTEST, LONGEST = 2, 120     # days between: more often isn't a pattern, and less often isn't "usual"
_lock = threading.Lock()
_AMOUNT = re.compile(r"^(?:\d+(?:[.,]\d+)? ?(?:x|kg|g|l|ml|litres?|packs?|bags?|bottles?|cans?|tins?|loaves|loaf|dozen|boxes|box|tubs?|punnets?|jars?|packets?|cartons?|bunch(?:es)?|rolls?)?(?: of)? |(?:a|an|some|the|more|two|three|four|six|half a) (?:(?:pack|bag|bottle|can|tin|loaf|dozen|box|carton|bunch|kilo|tub|punnet|jar|packet)s?(?: of)? )?)", re.I)


def key(name: str) -> str:
    """"2 x Bananas" and "banana" are one thing."""
    bare = " ".join(re.sub(r"\(.*?\)|[^\w' -]", " ", name.lower()).split())
    bare = re.sub(r" x ?\d+$", "", _AMOUNT.sub("", bare)).strip()
    return " ".join(_one_of(re.sub(r"(?<=[^s])s$", "", re.sub(r"(?<=[a-z]{3}(?:to|sh|ch))es$", "", w))) if len(w) > 3 else w for w in bare.split())


def _one_of(word: str) -> str:
    """"berrie" (what's left of "berries") -> "berry" (NEXT_VERSION)."""
    return word[:-2] + "y" if len(word) > 4 and word.endswith("ie") else word


_NUMBERS = {"a": 1, "an": 1, "two": 2, "three": 3, "four": 4, "six": 6}
_MANY = re.compile(r"^(?P<n>\d+(?:[.,]\d+)?|an?|two|three|four|six) ?(?P<u>x|kg|g|l|ml|litres?|dozen)?\b|\bx ?(?P<n2>\d+)$|\b(?P<n3>\d+(?:[.,]\d+)?) ?(?P<u3>kg|g|l|ml|litres?)$", re.I)
_IN = {"kg": ("g", 1000), "g": ("g", 1), "l": ("ml", 1000), "litre": ("ml", 1000), "litres": ("ml", 1000), "ml": ("ml", 1), "dozen": ("", 12)}


def many(name: str) -> tuple[float, str]:
    """How much of it: "3 x coffee" is 3, "2 kg rice" 2000 g, and "coffee" 1 (NEXT_VERSION)."""
    m = _MANY.search(name.strip().lower())
    if m is None:
        return 1.0, ""
    n, u = m.group("n") or m.group("n2") or m.group("n3"), m.group("u") or m.group("u3") or ""
    unit, times = _IN.get(u, ("", 1))
    return max(0.01, float(_NUMBERS.get(n) or n.replace(",", ".")) * times), unit


def _the_list(siris: "SirisAI") -> str | None:
    from app.household import meals

    return meals._find_list(siris, siris.settings.shopping_list, ("shopping", "groceries", "grocery"))  # noqa: SLF001


def _now() -> datetime:
    return datetime.now(UTC)


def _today(siris: "SirisAI", now: datetime) -> date:
    return now.astimezone(clock.get_zone(siris.settings.timezone)).date()


def watch(siris: "SirisAI", now: datetime | None = None) -> list[str]:
    """What has been bought since the last look. A list that can't be read raises: it isn't an empty one."""
    now = now or _now()
    client = getattr(siris, "_home_assistant_client", None)
    where = _the_list(siris) if client is not None else None
    if where is None:
        return []
    state = str((client.get_state(where) or {}).get("state") or "")
    if not state.isdigit():
        return []   # the list's own service is away, and gives an empty answer
    rows = [i for i in client.get_todo_items(where, status=None) if isinstance(i, dict) and str(i.get("summary") or "").strip()]
    waiting = {key(i["summary"]): str(i["summary"]).strip() for i in rows if i.get("status") != "completed"}
    ticked = {key(i["summary"]): str(i["summary"]).strip() for i in rows if i.get("status") == "completed"}
    if int(state) and not waiting:
        return []
    with _lock:
        before = siris.state.get(SEEN_KEY) or {}
        was = {key(n): [n, since] for n, since in (before.get("waiting") or {}).values()}
        same = before.get("list") == where
        siris.state.set(SEEN_KEY, {"list": where, "waiting": {k: [n, was[k][1] if same and k in was else now.isoformat()] for k, n in waiting.items() if k}, "ticked": sorted(k for k in ticked if k)})
        if not same:   # the first look, or another list: what's ticked there now may be from last year
            return []
        old = {" ".join(map(_one_of, k.split())) for k in before.get("ticked") or []}
        bought = {k: n for k, n in ticked.items() if k and k not in waiting and (k not in old or k in was)}
        bought |= {k: n for k, (n, since) in was.items() if k not in waiting and k not in ticked and now - datetime.fromisoformat(since) > OOPS}
        new = [set(k.split()) for k in waiting if k not in was]
        bought = {k: n for k, n in bought.items() if k in ticked or not any(set(k.split()) & words for words in new)}   # "Milk" became "Milk 2L"
        if bought:
            _bought(siris, bought, _today(siris, now))
    return sorted(bought.values())


def _bought(siris: "SirisAI", items: dict[str, str], on: date) -> None:
    kept = _kept(siris)
    for k, name in items.items():
        rows = [r for r in _times(kept.get(k) or {}) if r[0] != on.isoformat()]
        rows = [*rows, (on.isoformat(), list(many(name)))][-KEEP_DAYS:]
        kept[k] = {"name": re.sub(r" x ?\d+$", "", _AMOUNT.sub("", name)).strip() or name, "days": [d for d, _ in rows], "amounts": [a for _, a in rows]}
    if len(kept) > MOST:
        kept = dict(sorted(kept.items(), key=lambda e: e[1]["days"][-1])[-MOST:])
    siris.state.set(BOUGHT_KEY, kept)


def _kept(siris: "SirisAI") -> dict[str, dict[str, Any]]:
    """By today's names: "berrie" was kept before NEXT_VERSION."""
    out: dict[str, dict[str, Any]] = {}
    for k, e in (siris.state.get(BOUGHT_KEY) or {}).items():
        k = " ".join(map(_one_of, k.split()))
        rows = dict([*_times(out.get(k) or {}), *_times(e)])
        out[k] = {"name": e["name"], "days": sorted(rows)[-KEEP_DAYS:], "amounts": [rows[d] for d in sorted(rows)][-KEEP_DAYS:]}
    return out


def _times(entry: dict[str, Any]) -> list[tuple[str, list[Any]]]:
    days = list(entry.get("days") or [])
    amounts = list(entry.get("amounts") or [])
    return list(zip(days, [*[[1.0, ""]] * (len(days) - len(amounts)), *amounts], strict=True))


def _stocked(entry: dict[str, Any]) -> float:
    """How many times the usual amount was bought last: six packs of coffee last six times as long (NEXT_VERSION)."""
    amounts = [a for _, a in _times(entry)]
    if len(amounts) < ENOUGH:
        return 1.0
    (last, unit), before = amounts[-1], [n for n, u in amounts[:-1] if u == amounts[-1][1]]
    return min(8.0, max(1.0, last / median(before))) if len(before) >= ENOUGH - 1 else 1.0


def not_bought(siris: "SirisAI", names: list[str]) -> None:
    """Taken off the list without being bought (NEXT_VERSION): moved to another one, or not wanted."""
    gone = {key(n) for n in names}
    with _lock:
        seen = siris.state.get(SEEN_KEY)
        if seen:
            siris.state.set(SEEN_KEY, {**seen, "waiting": {k: v for k, v in (seen.get("waiting") or {}).items() if key(v[0]) not in gone}, "ticked": sorted({*(seen.get("ticked") or []), *gone})})


def on_days(siris: "SirisAI", since: date | None = None, until: date | None = None) -> list[dict[str, Any]]:
    """What was bought from `since` to `until`, the latest day first; with neither, the last day anything was (NEXT_VERSION)."""
    days: dict[str, list[str]] = {}
    for e in _kept(siris).values():
        for d in e["days"]:
            if (since is None or d >= since.isoformat()) and (until is None or d <= until.isoformat()):
                days.setdefault(d, []).append(e["name"])
    rows = [{"date": d, "items": sorted(days[d], key=str.lower)} for d in sorted(days, reverse=True)]
    return rows if since or until else rows[:1]


def _every(days: list[str]) -> float | None:
    on = [date.fromisoformat(d) for d in days]
    return float(median((b - a).days for a, b in zip(on, on[1:], strict=False))) if len(on) >= ENOUGH else None


def report(siris: "SirisAI", item: str = "", now: datetime | None = None) -> dict[str, Any]:
    """{due: [...], usual: [...], known: how many things it has seen bought}, or one thing's {name, last, every_days, times}."""
    today = _today(siris, now or _now())
    kept = _kept(siris)
    waiting = set((siris.state.get(SEEN_KEY) or {}).get("waiting") or {})
    rows = []
    for k, e in kept.items():
        every, last = _every(e["days"]), date.fromisoformat(e["days"][-1])
        rows.append({"key": k, "name": e["name"], "last": last.isoformat(), "days_ago": (today - last).days, "every_days": round(every) if every else None, "lasts_days": round(every * _stocked(e)) if every else None, "times": len(e["days"]), "on_list": k in waiting})
    if item:
        wanted = set(key(item).split())
        hits = [r for r in rows if r["key"] == key(item)] or [r for r in rows if wanted and wanted <= set(r["key"].split())]
        return {**max(hits, key=lambda r: r["last"]), "found": True} if hits else {"found": False, "name": item}
    usual = sorted((r for r in rows if r["every_days"] and SHORTEST <= r["every_days"] <= LONGEST and r["days_ago"] <= 2 * r["every_days"] + r["lasts_days"]), key=lambda r: r["every_days"])
    due = sorted((r for r in usual if not r["on_list"] and r["days_ago"] >= r["lasts_days"] - max(1, round(r["every_days"] * .1))), key=lambda r: r["lasts_days"] - r["days_ago"])
    return {"due": due[:15], "usual": usual[:40], "known": len(rows)}


__all__ = ["key", "many", "not_bought", "on_days", "report", "watch"]
