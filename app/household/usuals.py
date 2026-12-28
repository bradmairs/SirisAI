"""What you usually buy, and what's probably running low (NEXT_VERSION).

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
BOUGHT_KEY = "shopping:bought"   # {key: {name, days: [the latest last]}}
ENOUGH = 3          # times bought before it says how often
KEEP_DAYS = 12      # the latest times, for each
MOST = 300
OOPS = timedelta(minutes=20)   # taken off again this soon, it was a mistake and not a purchase
SHORTEST, LONGEST = 2, 120     # days between: more often isn't a pattern, and less often isn't "usual"
_lock = threading.Lock()
_AMOUNT = re.compile(r"^(?:\d+(?:[.,]\d+)? ?(?:x|kg|g|l|ml|litres?|packs?|bags?|bottles?|cans?|tins?|loaves|loaf|dozen|boxes|box)?(?: of)? |(?:a|an|some|the|more|two|three|four|six|half a) (?:(?:pack|bag|bottle|can|tin|loaf|dozen|box|carton|bunch|kilo)s?(?: of)? )?)", re.I)


def key(name: str) -> str:
    """"2 x Bananas" and "banana" are one thing."""
    bare = " ".join(re.sub(r"\(.*?\)|[^\w' -]", " ", name.lower()).split())
    bare = re.sub(r" x ?\d+$", "", _AMOUNT.sub("", bare)).strip()
    return " ".join(re.sub(r"(?<=[^s])s$", "", re.sub(r"(?<=[a-z]{3}(?:to|sh|ch))es$", "", w)) if len(w) > 3 else w for w in bare.split())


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
        was = before.get("waiting") or {}
        same = before.get("list") == where
        siris.state.set(SEEN_KEY, {"list": where, "waiting": {k: [n, was[k][1] if same and k in was else now.isoformat()] for k, n in waiting.items() if k}, "ticked": sorted(k for k in ticked if k)})
        if not same:   # the first look, or another list: what's ticked there now may be from last year
            return []
        old = set(before.get("ticked") or [])
        bought = {k: n for k, n in ticked.items() if k and k not in waiting and (k not in old or k in was)}
        bought |= {k: n for k, (n, since) in was.items() if k not in waiting and k not in ticked and now - datetime.fromisoformat(since) > OOPS}
        new = [set(k.split()) for k in waiting if k not in was]
        bought = {k: n for k, n in bought.items() if k in ticked or not any(set(k.split()) & words for words in new)}   # "Milk" became "Milk 2L"
        if bought:
            _bought(siris, bought, _today(siris, now))
    return sorted(bought.values())


def _bought(siris: "SirisAI", items: dict[str, str], on: date) -> None:
    kept = dict(siris.state.get(BOUGHT_KEY) or {})
    for k, name in items.items():
        days = [d for d in (kept.get(k) or {}).get("days") or [] if d != on.isoformat()]
        kept[k] = {"name": _AMOUNT.sub("", name).strip() or name, "days": [*days, on.isoformat()][-KEEP_DAYS:]}
    if len(kept) > MOST:
        kept = dict(sorted(kept.items(), key=lambda e: e[1]["days"][-1])[-MOST:])
    siris.state.set(BOUGHT_KEY, kept)


def _every(days: list[str]) -> float | None:
    on = [date.fromisoformat(d) for d in days]
    return float(median((b - a).days for a, b in zip(on, on[1:], strict=False))) if len(on) >= ENOUGH else None


def report(siris: "SirisAI", item: str = "", now: datetime | None = None) -> dict[str, Any]:
    """{due: [...], usual: [...], known: how many things it has seen bought}, or one thing's {name, last, every_days, times}."""
    today = _today(siris, now or _now())
    kept = siris.state.get(BOUGHT_KEY) or {}
    waiting = set((siris.state.get(SEEN_KEY) or {}).get("waiting") or {})
    rows = []
    for k, e in kept.items():
        every, last = _every(e["days"]), date.fromisoformat(e["days"][-1])
        rows.append({"key": k, "name": e["name"], "last": last.isoformat(), "days_ago": (today - last).days, "every_days": round(every) if every else None, "times": len(e["days"]), "on_list": k in waiting})
    if item:
        wanted = set(key(item).split())
        hits = [r for r in rows if r["key"] == key(item)] or [r for r in rows if wanted and wanted <= set(r["key"].split())]
        return {**max(hits, key=lambda r: r["last"]), "found": True} if hits else {"found": False, "name": item}
    usual = sorted((r for r in rows if r["every_days"] and SHORTEST <= r["every_days"] <= LONGEST and r["days_ago"] <= 3 * r["every_days"]), key=lambda r: r["every_days"])
    due = sorted((r for r in usual if not r["on_list"] and r["days_ago"] >= r["every_days"] - max(1, round(r["every_days"] * .1))), key=lambda r: r["every_days"] - r["days_ago"])
    return {"due": due[:15], "usual": usual[:40], "known": len(rows)}


__all__ = ["key", "report", "watch"]
