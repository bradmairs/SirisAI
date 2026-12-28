"""The attention feed: one list of everything that needs the user, for
SirisOS's inbox and anything else that wants it (GET /siris/hub/v1/attention,
live at .../attention/stream).

Two kinds of producer:

- **Raised** as they happen: every push notification (`notify`, whoever sent
  it -- the intruder check, self-healing, the security watch...) becomes an
  alert, and an unattended action that needs confirmation (a routine, a chat
  turn nobody is watching) becomes an approval with Approve/Decline. A push
  with the same title and message as an open alert updates it instead of
  adding another.
- **Synced** from state SirisAI already keeps: open habit suggestions, jobs
  waiting for cheap power, non-urgent notifications queued for the briefing,
  and second-brain links waiting for review. A sync raises what's new,
  leaves alone what the user dismissed, and closes items whose underlying
  thing went away (accepted in chat, run, delivered in the briefing). An
  answer is for this time: once an alert's trouble has gone away, the next
  time is a new card (`AttentionFeed.sync`).

Acting on an item does the real thing (approving runs the held tool call
with confirmed=True, accepting a habit creates its automation, cancelling a
job cancels it) under a trigger naming the feed, so the audit log and the
autonomy timeline say where the decision came from. Dismissing hides it
everywhere -- the dismissal is server-side, so the phone and the desktop
agree.

Subscribers (the SSE stream) get every change pushed to them from whatever
thread made it.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.db.models import AttentionItem

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

SEVERITIES = ("urgent", "attention", "info")
BRAIN_SYNC_SECONDS = 600


AGAIN = timedelta(hours=6)   # gone for this long, trouble that comes back is a new card; sooner, it's still the same trouble
NEVER = timedelta.max
_ANSWERS = ("Acknowledged", "Dismissed", "Declined")

QUIET = "quiet"   # 4.67: raised by a kind of card that's turned off


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _iso(value: datetime) -> str:
    return value.replace(tzinfo=UTC).isoformat()


def action(id: str, label: str, style: str = "secondary", confirm: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"id": id, "label": label, "style": style}
    if confirm:
        out["confirm"] = confirm
    return out


ACKNOWLEDGE = action("acknowledge", "Got it", "primary")


class AttentionFeed:
    def __init__(self, session_factory: sessionmaker) -> None:
        self._session_factory = session_factory
        self._subscribers: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = []
        self._lock = threading.Lock()
        self._last_brain_sync: float | None = None  # None = never (monotonic() can be small just after boot)
        # 4.37.0: (title, body, kind) -> actions or None; SirisAI sets it so a card with only Got it -- including
        # ones raised before Fix it existed, and producers that pass no actions -- offers Fix it when it's a problem.
        self.offer: Any = None
        self._offers: dict[tuple[str, str, str], tuple[float, Any]] = {}
        # 4.67: () -> the sources whose cards you turned off (app/hub/cards.py); SirisAI sets it. Theirs are kept with
        # status "quiet", for the weekly summary, and never shown.
        self.quiet: Any = None

    # -- reading -----------------------------------------------------------

    def list(self, status: str | None = "open", limit: int = 100) -> list[dict[str, Any]]:
        with self._session_factory() as session:
            stmt = select(AttentionItem).order_by(AttentionItem.updated_at.desc()).limit(limit)
            stmt = stmt.where(AttentionItem.status == status) if status else stmt.where(AttentionItem.status != QUIET)
            rows = session.scalars(stmt).all()
            items = [self._with_fix(self._serialize(r)) for r in rows]
        if status == "open":
            items.sort(key=lambda i: (SEVERITIES.index(i["severity"]), -_ts(i["updated_at"])))
        return items

    def get(self, item_id: int) -> dict[str, Any] | None:
        with self._session_factory() as session:
            row = session.get(AttentionItem, item_id)
            return self._with_fix(self._serialize(row)) if row else None

    def counts(self) -> dict[str, int]:
        open_items = self.list("open", limit=500)
        return {"open": len(open_items), "urgent": sum(1 for i in open_items if i["severity"] == "urgent")}

    def _payload(self, item_id: int) -> dict[str, Any]:
        with self._session_factory() as session:
            row = session.get(AttentionItem, item_id)
            return json.loads(row.payload or "{}") if row else {}

    # -- writing -----------------------------------------------------------

    def raise_item(
        self,
        key: str,
        kind: str,
        title: str,
        *,
        source: str,
        severity: str = "attention",
        body: str = "",
        link: str | None = None,
        actions: list[dict[str, Any]] | None = None,
        payload: dict[str, Any] | None = None,
        reopen: bool = True,
        again: timedelta | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any] | None:
        """Open an item, or update the open one with the same key. With
        reopen=False a key the user already dismissed or finished stays
        closed (synced sources: don't re-suggest what was declined), or for
        `again` when "not now" was the answer to something still broken."""
        with self._session_factory() as session:
            rows = session.scalars(select(AttentionItem).where(AttentionItem.key == key).order_by(AttentionItem.id.desc())).all()
            current = next((r for r in rows if r.status == "open"), None) or next((r for r in rows if r.status == QUIET), None)
            if current is None and rows and not reopen and (again is None or rows[0].updated_at > _now() - again):
                return None
            row = current or AttentionItem(key=key, created_at=now or _now())
            if now is not None and kind == "alert":   # 4.126.0: one of the synced ones, which know when they're over
                from app.hub import troubles

                body = troubles.with_count(body, [r.created_at for r in rows if r is not current], row.created_at)
            from app.core.secrets import scrub   # 4.29.0: no secrets in the feed

            title, body = scrub(title), scrub(body)
            row.kind, row.severity, row.title, row.body = kind, severity, title[:300], body[:2000]
            row.source, row.link = source, link
            row.actions = json.dumps(actions if actions is not None else [ACKNOWLEDGE])
            row.payload = json.dumps(payload or {}, default=str)
            shown = current is not None and current.status == "open"
            quiet = self._is_quiet(source, kind, severity)
            row.status, row.updated_at = QUIET if quiet else "open", _now()
            if current is None:
                session.add(row)
            session.commit()
            item = self._serialize(row)
        if not quiet:
            self._publish("upsert", item)
        elif shown:
            self._publish("remove", item)
        return item

    def _is_quiet(self, source: str, kind: str, severity: str) -> bool:
        """Never something urgent, or something waiting for your OK."""
        if self.quiet is None or severity == "urgent" or kind in ("confirm", "waiting"):
            return False
        try:
            return source in self.quiet()
        except Exception:  # noqa: BLE001 - a card too many beats a card lost
            return False

    def hush(self, source: str) -> int:
        """Put this source's open cards away, now that it's been turned off."""
        with self._session_factory() as session:
            rows = [r for r in session.scalars(select(AttentionItem).where(AttentionItem.source == source, AttentionItem.status == "open"))
                    if self._is_quiet(r.source, r.kind, r.severity)]
            for r in rows:
                r.status = QUIET
            session.commit()
            items = [self._serialize(r) for r in rows]
        for item in items:
            self._publish("remove", item)
        return len(items)

    def held(self, source: str) -> list[dict[str, Any]]:
        """This source's cards that still stand, shown or kept aside (4.85.0, app/triage/today.py)."""
        with self._session_factory() as session:
            rows = session.scalars(select(AttentionItem).where(AttentionItem.source == source, AttentionItem.status.in_(("open", QUIET)))
                                   .order_by(AttentionItem.id.desc()).limit(50)).all()
            return [self._serialize(r) for r in rows]

    def show(self, source: str) -> int:
        """Bring back this source's cards that were kept aside, unless you turned the source off."""
        with self._session_factory() as session:
            rows = [r for r in session.scalars(select(AttentionItem).where(AttentionItem.source == source, AttentionItem.status == QUIET))
                    if not self._is_quiet(r.source, r.kind, r.severity)]
            for r in rows:
                r.status = "open"
            session.commit()
            items = [self._serialize(r) for r in rows]
        for item in items:
            self._publish("upsert", item)
        return len(items)

    def close(self, item_id: int, status: str, outcome: str | None = None) -> dict[str, Any] | None:
        with self._session_factory() as session:
            row = session.get(AttentionItem, item_id)
            if row is None:
                return None
            row.status, row.outcome = status, (outcome or "")[:500] or None
            row.updated_at = row.resolved_at = _now()
            session.commit()
            item = self._serialize(row)
        self._publish("remove", item)
        return item

    def resolve_key(self, key: str, outcome: str) -> None:
        with self._session_factory() as session:
            ids = [r.id for r in session.scalars(select(AttentionItem).where(AttentionItem.key == key, AttentionItem.status.in_(("open", QUIET))))]
        for item_id in ids:
            self.close(item_id, "done", outcome)

    def supersede(self, source: str, keep_key: str, outcome: str) -> None:
        """Close the open items from `source` other than `keep_key`: a weekly
        report replaces last week's instead of piling up beside it."""
        with self._session_factory() as session:
            ids = [r.id for r in session.scalars(select(AttentionItem).where(
                AttentionItem.source == source, AttentionItem.status == "open", AttentionItem.key != keep_key))]
        for item_id in ids:
            self.close(item_id, "done", outcome)

    def sync(self, source: str, wanted: list[dict[str, Any]], outcome: str = "No longer needed", *, now: datetime | None = None,
             again: timedelta | None = None, retry: timedelta | None = None, remind: timedelta | None = None) -> list[str]:
        """Make the open items from `source` match `wanted` (raise_item kwargs,
        each with a `key`): new ones open, answered ones stay closed while the
        same trouble lasts, open ones that aren't wanted any more close as done.

        4.126.0: until now a key that had been closed once never opened again, so the second leak under the same
        sink, or a server going down again a month later, got no card at all. Now `again` is how long something has to
        have been gone for its return to be a new card (six hours for an alert; never for anything else unless given).
        One that comes back sooner opens its old card again, unless that was answered. `retry`: a card closed by one of
        its buttons ("Restart") comes back when it's still wrong after that long. `remind`: so does one that was put off.
        Gives back the keys that are new."""
        at = (now.astimezone(UTC).replace(tzinfo=None) if now is not None and now.tzinfo else now) or _now()
        keys = {spec["key"] for spec in wanted}
        opened = []
        for spec in wanted:
            spec = dict(spec)
            key, kind = spec.pop("key"), spec.pop("kind")
            how = self._standing(key, outcome, at, again if again is not None else AGAIN if kind == "alert" else NEVER, retry, remind)
            if how == "closed":
                continue
            item = self.raise_item(key, kind, spec.pop("title"), source=source, reopen=True, now=at, **spec)
            if how == "new" and item is not None:
                opened.append(key)
        with self._session_factory() as session:
            for row in session.scalars(select(AttentionItem).where(AttentionItem.source == source, AttentionItem.gone_at.is_(None))):
                if row.key not in keys:
                    row.gone_at = at
            stale = [
                r.id
                for r in session.scalars(select(AttentionItem).where(AttentionItem.source == source, AttentionItem.status.in_(("open", QUIET))))
                if r.key not in keys
            ]
            session.commit()
        for item_id in stale:
            self.close(item_id, "done", outcome)
        return opened

    def _standing(self, key: str, outcome: str, at: datetime, again: timedelta, retry: timedelta | None, remind: timedelta | None) -> str:
        """"new", "open" (it's there, or its old card has been put back) or "closed" (it was answered)."""
        with self._session_factory() as session:
            rows = session.scalars(select(AttentionItem).where(AttentionItem.key == key).order_by(AttentionItem.id.desc())).all()
            if not rows:
                return "new"
            if any(r.status in ("open", QUIET) for r in rows):
                return "open"
            row = rows[0]
            cleared = row.outcome == outcome[:500]   # closed by itself, not by anyone
            gone = row.gone_at or (row.resolved_at if cleared else None)
            if gone is not None and at - gone >= again:
                return "new"
            if cleared:
                row.status, row.outcome, row.resolved_at, row.gone_at = "open", None, None, None
                session.commit()
                return "open"
            since = at - (row.resolved_at or row.updated_at)
            if (remind is not None and since >= remind) or (retry is not None and row.outcome not in _ANSWERS and since >= retry):
                return "new"
            if row.gone_at is not None:
                row.gone_at = None
                session.commit()
            return "closed"

    # -- live updates --------------------------------------------------------

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=200)
        with self._lock:
            self._subscribers.append((asyncio.get_running_loop(), queue))
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        with self._lock:
            self._subscribers = [(loop, q) for loop, q in self._subscribers if q is not queue]

    def _with_fix(self, item: dict[str, Any]) -> dict[str, Any]:
        """A problem card that only says Got it gets Fix it (or Ask SirisAI) too (4.37.0); worked out once per card
        every 10 minutes."""
        if self.offer is None or item["status"] != "open" or item["actions"] != [ACKNOWLEDGE]:
            return item
        key = (item["title"], item["body"], item["kind"])
        now = time.monotonic()
        hit = self._offers.get(key)
        if hit is None or now - hit[0] > 600:
            try:
                found = self.offer(item["title"], item["body"], item["kind"])
            except Exception:  # noqa: BLE001
                found = None
            if len(self._offers) > 500:
                self._offers.clear()
            self._offers[key] = hit = (now, found)
        return {**item, "actions": hit[1]} if hit[1] else item

    def _publish(self, kind: str, item: dict[str, Any]) -> None:
        item = self._with_fix(item)
        with self._lock:
            subscribers = list(self._subscribers)
        if not subscribers:
            return
        event = {"type": kind, "items": [item], "counts": self.counts()}
        for loop, queue in subscribers:
            try:
                loop.call_soon_threadsafe(_offer, queue, event)
            except RuntimeError:  # that loop has closed; its stream is gone
                self.unsubscribe(queue)

    @staticmethod
    def _serialize(row: AttentionItem) -> dict[str, Any]:
        return {
            "id": row.id,
            "key": row.key,
            "kind": row.kind,
            "severity": row.severity,
            "title": row.title,
            "body": row.body or "",
            "source": row.source,
            "link": row.link,
            "actions": json.loads(row.actions or "[]"),
            "status": row.status,
            "outcome": row.outcome,
            "created_at": _iso(row.created_at),
            "updated_at": _iso(row.updated_at),
        }


