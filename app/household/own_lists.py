"""Your own lists (4.128.0): a packing list, a camping checklist, presents, things to ask the builder.

The shopping list and to-do lists are Home Assistant's and Apple Reminders'. Any other list had nowhere to live: "add
sunscreen to the packing list" went to the model, which said it had and kept nothing. These are kept by SirisAI, ticked
off as you go, gone through one at a time out loud, and used again next time with everything unticked.
"""

from __future__ import annotations

import re
import threading
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from app.core.siris import SirisAI

KEY = "lists:own"      # {id: {name, items: [{text, done}], touched}}
OPEN_KEY = "lists:open"   # {id, at, walk: the item being asked about or None, trail: the ones before it, asked: waiting to be told what goes on it}
GONE_KEY = "lists:gone"   # the last one deleted
MOST_LISTS, MOST_ITEMS = 40, 150
OPEN_FOR = timedelta(minutes=30)
WALK_FOR = timedelta(minutes=15)
_lock = threading.RLock()
_PLAIN = frozenset("the my our a an list lists checklist checklists for of to called named new".split())


def words(text: str) -> frozenset[str]:
    return frozenset(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in re.findall(r"[a-z0-9]+", text.lower().replace("'", "")) if w not in _PLAIN)


def every(siris: "SirisAI") -> dict[str, dict[str, Any]]:
    return dict(siris.state.get(KEY) or {})


def _named(name: str) -> str:
    """"packing" -> "Packing list"; "camping checklist" stays."""
    name = re.sub(r"^(?:my|the|our|a|an|new) ", "", " ".join(name.split())[:80], flags=re.I).strip(" .,:")
    if not re.search(r"\b(?:check)?lists?\b", name, re.I):
        what, _, where = name.partition(" for ")   # "packing for Bali" -> "Packing list for Bali"
        name = f"{what} list for {where}" if where else f"{name} list"
    return name[0].upper() + name[1:]


def find(siris: "SirisAI", said: str | None) -> tuple[str, dict[str, Any]] | None:
    """The list meant: by its name, or part of it (the one used last, if several fit). None: the one that's open."""
    rows = every(siris)
    if not said:
        now = current(siris)
        return (now["id"], rows[now["id"]]) if now else None
    if said in rows:   # its id, from SirisOS
        return said, rows[said]
    wanted = words(said)
    if not wanted:
        return None
    hits = [(i, r) for i, r in rows.items() if words(r["name"]) == wanted] or [(i, r) for i, r in rows.items() if wanted <= words(r["name"])]
    return max(hits, key=lambda h: h[1]["touched"]) if hits else None


def current(siris: "SirisAI", within: timedelta = OPEN_FOR) -> dict[str, Any] | None:
    now = siris.state.get(OPEN_KEY)
    if not now or now.get("id") not in every(siris) or datetime.now(UTC) - datetime.fromisoformat(now["at"]) > within:
        return None
    return now


def walking(siris: "SirisAI") -> dict[str, Any] | None:
    now = current(siris, WALK_FOR)
    return now if now and now.get("walk") is not None else None


def _open(siris: "SirisAI", key: str, walk: int | None = None, asked: bool = False, trail: list[int] | None = None) -> None:
    siris.state.set(OPEN_KEY, {"id": key, "at": datetime.now(UTC).isoformat(), "walk": walk, "asked": asked, "trail": trail or []})


def _save(siris: "SirisAI", key: str, row: dict[str, Any]) -> None:
    rows = every(siris)
    rows[key] = {**row, "touched": datetime.now(UTC).isoformat()}
    siris.state.set(KEY, rows)


def _need(siris: "SirisAI", name: str | None) -> tuple[str, dict[str, Any]]:
    found = find(siris, name)
    if found is None:
        raise ValueError(f"There's no {_named(name).lower()}. Say \"make a {_named(name).lower()}\" to start one." if name else "Which list? Say its name.")
    return found


