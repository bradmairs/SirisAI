"""Who hasn't answered you, and who you haven't answered (4.92.0).

You ask someone something by email and they never reply; or you read an email, mean to answer it, and it scrolls away.
Once a day this looks at who, what and when for the last three weeks of email, sent and received, and puts it into
conversations. It only counts when:

- the last word in the conversation is an email that asks for something (a question, "let me know", "could you"), in its
  own words and not in what it quotes;
- it's between people: nothing automated, no newsletters, and for theirs, sent to you and not only copied to you;
- three working days have gone by (SIRISAI_EMAIL_WAITING_DAYS; 0 turns it off).

It's worked out by code: no model reads your email for this. Each gets a quiet card. "Draft a follow-up" saves a short,
polite one in your Drafts, in the same conversation; nothing is sent. The card goes when they (or you) reply, and one you
put away stays away. Ask "who hasn't replied to me?" or "who do I need to reply to?" any time.
"""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import UTC, date, datetime, timedelta
from email.utils import getaddresses, parseaddr
from typing import TYPE_CHECKING, Any

from app.core import clock
from app.hub.attention import action, register_action

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

SOURCE = "waiting"
LOOK_BACK = 21
MOST_CARDS = 5
MOST_READ = 40   # emails opened in one look, to see whether they ask something
_QUOTED = re.compile(r"^(?:>|On .{5,200}wrote:\s*$|-{2,} ?(?:Original|Forwarded) message|_{8,}\s*$|From: .+|-- ?$|Sent from my )", re.I | re.M)
_ASKS = re.compile(r"\?(?=\s|$|[\"')])|\blet me know\b|\b(?:could|can|would|will) you\b|\bplease (?:\w+ )?(?:confirm|send|advise|reply|respond|let|check|review|call|provide|sign|complete|fill|forward|approve)\b"
                   r"|\b(?:looking forward to|awaiting|waiting (?:for|on)) your\b|\bget back to me\b", re.I)
_RE = re.compile(r"^(?:\s*(?:re|fwd?|aw|sv)\s*:\s*)+", re.I)


def asks(body: str) -> bool:
    """Whether an email asks for something, in its own words."""
    m = _QUOTED.search(body or "")
    own = (body or "")[:m.start()] if m else body or ""
    return bool(_ASKS.search(re.sub(r"https?://\S+", " ", own)))


def working_days(start: date, end: date) -> int:
    return sum(1 for n in range(1, max(0, (end - start).days) + 1) if (start + timedelta(days=n)).weekday() < 5)


