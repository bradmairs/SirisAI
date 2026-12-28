"""Doing the shopping with you (4.136.0): the shopping list by section of the shop, one section at a time.

"I'm at the shops." "9 things, in 4 sections. Fruit and veg: bananas and apples?" "Got them." "Fridge: milk?" "They didn't
have any." What you got is ticked off in Home Assistant as you go, so whoever shares the list sees it. The list is read
again at every step: something added at home while you're there still comes up. Where a thing is goes by its name
(app/household/aisles.py).
"""

from __future__ import annotations

import re
import threading
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.household import aisles, usuals

if TYPE_CHECKING:
    from app.core.siris import SirisAI

TRIP_KEY = "shopping:trip"   # {list, at, section, asked: [names], line: what was said last, left: [names passed over]}
TRIP_FOR = timedelta(minutes=45)
OVER_KEY, OVER_FOR = "shopping:over", timedelta(minutes=15)   # {at, left: [names]}
_lock = threading.RLock()


def _client(siris: "SirisAI") -> Any:
    client = getattr(siris, "_home_assistant_client", None)
    if client is None:
        raise ValueError("The shopping list is one of Home Assistant's, and that isn't connected.")
    return client


def _where(siris: "SirisAI") -> str:
    _client(siris)
    if (where := usuals._the_list(siris)) is None:  # noqa: SLF001
        raise ValueError("I can't find a shopping list in Home Assistant.")
    return where


def waiting(siris: "SirisAI", where: str | None = None) -> list[dict[str, Any]]:
    """What's still to get. A list that can't be read raises: it isn't an empty one."""
    client, where = _client(siris), where or _where(siris)
    state = str((client.get_state(where) or {}).get("state") or "")
    if state in ("unavailable", "unknown"):
        raise ValueError("Home Assistant can't read the shopping list just now.")
    rows = [i for i in client.get_todo_items(where, status="needs_action") if isinstance(i, dict) and str(i.get("summary") or "").strip() and i.get("status") != "completed"]
    if state.isdigit() and int(state) and not rows:
        raise ValueError("Home Assistant can't read the shopping list just now.")
    return rows


def _names(rows: list[dict[str, Any]]) -> list[str]:
    return [str(r["summary"]).strip() for r in rows]


def _small(name: str) -> str:
    return name[0].lower() + name[1:] if (name[1:2].islower() or name[:2] == "A ") and not re.search(r"\b[A-Z]\w+ [A-Z]", name) else name


def many(name: str) -> bool:
    """"Eggs are", but "hommus is"."""
    word = name.strip().lower()
    return word.endswith("s") and not re.search(r"(?:ss|hommus|hummus|houmous|asparagus|couscous|molasses|swiss|lens|gas|citrus)$", word)


def join(names: list[str], most: int = 12) -> str:
    said = [_small(n) for n in names]
    if len(said) > most:
        return f"{', '.join(said[:most])} and {len(said) - most} more"
    return " and ".join([", ".join(said[:-1]), said[-1]]) if len(said) > 1 else said[0] if said else ""


def named(names: list[str], said: str) -> list[str]:
    """The things on the list that `said` means: "the milk" is "2 litres of milk", and "bananas" isn't "banana bread"."""
    k = usuals.key(re.sub(r"^(?:the|any|my|our|those|that) ", "", said.strip(), flags=re.I))
    ws = k.split()
    return [n for n in names if usuals.key(n) == k] or [n for n in names if ws and usuals.key(n).split()[-len(ws):] == ws] or [n for n in names if ws and set(ws) <= set(usuals.key(n).split())]


def _pick(names: list[str], said: list[str]) -> list[str]:
    out: list[str] = []
    for s in said:
        hits = named(names, s)
        if not hits:
            raise ValueError(f"There's no {s} on the shopping list.")
        if len(hits) > 1:
            raise ValueError(f"Which one: {join(hits)}?")
        out += [h for h in hits if h not in out]
    return out


def _tick(siris: "SirisAI", where: str, rows: list[dict[str, Any]], names: list[str]) -> list[str]:
    client, done = _client(siris), []
    for r in rows:
        if str(r["summary"]).strip() in names:
            client.complete_todo_item(where, str(r.get("uid") or r["summary"]))
            done.append(str(r["summary"]).strip())
    return done


def by_section(siris: "SirisAI", only: str = "") -> dict[str, Any]:
    names = _names(waiting(siris))
    rows = aisles.sort(names, aisles.own(siris))
    if only:
        wanted = aisles.called(only)
        if wanted is None:
            raise ValueError(f"The sections are {', '.join(aisles.SECTIONS)}.")
        here = next((n for s, n in rows if s == wanted), [])
        return {"section": wanted, "items": here, "message": f"{wanted}: {join(here)}." if here else f"Nothing on the shopping list from {_from(wanted)}."}
    return {"sections": [{"section": s, "items": n} for s, n in rows], "message": " ".join(f"{s}: {join(n)}." for s, n in rows) or "Nothing on the shopping list."}


