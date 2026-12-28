"""How often something has gone wrong, from the cards (NEXT_VERSION).

Every card about trouble is one time it happened: the freezer too warm, the server not answering, a backup late. One time
is no pattern, and the third in a month is what's worth fixing properly, so a card says when it's not the first, the
weekly summary names what keeps coming back, and "what keeps going wrong?", "has the freezer been warm before?" and "when
did the server last go down?" are answered (app/cortex/lately.py).

Cards only counted once before this version, so counts start from the day it was installed, and that's said.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

if TYPE_CHECKING:
    from app.core.siris import SirisAI

SOURCES = ("servers", "server-disks", "server-backups", "house", "downloads", "nas", "cron", "health-import", "standing", "expiry")
SINCE_KEY = "troubles:since"
OFTEN = 3        # times in DAYS: it keeps happening
DAYS = 30
_COUNTED = re.compile(r"\s*It's happened \w+(?: \w+)? in the last 30 days, the last on [^.]*\.$")
_VARIES = re.compile(r" ?\([^)]*\)| for \d.*$| \d[\d.]* (?:minutes|hours|days)(?: old)?\b.*$|,? free space.*$", re.I)


def times(n: int) -> str:
    return {1: "once", 2: "twice"}.get(n, f"{n} times")


def with_count(body: str, before: list[datetime], at: datetime) -> str:
    """The card's words, and how many times this makes when it isn't the first lately."""
    body = _COUNTED.sub("", body)
    lately = [b for b in before if at - b <= timedelta(days=DAYS)]
    if not lately:
        return body
    return f"{body.rstrip()} It's happened {times(len(lately) + 1)} in the last 30 days, the last on {max(lately):%A %-d %B}.".strip()


def named(key: str, title: str) -> str:
    """What it's called when it isn't about one time: "Freezer is -5°C" was the freezer being too warm."""
    if key.startswith("house:warm:"):
        return re.sub(r" is -?[\d.]+ ?°C$", " was too warm", title)
    if key.startswith("house:open:"):
        return re.sub(r" has been open.*$", " was left open", title)
    if key.startswith("house:leak:"):
        return title.replace("Water detected: ", "Water at ", 1)
    if key.startswith("servers:down:"):
        return title.replace("isn't answering", "stopped answering")
    if key.startswith("servers:disk:"):
        return re.sub(r" is \d+% full$", " was nearly full", title)
    if key.startswith("server-backups:"):
        return re.sub(r" is [\d.]+ (?:hours|days) old$", " was late", title)
    if key.startswith("cron:"):
        return re.sub(r" (didn't run) at .*$| \(exit \d+\)$", lambda m: f" {m.group(1)}" if m.group(1) else "", title)
    return _VARIES.sub("", title).strip()


def note_start(siris: "SirisAI") -> None:
    if not siris.state.get(SINCE_KEY):
        siris.state.set(SINCE_KEY, datetime.now(UTC).isoformat())


def since(siris: "SirisAI") -> datetime:
    kept = siris.state.get(SINCE_KEY)
    return datetime.fromisoformat(kept) if kept else datetime.now(UTC)


def every(siris: "SirisAI", start: datetime | None = None, end: datetime | None = None) -> list[dict[str, Any]]:
    """Each time, newest first: {key, source, name, at, over (None while it lasts)}."""
    from app.db.models import AttentionItem

    wanted = select(AttentionItem).where(AttentionItem.source.in_(SOURCES), AttentionItem.kind == "alert").order_by(AttentionItem.created_at.desc()).limit(2000)
    if start is not None:
        wanted = wanted.where(AttentionItem.created_at >= start.astimezone(UTC).replace(tzinfo=None))
    if end is not None:
        wanted = wanted.where(AttentionItem.created_at <= end.astimezone(UTC).replace(tzinfo=None))
    with siris.attention._session_factory() as session:  # noqa: SLF001
        return [{"key": r.key, "source": r.source, "name": named(r.key, r.title), "at": r.created_at.replace(tzinfo=UTC),
                 "over": r.gone_at.replace(tzinfo=UTC) if r.gone_at else None, "open": r.status == "open"} for r in session.scalars(wanted)]


def grouped(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One for each thing, the commonest first: {name, times, last, open}."""
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        g = out.setdefault(r["key"], {"key": r["key"], "name": r["name"], "times": 0, "last": r["at"], "open": r["open"]})
        g["times"] += 1
    return sorted(out.values(), key=lambda g: (-g["times"], -g["last"].timestamp()))


def keeps(siris: "SirisAI", now: datetime, days: int = DAYS) -> list[dict[str, Any]]:
    return [g for g in grouped(every(siris, now - timedelta(days=days), now)) if g["times"] >= OFTEN]


def lines(siris: "SirisAI", now: datetime) -> list[str]:
    """For the weekly summary."""
    return [f"{g['name']} {times(g['times'])} in the last 30 days, so it needs a proper fix." for g in keeps(siris, now)[:4]]