def _offer(queue: asyncio.Queue, event: dict[str, Any]) -> None:
    try:
        queue.put_nowait(event)
    except asyncio.QueueFull:  # a stalled client misses updates, not the server
        pass


def _ts(iso: str) -> float:
    return datetime.fromisoformat(iso).timestamp()


def _digest(*parts: str) -> str:
    return hashlib.sha1("\x1f".join(parts).encode()).hexdigest()[:16]


# -- producers ----------------------------------------------------------------


def source_from_trigger(trigger: str | None) -> str:
    """'self-healing: watched container plex is down' -> 'self-healing'."""
    if not trigger:
        return "siris"
    head = trigger.split(":", 1)[0].strip()
    return head[:60] or "siris"


BRIEFING_TITLE = "SirisAI: daily briefing"
LISTEN = action("listen", "Read it to me", "primary")


def raise_briefing(siris: "SirisAI", text: str) -> None:
    """6.74: the briefing as one tidy card with Read it to me, not a wall of
    text. The text stays in the body: SirisOS hides the body of a card with a
    Listen action and reads it aloud through SirisAI's voice on tap. One card a
    day (yesterday's closes), and copies from before 6.74 are cleared."""
    from app.core import clock

    day = datetime.now(UTC).astimezone(clock.get_zone(siris.settings.timezone)).date()
    key = f"briefing:{day.isoformat()}"
    for item in siris.attention.list():
        if item["title"] == BRIEFING_TITLE:
            siris.attention.close(item["id"], "done", "Replaced by the tidy briefing card")
    siris.attention.supersede("briefing", key, "Replaced by today's briefing")
    siris.attention.raise_item(
        key, "notice", f"Your briefing for {day:%A} is ready", source="briefing", severity="info", body=text,
        actions=[LISTEN, action("acknowledge", "Got it", "secondary")],
    )