def _the(row: dict[str, Any]) -> str:
    name = row["name"]
    return f"the {name[0].lower()}{name[1:]}" if name.split()[0].lower() in _KNOWN or name[1:2].islower() else f"the {name}"


_KNOWN = frozenset("packing camping shopping".split())


def _join(items: list[str], most: int = 15) -> str:
    items = [i[0].lower() + i[1:] if i[1:2].islower() and i.split()[0] not in ("ID",) else i for i in items]
    if len(items) > most:
        return f"{', '.join(items[:most])} and {len(items) - most} more"
    return " and ".join([", ".join(items[:-1]), items[-1]]) if len(items) > 1 else items[0] if items else ""


def _left(row: dict[str, Any]) -> list[str]:
    return [i["text"] for i in row["items"] if not i["done"]]


def _packing(siris: "SirisAI", name: str) -> tuple[list[str], str]:
    """What to start a packing list with: the trip in the calendar and its weather, else what you took last time."""
    from app.travel import service as travel

    where = words(name) - {"packing"}
    try:
        trips = travel.upcoming(siris)
    except Exception:  # noqa: BLE001 - no calendar to ask
        trips = []
    trip = next((t for t in trips if where and where <= words(f"{t.get('destination') or ''} {t.get('title') or ''}")), None if where else trips[0] if trips else None)
    if trip and trip.get("packing"):
        return list(trip["packing"]), f"what your trip to {trip['destination']} needs{' (without the forecast, which I could not get)' if trip.get('weather_unread') else ''}"
    before = [r for r in every(siris).values() if "packing" in words(r["name"]) and r["items"]]
    if before:
        last = max(before, key=lambda r: r["touched"])
        return [i["text"] for i in last["items"]], f"the same as {_the(last)}"
    return ["Phone charger", "Wallet and cards", "Keys", "Toiletries", "Medication", "Clothes", "Underwear and socks", "Sleepwear"], "the basics"


# ---- what can be done ----

def make(siris: "SirisAI", name: str, items: list[str] | None = None) -> dict[str, Any]:
    with _lock:
        name, rows = _named(name), every(siris)
        if not words(name):
            raise ValueError("What's the list called?")
        same = next(((i, r) for i, r in rows.items() if words(r["name"]) == words(name)), None)
        if same is not None:
            if items:
                return add(siris, items, same[1]["name"])
            _open(siris, same[0])
            left = _left(same[1])
            return {"name": same[1]["name"], "message": f"You have {_the(same[1])} already, with {len(same[1]['items'])} on it"
                    + (f" and {len(left)} left to tick" if len(left) != len(same[1]["items"]) else "") + ". Say \"go through it\", or \"start it again\" to untick everything."}
        if len(rows) >= MOST_LISTS:
            raise ValueError(f"That would be more than {MOST_LISTS} lists. Delete one first.")
        how = ""
        if not items and "packing" in words(name):
            items, how = _packing(siris, name)
        key = f"l{int(datetime.now(UTC).timestamp() * 1000):x}"
        row = {"name": name, "items": [{"text": t, "done": False} for t in _fresh([], items or [])]}
        _save(siris, key, row)
        _open(siris, key, asked=not items)
        if not items:
            return {"name": name, "message": f"Started {_the(row)}. What goes on it?"}
        return {"name": name, "items": _left(row), "message": f"Started {_the(row)}{f' with {how}' if how else ''}: {_join(_left(row))}. Add or take off what you like, or say \"go through it\" when you're ready."}


def _fresh(there: list[dict[str, Any]], items: list[str]) -> list[str]:
    known, out = {words(i["text"]) or frozenset([i["text"].lower()]) for i in there}, []
    for t in items:
        t = " ".join(str(t).split())[:120].strip(" .,")
        same = words(t) or frozenset([t.lower()])
        if t and same not in known:
            known.add(same)
            out.append(t[0].upper() + t[1:])
    return out