def _from(section: str) -> str:
    return "everything else" if section == aisles.ELSE else f"the {section[0].lower()}{section[1:]}" + (" section" if section not in ("Fridge", "Freezer", "Bakery", "Pantry") else "")


# ---- one section at a time ----

def just_over(siris: "SirisAI") -> list[str] | None:
    """What was still to get when a trip ended in the last quarter of an hour: whoever it was is probably still there (NEXT_VERSION)."""
    was = siris.state.get(OVER_KEY)
    return was["left"] if was and trip(siris) is None and datetime.now(UTC) - datetime.fromisoformat(was["at"]) <= OVER_FOR else None


def trip(siris: "SirisAI") -> dict[str, Any] | None:
    now = siris.state.get(TRIP_KEY)
    return now if now and datetime.now(UTC) - datetime.fromisoformat(now["at"]) <= TRIP_FOR else None


def _ask(siris: "SirisAI", where: str, after: str | None, passed: list[str], opening: str = "") -> dict[str, Any]:
    """The next section with something left in it. What was passed over isn't asked about twice."""
    names = _names(waiting(siris, where))
    order = [*aisles.SECTIONS, aisles.ELSE]
    rows = aisles.sort([n for n in names if n not in passed], aisles.own(siris))
    # After the last one, back to the start: something may have been added to a section that was done.
    rows = sorted(rows, key=lambda r: (order.index(r[0]) <= order.index(after) if after else False, order.index(r[0])))
    if not rows:
        siris.state.set(TRIP_KEY, None)
        siris.state.set(OVER_KEY, {"at": datetime.now(UTC).isoformat(), "left": names})
        return {"message": opening + (f"That's the lot, except {join(names)}, still on the list." if names else "That's everything on the list."), "left": names}
    section, here = rows[0]
    line = f"{section}: {join(here)}"
    siris.state.set(TRIP_KEY, {"list": where, "at": datetime.now(UTC).isoformat(), "section": section, "asked": here, "line": line, "left": passed})
    return {"section": section, "items": here, "message": f"{opening}{line}?"}


def start(siris: "SirisAI") -> dict[str, Any]:
    with _lock:
        where = _where(siris)
        names = _names(waiting(siris, where))
        if not names:
            siris.state.set(TRIP_KEY, None)
            return {"message": "Nothing on the shopping list."}
        sections = len(aisles.sort(names, aisles.own(siris)))
        how = f"{len(names)} thing{'s' if len(names) != 1 else ''}{f', in {sections} sections' if sections > 1 else ''}. Say got them, skip, or what they didn't have. "
        return _ask(siris, where, None, [], how)


def step(siris: "SirisAI", how: str, items: list[str] | None = None) -> dict[str, Any]:
    """got: everything asked about, except `items`. only: just `items`, and the rest is still asked about. skip, again, stop."""
    with _lock:
        now = trip(siris)
        if now is None:
            raise ValueError("I'm not going through the shopping list just now. Say \"I'm at the shops\" to start.")
        where, passed = now["list"], list(now.get("left") or [])
        rows = waiting(siris, where)
        here = [n for n in _names(rows) if n in now["asked"]]
        if how == "stop":
            siris.state.set(TRIP_KEY, None)
            left = _names(rows)
            return {"message": f"Okay. {len(left)} left on the list: {join(left)}." if left else "Okay. That's everything on the list.", "left": left}
        if how == "again":
            if not here:
                return _ask(siris, where, now["section"], passed)
            siris.state.set(TRIP_KEY, {**now, "at": datetime.now(UTC).isoformat()})
            return {"section": now["section"], "items": here, "message": f"{now['line']}?"}
        if how == "only":
            done = _tick(siris, where, rows, _pick(_names(rows), items or []))
            rest = [n for n in here if n not in done]
            if rest:
                line = f"{now['section']}: {join(rest)}"
                siris.state.set(TRIP_KEY, {**now, "at": datetime.now(UTC).isoformat(), "asked": rest, "line": line})
                return {"ticked": done, "list": where, "section": now["section"], "items": rest, "message": f"Ticked off {join(done)}. Still in {_from(now['section'])}: {join(rest)}?"}
            return {**_ask(siris, where, now["section"], passed), "ticked": done, "list": where}
        if how == "skip" and items and (gone := _pick(_names(rows), items)) and (rest := [n for n in here if n not in gone]):
            line = f"{now['section']}: {join(rest)}"   # what they don't have, further on: it isn't asked about
            siris.state.set(TRIP_KEY, {**now, "at": datetime.now(UTC).isoformat(), "asked": rest, "line": line, "left": [*passed, *gone]})
            return {"section": now["section"], "items": rest, "message": f"Okay, I'll leave {join(gone)} on the list. {line}?"}
        keep = _pick(here, items) if how == "got" and items else here if how == "skip" else []
        done = _tick(siris, where, rows, [n for n in here if n not in keep])
        opening = f"Ticked off {join(done)}. " if items and done else ""
        return {**_ask(siris, where, now["section"], [*passed, *keep], opening), "ticked": done, "list": where}


