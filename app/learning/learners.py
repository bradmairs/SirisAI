"""What SirisAI learns by itself, and whether it has anything to learn from (NEXT_VERSION).

Two things it was meant to notice had never once worked: nobody could tell "nothing found" from "nothing looked at". Each
one that learns by itself says here how much it has gone by, when it last looked and what it found. "What have you
learned?" reads it, and one that should have something to go by and hasn't is a line in the weekly report.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

SINCE_KEY = "learners:since"   # when this was first asked: nothing is stuck before it's had time to start
OVERDUE = timedelta(days=16)   # two weekly looks and a bit
Row = dict[str, Any]


def _n(count: int, what: str, many: str | None = None) -> str:
    return f"{count:,} {what if count == 1 else many or what + 's'}"


def _today(siris: "SirisAI", now: datetime) -> date:
    return now.astimezone(clock.get_zone(siris.settings.timezone)).date()


def _habits(siris: "SirisAI", now: datetime, old: bool) -> Row | None:
    from app.anticipation import habits

    if getattr(siris, "_home_assistant_client", None) is None or siris.settings.habit_check_interval_days <= 0:
        return None
    looked = siris.state.get(habits.LOOKED_KEY)
    if looked is None:
        return {"key": "habits", "says": "I look once a week for things you do by hand at the same time, and haven't yet.",
                "stuck": "It hasn't looked for your habits yet, and should each week." if old else None}
    waiting = habits.suggestions(siris)
    says = f"I looked at {_n(looked['changes'], 'change')} around the house over {_n(looked['days'], 'day')}"
    says += f" and have {_n(len(waiting), 'habit')} I could automate for you." if waiting else " and found nothing new you do at the same time most days."
    stuck = None
    if now - datetime.fromisoformat(looked["at"]) > OVERDUE:
        stuck = "It hasn't looked for your habits for over two weeks."
    elif looked["changes"] and looked["days"] < 5:
        says = "I looked for habits, but Home Assistant only has a few days to go by so far."
    elif not looked["changes"]:
        says = "I looked for habits, but Home Assistant's logbook had nothing to go by."
        stuck = "Home Assistant's logbook gives it nothing to find habits in. Check the logbook and recorder are on there."
    return {"key": "habits", "says": says, "stuck": stuck, "waiting": len(waiting)}


def _power(siris: "SirisAI", now: datetime, old: bool) -> Row | None:
    from app.household import energy_days

    days = energy_days.kept_days(siris)
    if not days:
        return None   # no meters, or not a night yet
    first, last = date.fromisoformat(days[0]), date.fromisoformat(days[-1])
    late = (_today(siris, now) - last).days > 3
    return {"key": "power", "says": f"I've kept {_n(len(days), 'day')} of power use, since {first:%-d %B}.",
            "stuck": f"It has no power use kept since {last:%-d %B}. Check the energy sensors in Home Assistant." if late else None}


def _sleep(siris: "SirisAI", now: datetime, old: bool) -> Row | None:
    from app.core.user_context import get_current_user_id
    from app.health import insights

    kept = siris.state.get(f"{insights.HOUSE_KEY}:{get_current_user_id()}") or {}
    nights = kept.get("nights") or {}
    if not nights:
        return None
    warm, screen = (sum(k in n for n in nights.values()) for k in ("warm", "screen"))
    bits = [b for b in (warm and f"{_n(warm, 'night')} of how warm the bedroom was", screen and f"{_n(screen, 'night')} of whether the TV was on late") if b]
    found = [f["text"] for f in insights.current(siris) if f.get("factor") in ("warm_bedroom", "late_screen")]
    return {"key": "sleep", "says": f"For your sleep, I have {' and '.join(bits)}." + (f" {found[0]}" if found else ""), "stuck": None}


def _on_its_own(siris: "SirisAI", now: datetime, old: bool) -> Row | None:
    from app.learning import feedback

    rows = [r for r in siris.outcomes.summary(60, now) if not r["subject"].startswith("attention:")]
    kept, undone = sum(r["kept"] for r in rows), sum(r["undone"] for r in rows)
    if not kept + undone:
        return None
    asking = len(feedback.demoted_keys(siris))
    says = f"Of the last {_n(kept + undone, 'thing')} I did in the house on my own, you put {undone or 'none'} back."
    return {"key": "own", "says": says + (f" I ask first about {asking} of them now." if asking else ""), "stuck": None}


def _from_you(siris: "SirisAI", now: datetime, old: bool) -> Row | None:
    from app.cortex import taught
    from app.learning import reflection

    phrases, cases = len(taught.every(siris)), len(reflection.learned_cases(siris))
    bits = [b for b in (phrases and _n(phrases, "phrase") + " you taught me", cases and _n(cases, "correction") + " I test myself on") if b]
    return {"key": "you", "says": f"From you, I have {' and '.join(bits)}.", "stuck": None} if bits else None


LEARNERS: tuple[Callable[["SirisAI", datetime, bool], Row | None], ...] = (_habits, _power, _sleep, _on_its_own, _from_you)


def report(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    since = siris.state.get(SINCE_KEY)
    if since is None:
        since = now.isoformat()
        siris.state.set(SINCE_KEY, since)
    old = now - datetime.fromisoformat(since) > OVERDUE
    rows = []
    for learner in LEARNERS:
        try:
            if (row := learner(siris, now, old)) is not None:
                rows.append(row)
        except Exception:  # noqa: BLE001 - the others can still be told
            logger.exception("Couldn't tell what %s has learned", learner.__name__)
    return {"learners": rows, "text": " ".join(r["says"] for r in rows) or "Nothing by myself yet. I pick things up from how the house is used and what you put right."}


def stuck(siris: "SirisAI", now: datetime | None = None) -> list[str]:
    """For the weekly report: what should be learning and isn't."""
    return [r["stuck"] for r in report(siris, now)["learners"] if r["stuck"]]
