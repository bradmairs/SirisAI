"""Who has what (4.98.0): "I lent the drill to Sam", "I borrowed Jo's ladder", "who has my drill?", "Sam gave it back"."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

MOST = 100


def _key() -> str:
    from app.core.user_context import DEFAULT_USER_ID, get_current_user_id

    who = get_current_user_id() or DEFAULT_USER_ID
    return "loans" if who == DEFAULT_USER_ID else f"loans:{who}"


def bare(what: str) -> str:
    return re.sub(r"^(?:the|my|our|his|her|their|a|an|some)\s+", "", " ".join(what.split()).strip(" .!?"), flags=re.I)


def every(siris: "SirisAI") -> list[dict[str, Any]]:
    return list(siris.state.get(_key()) or [])


def _words(text: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[\w$']+", text.lower())}


def find(siris: "SirisAI", what: str, who: str = "") -> list[dict[str, Any]]:
    wanted, first = _words(bare(what)), who.lower().split()[:1]   # NEXT_VERSION: a name of only spaces crashed
    return [r for r in every(siris) if wanted and wanted <= _words(r["what"]) and (not first or first == r["who"].lower().split()[:1])]


def add(siris: "SirisAI", what: str, who: str, borrowed: bool = False) -> dict[str, Any]:
    what, who = bare(what), who.strip(" .!?")
    if not what or not who:
        raise ValueError("Tell me what it is, and who has it.")
    row = {"what": what, "who": who, "borrowed": borrowed, "since": datetime.now(UTC).isoformat()}
    kept = [r for r in every(siris) if r["what"].lower() != what.lower() or r["borrowed"] != borrowed]   # it can only be in one place
    siris.state.set(_key(), [*kept, row][-MOST:])
    return {**row, "message": f"Okay, I'll remember you borrowed {_the(what)} from {who}." if borrowed else f"Okay, I'll remember {who} has your {what}."}


def _the(what: str) -> str:
    return what if what.startswith("$") else f"the {what}"


def back(siris: "SirisAI", what: str, who: str = "") -> dict[str, Any]:
    found = find(siris, what, who)
    if len(found) != 1:
        raise ValueError(f"I don't have {_the(bare(what))} down as lent or borrowed." if not found else f"Which one: {' or '.join(r['what'] + ' (' + r['who'] + ')' for r in found)}?")
    siris.state.set(_key(), [r for r in every(siris) if r != found[0]])
    r = found[0]
    return {"returned": r, "message": f"Good, {_the(r['what'])} is back with {r['who']}." if r["borrowed"] else f"Good, you have your {r['what']} back from {r['who']}."}


__all__ = ["add", "back", "bare", "every", "find"]
