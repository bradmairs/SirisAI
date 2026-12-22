"""Which tools are used, and which never are (7.17).

SirisAI has ~250 tools. Every one the model is offered costs prompt tokens
and gives a small model another way to go wrong, so this lists, from the
audit log, how often each registered tool ran over the last `days` (capped
at SIRISAI_AUDIT_KEEP_DAYS, since older entries are pruned), and the
families where nothing ran at all: candidates to merge or remove. Nothing
is removed automatically; see GET /siris/upkeep/tool-usage.

4.67: `overview` is the whole list for the checks page, to go through once and hide in one go, without waiting for the
monthly card or 60 days of records (two weeks is enough there, since you're choosing). It separates tools nothing has
used from ones only SirisAI's own jobs use: hiding those from the chat model doesn't stop the jobs. Hiding is safe to
get wrong: a hidden tool you ask for by name is offered for that question (`named`), and once it's used it's back for
good (`bring_back`).
"""

import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select

from app.db.models import ToolExecution
from app.hub.attention import action, register_action

if TYPE_CHECKING:
    from app.core.siris import SirisAI


def _family(name: str) -> str:
    return name.split("_", 1)[0]


def report(siris: "SirisAI", days: int = 60, now: datetime | None = None) -> dict[str, Any]:
    keep = getattr(siris.settings, "audit_keep_days", 0) or 0
    days = max(1, min(days, keep)) if keep > 0 else max(1, days)
    since = ((now or datetime.now(UTC)) - timedelta(days=days)).astimezone(UTC).replace(tzinfo=None)
    with siris.audit._session_factory() as session:
        rows = session.execute(
            select(ToolExecution.tool_name, func.count(ToolExecution.id)).where(ToolExecution.created_at >= since).group_by(ToolExecution.tool_name)
        ).all()
    runs = Counter({name: int(count) for name, count in rows})
    registered = sorted(t.name for t in siris.tools.list())
    unused = [n for n in registered if not runs.get(n)]
    families: dict[str, list[str]] = {}
    for name in registered:
        families.setdefault(_family(name), []).append(name)
    idle_families = sorted(f for f, names in families.items() if all(not runs.get(n) for n in names) and len(names) > 1)
    return {
        "days": days,
        "registered": len(registered),
        "used": len(registered) - len(unused),
        "unused": unused,
        "idle_families": {f: families[f] for f in idle_families},
        "most_used": [{"tool": n, "runs": c} for n, c in runs.most_common(15) if n in set(registered)],
    }


FEED_KEY = "upkeep:tool_trim"
SOURCE = "tool_trim"


def audit_days(siris: "SirisAI", now: datetime | None = None) -> float:
    """How many days the audit log covers (it starts empty on a new install)."""
    with siris.audit._session_factory() as session:
        first = session.scalar(select(func.min(ToolExecution.created_at)))
    if first is None:
        return 0.0
    return ((now or datetime.now(UTC)).replace(tzinfo=None) - first).total_seconds() / 86400


def candidates(siris: "SirisAI", now: datetime | None = None) -> list[str]:
    """Unused tools worth hiding (7.27): never ones that ask first or are restricted
    (rare but important), core ones, or ones already hidden."""
    from app.plugins.base import ToolPermission
    from app.plugins.selector import CORE_TOOLS

    days = siris.settings.tool_trim_after_days
    if days <= 0 or audit_days(siris, now) < days:
        return []
    keep = {
        t.name for t in siris.tools.list()
        if t.permission in (ToolPermission.CONFIRM_REQUIRED, ToolPermission.RESTRICTED)
    } | set(CORE_TOOLS) | siris.hidden_tool_names()
    return [n for n in report(siris, days, now)["unused"] if n not in keep]


def propose(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any] | None:
    """Monthly: put the unused tools in the feed, to hide with one tap."""
    names = candidates(siris, now)
    if not names:
        return None
    days = siris.settings.tool_trim_after_days
    shown = ", ".join(names[:12]) + (f" and {len(names) - 12} more" if len(names) > 12 else "")
    return siris.attention.raise_item(
        FEED_KEY,
        "suggestion",
        f"{len(names)} tools you haven't used in {days} days",
        source=SOURCE,
        severity="info",
        body=(
            f"Hiding them means the model has fewer to choose from, so answers are faster and it picks the right one "
            f"more often. They still work from routines and the feed, and you can bring any back on the Settings page "
            f"(Tools the model isn't offered). {shown}."
        ),
        actions=[action("hide", "Hide them", "primary"), action("dismiss", "Keep them")],
        payload={"tools": names},
    )


