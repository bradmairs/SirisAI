"""How long each part of a chat turn takes (SirisAI 4.6), so speed work
starts from numbers: gathering context, choosing tools, the model's first
call, running the tool, writing the answer, the first word a streaming
client saw, and the whole turn.

Each finished turn records its stages as metrics ("turn_<stage>_ms"), and
the last few turns are kept in memory with their breakdown.
GET /siris/timings returns the typical (median) and slow (95th percentile)
time per stage, plus those recent turns.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

STAGES = ("wording", "context", "tools", "model", "tool", "answer", "first_word", "total")
_RECENT: deque[dict[str, Any]] = deque(maxlen=200)


class TurnTimer:
    def __init__(self) -> None:
        self.started = time.perf_counter()
        self.stages: dict[str, float] = {}
        self.path = "model"
        self.question = ""
        self.tools: list[str] = []

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        began = time.perf_counter()
        try:
            yield
        finally:
            self.stages[name] = self.stages.get(name, 0.0) + (time.perf_counter() - began) * 1000

    def mark(self, name: str) -> None:
        """Time since the turn started, once (the first word, say)."""
        self.stages.setdefault(name, (time.perf_counter() - self.started) * 1000)

    def finish(self) -> dict[str, float]:
        self.stages["total"] = (time.perf_counter() - self.started) * 1000
        return {k: round(v, 1) for k, v in self.stages.items()}


def record(siris: "SirisAI", timer: TurnTimer) -> dict[str, float]:
    stages = timer.finish()
    from app.core.user_context import get_turn_role

    if get_turn_role() == "self_test":   # 4.67: dozens a night, which would soon be all these numbers show
        return stages
    try:
        samples = {f"turn_{k}_ms": v for k, v in stages.items()}
        from app.cortex import trial

        arm = trial.arm(siris)
        if arm and timer.path != "quick":  # a speed trial day (app/cortex/trial.py); quick commands skip the model
            samples.update({f"turn_{k}_ms@{arm}": v for k, v in stages.items()})
        siris.metrics.record_samples(samples)
    except Exception:  # noqa: BLE001 - timings must never break a turn
        pass
    # The question is kept in memory only, short, to show on the checks page which ones were slow (4.66).
    from app.core import secrets_guard

    _RECENT.appendleft({"at": datetime.now(UTC).isoformat(), "path": timer.path, "stages": stages, "tools": timer.tools[:6],
                        "question": secrets_guard.redact(" ".join(timer.question.split())[:90])})
    return stages


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(pct / 100 * (len(ordered) - 1))))
    return round(ordered[index], 1)


def summary(siris: "SirisAI", limit: int = 200) -> dict[str, Any]:
    stages = {}
    for name in STAGES:
        values = siris.metrics.recent_values(f"turn_{name}_ms", limit=limit)
        if values:
            stages[name] = {"p50_ms": _percentile(values, 50), "p95_ms": _percentile(values, 95), "count": len(values)}
    return {"stages": stages, "recent": list(_RECENT)[:20], "where": where(stages), "slowest": slowest()}


# What each part of a turn is, in plain words, and what makes it quicker (4.66, the checks page).
_PARTS = {
    "wording": ("Checking for a question it knows in other words", "Turn off \"Understand other wordings\" in Settings if it hardly ever finds one."),
    "context": ("Looking in your notes and memories", "Check SIRISAI_BRAIN_KEEP_WARM is on and the embedding model is loaded."),
    "tools": ("Choosing which tools to offer", "Keep the embedding model loaded on the Ollama machine."),
    "model": ("The model deciding what to do", "A quicker model, or keeping it loaded (SIRISAI_OLLAMA_WARM_HOURS), helps most. Compare models shows both."),
    "tool": ("Waiting for the service asked", "See which services are slow in the service test."),
    "answer": ("The model writing the answer", "A quicker model helps most."),
}


def where(stages: dict[str, Any]) -> dict[str, Any]:
    """Where a typical reply's time goes: each part's share, the biggest, and what would help it."""
    typical = {k: stages[k]["p50_ms"] for k in _PARTS if k in stages and stages[k]["p50_ms"]}
    whole = sum(typical.values())
    if not whole:
        return {"parts": [], "verdict": "No replies timed yet."}
    parts = [{"stage": k, "what": _PARTS[k][0], "typical_ms": v, "slow_ms": stages[k]["p95_ms"], "share": round(100 * v / whole)}
             for k, v in sorted(typical.items(), key=lambda kv: -kv[1])]
    top = parts[0]
    total = (stages.get("total") or {}).get("p50_ms") or whole
    return {"parts": parts, "verdict": f"A typical reply takes {total / 1000:.1f} s. Most of it ({top['share']}%) is: "
                                       f"{top['what'][0].lower() + top['what'][1:]}. {_PARTS[top['stage']][1]}"}


def slowest(limit: int = 8) -> list[dict[str, Any]]:
    """The slowest replies since SirisAI started, with the part that took longest."""
    out = []
    for turn in sorted(_RECENT, key=lambda t: -t["stages"].get("total", 0))[:limit]:
        parts = {k: v for k, v in turn["stages"].items() if k in _PARTS}
        top = max(parts, key=lambda k: parts[k]) if parts else None
        out.append({**turn, "mostly": _PARTS[top][0] if top else None, "mostly_ms": parts[top] if top else None})
    return out


def slow_tools(siris: "SirisAI", days: int = 7, limit: int = 8) -> list[dict[str, Any]]:
    """The tools your questions waited on longest this week: typical and worst times. Background checks aren't counted."""
    from sqlalchemy import select

    from app.db.models import ToolExecution

    since = (datetime.now(UTC) - timedelta(days=days)).replace(tzinfo=None)
    with siris.audit._session_factory() as session:
        rows = session.execute(
            select(ToolExecution.tool_name, ToolExecution.duration_ms)
            .where(ToolExecution.created_at >= since, ToolExecution.error.is_(None), ToolExecution.conversation_id.is_not(None))).all()
    took: dict[str, list[float]] = {}
    for name, ms in rows:
        took.setdefault(name, []).append(float(ms or 0))
    found = [{"tool": t, "runs": len(v), "typical_ms": round(_percentile(v, 50)), "worst_ms": round(max(v))} for t, v in took.items()]
    return sorted((r for r in found if r["typical_ms"] >= 300), key=lambda r: -r["typical_ms"])[:limit]
