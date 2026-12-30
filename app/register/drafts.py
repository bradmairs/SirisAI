"""Drafts for the work register (4.138.0).

SirisOS keeps a register of work decisions, advice, and reviews and checks. SirisAI notices one, drafts what was really said and
lists what's missing; SirisOS asks for that on Home, keeps the entry, and says here what became of the draft, so the same
thing isn't suggested again. Learnings go to his Siris notes instead (app/learning/from_chat.py). How the two talk is written down in docs/work-register.md.

SirisAI raises no card and sends no push for a draft: SirisOS does the asking, so one decision never brings two prompts.
What notices things is app/register/notice.py, and app/register/from_notes.py for his Siris notes. Drafts stay on this machine.
"""

from __future__ import annotations

import re
import secrets
import threading
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from app.core import secrets_guard

if TYPE_CHECKING:
    from app.core.siris import SirisAI

KEY = "work_register_drafts"
KEEP_WAITING, KEEP_ANSWERED = 100, 500
_lock = threading.Lock()

# kind: (the field that says what it is, the others to ask for, the ones that can wait or stay empty)
KINDS: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "decision": ("description", ("date", "project", "action"), ("reviewed_by", "reviewed_date", "closed_out")),
    "advice": ("advice", ("date", "area", "topic", "person"), ("sector", "role", "company", "source", "examples", "project")),
    "review": ("topic", ("date", "project", "reviewer", "outcome"), ("client", "project_stage")),
}
_COMMON = frozenset("the and for with that this from was were are will have has had been not but you our its they them then than because decided decision "
                    "going use using instead learned learnt lesson advised told said".split())


def _words(text: str) -> set[str]:
    return {w[:6] for w in re.findall(r"[a-z0-9]+", text.lower().replace("\u2019", "").replace("'", "")) if (len(w) > 2 or w.isdigit()) and w not in _COMMON}


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", text))


def _main(draft: dict[str, Any]) -> str:
    return str(draft["fields"].get(KINDS[draft["kind"]][0]) or "")


def alike(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Whether two drafts are about the same thing. A different size or another project makes it another decision."""
    one, two = (str(x["fields"].get("project") or "").lower() for x in (a, b))
    if one and two and one != two:
        return False
    for x in {_main(a), a["quote"]}:
        for y in {_main(b), b["quote"], b.get("noticed_as") or ""}:
            if not x or not y or not (_numbers(x) <= _numbers(y) or _numbers(y) <= _numbers(x)):
                continue
            wx, wy = _words(x), _words(y)
            if wx == wy and wx or min(len(wx), len(wy)) >= 3 and len(wx & wy) / min(len(wx), len(wy)) >= 0.75:
                return True
    return False


def _all(siris: "SirisAI") -> list[dict[str, Any]]:
    return [r for r in siris.state.get(KEY) or [] if r["kind"] in KINDS]   # 4.138.0 drafted learnings too


def _keep(siris: "SirisAI", rows: list[dict[str, Any]]) -> None:
    waiting = [r["id"] for r in rows if r["status"] == "waiting"][-KEEP_WAITING:]
    answered = [r["id"] for r in rows if r["status"] != "waiting"][-KEEP_ANSWERED:]
    kept = {*waiting, *answered}
    siris.state.set(KEY, [r for r in rows if r["id"] in kept])


def add(siris: "SirisAI", kind: str, fields: dict[str, str], quote: str, source: dict[str, str]) -> dict[str, Any] | None:
    """Keep a draft, or None when it's one he's been asked about already, whatever he answered. A repeat that says more
    than a draft still waiting fills in what that one was missing."""
    main, ask, later = KINDS[kind]
    fields = {k: " ".join(str(v).split())[:1000] for k, v in fields.items() if k in (main, *ask, *later) and str(v or "").strip()}
    quote = " ".join(quote.split())[:1000]
    if not fields.get(main) or any(secrets_guard.holds_secret(t) or secrets_guard.HIDDEN in t for t in (*fields.values(), quote)):
        return None
    now = datetime.now(UTC).isoformat(timespec="seconds")
    draft = {"id": f"reg_{secrets.token_hex(5)}", "kind": kind, "status": "waiting", "fields": fields, "quote": quote, "noticed_as": fields[main],
             "source": source, "created_at": now, "updated_at": now, "entry_id": None}
    with _lock:
        rows = _all(siris)
        same = next((r for r in reversed(rows) if alike(draft, r)), None)
        if same is None:
            _keep(siris, [*rows, draft])
            return draft
        more = {k: v for k, v in fields.items() if k not in same["fields"]}
        if same["status"] == "waiting" and same["kind"] == kind and more:
            same["fields"] |= more
            same["updated_at"] = now
            _keep(siris, rows)
        return None


def shown(draft: dict[str, Any]) -> dict[str, Any]:
    """A draft as SirisOS gets it, with what's missing."""
    main, ask, later = KINDS[draft["kind"]]
    return {**{k: v for k, v in draft.items() if k != "noticed_as"},
            "missing": [f for f in (main, *ask) if f not in draft["fields"]], "optional": [f for f in later if f not in draft["fields"]]}


def listing(siris: "SirisAI", status: str = "waiting") -> list[dict[str, Any]]:
    """Newest first."""
    return [shown(r) for r in reversed(_all(siris)) if status in ("all", r["status"])]


def answer(siris: "SirisAI", draft_id: str, outcome: str, entry_id: str | None = None, fields: dict[str, str] | None = None) -> dict[str, Any] | None:
    """What became of a draft. May be sent again: the last one counts. None when there's no such draft."""
    with _lock:
        rows = _all(siris)
        row = next((r for r in rows if r["id"] == draft_id), None)
        if row is None:
            return None
        row["status"], row["updated_at"] = outcome, datetime.now(UTC).isoformat(timespec="seconds")
        row["entry_id"] = entry_id or row["entry_id"]
        if fields:   # the entry as he left it, so the same thing said in those words is known too
            row["fields"] = {k: v for k, v in fields.items() if v.strip()}
        _keep(siris, rows)
        return shown(row)