ENOUGH_DAYS = 14
# Words in tool names that say nothing about what the tool is for.
_COMMON = frozenset("get list check status run show set add remove delete create update find search resolve note notes home assistant my by of the to for and all "
                    "now next last days day report summary overview info entity entities item items history recent system service services".split())


def _asked_for(siris: "SirisAI", days: int, now: datetime | None = None) -> Counter:
    """How often each tool ran because someone asked (chat or voice), not for a job, a routine or a test."""
    since = ((now or datetime.now(UTC)) - timedelta(days=days)).astimezone(UTC).replace(tzinfo=None)
    with siris.audit._session_factory() as session:
        rows = session.execute(select(ToolExecution.tool_name, ToolExecution.trigger, ToolExecution.conversation_id).where(ToolExecution.created_at >= since)).all()
    return Counter(name for name, trigger, conversation in rows
                   if str(trigger or "").startswith(("chat", "planner", "voice")) and not str(conversation or "").startswith(("self-test", "eval-")))


def overview(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any]:
    """Every tool the chat model could do without, and the ones already hidden."""
    from app.plugins.base import ToolPermission
    from app.plugins.selector import CORE_TOOLS

    covered = audit_days(siris, now)
    days = max(1, min(int(covered) + 1, siris.settings.tool_trim_after_days or 60))
    ran = set(report(siris, days, now)["unused"])
    asked = _asked_for(siris, days, now)
    hidden = siris.hidden_tool_names()
    rows = []
    kept = 0
    for tool in siris.tools.list():
        if tool.name in hidden or asked.get(tool.name):
            continue
        if tool.permission in (ToolPermission.CONFIRM_REQUIRED, ToolPermission.RESTRICTED) or tool.name in CORE_TOOLS:
            kept += 1   # rare but important, or always needed
            continue
        never = tool.name in ran
        rows.append({"name": tool.name, "family": _family(tool.name), "what": tool.description.split(". ")[0][:160], "suggested": never,
                     "why": "Never used" if never else "Only used by SirisAI's own jobs"})
    known = {t.name: t for t in siris.tools.list()}
    total = len(known)
    return {
        "days": days, "enough": covered >= ENOUGH_DAYS, "registered": total, "offered": total - len(hidden & set(known)), "asked_for": len(asked),
        "kept_anyway": kept, "unused": sorted(rows, key=lambda r: (not r["suggested"], r["family"], r["name"])),
        "hidden": [{"name": n, "what": known[n].description.split(". ")[0][:160] if n in known else "Not set up here"} for n in sorted(hidden)],
    }


def choose(siris: "SirisAI", hide: list[str], show: list[str]) -> dict[str, Any]:
    """Hide these from the chat model, and offer those again. Undone from Settings like any other change."""
    from app.core import settings_overrides
    from app.plugins.selector import CORE_TOOLS

    unknown = [n for n in hide if siris.tools.get(n) is None]
    if unknown:
        raise ValueError(f"There's no tool called {unknown[0]}.")
    stuck = sorted(set(hide) & set(CORE_TOOLS))
    if stuck:
        raise ValueError(f"{stuck[0].replace('_', ' ')} is always offered.")
    before = siris.hidden_tool_names()
    after = (before | set(hide)) - set(show)
    if after != before:
        settings_overrides.update(siris, {"hidden_tools": ", ".join(sorted(after))})
    return overview(siris)


def named(prompt: str, hidden: set[str]) -> set[str]:
    """Hidden tools the message asks for in so many words: "what's in the logbook?" is home_assistant_get_logbook."""
    if not hidden:
        return set()
    said = {_one(w) for w in re.findall(r"[a-z0-9]+", (prompt or "").lower())}
    found = set()
    for name in hidden:
        telling = {_one(w) for w in name.split("_") if w not in _COMMON}
        if telling and telling <= said and any(len(w) >= 4 for w in telling):
            found.add(name)
    return found


def _one(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def bring_back(siris: "SirisAI", used: list[str]) -> list[str]:
    """A hidden tool that was just used in chat is wanted after all."""
    back = sorted(set(used) & siris.hidden_tool_names())
    if back:
        choose(siris, [], back)
    return back


def _hide(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
    from app.core import settings_overrides

    names = payload.get("tools") or []
    hidden = sorted(siris.hidden_tool_names() | set(names))
    result = settings_overrides.update(siris, {"hidden_tools": ", ".join(hidden)})
    return result, f"Hid {len(names)} tools"


register_action(SOURCE, "hide", _hide)
