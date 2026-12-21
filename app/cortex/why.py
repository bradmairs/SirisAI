""""Why did you say that?" (4.66): what an answer was based on.

Each turn keeps what went into its answer: the tools it ran and what they were asked, the notes and memories put in
front of the model, and whether the notes were read again before giving up. Asking "why did you say that?", "how do
you know?" or "where did you get that?" reads it back, from the record and not from the model, which would make up a
reason. An answer with nothing behind it says so: it came from the model's own knowledge.

explain_recent_action is the other question ("why did you restart Plex?"): why something was done.
"""

from __future__ import annotations

import re
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.orchestrator import CortexResult

KEY = "why:turns"   # {conversation id: its last turn}
KEEP = 40
_sources: ContextVar[dict[str, Any] | None] = ContextVar("siris_turn_sources", default=None)

_ASKED = re.compile(
    r"^\W*(?:(?:ok(?:ay)?|wait|hang on|so|and|but|siris|hey|sorry|um)\W+)*(?:"
    r"why (?:did|do|would) you (?:say|think|tell me) (?:that|this|so|it)"
    r"|(?:how|why) (?:do|did|would) you know(?: (?:that|this|it))?"
    r"|where (?:did|do) you (?:get|find|hear|read) (?:that|this|it)(?: from)?"
    r"|where (?:did|does) (?:that|this) (?:answer )?come from"
    r"|what(?:'s| is| was| were| are) your (?:source|sources|evidence)(?: (?:for|of) (?:that|this|it))?"
    r"|what(?:'s| is| was) (?:that|this|it|your answer) based on"
    r"|what (?:did|do) you base (?:that|this|it) on"
    r"|(?:show|tell) me your sources?(?: for (?:that|this|it))?"
    r"|says who)(?:\W+(?:then|please|sir|siris|though|anyway|exactly))*\W*$", re.I)

_HIDE = frozenset({"pin", "password", "token", "key", "code", "secret"})


def begin() -> dict[str, Any]:
    """A fresh record for this turn. The context engine fills it in from its own threads (the same dict)."""
    found: dict[str, Any] = {"notes": [], "memories": []}
    _sources.set(found)
    return found


def saw(kind: str, items: list[str]) -> None:
    found = _sources.get()
    if found is not None:
        kept = found.setdefault(kind, [])
        kept += [i for i in items if i and i not in kept]


def asked(prompt: str) -> bool:
    return len(prompt or "") <= 90 and bool(_ASKED.match((prompt or "").replace("\u2019", "'").strip()))


def _titles(output: Any) -> list[str]:
    """Titles of the notes a tool answered with."""
    rows = output if isinstance(output, list) else [
        r for k in ("notes", "from_notes", "results", "hits") for r in ((output.get(k) or []) if isinstance(output, dict) and isinstance(output.get(k), list) else [])]
    return [str(r["title"])[:80] for r in rows if isinstance(r, dict) and r.get("title")][:4]


def keep(siris: "SirisAI", conversation_id: str, prompt: str, result: "CortexResult", path: str, rescued: bool = False) -> None:
    if result.error or not result.response:
        return
    from app.core import secrets_guard

    ran = [*result.plan, *([result.tool_call] if result.tool_call else [])]
    found = _sources.get() or {}
    tools = []
    for o in ran:
        with_ = ", ".join(f"{k.replace('_', ' ')}: {str(v)[:60]}" for k, v in (o.arguments or {}).items()
                          if v not in (None, "", []) and not _HIDE & set(k.lower().split("_")))
        failed = bool(getattr(o, "error", None)) or (isinstance(o.result, dict) and bool(o.result.get("error")))
        tools.append({"name": o.name, "with": secrets_guard.redact(with_), "failed": failed,
                      "notes": _titles(o.result) if o.name.startswith(("brain_", "obsidian_", "recall")) else []})
    turns = dict(siris.state.get(KEY) or {})
    turns.pop(conversation_id, None)
    turns[conversation_id] = {
        "at": datetime.now(UTC).isoformat(), "question": secrets_guard.redact(prompt[:200]), "path": path, "model": result.model_role,
        "tools": tools, "notes": [str(n)[:80] for n in found.get("notes") or []][:5],
        "memories": [secrets_guard.redact(str(m)[:160]) for m in found.get("memories") or []][:3],
        "read_notes_again": rescued, "corrected": bool(result.number_check),
    }
    siris.state.set(KEY, dict(list(turns.items())[-KEEP:]))


def last(siris: "SirisAI", conversation_id: str) -> dict[str, Any] | None:
    return (siris.state.get(KEY) or {}).get(conversation_id)


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def explain(turn: dict[str, Any]) -> str:
    """In words, for the answer to `turn["question"]`."""
    about = f" (\"{turn['question'].strip()[:80]}\")" if turn.get("question") else ""
    lines = []
    worked = [t for t in turn["tools"] if not t["failed"]]
    if worked:
        looked = [t["name"].replace("_", " ") + (f" ({t['with']})" if t["with"] else "") for t in worked]
        lines.append(f"For your last question{about} I looked it up just then with {_and(looked[:4])}.")
        notes = list(dict.fromkeys(n for t in worked for n in t.get("notes") or []))
        if notes:
            lines.append(f"That found these notes: {_and(notes[:4])}.")
    failed = [t["name"].replace("_", " ") for t in turn["tools"] if t["failed"]]
    if failed:
        lines.append(f"I also tried {_and(failed[:3])}, which didn't work.")
    if turn.get("read_notes_again"):
        lines.append("I couldn't find it at first, so I read your notes again before answering.")
    if turn.get("notes"):
        lines.append(f"I had {'this note' if len(turn['notes']) == 1 else 'these notes'} from Siris in front of me: {_and(turn['notes'][:3])}.")
    if turn.get("memories"):
        lines.append("I also remembered: " + "; ".join(m.rstrip(".") for m in turn["memories"][:2]) + ".")
    if turn.get("corrected"):
        lines.append("I checked the numbers against what I'd looked up and corrected one.")
    if not worked:
        if turn.get("notes") or turn.get("memories") or turn.get("read_notes_again"):
            lines.insert(0, f"I didn't look anything up live for your last question{about}.")
        else:
            lines.insert(0, f"I didn't look anything up for your last question{about}: that came from what the model already "
                            "knows, so check it if it matters.")
    return " ".join(lines)
