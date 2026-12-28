"""Reminders in Apple Reminders (4.116.0, Brad's choice on 28 December 2026).

"Remind me to call the bank at 5" is a task on the list in SirisOS, which is Apple Reminders, so it's on the phone with
everything else and gives its alert there. SirisOS sends the alert itself while Reminders hasn't got it yet.

What stays here, sent by SirisAI as before: timers and alarms; anything due within `SOON` minutes, which might not reach
the phone in time; repeats a task can't hold ("every 2 hours", "every second month"); what a guest or a child asks for; and
anything SirisOS doesn't take, so a reminder is never lost. The answer says so when it isn't what you'd expect.

SirisAI can add, tick off, move and, when you ask, delete one.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from app.core.clock import get_zone

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger("sirisai.reminders")

SOON = timedelta(minutes=15)
ID = "sirisos:"
TICK_IT = "Tick it off each time, so the next one comes round."
WONT_REPEAT = "That kind of repeat doesn't fit in Apple Reminders, so I'll send it myself."
DIDNT_TAKE = "I couldn't put it in Apple Reminders just now, so I'll send it myself."
DELETE_IT = "That one is in Apple Reminders. Use task_delete with its words and id."


def on(siris: "SirisAI | None") -> bool:
    """Whether "remind me" goes there: set up, wanted, and asked for by you rather than a guest."""
    from app.core import guest
    from app.core.user_context import get_turn_role

    return bool(siris is not None and siris.settings.reminders_in_apple and getattr(siris, "_sirisos_client", None) is not None
                and siris.tools.get("task_add") is not None and siris.tools.get("sirisos_facts") is not None
                and get_turn_role() == "adult" and not guest.is_on(siris))


def is_one(reminder_id: Any) -> bool:
    return str(reminder_id).startswith(ID)


def stays(message: str) -> bool:
    """A timer, an alarm, or "tell me the weather every morning", which SirisAI looks up when it's due."""
    from app.cortex import dated, jot, schedules

    return message in dated.ALARMS or message.startswith((schedules.TELL, schedules.TELL_IF)) or jot._is_timer({"message": message})  # noqa: SLF001


def repeats(rule: str | None) -> str | None:
    """The task's own word for a rule of app/reminders/repeat.py, or None when it has none."""
    if not rule:
        return "none"
    kind = rule.split("@")[0]
    if kind == "daily":
        return "daily"
    if kind == "weekly:0,1,2,3,4":
        return "weekdays"
    if re.fullmatch(r"weekly:\d(?:/2)?", kind):
        return "fortnightly" if kind.endswith("/2") else "weekly"
    if (m := re.fullmatch(r"monthly:(\d+)", kind)) and int(m.group(1)) <= 28:   # the 31st would become the 28th for good
        return "monthly"
    return None


def _moment(siris: "SirisAI", on_: str, at: str) -> datetime:
    return datetime.combine(date.fromisoformat(on_), time.fromisoformat(at), get_zone(siris.settings.timezone)).astimezone(UTC)


def row(siris: "SirisAI", task: dict[str, Any]) -> dict[str, Any] | None:
    """A task with a day and a time as `ReminderStore` gives a reminder; `repeats` is only for saying."""
    from app.cortex import tasks

    if not task.get("id") or not task.get("due") or not task.get("time"):
        return None
    due = _moment(siris, str(task["due"]), str(task["time"])).replace(tzinfo=None).isoformat()
    again = tasks.REPEATS.get(str(task.get("repeat") or ""))
    return {"id": str(task["id"]), "message": str(task.get("title") or ""), "due_at": due, "status": "pending", "created_at": due, "in": "Apple Reminders",
            "due": task["due"], "time": task["time"], **({"repeats": again} if again else {})}


def rows(siris: "SirisAI", now: datetime | None = None) -> list[dict[str, Any]]:
    """The ones still to come, soonest first. None of them when SirisOS isn't answering."""
    from app.cortex import tasks

    if not on(siris):
        return []
    try:
        found = tasks._look(siris)  # noqa: SLF001
        out = [r for t in tasks.rows(found) if (r := row(siris, t)) is not None]
    except Exception:  # noqa: BLE001
        logger.info("Couldn't read the reminders in SirisOS", exc_info=True)
        return []
    after = (now or datetime.now(UTC)).astimezone(UTC).replace(tzinfo=None).isoformat()
    return sorted((r for r in out if r["due_at"] > after), key=lambda r: r["due_at"])