def conversations(rows: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """The emails sorted into conversations, each oldest first: by what they say they answer, or, since some mail programs
    leave that out, by the same subject with the same person."""
    group: dict[str, str] = {}

    def find(k: str) -> str:
        while group.setdefault(k, k) != k:
            k = group[k]
        return k

    keys = []
    for r in rows:
        subject = " ".join(_RE.sub("", r["subject"]).lower().split())
        others = getaddresses([r["to"], r["cc"]] if r["mine"] else [r["from"]])
        own = [r["id"] or f"uid:{r['uid']}", *r["after"], *(f"{subject}|{a.lower()}" for _, a in others if subject and a)]
        for k in own[1:]:
            group[find(k)] = find(own[0])
        keys.append(own[0])
    out: dict[str, list[dict[str, Any]]] = {}
    for r, k in zip(rows, keys, strict=True):
        out.setdefault(find(k), []).append(r)
    return [sorted(c, key=lambda r: r["at"]) for c in out.values()]


def _name(address: str) -> str:
    shown, plain = parseaddr(address)
    return shown.strip(" '\"") or plain


# Addresses nobody in particular writes from.
_A_DESK = re.compile(r"^(?:news|newsletters?|marketing|rewards|members?(?:hip)?|offers?|promo(?:tions)?|bookings?|reservations?|(?:your[-_.]?)?orders?|ticket(?:s|ing)|receipts?|invoices?|billing|alerts?|updates?|mailer|feedback|surveys?|"
                     r"(?:customer|member|client)[-_.]?(?:services?|care|support|relations))(?:[-_.+][^@]*)?@", re.I)
_SENT_TO_MANY = re.compile(r"\bunsubscribe\b|\btrouble (?:viewing|reading|seeing)\b|\bview (?:this (?:email|message) )?(?:in (?:your |a )?browser|online)\b|\bdo not reply\b|\bthis (?:is an automated|email was sent (?:to|by))\b|\bcan(?:'t|not) (?:read|view|see) this email\b", re.I)


def _bodies(client: Any, uids: list[str]) -> dict[str, str]:
    if not uids:
        return {}
    if hasattr(client, "read_many"):
        return dict(client.read_many(uids))
    out = {}
    for uid in uids:
        try:
            out[uid] = str(client.read(uid)["body"])
        except Exception:  # noqa: BLE001 - one that can't be opened doesn't stop the rest
            logger.info("An email couldn't be opened to see if it asks something", exc_info=True)
    return out


def look(siris: "SirisAI", now: datetime | None = None, client: Any = None) -> dict[str, list[dict[str, Any]]]:
    """{"waiting_on": [they haven't answered], "to_answer": [you haven't]}, longest wait first."""
    client = client or getattr(siris, "email_client", None)
    if client is None:
        raise ValueError("Email isn't set up.")
    now = now or datetime.now(UTC)
    zone = clock.get_zone(siris.settings.timezone)
    today, least = now.astimezone(zone).date(), max(1, siris.settings.email_waiting_days)
    out: dict[str, list[dict[str, Any]]] = {"waiting_on": [], "to_answer": []}
    asked: list[tuple[dict[str, Any], datetime, str]] = []
    for talk in sorted(conversations([r for r in client.headers_since(LOOK_BACK) if r["at"] > 0]), key=lambda c: c[-1]["at"], reverse=True):
        last = talk[-1]
        sent = datetime.fromtimestamp(last["at"], zone)
        if working_days(sent.date(), today) < least or len(asked) >= MOST_READ:
            continue
        if last["mine"]:
            people = [(n, a) for n, a in getaddresses([last["to"]]) if a and not client._mine(a)]  # noqa: SLF001
            if not people or len(people) > 4 or any(re.search(r"no[-_.]?reply|do[-_.]?not[-_.]?reply|unsubscribe", a, re.I) for _, a in people):
                continue
            who = " and ".join((n.strip(" '\"") or a) for n, a in people[:2]) + (f" and {len(people) - 2} more" if len(people) > 2 else "")
        else:
            if not last["from_a_person"] or not any(client._mine(a) for _, a in getaddresses([last["to"]])):  # noqa: SLF001
                continue
            if _A_DESK.match(parseaddr(last["from"])[1]) and not any(r["mine"] for r in talk):
                continue   # 4.105.2: a booking confirmation or a shop's news isn't somebody waiting, unless you've written to them
            who = _name(last["from"])
        asked.append((last, sent, who))
    bodies = _bodies(client, [last["uid"] for last, _, _ in asked])
    for last, sent, who in asked:
        body = bodies.get(last["uid"], "")
        if not asks(body) or not last["mine"] and _SENT_TO_MANY.search(body):
            continue
        out["waiting_on" if last["mine"] else "to_answer"].append({
            "uid": last["uid"], "who": who, "subject": _RE.sub("", last["subject"]).strip() or "(no subject)", "sent": sent.isoformat(),
            "days": (today - sent.date()).days, "key": hashlib.sha256((last["id"] or f"{last['at']}{last['subject']}").encode()).hexdigest()[:16]})
    for rows in out.values():
        rows.sort(key=lambda r: -r["days"])
    return out


def follow_up(siris: "SirisAI", sent: str, who: str) -> str:
    first = re.split(r"[ ,@]", who.strip())[0].strip()
    hello = f"Hi {first}," if first and "@" not in who and " and " not in who and first.isalpha() else "Hi,"
    day = datetime.fromisoformat(sent).astimezone(clock.get_zone(siris.settings.timezone))
    name = siris.settings.triage_signature or "Brad"
    return f"{hello}\n\nJust following up on my email from {day:%A} {day.day} {day:%B}. Have you had a chance to look at it?\n\nThanks,\n{name}"


def check(siris: "SirisAI", now: datetime | None = None) -> dict[str, int]:
    """Once a day: a card for each, and the cards of the ones answered since put away."""
    found = look(siris, now)
    wanted = []
    for kind, rows in found.items():
        for r in rows[:MOST_CARDS]:
            day, mine = datetime.fromisoformat(r["sent"]), kind == "waiting_on"
            wanted.append({
                "key": f"{SOURCE}:{kind}:{r['key']}", "kind": "suggestion", "severity": "info",
                "title": (f"No reply from {r['who']}: {r['subject']}" if mine else f"You haven't answered {r['who']}: {r['subject']}")[:200],
                "body": f"{'You asked' if mine else 'They asked'} on {day:%A} {day.day} {day:%B}, {r['days']} days ago.",
                "actions": [*([action("follow_up", "Draft a follow-up", "primary")] if mine else []), action("dismiss", "Stop waiting" if mine else "No need")],
                "payload": {"uid": r["uid"], "sent": r["sent"], "who": r["who"]}})
    siris.attention.sync(SOURCE, wanted, "Answered, or over three weeks old")
    return {k: len(v) for k, v in found.items()}


def _follow_up(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
    result = siris.run_tool("email_draft_reply", {"uid": payload["uid"], "body": follow_up(siris, payload["sent"], payload["who"])}, trigger=trigger)
    return result, "Saved in your Drafts"


register_action(SOURCE, "follow_up", _follow_up)