def add(siris: "SirisAI", items: list[str], name: str | None = None) -> dict[str, Any]:
    with _lock:
        found = find(siris, name)
        if found is None:
            if not name:
                raise ValueError("Which list? Say its name.")
            return make(siris, name, items)
        key, row = found
        new = _fresh(row["items"], items)[:max(0, MOST_ITEMS - len(row["items"]))]
        back = {words(t) for t in items} - {words(t) for t in new}
        for i in row["items"]:   # it was ticked, and it's wanted again
            if i["done"] and words(i["text"]) in back:
                i["done"], new = False, [*new, i["text"]] if i["text"] not in new else new
        have = {i["text"] for i in row["items"]}
        row["items"] += [{"text": t, "done": False} for t in new if t not in have]
        _save(siris, key, row)
        _open(siris, key)
        return {"name": row["name"], "added": new, "message": f"Added {_join(new)} to {_the(row)}." if new else f"{_join(items).capitalize()} {'is' if len(items) == 1 else 'are'} on {_the(row)} already."}


def _item(row: dict[str, Any], said: str) -> int:
    wanted = words(said)
    texts = [i["text"] for i in row["items"]]
    hits = [n for n, t in enumerate(texts) if t.lower() == said.lower() or words(t) == wanted] or [n for n, t in enumerate(texts) if wanted and wanted <= words(t)]
    if not hits:
        raise ValueError(f"There's no {said} on {_the(row)}.")
    if len(hits) > 1:
        raise ValueError(f"Which one: {_join([texts[n] for n in hits[:5]])}?")
    return hits[0]


def change(siris: "SirisAI", how: str, items: list[str], name: str | None = None) -> dict[str, Any]:
    """Tick, untick or remove."""
    with _lock:
        key, row = _need(siris, name)
        got = []
        for said in items:
            n = _item(row, said)
            got.append(row["items"][n]["text"])
            if how == "remove":
                row["items"].pop(n)
            else:
                row["items"][n]["done"] = how == "tick"
        _save(siris, key, row)
        _open(siris, key)
        left = _left(row)
        if how != "tick":
            return {"message": f"{'Took' if how == 'remove' else 'Unticked'} {_join(got)}{' off ' + _the(row) if how == 'remove' else ''}.", "left": left}
        return {"message": f"Ticked {_join(got)}. " + (f"{len(left)} left{': ' + _join(left) if len(left) <= 4 else ''}." if left else f"That's everything on {_the(row)}."), "left": left}


def show(siris: "SirisAI", name: str | None = None, only_left: bool = False) -> dict[str, Any]:
    key, row = _need(siris, name)
    _open(siris, key)
    left, total = _left(row), len(row["items"])
    if not total:
        said = f"Nothing's on {_the(row)} yet."
    elif not left:
        said = f"Everything on {_the(row)} is ticked, all {total}. Say \"start it again\" to use it another time."
    elif len(left) == total:
        said = f"{total} on {_the(row)}: {_join([i['text'] for i in row['items']])}."
    else:
        said = f"{len(left)} of {total} left on {_the(row)}: {_join(left)}."
        if not only_left:
            said += f" Done: {_join([i['text'] for i in row['items'] if i['done']])}."
    return {"name": row["name"], "left": left, "total": total, "message": said}


def everything(siris: "SirisAI") -> dict[str, Any]:
    rows = sorted(every(siris).values(), key=lambda r: r["touched"], reverse=True)
    if not rows:
        return {"lists": [], "message": "I'm not keeping any lists of yours yet. Say \"make a packing list\" to start one. The shopping list is in Home Assistant."}
    each = [f"{r['name']} ({'empty' if not r['items'] else 'all ticked' if not _left(r) else str(len(_left(r))) + ' to go'})" for r in rows]
    return {"lists": [r["name"] for r in rows], "message": f"{len(rows)} list{'s' if len(rows) != 1 else ''}: {'; '.join(each[:15])}."}


