"""Keeping count of anything (NEXT_VERSION): push ups, pages, loads of washing, minutes of guitar.

"I did 30 push ups" adds to the day, "how many this week?" adds them up, and "I want to do 100 push ups a week" says how many
are left. Steps, water, weight, coffee and the gym have places of their own, and money is SirisOS's.
"""

from __future__ import annotations

import re
import threading
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock

if TYPE_CHECKING:
    from app.core.siris import SirisAI

MOST = 3000
_lock = threading.Lock()


def _key() -> str:
    from app.core.user_context import DEFAULT_USER_ID, get_current_user_id

    who = get_current_user_id() or DEFAULT_USER_ID
    return "tally" if who == DEFAULT_USER_ID else f"tally:{who}"


def _kept(siris: "SirisAI") -> dict[str, Any]:
    kept = siris.state.get(_key()) or {}
    return {"rows": list(kept.get("rows") or []), "aims": dict(kept.get("aims") or {}), "last": kept.get("last") or 0, "gone": kept.get("gone")}


def _today(siris: "SirisAI") -> date:
    return clock.now_local(siris.settings.timezone).date()


def _words(what: str) -> list[str]:
    said = re.sub(r"\b(push|sit|pull|chin|press|step)[- ]?(up)", r"\1\2", what.lower())
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in re.findall(r"[a-z0-9]+", said.replace("'", "")) if w not in ("my", "the", "some", "more", "of")]


def key(what: str) -> str:
    return " ".join(_words(what))


def find(siris: "SirisAI", what: str) -> str | None:
    """The one counted thing meant, by its name or part of it."""
    kept, wanted = _kept(siris), key(what)
    known = dict.fromkeys([r["key"] for r in reversed(kept["rows"])] + list(kept["aims"]))
    if not wanted or wanted in known:
        return wanted or None
    hits = [k for k in known if set(wanted.split()) <= set(k.split())]
    return hits[0] if len(hits) == 1 else None


def latest(siris: "SirisAI") -> dict[str, Any] | None:
    return max(_kept(siris)["rows"], key=lambda r: r["id"], default=None)


def show(n: float, what: str, minutes: bool = False) -> str:
    if minutes:
        whole, over = divmod(round(n), 60)
        said = " ".join(p for p in (f"{whole} h" if whole else "", f"{over} min" if over else "") if p) or "0 min"
        return f"{said if whole else f'{over} minute' + ('' if over == 1 else 's')} of {what}"
    number = f"{n:,.0f}" if n == int(n) else f"{n:,.2f}".rstrip("0")
    if n == 1:
        first, _, rest = what.partition(" of ")
        first = re.sub(r"(?<=[^s])s$", "", re.sub(r"(?<=(?:sh|ch|ss))es$", "", first))
        what = first + (f" of {rest}" if rest else "")
    return f"{number} {what}"


def bounds(siris: "SirisAI", period: str) -> tuple[date | None, date]:
    today = _today(siris)
    monday, first = today - timedelta(days=today.weekday()), today.replace(day=1)
    return {"today": (today, today), "yesterday": (today - timedelta(days=1),) * 2, "this week": (monday, today), "last week": (monday - timedelta(days=7), monday - timedelta(days=1)),
            "this month": (first, today), "last month": ((first - timedelta(days=1)).replace(day=1), first - timedelta(days=1)), "this year": (today.replace(month=1, day=1), today)}.get(period, (None, today))


def _between(rows: list[dict[str, Any]], first: date | None, last: date) -> list[dict[str, Any]]:
    return [r for r in rows if (first is None or r["on"] >= first.isoformat()) and r["on"] <= last.isoformat()]


def _aim(siris: "SirisAI", k: str, kept: dict[str, Any]) -> dict[str, Any] | None:
    aim = kept["aims"].get(k)
    if aim is None:
        return None
    first, last = bounds(siris, {"day": "today", "week": "this week", "month": "this month"}[aim["per"]])
    done = sum(r["n"] for r in _between([r for r in kept["rows"] if r["key"] == k], first, last))
    return {**aim, "done": done, "left": max(0, aim["n"] - done)}


