"""Presents: ideas for people, and what you've given them (4.133.0).

"Gift idea for Jo: a cookbook" is kept with their name, comes up when you ask and on the card before their birthday, and is
taken as used once you say you gave it. "What did I give Jo last year?" stops the same scarf twice.
"""

from __future__ import annotations

import re
import threading
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

from app.core import clock
from app.core.user_context import get_current_user_id

if TYPE_CHECKING:
    from app.core.siris import SirisAI

KEY = "people:gifts"   # [{id, by: whose list it is, to, what, given: a day or None, for, added}]
MOST = 500
_lock = threading.Lock()


def who(name: str) -> str:
    bare = re.sub(r"^(?:my|our) ", "", " ".join((name or "").split()), flags=re.I).strip(" .,'\u2019")
    return " ".join(w[:1].upper() + w[1:] for w in bare.split())[:60]


def _rows(siris: "SirisAI") -> list[dict[str, Any]]:
    return list(siris.state.get(KEY) or [])


def _theirs(rows: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    """Dom and Dom Example are the same person; two people with one first name are told apart when both names are said."""
    said = who(name).lower().split()
    mine = [r for r in rows if r["by"] == get_current_user_id()]   # nobody else in the house is told what they're getting
    return [r for r in mine if said and (r["to"].lower().split() == said or (len(said) == 1 or " " not in r["to"]) and r["to"].lower().split()[0] == said[0])]


def _words(text: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z0-9]+", text.lower())} - {"a", "an", "the", "some", "new", "pair", "of", "that"}


def of(siris: "SirisAI", name: str) -> dict[str, Any]:
    rows = _theirs(_rows(siris), name)
    several = len({r["to"].lower() for r in rows if " " in r["to"]}) > 1   # NEXT_VERSION: two people called that, so say whose each is

    def named(r: dict[str, Any]) -> str:
        return f"{r['what']} (for {r['to']})" if several and " " in r["to"] else r["what"]

    return {"name": who(name), "ideas": [named(r) for r in rows if not r["given"]],
            "given": [{"what": named(r), "on": r["given"], "for": r["for"]} for r in sorted(rows, key=lambda r: r["given"] or "", reverse=True) if r["given"]]}


def add(siris: "SirisAI", name: str, what: str, given: bool = False, occasion: str = "", on: str = "", now: datetime | None = None) -> dict[str, Any]:
    to, what = who(name), " ".join((what or "").split()).strip(" .")[:200]
    if not to or not what:
        raise ValueError("Say who it's for and what it is.")
    today = (now or datetime.now(UTC)).astimezone(clock.get_zone(siris.settings.timezone)).date()
    day = (date.fromisoformat(on) if on else today).isoformat() if given else None
    with _lock:
        rows = _rows(siris)
        same = [r for r in _theirs(rows, to) if not r["given"] and (_words(r["what"]) == _words(what) or given and _words(r["what"]) and _words(r["what"]) <= _words(what))]
        if same and not given:
            return {"name": to, "what": same[0]["what"], "message": f"That's already an idea for {to}."}
        rows = [r for r in rows if r not in same]   # the idea has been used
        rows.append({"id": max((r["id"] for r in rows), default=0) + 1, "by": get_current_user_id(), "to": to, "what": what, "given": day, "for": (occasion or "").strip()[:40], "added": today.isoformat()})
        siris.state.set(KEY, rows[-MOST:])
    said = f"Noted: you gave {to} {what}{f' for {occasion}' if occasion else ''}." if given else f"Noted, an idea for {to}: {what}."
    return {"name": to, "what": what, "given": day, "message": said}


def drop(siris: "SirisAI", name: str, what: str) -> dict[str, Any]:
    with _lock:
        rows = _rows(siris)
        hits = [r for r in _theirs(rows, name) if _words(what) and _words(what) <= _words(r["what"])]
        if len(hits) != 1:
            raise ValueError(f"There's nothing like \"{what}\" kept for {who(name)}." if not hits else f"More than one fits: {'; '.join(r['what'] for r in hits[:5])}. Say which.")
        siris.state.set(KEY, [r for r in rows if r is not hits[0]])
    return {"name": who(name), "what": hits[0]["what"], "message": f"Gone: {hits[0]['what']}, for {who(name)}."}


__all__ = ["add", "drop", "of", "who"]