def again(siris: "SirisAI", name: str | None = None) -> dict[str, Any]:
    with _lock:
        key, row = _need(siris, name)
        for i in row["items"]:
            i["done"] = False
        _save(siris, key, row)
        _open(siris, key)
        return {"message": f"{_the(row)[0].upper()}{_the(row)[1:]} is ready to use again, with all {len(row['items'])} unticked."}


def delete(siris: "SirisAI", name: str | None = None) -> dict[str, Any]:
    with _lock:
        key, row = _need(siris, name)
        rows = every(siris)
        rows.pop(key)
        siris.state.set(KEY, rows)
        siris.state.set(GONE_KEY, {"id": key, "row": row})
        siris.state.set(OPEN_KEY, None)
        return {"message": f"Deleted {_the(row)}. Say \"bring back {_the(row)}\" if you didn't mean it."}


def restore(siris: "SirisAI") -> dict[str, Any]:
    with _lock:
        gone = siris.state.get(GONE_KEY)
        if not gone:
            raise ValueError("There's no deleted list to bring back.")
        _save(siris, gone["id"], gone["row"])
        siris.state.set(GONE_KEY, None)
        _open(siris, gone["id"])
        return {"message": f"{_the(gone['row'])[0].upper()}{_the(gone['row'])[1:]} is back, with {len(gone['row']['items'])} on it."}


# ---- from SirisOS (NEXT_VERSION) ----

def from_screen(siris: "SirisAI", do: Callable[[], Any], moves: bool = False) -> Any:
    """Something done to a list on a screen. A list being gone through on a speaker carries on where it was, unless its
    items have moved, and "it" stays the list that was last talked about."""
    with _lock:
        before = siris.state.get(OPEN_KEY)
        done = do()
        if before and before.get("id") in every(siris):
            siris.state.set(OPEN_KEY, {**before, "walk": None, "asked": False, "trail": []} if moves else before)
        else:
            siris.state.set(OPEN_KEY, None)
        return done


# ---- one at a time ----

def _ask(row: dict[str, Any], after: int) -> int | None:
    return next((n for n, i in enumerate(row["items"]) if n > after and not i["done"]), None)


def walk(siris: "SirisAI", name: str | None = None) -> dict[str, Any]:
    with _lock:
        key, row = _need(siris, name)
        first = _ask(row, -1)
        if first is None:
            return show(siris, name)
        _open(siris, key, walk=first)
        left = len(_left(row))
        return {"message": f"{left} to go. Say yes, skip or stop. {row['items'][first]['text']}?"}


def reply(siris: "SirisAI", how: str) -> dict[str, Any]:
    """"yes", "skip", "back", "again" or "stop", to the one that was asked about."""
    with _lock:
        now = walking(siris)
        if now is None:
            raise ValueError("I'm not going through a list just now.")
        key, n = now["id"], now["walk"]
        row = every(siris)[key]
        if n >= len(row["items"]):
            n = len(row["items"]) - 1
        if how == "yes" and n >= 0:
            row["items"][n]["done"] = True
            _save(siris, key, row)
        trail = list(now.get("trail") or [])
        if how == "back":
            nxt = trail.pop() if trail else n
        else:
            nxt = _ask(row, n) if how in ("yes", "skip") else n if how == "again" else None
            trail += [n] if how in ("yes", "skip") else []
        if nxt is not None and how == "back" and row["items"][nxt]["done"]:
            row["items"][nxt]["done"] = False
            _save(siris, key, row)
        _open(siris, key, walk=nxt, trail=trail)
        if nxt is not None:
            return {"message": f"{row['items'][nxt]['text']}?"}
        left = _left(row)
        return {"message": f"That's everything on {_the(row)}, all {len(row['items'])}." if not left else f"{len(left)} left: {_join(left)}.", "left": left}