def on_push(siris: "SirisAI", arguments: dict[str, Any], trigger: str | None) -> None:
    """Every push notification also lands in the feed -- except a
    confirmation request (notify_confirmation_needed), which
    raise_confirmation() already put there with working Approve/Decline."""
    if getattr(siris, "attention", None) is None:  # a stand-in SirisAI without a feed
        return
    if arguments.get("actions") or (trigger or "").endswith(": action needed confirmation"):
        return
    if (trigger or "").startswith("upkeep:"):  # app/upkeep/alerts.py raised its own item before pushing
        return
    title = str(arguments.get("title") or "SirisAI")
    message = str(arguments.get("message") or "")
    if title == BRIEFING_TITLE:
        raise_briefing(siris, message)
        return
    priority = arguments.get("priority")
    source = source_from_trigger(trigger)
    # 4.31.0: a caller that raised its own card and then pushed (the wind-down
    # suggestion) got a second, "alert" copy of it ("Time to wind down" twice
    # on Home, 26 Nov). The card it raised already says it.
    try:
        if any(i.get("title") == title and i.get("source") == source for i in siris.attention.list("open")):
            return
    except Exception:  # noqa: BLE001 - a duplicate beats a missing alert
        pass
    severity = "urgent" if priority in ("urgent", "high") or source in ("intruder_check", "self-healing") else "attention"
    link = None
    if source == "intruder_check":
        link = "cameras"
    actions = [ACKNOWLEDGE]
    if source == "intruder_check":
        actions = [
            action("lockdown", "Lock down", "danger", confirm="Run the lockdown protocol now?"),
            action("acknowledge", "It's fine", "secondary"),
        ]
    else:
        actions = _fix_actions(siris, title, message, "alert") or actions
    raised = siris.attention.raise_item(
        f"push:{_digest(title, message)}", "alert", title, source=source, severity=severity, body=message, link=link, actions=actions
    )
    _auto_fix(siris, raised)


