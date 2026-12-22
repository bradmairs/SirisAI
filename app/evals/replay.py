"""Questions you said were answered wrong, asked again and the whole answer checked (4.67).

A 👎 or "no, I meant..." already becomes a test of which tool is picked (app/learning). That says nothing about the
answer: the right tool with a wrong reading of what it returned still passes. So each night a few of them are put
through the whole of SirisAI again, reading only, and the new answer is judged:

1. by rule: it failed, gave up, used the tool you said was wrong (or not the one you said was right), or said the
   same wrong thing again;
2. then by the model on your own machine, which reads the question, the old answer, what you said about it, what the
   tools returned and the new answer. It says right or wrong; an answer it can't judge counts as neither.

Right three nights in a row and it's put right, and isn't asked again. Requests that change something are never
replayed. The results are on the checks page and in the weekly summary, not a card each.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from app.core import clock
from app.db.models import Outcome

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

KEY = "replay:results"
PER_NIGHT = 4
DONE_AFTER = 3
DAYS = 60
_JUDGE = """You check a home assistant's answers. Decide whether the NEW ANSWER is right.

Question: {request}
An earlier answer the user said was wrong: {was}
What the user said about it: {note}
What the assistant's tools returned this time: {data}
NEW ANSWER: {now}

It is right only if it answers the question that was asked, agrees with what the tools returned, and doesn't repeat what the user said was wrong. Don't use your own knowledge of the user.
Reply with one line: RIGHT, WRONG or UNSURE, then a colon and a short reason."""


def marked(siris: "SirisAI", now: datetime | None = None) -> list[dict[str, Any]]:
    """What you've said was wrong lately, newest first, one for each request: {request, was, note, right_tool, wrong_tool}."""
    from app.learning.thumbs import FEEDBACK_KEY

    since = (now or datetime.now(UTC)) - timedelta(days=DAYS)
    found = [{"at": str(f.get("at") or ""), "request": str(f.get("request") or ""), "was": str(f.get("reply") or ""), "note": str(f.get("note") or ""),
              "right_tool": f.get("right_tool"), "tools": list(f.get("tools") or [])}
             for f in siris.state.get(FEEDBACK_KEY) or [] if str(f.get("at") or "") >= since.isoformat()]
    with siris.outcomes._session_factory() as session:  # noqa: SLF001
        rows = session.execute(select(Outcome.detail, Outcome.created_at).where(
            Outcome.signal == "corrected", Outcome.source == "chat", Outcome.created_at >= since.replace(tzinfo=None))).all()
    for detail, at in rows:
        d = json.loads(detail or "{}")
        found.append({"at": at.replace(tzinfo=UTC).isoformat(), "request": str(d.get("request") or ""), "was": "", "note": str(d.get("correction") or ""),
                      "right_tool": d.get("right_tool"), "tools": [d["wrong_tool"]] if d.get("wrong_tool") else []})
    out: dict[str, dict[str, Any]] = {}
    for f in sorted(found, key=lambda f: f["at"], reverse=True):
        if _can_replay(siris, f):
            out.setdefault(" ".join(f["request"].lower().split()), f)
    return list(out.values())


def _can_replay(siris: "SirisAI", item: dict[str, Any]) -> bool:
    from app.cortex import follow_up
    from app.cortex.guards import is_question
    from app.plugins.base import ToolPermission

    text = item["request"]
    if not 2 <= len(text.split()) <= 40 or "[[image" in text or follow_up.leans(text):
        return False
    used = [siris.tools.get(t) for t in [*item["tools"], item["right_tool"]] if t]
    if any(t is None or t.permission is not ToolPermission.READ for t in used):
        return False
    return bool(used) or is_question(text)


def _by_rule(item: dict[str, Any], answer: str, used: list[str]) -> str | None:
    """What's plainly wrong, or None."""
    from app.second_brain.lookup import gave_up

    if answer.startswith("(no answer") or not answer.strip():
        return "It didn't answer."
    if gave_up(answer):
        return "It gave up."
    if item["right_tool"] and item["right_tool"] not in used:
        return f"It didn't use {item['right_tool'].replace('_', ' ')}."
    if not item["right_tool"] and item["tools"] and item["tools"][0] in used and item["note"] and re.match(r"\W*(?:wrong tool|not that)", item["note"], re.I):
        return f"It used {item['tools'][0].replace('_', ' ')} again."

    def plain(text: str) -> str:
        return " ".join(re.findall(r"\w+", text.lower()))

    if item["was"] and plain(item["was"]) == plain(answer):
        return "It said the same thing again."
    return None