def _to_go(aim: dict[str, Any] | None) -> str:
    if aim is None:
        return ""
    when = {"day": "today", "week": "this week", "month": "this month"}[aim["per"]]
    if not aim["left"]:
        return f" That's your {'daily' if aim['per'] == 'day' else aim['per'] + 'ly'} {show(aim['n'], aim['what'], aim['min'])} done."
    return f" {show(aim['left'], aim['what'], aim['min']).split(' of ')[0] if aim['min'] else show(aim['left'], '').strip()} to go {when}."


def add(siris: "SirisAI", what: str, n: float, on: str = "", minutes: bool = False) -> dict[str, Any]:
    what, today = " ".join((what or "").split()).strip(" .!?")[:60], _today(siris)
    if not key(what):
        raise ValueError("Say what to count.")
    if not 0 < n <= 100_000:
        raise ValueError("Say how many, as a number above nothing.")
    day = date.fromisoformat(on[:10]) if on else today
    if day > today:
        raise ValueError("That hasn't happened yet.")
    with _lock:
        kept = _kept(siris)
        k = find(siris, what) or key(what)
        before = [r for r in kept["rows"] if r["key"] == k]
        if before:
            what, minutes = before[-1]["what"], before[-1]["min"]
        row = {"id": kept["last"] + 1, "key": k, "what": what, "n": n, "min": minutes, "on": day.isoformat()}
        kept["rows"], kept["last"] = [*kept["rows"], row][-MOST:], row["id"]
        siris.state.set(_key(), kept)
    total = sum(r["n"] for r in [*before, row] if r["on"] == row["on"])
    when = "today" if day == today else "yesterday" if day == today - timedelta(days=1) else f"on {day:%A} {day.day} {day:%B}"
    said = f"Noted, {show(n, what, minutes)}" + (f". That makes {show(total, what, minutes)} {when}." if total != n else f" {when}.")
    said += _to_go(_aim(siris, k, kept)) if day == today else ""
    if not before and k not in kept["aims"]:
        said += f" I'll keep count: ask \"{'how much' if minutes else 'how many'} {what} this week?\" any time."
    return {**row, "total": total, "message": said}


def remove(siris: "SirisAI", row_id: int) -> dict[str, Any]:
    with _lock:
        kept = _kept(siris)
        gone = next((r for r in kept["rows"] if r["id"] == row_id), None)
        if gone is None:
            raise ValueError("I don't have that one.")
        kept["rows"] = [r for r in kept["rows"] if r["id"] != row_id]
        siris.state.set(_key(), kept)
    return {"removed": gone, "message": f"Okay, I've taken {show(gone['n'], gone['what'], gone['min'])} back off."}


def forget(siris: "SirisAI", what: str) -> dict[str, Any]:
    """Everything counted under one name, and its target. "Undo that" puts it back."""
    with _lock:
        kept = _kept(siris)
        k = find(siris, what)
        if k is None:
            raise ValueError(f"I'm not counting {what}.")
        gone, target = [r for r in kept["rows"] if r["key"] == k], kept["aims"].pop(k, None)
        kept["rows"] = [r for r in kept["rows"] if r["key"] != k]
        kept["gone"] = {"key": k, "rows": gone, "aim": target}
        siris.state.set(_key(), kept)
    name = gone[-1]["what"] if gone else what
    return {"forgot": name, "message": f"Okay, I've stopped counting {name} and cleared what was there. Say \"undo that\" to get it back."}


def restore(siris: "SirisAI") -> dict[str, Any]:
    """The last count that was forgotten, back as it was."""
    with _lock:
        kept = _kept(siris)
        back = kept["gone"]
        if not back:
            raise ValueError("There's nothing to bring back.")
        kept["rows"] = sorted([*kept["rows"], *back["rows"]], key=lambda r: r["id"])[-MOST:]
        if back["aim"]:
            kept["aims"].setdefault(back["key"], back["aim"])
        kept["gone"] = None
        siris.state.set(_key(), kept)
    return {"message": "Okay, that count is back."}


