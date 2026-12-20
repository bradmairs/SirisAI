"""Sleep debt settings (4.60): health_sleep_debt.

Sleep debt is the hours owed against a target over the last 14 nights (scores.sleep_debt). Brad sets two things:

- **target_h**: the hours a night it's counted against, 7.5 unless changed (6 to 10).
- **in_readiness**: whether significant debt counts against readiness at all (on unless turned off).

The same two settings are in My SETSTRA, and they're kept in step whichever app changed them last: each change carries
`updated_at`, and a change older than the one kept is ignored (the newer is returned, for the app to take). SirisOS's
Settings sends changes with no time, which means now.

A change scores every kept morning again, this morning's included (overview.rescore), so the readiness history and
the sleep page all follow the new rule.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from app.health import scores

if TYPE_CHECKING:
    from app.core.siris import SirisAI

KEY = "health_sleep_debt"
TARGET_MIN, TARGET_MAX = 6.0, 10.0


def _stamp(value: Any) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def settings(siris: "SirisAI") -> dict[str, Any]:
    """{target_h, in_readiness, updated_at (ISO, or None while it's never been changed)}."""
    stored = siris.state.get(KEY) or {}
    return {"target_h": float(stored.get("target_h") or scores.SLEEP_TARGET_H),
            "in_readiness": bool(stored.get("in_readiness", True)), "updated_at": stored.get("updated_at")}


def rule(siris: "SirisAI") -> scores.DebtRule:
    s = settings(siris)
    return scores.DebtRule(target_h=s["target_h"], in_readiness=s["in_readiness"])


def save(siris: "SirisAI", changes: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """Change the settings: target_h, in_readiness, and updated_at (when it was changed, in the app that changed it;
    now when left out). Older than what's kept: nothing changes. Returns the settings kept, with `changed` (whether
    this changed them) and `rescored` (how many kept mornings changed score)."""
    current = settings(siris)
    at = _stamp(changes.get("updated_at")) if changes.get("updated_at") else (now or datetime.now(UTC))
    if at is None:
        raise ValueError("updated_at is an ISO 8601 time.")
    kept_at = _stamp(current["updated_at"])
    if kept_at is not None and at <= kept_at:
        return {**current, "changed": False, "rescored": 0}
    out = dict(current)
    if changes.get("target_h") is not None:
        target = round(float(changes["target_h"]), 2)
        if not TARGET_MIN <= target <= TARGET_MAX:
            raise ValueError("The sleep target is between 6 and 10 hours.")
        out["target_h"] = target
    if changes.get("in_readiness") is not None:
        out["in_readiness"] = bool(changes["in_readiness"])
    out["updated_at"] = at.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    siris.state.set(KEY, out)
    rescored = 0
    if (out["target_h"], out["in_readiness"]) != (current["target_h"], current["in_readiness"]):
        from app.health import overview

        rescored = overview.rescore_all(siris)
    return {**out, "changed": True, "rescored": rescored}