def _fix_actions(siris: "SirisAI", title: str, body: str, kind: str) -> list[dict[str, Any]] | None:
    """4.37.0: Fix it (or Ask SirisAI) on a problem card (app/hub/fixes.py); None when it isn't one."""
    try:
        from app.hub import fixes

        return fixes.actions_for(siris, title, body, kind)
    except Exception:  # noqa: BLE001 - a card with Got it beats no card
        logger.debug("Working out a fix for %r failed", title, exc_info=True)
        return None


def _auto_fix(siris: "SirisAI", item: dict[str, Any] | None) -> None:
    """4.38.0: a card about something Fix it fixed before is fixed by itself (app/hub/fixes.py auto_fix)."""
    try:
        from app.hub import fixes

        fixes.auto_fix(siris, item)
    except Exception:  # noqa: BLE001
        logger.debug("Fixing by itself failed", exc_info=True)


def raise_confirmation(siris: "SirisAI", context: str, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
    if getattr(siris, "attention", None) is None:  # a stand-in SirisAI without a feed
        return None
    description, tried = tool_name, ""
    try:
        from app.automations import trial
        from app.voice.confirmations import describe_call

        description = describe_call(tool_name, arguments)
        tried = trial.line(siris, tool_name, arguments)   # 4.85.0
    except Exception:  # noqa: BLE001 - a plain tool name is a fine fallback
        pass
    return siris.attention.raise_item(
        f"confirm:{_digest(context, tool_name, json.dumps(arguments, sort_keys=True, default=str))}",
        "confirm",
        f"Approve: {description}",
        source=source_from_trigger(context),
        severity="attention",
        body=f"{context} wants to run {tool_name} and needs your OK." + (f" {tried}" if tried else ""),
        actions=[action("approve", "Approve", "primary"), action("decline", "Decline", "secondary")],
        payload={"tool": tool_name, "arguments": arguments, "context": context},
    )


def sync_all(siris: "SirisAI", *, include_brain: bool = True) -> None:
    """Refresh every synced source. Each is best-effort on its own."""
    try:
        from app.core.approvals import close_expired

        close_expired(siris)
    except Exception:
        logger.debug("closing expired approvals failed", exc_info=True)
    for name, fn in (("habits", _sync_habits), ("energy", _sync_jobs), ("briefing", _sync_pending)):
        try:
            fn(siris)
        except Exception:
            logger.debug("attention sync %s failed", name, exc_info=True)
    from app.hub import troubles

    troubles.note_start(siris)
    last = siris.attention._last_brain_sync
    if include_brain and siris.second_brain is not None and (last is None or time.monotonic() - last > BRAIN_SYNC_SECONDS):
        siris.attention._last_brain_sync = time.monotonic()
        try:
            _sync_brain(siris)
        except Exception:
            logger.debug("attention sync brain failed", exc_info=True)


def _sync_habits(siris: "SirisAI") -> None:
    from app.anticipation import habits

    siris.attention.sync(
        "habits",
        [
            {
                "key": f"habit:{s['id']}",
                "kind": "suggestion",
                "title": f"Automate this? {s.get('description') or s['id']}",
                "body": "You do this by hand at about the same time most days. I can set up a Home Assistant automation for it.",
                "severity": "info",
                "actions": [action("accept", "Create automation", "primary"), action("dismiss", "No thanks")],
                "payload": {"suggestion_id": s["id"]},
            }
            for s in habits.suggestions(siris)
        ],
        outcome="Handled elsewhere",
    )


def _sync_jobs(siris: "SirisAI") -> None:
    wanted = []
    for job in siris.deferred_jobs.list("waiting"):
        deadline = f" (by {job['deadline'][:16].replace('T', ' ')} at the latest)" if job.get("deadline") else ""
        wanted.append(
            {
                "key": f"job:{job['id']}",
                "kind": "waiting",
                "title": f"Waiting for cheap power: {job.get('reason') or job['tool_name']}",
                "body": f"{job['tool_name']} will run at the next cheap moment{deadline}.",
                "severity": "info",
                "actions": [action("cancel", "Cancel job", "danger", confirm="Cancel this job?")],
                "payload": {"job_id": job["id"]},
            }
        )
    siris.attention.sync("energy", wanted, outcome="Ran or was cancelled")


def _sync_pending(siris: "SirisAI") -> None:
    siris.attention.sync(
        "briefing",
        [
            {
                "key": f"pending:{p['id']}",
                "kind": "notice",
                "title": p["message"][:140],
                "body": p["message"],
                "severity": "info" if p.get("severity") != "warning" else "attention",
            }
            for p in siris.pending_notifications.list_pending()
        ],
        outcome="Delivered in the briefing",
    )


def _sync_brain(siris: "SirisAI") -> None:
    insights = siris.second_brain.insights(days=7)
    wanted = []
    # 4.26: only what's yours to decide: this week's batch (it ends) and unsure auto links to look over.
    # Links about to be made automatically need nothing from you, so they don't ask.
    batch = insights.get("link_batch") or {}
    unsure = int(batch["left"]) if "left" in batch else len(insights.get("suggested_links") or [])
    review = len(insights.get("auto_linked") or [])
    if unsure or review:
        parts = []
        if unsure:
            of = f" of {batch['total']}" if batch.get("total") else ""
            parts.append(f"{unsure}{of} suggested link{'s' if (batch.get('total') or unsure) != 1 else ''} left this week")
        if review:
            parts.append(f"{review} automatic link{'s' if review != 1 else ''} to look over")
        wanted.append(
            {
                "key": "brain:links",
                "kind": "review",
                "title": "Siris links to review",
                "body": "; ".join(parts) + ".",
                "severity": "info",
                "link": "brain:links",
                "actions": [],
            }
        )
    inbox = int((insights.get("summary") or {}).get("inbox") or 0)
    if inbox:
        wanted.append(
            {
                "key": "brain:inbox",
                "kind": "review",
                "title": f"{inbox} note{'s' if inbox != 1 else ''} in Siris' inbox",
                "body": "New notes wait in 00-Inbox until they're sorted.",
                "severity": "info",
                "link": "brain:inbox",
                "actions": [],
            }
        )
    siris.attention.sync("second-brain", wanted, outcome="Reviewed", again=timedelta(days=1))


# -- acting ---------------------------------------------------------------------


class UnknownAction(ValueError):
    pass


# (source, action id) -> handler(siris, item, payload, trigger) -> (result, outcome).
# Features with their own feed items (the learning loop's memory proposals,
# goal check-ins, updates...) register here instead of growing act() below.
_HANDLERS: dict[tuple[str, str], Any] = {}


def register_action(source: str, action_id: str, handler: Any) -> None:
    _HANDLERS[(source, action_id)] = handler


def _learn(siris: "SirisAI", item: dict[str, Any], action_id: str, payload: dict[str, Any]) -> None:
    try:
        from app.learning.observe import on_attention_action

        on_attention_action(siris, item, action_id, payload)
    except Exception:  # noqa: BLE001 - learning is never in the way of acting
        logger.debug("Recording the outcome of an attention action failed", exc_info=True)


def act(
    siris: "SirisAI", item_id: int, action_id: str, client: str = "the app", body: str | None = None, pin: str | None = None,
    sudo_password: Any = None,
) -> tuple[dict[str, Any], Any]:
    """Do what the action says, then close the item. Raises LookupError for
    an unknown or already-closed item and UnknownAction for an action the
    item doesn't offer. A held action past its expiry raises ApprovalExpired
    (and closes); a high-risk one needs `pin` when an approval PIN is set
    (app/core/approvals.py: PinRequired, PinRejected). One that needs the
    server's password raises SudoRequired until `sudo_password` comes with it (app/ssh/sudo.py)."""
    from app.core import approvals
    from app.ssh import sudo

    item = siris.attention.get(item_id)
    if item is None or item["status"] != "open":
        raise LookupError(f"No open attention item {item_id}")
    if action_id not in {a["id"] for a in item["actions"]} and action_id != "dismiss":
        raise UnknownAction(f"Item {item_id} has no action '{action_id}'")
    payload = siris.attention._payload(item_id)
    if body is not None and item["source"] == "triage" and action_id == "send":
        if not body.strip():
            raise UnknownAction("An edited reply can't be empty")
        payload = {**payload, "body": body.strip()}
    elif body is not None and body.strip() and item["source"] == "devices" and action_id == "name":
        payload = {**payload, "body": body.strip()[:80]}  # the name typed in
    trigger = f"attention feed: the user chose '{action_id}' on '{item['title']}' in {client}"
    result: Any = None

    risky = action_id not in ("acknowledge", "decline", "dismiss", "listen")
    if risky and approvals.expired(siris, item):
        siris.attention.close(item_id, "dismissed", f"Expired: approvals last {siris.settings.approval_expiry_minutes:g} minutes")
        raise approvals.ApprovalExpired(f"That approval expired (they last {siris.settings.approval_expiry_minutes:g} minutes). Ask again if you still want it.")
    verified = risky and approvals.action_needs_pin(siris, item, action_id, payload)
    if verified:
        approvals.check_pin(siris, pin)
    with approvals.pin_verified() if verified else contextlib.nullcontext(), sudo.given(sudo_password):
        return _dispatch(siris, item, item_id, action_id, payload, trigger)


def _dispatch(siris: "SirisAI", item: dict[str, Any], item_id: int, action_id: str, payload: dict[str, Any], trigger: str) -> tuple[dict[str, Any], Any]:
    result: Any = None
    if action_id == "listen":   # read aloud by the client; the card stays until "Got it"
        return item, {"text": item["body"]}
    from app.ssh import sudo

    if not sudo.was_given():   # sent again with the password: this tap was counted the first time
        try:
            from app.hub import cards

            cards.answered(siris, item, action_id)   # 4.67: which kinds are worth a card
        except Exception:  # noqa: BLE001 - never in the way of acting
            logger.debug("Noting an answered card failed", exc_info=True)
        _learn(siris, item, action_id, payload)
    if action_id in ("acknowledge", "decline"):
        closed = siris.attention.close(item_id, "done" if action_id == "acknowledge" else "dismissed", action_id.capitalize() + "d")
        return closed or item, None
    if action_id == "dismiss":
        if item["source"] == "habits" and payload.get("suggestion_id"):
            from app.anticipation import habits

            habits.set_status(siris, payload["suggestion_id"], "dismissed")
        closed = siris.attention.close(item_id, "dismissed", "Dismissed")
        return closed or item, None

    if action_id in ("fix", "ask", "untrack") and (item["source"], action_id) not in _HANDLERS:  # 4.37.0: Fix it / Ask SirisAI
        from app.hub import fixes

        return fixes.act(siris, item, item_id, action_id, trigger)
    handler = _HANDLERS.get((item["source"], action_id))
    if handler is not None:
        result, outcome = handler(siris, item, payload, trigger)
    elif action_id == "approve" and item["kind"] == "confirm":
        result = siris.run_tool(payload["tool"], payload.get("arguments") or {}, confirmed=True, trigger=trigger)
        outcome = f"Approved and ran {payload['tool']}"
    elif action_id == "accept" and item["source"] == "habits":
        result = siris.run_tool("accept_habit_suggestion", {"suggestion_id": payload["suggestion_id"]}, confirmed=True, trigger=trigger)
        outcome = "Automation created"
    elif action_id == "cancel" and item["source"] == "energy":
        result = {"cancelled": siris.deferred_jobs.cancel(int(payload["job_id"]))}
        outcome = "Job cancelled"
    elif action_id == "lockdown":
        result = siris.run_tool("run_protocol", {"name": "lockdown"}, confirmed=True, trigger=trigger)
        outcome = "Lockdown run"
    else:
        raise UnknownAction(f"Item {item_id} has no action '{action_id}'")
    closed = siris.attention.close(item_id, "done", outcome)
    return closed or item, result