# ---- without a trip ----

def got_all_but(siris: "SirisAI", items: list[str]) -> dict[str, Any]:
    """"I got everything except the milk"."""
    with _lock:
        where = _where(siris)
        rows = waiting(siris, where)
        names = _names(rows)
        keep = _pick(names, items)
        done = _tick(siris, where, rows, [n for n in names if n not in keep])
        siris.state.set(TRIP_KEY, None)
        return {"ticked": done, "list": where, "message": f"Ticked off {join(done)}. {join(keep)[0].upper()}{join(keep)[1:]} {'is' if len(keep) == 1 and not many(keep[0]) else 'are'} still on the list." if done else f"Nothing else was on the list: {join(keep)}."}


def _drop(siris: "SirisAI", where: str, row: dict[str, Any]) -> None:
    _client(siris).remove_todo_item(where, str(row.get("uid") or row["summary"]))
    if where == usuals._the_list(siris):  # noqa: SLF001
        usuals.not_bought(siris, [str(row["summary"])])


def take_off(siris: "SirisAI", items: list[str]) -> dict[str, Any]:
    """Off the list without being bought, so it doesn't count as something you buy."""
    with _lock:
        where = _where(siris)
        rows = waiting(siris, where)
        gone = _pick(_names(rows), items)
        for r in rows:
            if str(r["summary"]).strip() in gone:
                _drop(siris, where, r)
        return {"removed": gone, "list": where, "message": f"{join(gone)[0].upper()}{join(gone)[1:]} {'is' if len(gone) == 1 and not many(gone[0]) else 'are'} off the shopping list."}


def move(siris: "SirisAI", items: list[str], to: str) -> dict[str, Any]:
    """From the shopping list to another one, or from another one to it. It's put on the new list before it leaves the old."""
    from app.cortex import jot
    from app.household import own_lists

    with _lock:
        shopping, client = _where(siris), _client(siris)
        theirs = jot.the_list(siris, to)
        mine = None if theirs else own_lists.find(siris, to)
        if theirs is None and mine is None:
            raise ValueError(f"There's no {re.sub(r' list$', '', to)} list. Say \"make a {re.sub(r' list$', '', to)} list\" first.")
        if theirs and theirs[0] == shopping:   # onto the shopping list: from whichever of your own has it
            for key, row in sorted(own_lists.every(siris).items(), key=lambda r: r[1]["touched"], reverse=True):
                texts = [i["text"] for i in row["items"] if not i["done"]]
                if all(len(named(texts, s)) == 1 for s in items):
                    going = [named(texts, s)[0] for s in items]
                    for g in going:
                        if already(client, shopping, g) is None:
                            client.add_todo_item(shopping, g)
                    own_lists.change(siris, "remove", going, key)
                    return {"moved": going, "message": f"Moved {join(going)} from {own_lists._the(row)} to the shopping list."}  # noqa: SLF001
            raise ValueError(f"I can't find {join(items)} on one of your other lists.")
        rows = waiting(siris, shopping)
        going = _pick(_names(rows), items)
        if theirs:
            for g in going:
                if already(client, theirs[0], g) is None:
                    client.add_todo_item(theirs[0], g)
            label = jot._on_list(theirs[1])  # noqa: SLF001
        else:
            own_lists.add(siris, going, mine[0])   # type: ignore[index]
            label = own_lists._the(mine[1])   # type: ignore[index]  # noqa: SLF001
        for r in rows:
            if str(r["summary"]).strip() in going:
                _drop(siris, shopping, r)
        return {"moved": going, "message": f"Moved {join(going)} from the shopping list to {label}."}


def already(client: Any, where: str, item: str) -> dict[str, Any] | None:
    """The one that's on the list and still to get, if `item` is on it. Not being able to look isn't a reason not to add."""
    try:
        k = usuals.key(item)
        return next((i for i in client.get_todo_items(where, status="needs_action") if isinstance(i, dict) and k and i.get("status") != "completed" and usuals.key(str(i.get("summary") or "")) == k), None)
    except Exception:  # noqa: BLE001
        return None


def put_on(client: Any, where: str, item: str) -> dict[str, Any]:
    """Add it, unless it's there. "2 litres of milk" with "Milk" there changes how much, and doesn't make two."""
    there = already(client, where, item)
    if there is None:
        client.add_todo_item(where, item)
        return {"added": item, "list": where}
    was = str(there["summary"]).strip()
    if usuals.many(item) == usuals.many(was) or usuals.many(item) == (1.0, ""):
        return {"already_on_it": was, "list": where}
    client.rename_todo_item(where, str(there.get("uid") or was), item)
    return {"changed": item, "was": was, "list": where}


def on_a_trip(siris: "SirisAI") -> str | None:
    now = trip(siris)
    return f"The user is at the shops, going through the shopping list (shopping_trip tool). Just asked about: {now['line']}" if now else None


__all__ = ["already", "by_section", "got_all_but", "join", "move", "named", "on_a_trip", "put_on", "start", "step", "take_off", "trip", "waiting"]
