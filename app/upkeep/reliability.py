"""The weekly reliability report (SirisAI 5.0).

Sundays at SIRISAI_RELIABILITY_HOUR_LOCAL (20; blank = off), one item in
the attention feed (and a push when something's wrong) saying how SirisAI
itself held up over the week:

- **background jobs** that failed or ran slow, how often, and their last
  error (the scheduler writes each one down as it happens);
- **tools** that errored, the commonest error for each, and the ones paused
  right now because their service is down;
- **choosing tools**: the latest tool-choice accuracy and how it moved;
- **speed**: typical and slowest replies this week against last week, and
  how many were quick commands;
- **what to do** about each problem, in a line.

GET /siris/reliability gives the same for any number of days.

4.66: this is the one weekly summary. The card has what to fix, what SirisAI did on its own (the audit digest, which had
a card of its own two hours earlier), what it learned, and how it ran.
"""

from __future__ import annotations

import logging
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from app.core import clock

from app.db.models import MetricSample, ToolExecution
from app.upkeep import plain

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from app.core.siris import SirisAI

FAILURES_KEY = "reliability:job_failures"
KEEP = 300
_JOB_ADVICE = {
    "servers": "check SirisAI can still reach each server over SSH (SIRISAI_SSH_HOSTS)",
    "devices": "check the UniFi controller is up and its key still works",
    "parcels": "check the parcel tracker's key",
    "security": "look at the security watch's last error",
    "image_scan": "check Docker's socket is mounted and Trivy can pull its database",
    "speed_test": "the speed test server may have changed; it's harmless if it's only now and then",
    "conversation_summaries": "check the local model is running in Ollama",
    "warm_model": "check Ollama is running and SIRISAI_OLLAMA_MODEL is pulled",
    "health_checks": "check Health Auto Export is still sending",
}


def note_job_failure(siris: "SirisAI", name: str, error: str, slow: bool = False) -> None:
    failures = list(siris.state.get(FAILURES_KEY) or [])
    failures.append({"at": datetime.now(UTC).isoformat(), "job": name, "error": error[:300], "slow": slow})
    siris.state.set(FAILURES_KEY, failures[-KEEP:])


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, round(pct / 100 * (len(ordered) - 1)))], 1)


def _metric(siris: "SirisAI", name: str, start: datetime, end: datetime) -> list[float]:
    with siris.metrics._session_factory() as session:
        return [v for (v,) in session.execute(
            select(MetricSample.value).where(
                MetricSample.metric_name == name,
                MetricSample.created_at >= start.astimezone(UTC).replace(tzinfo=None),
                MetricSample.created_at < end.astimezone(UTC).replace(tzinfo=None),
            )
        ).all()]