def every(siris: "SirisAI", now: datetime | None = None) -> list[dict[str, Any]]:
    """Yours in both places, soonest first."""
    return sorted([*siris.reminders.list_pending(), *rows(siris, now)], key=lambda r: str(r["due_at"]))


def put(siris: "SirisAI", message: str, due: datetime, rule: str | None = None) -> dict[str, Any] | None:
    """The reminder as it is on the list, or None when SirisOS didn't take it. `due` is UTC."""
    from app.cortex import tasks

    there = (due + timedelta(seconds=30)).astimezone(get_zone(siris.settings.timezone)).replace(second=0, microsecond=0)
    title = " ".join(message.split()).strip(" .")[:300]
    again = repeats(rule)
    if not title or again is None:
        return None
    on_, at = there.date().isoformat(), f"{there:%H:%M}"
    client = tasks._client(siris)  # noqa: SLF001
    try:
        same = [t for t in tasks.named(siris, title) if tasks.words(t["title"]) == tasks.words(title) and t.get("due") == on_ and (t.get("repeat") or "none") == again]
        kept = next((t for t in same if t.get("time") == at), None)
        if kept is None and (bare := next((t for t in same if not t.get("time") and t.get("id")), None)) is not None:   # on the list for that day already: only the time is new
            client.task_move(bare["id"], on_, at)
            kept = {**bare, "time": at}
        if kept is None:
            # Asked for on a day off, so it isn't held back as a work task until Monday.
            made = client.task_add({"title": title, "due": on_, "time": at, "repeat": again, **({"area": "personal"} if there.weekday() > 4 else {})})
            kept = {"id": f"{ID}{made['id']}", "title": made.get("title") or title, "due": made.get("due") or on_, "time": made.get("time") or at, "repeat": again, "added": True}
        out = row(siris, kept)
    except Exception:  # noqa: BLE001 - it's kept here instead
        logger.warning("SirisOS didn't take a reminder, so it's kept here", exc_info=True)
        return None
    return {**out, **({"added": True} if kept.get("added") else {}), **({"note": TICK_IT} if again != "none" else {})} if out else None


def change(siris: "SirisAI", reminder_id: str, due: datetime | None, message: str | None, repeat: str | None) -> dict[str, Any]:
    """Another day or time. Its words and how it repeats are changed in Reminders."""
    from app.cortex import tasks

    if message or repeat or due is None:
        raise ValueError("That one is in Apple Reminders, where I can only change its day and time. Its words and repeat are changed there.")
    was = next((t for t in tasks.rows(tasks._look(siris)) if t.get("id") == reminder_id), None)  # noqa: SLF001
    there = due.astimezone(get_zone(siris.settings.timezone))
    siris._sirisos_client.task_move(reminder_id, there.date().isoformat(), f"{there:%H:%M}")  # type: ignore[union-attr]  # noqa: SLF001
    if was is None:   # a work task on a weekend isn't in the list, but it's there to be moved
        return {"id": reminder_id, "due": there.date().isoformat(), "time": f"{there:%H:%M}"}
    new = row(siris, {**was, "due": there.date().isoformat(), "time": f"{there:%H:%M}"})
    return {**(new or {}), "was": {"message": was["title"], "due": was.get("due"), "time": was.get("time")}}


def bring(siris: "SirisAI", reminder_id: int) -> dict[str, Any]:
    """One of SirisAI's own, put in Apple Reminders and only then ended here."""
    mine = siris.reminders.get(reminder_id)
    if mine is None or mine["status"] != "pending":
        raise ValueError(f"No pending reminder with id {reminder_id}.")
    if not on(siris) or not movable(mine):
        raise ValueError("That one has to stay with me.")
    made = put(siris, mine["message"], datetime.fromisoformat(mine["due_at"]).replace(tzinfo=UTC), mine.get("repeat"))
    if made is None:
        raise ValueError("SirisOS didn't take it, so it's still with me.")
    siris.reminders.cancel(reminder_id)
    return {**made, "message": f"\"{made['message']}\" is in Apple Reminders now.", "title": made["message"], "moved": True}


def movable(mine: dict[str, Any], now: datetime | None = None) -> bool:
    return (not stays(mine["message"]) and repeats(mine.get("repeat")) is not None
            and datetime.fromisoformat(mine["due_at"]).replace(tzinfo=UTC) > (now or datetime.now(UTC)) + SOON)


__all__ = ["bring", "change", "every", "is_one", "movable", "on", "put", "repeats", "row", "rows", "stays"]