def verdict(text: str | None) -> tuple[bool | None, str]:
    m = re.search(r"\b(RIGHT|WRONG|UNSURE)\b\s*[:.\-]*\s*(.*)", text or "")
    if m is None or m.group(1) == "UNSURE":
        return None, (m.group(2) if m else "")[:200]
    return m.group(1) == "RIGHT", m.group(2).strip()[:200]


async def _ask_judge(siris: "SirisAI", item: dict[str, Any], answer: str, data: str) -> tuple[bool | None, str]:
    from app.cortex.orchestrator import _local_client

    llm = _local_client(siris)   # the answers can be about anything of yours, so never a hosted model
    if llm is None:
        return None, "There's no model on this machine to judge it."
    try:
        said = await llm.generate([{"role": "user", "content": _JUDGE.format(
            request=item["request"][:500], was=item["was"][:500] or "(not kept)", note=item["note"][:300] or "(nothing)", data=data[:3500] or "(no tool was used)", now=answer[:1000])}])
    except Exception as exc:  # noqa: BLE001
        return None, f"The judge didn't answer: {type(exc).__name__}"
    return verdict(said.text)


def _data(siris: "SirisAI", conversation_id: str) -> str:
    return "\n".join(f"{m.get('tool_name') or 'tool'}: {str(m.get('content') or '')[:1500]}" for m in siris.conversation.get_messages(conversation_id)
                     if m.get("role") == "tool")


def run(siris: "SirisAI", now: datetime | None = None, limit: int = PER_NIGHT) -> dict[str, Any]:
    from app.core.scheduler import run_on_main_loop
    from app.upkeep import self_test, week_review

    now = now or datetime.now(UTC)
    today = now.astimezone(clock.get_zone(siris.settings.timezone)).date().isoformat()
    waiting = marked(siris, now)
    kept: dict[str, dict[str, Any]] = {k: v for k, v in (siris.state.get(KEY) or {}).items() if v.get("last", "") >= (now - timedelta(days=DAYS)).date().isoformat()}

    def key(item: dict[str, Any]) -> str:
        return " ".join(item["request"].lower().split())

    def stale(item: dict[str, Any]) -> bool:   # marked wrong again after it was put right
        return item["at"][:10] > kept[key(item)]["last"]

    todo = [i for i in waiting if key(i) not in kept or not kept[key(i)].get("done") or stale(i)]
    todo.sort(key=lambda i: (kept.get(key(i)) or {}).get("last") or "")
    tried = []
    for n, item in enumerate(todo[:limit]):
        conversation = f"self-test-again-{today}-{n}-{now:%H%M%S}"
        answers, calls = run_on_main_loop(self_test.ask_with_calls(siris, conversation, [item["request"]]))
        answer, used = answers[0], [c.split("(", 1)[0] for c in calls[0]]
        why = _by_rule(item, answer, used)
        right: bool | None = False if why else None
        if right is None:
            right, why = run_on_main_loop(_ask_judge(siris, item, answer, _data(siris, conversation)))
        was = {} if key(item) in kept and stale(item) else kept.get(key(item)) or {}
        streak = (was.get("streak") or 0) + (was.get("last") != today) if right else was.get("streak") or 0 if right is None else 0
        done = streak >= DONE_AFTER
        kept[key(item)] = {"request": item["request"][:300], "note": item["note"][:300], "was": item["was"][:300], "now": answer[:300], "right": right,
                           "why": why or "", "streak": streak, "done": done, "last": today}
        if done and not was.get("done"):
            week_review.log(siris, "put_right", item["request"][:90], now)
        tried.append(kept[key(item)])
    siris.state.set(KEY, dict(sorted(kept.items(), key=lambda kv: kv[1]["last"])[-200:]))
    return {"tried": len(tried), "right": sum(t["right"] is True for t in tried), "wrong": sum(t["right"] is False for t in tried), "waiting": max(0, len(todo) - len(tried))}


def summary(siris: "SirisAI") -> dict[str, Any]:
    kept = siris.state.get(KEY) or {}
    rows = sorted(kept.values(), key=lambda r: (r.get("done", False), r["right"] is not False, r["last"]))
    return {"items": rows[:30], "put_right": sum(bool(r.get("done")) for r in rows), "still_wrong": sum(r["right"] is False for r in rows),
            "marked": len(marked(siris))}


__all__ = ["marked", "run", "summary", "verdict"]