def build(siris: "SirisAI", days: int = 7, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    since = now - timedelta(days=days)
    out: dict[str, Any] = {"days": days, "since": since.isoformat(), "problems": []}

    jobs: dict[str, dict[str, Any]] = {}
    for f in siris.state.get(FAILURES_KEY) or []:
        if datetime.fromisoformat(f["at"]) < since:
            continue
        j = jobs.setdefault(f["job"], {"job": f["job"], "failed": 0, "slow": 0, "last_error": None})
        j["slow" if f.get("slow") else "failed"] += 1
        if not f.get("slow"):
            j["last_error"] = f["error"]
    out["jobs"] = sorted(jobs.values(), key=lambda j: -(j["failed"] + j["slow"]))
    for j in out["jobs"]:
        what = f"failed {plain._times(j['failed'])}" if j["failed"] else f"ran slow {plain._times(j['slow'])}"
        why = f" because {plain.reason(j['last_error'])}" if j["last_error"] else ""
        out["problems"].append(f"The {j['job'].replace('_', ' ')} job {what}{why}."
                               + (f" Fix: {_JOB_ADVICE[j['job']]}." if j["job"] in _JOB_ADVICE else ""))

    with siris.audit._session_factory() as session:
        rows = session.execute(
            select(ToolExecution.tool_name, ToolExecution.error).where(
                ToolExecution.created_at >= since.astimezone(UTC).replace(tzinfo=None), ToolExecution.error.is_not(None)
            )
        ).all()
    errors: dict[str, Counter] = {}
    for tool, error in rows:
        if "confirmation" in (error or "").lower() or "pin" in (error or "").lower():
            continue
        errors.setdefault(tool, Counter())[(error or "")[:160]] += 1
    out["tools"] = sorted(
        ({"tool": t, "errors": sum(c.values()), "commonest": c.most_common(1)[0][0]} for t, c in errors.items()),
        key=lambda t: -t["errors"],
    )[:8]
    # 6.73: in plain words, one line per service (the raw errors stay in out["tools"]).
    out["problems"] += plain.summarise([(tool, error) for tool, error in rows
                                        if not any(w in (error or "").lower() for w in ("confirmation", "pin"))])
    try:
        from app.core.health import broken_tools

        out["paused_tools"] = sorted(broken_tools(siris))
    except Exception:  # noqa: BLE001
        out["paused_tools"] = []
    if out["paused_tools"]:
        names = sorted({plain.service(t) for t in out["paused_tools"]})
        out["problems"].append("Paused for now because they're down: " + ", ".join(names) + ".")

    from app.evals import tool_choice

    history = siris.state.get(tool_choice.HISTORY_KEY) or []
    if history:
        latest = history[-1]
        out["tool_choice"] = {"accuracy": latest.get("choice_accuracy"), "previous": history[-2].get("choice_accuracy") if len(history) > 1 else None,
                              "details": latest.get("details_accuracy")}
        if out["tool_choice"]["previous"] is not None and out["tool_choice"]["accuracy"] < out["tool_choice"]["previous"] - 5:
            out["problems"].append(f"Picking the right tool fell from {out['tool_choice']['previous']}% to {out['tool_choice']['accuracy']}%: "
                                   "a model change or a new tool with an overlapping description is the usual cause.")

    this_week = _metric(siris, "turn_total_ms", since, now)
    last_week = _metric(siris, "turn_total_ms", since - timedelta(days=days), since)
    out["speed"] = {
        "replies": len(this_week), "p50_ms": _percentile(this_week, 50), "p95_ms": _percentile(this_week, 95),
        "previous_p50_ms": _percentile(last_week, 50),
    }
    if out["speed"]["p50_ms"] and out["speed"]["previous_p50_ms"] and out["speed"]["p50_ms"] > 1.3 * out["speed"]["previous_p50_ms"]:
        out["problems"].append(f"Replies got slower: typically {out['speed']['p50_ms'] / 1000:.1f} s, up from "
                               f"{out['speed']['previous_p50_ms'] / 1000:.1f} s.")
    # 7.27: the voice speed target -- something heard within SIRISAI_VOICE_TARGET_MS of finishing speaking.
    out["voice"] = voice_speed(siris, since, now)
    if out["voice"]["turns"] >= 5 and out["voice"]["p50_ms"] > out["voice"]["target_ms"]:
        out["problems"].append(
            f"Spoken replies typically start after {out['voice']['p50_ms'] / 1000:.1f} s (target "
            f"{out['voice']['target_ms'] / 1000:.1f} s); {out['voice']['within_target_percent']}% were on time."
        )
    try:   # 4.123.0: learning that has nothing to go by looks just like learning that found nothing
        from app.learning import learners

        out["problems"] += learners.stuck(siris, now)
    except Exception:  # noqa: BLE001
        logger.warning("Couldn't check what's being learned", exc_info=True)
    try:   # NEXT_VERSION: what keeps coming back
        from app.hub import troubles

        out["problems"] += troubles.lines(siris, now)
    except Exception:  # noqa: BLE001
        logger.warning("Couldn't count what keeps coming back", exc_info=True)
    out["ok"] = not out["problems"]
    return out


def voice_speed(siris: "SirisAI", since: datetime, now: datetime) -> dict[str, Any]:
    first = _metric(siris, "voice_first_audio_ms", since, now)
    answer = _metric(siris, "voice_first_answer_ms", since, now)
    target = siris.settings.voice_target_ms
    return {
        "turns": len(first), "target_ms": target,
        "p50_ms": _percentile(first, 50), "p90_ms": _percentile(first, 90),
        "answer_p50_ms": _percentile(answer, 50),
        "within_target_percent": round(100 * sum(v <= target for v in first) / len(first)) if first else None,
    }


def text(report: dict[str, Any]) -> str:
    """The feed item's body: what went wrong, one line each, what it did and learned, then how it ran."""
    lines = list(report["problems"]) or ["Nothing failed."]
    if report.get("did"):
        lines += ["", "What it did", *report["did"]]
    if report.get("learned"):
        lines += ["", "What it learned", *report["learned"]]
    if report.get("quiet"):
        lines += ["", "From the cards you turned off", *report["quiet"]]
    if report.get("did") or report.get("learned") or report.get("quiet"):
        lines += ["", "How it ran"]
    lines += report.get("week") or []   # 4.29.0: what broke and what fixed itself
    speed = report["speed"]
    if speed["replies"]:
        lines.append(f"{speed['replies']} replies, typically {speed['p50_ms'] / 1000:.1f} s.")
    voice = report.get("voice") or {}
    if voice.get("turns"):
        lines.append(f"{voice['turns']} spoken replies: first words after {voice['p50_ms'] / 1000:.1f} s typically, "
                     f"{voice['within_target_percent']}% within {voice['target_ms'] / 1000:.1f} s.")
    if report.get("tool_choice"):
        right = report["tool_choice"].get("details")
        lines.append(f"Picked the right tool {report['tool_choice']['accuracy']}% of the time"
                     + (f", and got the details right (which room, who, when) {right}%." if right is not None else "."))
    if lines[-1] == "How it ran":
        lines = lines[:-2]
    return "\n".join(lines)


def learned(siris: "SirisAI", now: datetime, days: int = 7) -> list[str]:
    """What it picked up this week: from chats, from being corrected, and what it now asks about first."""
    from app.learning import reflection
    from app.upkeep import week_review

    since = (now - timedelta(days=days)).isoformat()
    out: list[str] = []
    notes = list(dict.fromkeys(t.strip() for i in siris.state.get(week_review.LOG_KEY) or [] if i["kind"] == "learned" and i["at"] >= since
                               for t in str(i["text"]).split(",") if t.strip()))
    if notes:
        out.append(f"From your chats, about: {', '.join(notes[:6])}" + (f" and {len(notes) - 6} more." if len(notes) > 6 else "."))
    nights = [h for h in siris.state.get(reflection.HISTORY_KEY) or [] if str(h.get("at") or "") >= since]
    corrected = [c for h in nights for c in h.get("corrections") or []]
    if corrected:
        out.append(f"You put it right {plain._times(len(corrected))}, most recently: \"{str(corrected[-1]['request'])[:90]}\". Each is now one of its tests.")
    if nights:
        asking = [k for k in nights[-1].get("now_asking_first") or [] if k not in (nights[0].get("now_asking_first") or [])]
        if asking:
            out.append("It now asks first about: " + ", ".join(reflection._label(siris, k) for k in asking[:4]) + ".")
    return out


def weekly(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    report = build(siris, 7, now)
    try:
        from app.upkeep import week_review

        report["week"] = week_review.lines(siris, now)
    except Exception:  # noqa: BLE001
        report["week"] = []
    wrong_pins = 0
    try:
        from app.audit import digest

        found = digest.digest(siris, 7, now)
        # What failed is already said above, in more detail.
        report["did"], wrong_pins = digest.lines({**found, "failed_on_own": []}), found["wrong_pins"]
    except Exception:  # noqa: BLE001
        report["did"] = []
    try:
        report["learned"] = learned(siris, now)
    except Exception:  # noqa: BLE001
        report["learned"] = []
    try:   # 4.67: what the kinds of card you turned off had to say
        from app.hub import cards

        report["quiet"] = cards.lines(siris, now)
    except Exception:  # noqa: BLE001
        report["quiet"] = []
    count = len(report["problems"])
    title = "SirisAI this week: all fine" if report["ok"] else f"SirisAI this week: {count} thing{'s' if count != 1 else ''} to fix"
    # One card a week (6.73): keyed by the week, and last week's goes when this one arrives.
    key = f"reliability:{now.astimezone(clock.get_zone(siris.settings.timezone)):%G-W%V}"
    siris.attention.supersede("reliability", key, "Replaced by this week's report")
    siris.attention.supersede("audit-weekly", "", "It's in the weekly summary now")
    siris.attention.raise_item(
        key, "notice" if report["ok"] else "alert", title,
        source="reliability", severity="attention" if wrong_pins or not report["ok"] else "info", body=text(report),
    )
    if not report["ok"] and siris.tools.get("notify") is not None:
        try:
            siris.run_tool("notify", {"title": title, "message": text(report)[:900]}, trigger="reliability: the weekly report")
        except Exception:  # noqa: BLE001
            pass
    return report