def change(siris: "SirisAI", n: float) -> dict[str, Any]:
    """The last one was really this many."""
    if not 0 < n <= 100_000:
        raise ValueError("Say how many, as a number above nothing.")
    with _lock:
        kept = _kept(siris)
        if not kept["rows"]:
            raise ValueError("There's nothing counted yet.")
        last = max(kept["rows"], key=lambda r: r["id"])
        kept["rows"] = [{**r, "n": n} if r["id"] == last["id"] else r for r in kept["rows"]]
        siris.state.set(_key(), kept)
    total = sum(r["n"] for r in kept["rows"] if r["key"] == last["key"] and r["on"] == last["on"])
    return {"id": last["id"], "was": last["n"], "n": n, "message": f"Changed to {show(n, last['what'], last['min'])}" + (f", which makes {show(total, last['what'], last['min'])} that day." if total != n else ".")}


def aim(siris: "SirisAI", what: str, n: float, per: str = "week", minutes: bool = False) -> dict[str, Any]:
    """n a day, week or month; 0 takes it away."""
    if per not in ("day", "week", "month"):
        raise ValueError("Say how many a day, a week or a month.")
    with _lock:
        kept = _kept(siris)
        k = find(siris, what) or key(what)
        if not k:
            raise ValueError("Say what to count.")
        was = kept["aims"].pop(k, None)
        if n <= 0:
            if was is None:
                raise ValueError(f"There's no target for {what}.")
        else:
            kept["aims"][k] = {"what": what, "n": n, "per": per, "min": minutes}
        siris.state.set(_key(), kept)
    if n <= 0:
        return {"message": f"Okay, no target for {what} now."}
    return {"what": what, "n": n, "per": per, "message": f"Okay, {show(n, what, minutes)} a {per}.{_to_go(_aim(siris, k, kept))} Tell me as you go, like \"{'I did 20 minutes of' if minutes else 'I did 10'} {what}\"."}


def report(siris: "SirisAI", what: str = "", period: str = "today") -> dict[str, Any]:
    """One thing's total for a period (with last week by the same day, for this week), or everything that's counted."""
    kept = _kept(siris)
    if not what:
        out = []
        for k in dict.fromkeys([r["key"] for r in reversed(kept["rows"])] + list(kept["aims"])):
            mine = [r for r in kept["rows"] if r["key"] == k]
            row = mine[-1] if mine else kept["aims"][k]
            out.append({"what": row["what"], "minutes": row["min"], "this_week": sum(r["n"] for r in _between(mine, *bounds(siris, "this week"))), "total": sum(r["n"] for r in mine), "aim": _aim(siris, k, kept)})
        return {"counted": out}
    k = find(siris, what)
    if k is None:
        return {"what": what, "known": False}
    mine = [r for r in kept["rows"] if r["key"] == k]
    row = mine[-1] if mine else kept["aims"][k]
    first, last = bounds(siris, period)
    rows = _between(mine, first, last)
    days: dict[str, float] = {}
    for r in rows:
        days[r["on"]] = days.get(r["on"], 0) + r["n"]
    every: dict[str, float] = {}
    for r in mine:
        every[r["on"]] = every.get(r["on"], 0) + r["n"]
    best = max(every.items(), key=lambda e: (e[1], e[0])) if every else None
    out = {"what": row["what"], "minutes": row["min"], "known": True, "period": period, "total": sum(days.values()), "days": len(days), "best": {"on": best[0], "n": best[1]} if best else None,
           "since": mine[0]["on"] if mine else None, "last": max(every) if every else None, "aim": _aim(siris, k, kept)}
    if period == "this week":
        week = timedelta(days=7)
        out["by_now_last_week"] = sum(r["n"] for r in _between(mine, first - week if first else None, last - week))
    return out


__all__ = ["add", "aim", "bounds", "change", "find", "forget", "key", "latest", "remove", "report", "restore", "show"]
