"""Meeting prep from Siris (4.66): what your notes say about a meeting, on one card shortly before it starts.

For a meeting in the calendar: the notes about it, open tasks that mention it or the people coming, who's coming, and
when you last had the same meeting. Only what matches counts: searching always finds something, so a note has to
contain one of the title's own words (not "meeting" or "weekly") or the name of someone coming.

`check` runs every few minutes and raises the card SIRISAI_MEETING_PREP_MINUTES before the start (30; 0 = off), once
per meeting, and only when something was found. It never pushes. The same is in "prepare me for my next meeting".
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

SOURCE = "meeting-prep"
DONE_KEY = "meeting_prep:done"   # {event: when it starts}
LONGEST = timedelta(hours=4)     # longer is a day out, a shift or leave, not a meeting
_COMMON = frozenset(
    "a an and at about the to of for in on with from by re fw fwd vs or our my your meeting meet meetings call calls catch up "
    "catchup chat sync weekly monthly fortnightly daily standup stand session review discussion discuss update updates team "
    "teams zoom online appointment appt event lunch dinner breakfast coffee drinks new first second next final follow "
    "followup invite invitation tentative hold busy block time work office home day week month today tomorrow birthday "
    "minutes min hour hours am pm part phase no q1 q2 q3 q4".split())


def words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9][a-z0-9&]+", (text or "").lower()) if w not in _COMMON and not w.isdigit()}


def _mine(siris: "SirisAI") -> set[str]:
    s = siris.settings
    return {str(a).lower() for a in (s.email_username, s.caldav_username) if a}


def people(siris: "SirisAI", event: dict[str, Any]) -> list[dict[str, Any]]:
    """Who's coming: the invitation's addresses, and anyone you know who's named in the title."""
    try:
        from app.people import service

        known = service.everyone(siris)
    except Exception:  # noqa: BLE001 - no people yet
        known = []
    title = set(re.findall(r"[a-z]+", (event.get("summary") or "").lower()))
    firsts = [str(p["name"]).split()[0].lower() for p in known if p.get("name")]
    out: dict[str, dict[str, Any]] = {}
    for p in known:
        full = str(p.get("name") or "").lower().split()
        if full and (all(w in title for w in full) or (full[0] in title and firsts.count(full[0]) == 1)):
            out[" ".join(full)] = {"name": p["name"], "relation": p.get("relation"), "notes": (p.get("notes") or "")[:200] or None}
    for address in event.get("attendees") or []:
        local, _, domain = str(address).lower().partition("@")
        if str(address).lower() in _mine(siris) or "calendar.google.com" in domain or re.search(r"no.?reply|room|resource", local):
            continue
        parts = [w for w in re.split(r"[._\-+]", local) if w.isalpha()]
        who = next((p for p in known if p.get("name") and (
            str(p["name"]).lower().split() == parts or (len(parts) == 1 and str(p["name"]).lower().split()[0] == parts[0]))), None)
        name = str(who["name"]) if who else " ".join(w.capitalize() for w in parts) or local
        out.setdefault(name.lower(), {"name": name, "relation": (who or {}).get("relation"), "notes": ((who or {}).get("notes") or "")[:200] or None})
    return list(out.values())[:12]


def _names(who: list[dict[str, Any]]) -> set[str]:
    """Names to look for. One letter or a common word on its own finds the wrong notes."""
    return {w for p in who for w in words(str(p["name"])) if len(w) >= 3}


def notes(siris: "SirisAI", event: dict[str, Any], who: list[dict[str, Any]], limit: int = 4) -> list[dict[str, Any]]:
    from app.second_brain import lookup

    brain = siris.second_brain
    topic, names = words(event.get("summary") or ""), _names(who)
    found: dict[str, dict[str, Any]] = {}
    for query in [" ".join(sorted(topic, key=(event.get("summary") or "").lower().find)), *[str(p["name"]) for p in who[:4]]]:
        if not query.strip():
            continue
        for n in lookup.search(brain, query, 6):
            title = str(n.get("title") or "")
            excerpts = [" ".join(str(e).split()) for e in n.get("excerpts") or []]
            said = words(title + " " + " ".join(excerpts))
            if not title or not (said & topic or said & names):
                continue
            in_title = len(words(title) & (topic | names))
            row = {"title": title, "says": (excerpts or [str(n.get("card") or "")])[0][:220], "_rank": 2 * in_title + len(said & topic)}
            if title not in found or row["_rank"] > found[title]["_rank"]:
                found[title] = row
    best = sorted(found.values(), key=lambda r: -r["_rank"])[:limit]
    return [{"title": r["title"], "says": r["says"]} for r in best]


def tasks(siris: "SirisAI", event: dict[str, Any], who: list[dict[str, Any]], about: list[dict[str, Any]], limit: int = 5) -> list[dict[str, Any]]:
    """Open tasks that mention the meeting's subject or the people coming, or sit in a note named after it."""
    wanted = words(event.get("summary") or "") | _names(who)
    titles = {n["title"] for n in about if words(n["title"]) & wanted}
    out = [t for t in siris.second_brain.tasks() or [] if isinstance(t, dict)
           and (words(str(t.get("task"))) & wanted or t.get("note") in titles or words(str(t.get("note"))) & wanted)]
    return [{"task": str(t.get("task"))[:200], "note": t.get("note"), "due": t.get("due")} for t in out[:limit]]


def last_time(siris: "SirisAI", event: dict[str, Any], start: datetime | None, days: int = 180) -> str | None:
    """The date this meeting (the same title) last happened."""
    calendar = getattr(siris, "calendar", None)
    title = (event.get("summary") or "").strip().lower()
    if calendar is None or start is None or not title:
        return None
    past = [str(e.get("start"))[:10] for e in calendar.events_between(start - timedelta(days=days), start - timedelta(hours=1))
            if (e.get("summary") or "").strip().lower() == title]
    return max(past, default=None)


def _when(value: Any) -> datetime | None:
    """An event's start or end; None for an all-day one."""
    text = str(value or "")
    if len(text) <= 10:
        return None
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def gather(siris: "SirisAI", event: dict[str, Any]) -> dict[str, Any]:
    """{people, notes, tasks, last_time}: each on its own, so one that fails leaves the rest."""
    out: dict[str, Any] = {"people": [], "notes": [], "tasks": [], "last_time": None}

    def fill(key: str, call: Any) -> None:
        try:
            out[key] = call()
        except Exception:  # noqa: BLE001
            logger.info("Meeting prep: %s failed", key, exc_info=True)

    fill("people", lambda: people(siris, event))
    if siris.second_brain is not None:
        fill("notes", lambda: notes(siris, event, out["people"]))
        fill("tasks", lambda: tasks(siris, event, out["people"], out["notes"]))
    fill("last_time", lambda: last_time(siris, event, _when(event.get("start"))))
    return out


def page(event: dict[str, Any], found: dict[str, Any]) -> str:
    lines = []
    if event.get("location"):
        lines.append(f"Where: {str(event['location'])[:160]}")
    if found["people"]:
        lines.append("With: " + ", ".join(p["name"] + (f" ({p['relation']})" if p.get("relation") else "") for p in found["people"]) + ".")
    if found["last_time"]:
        lines.append(f"Last time: {datetime.fromisoformat(found['last_time']):%a %-d %b}.")
    if found["tasks"]:
        lines.append("Still open:")
        lines += [f"- {t['task']}" + (f" (due {t['due']})" if t.get("due") else "") for t in found["tasks"]]
    if found["notes"]:
        lines.append("From your notes:")
        lines += [f"- {n['title']}: {n['says']}" if n["says"] else f"- {n['title']}" for n in found["notes"]]
    about = [p for p in found["people"] if p.get("notes")]
    if about:
        lines.append("About them:")
        lines += [f"- {p['name']}: {p['notes']}" for p in about[:4]]
    return "\n".join(lines)


def check(siris: "SirisAI", now: datetime | None = None) -> list[str]:
    """Raise the card for each meeting starting soon. Returns the meetings a card went up for."""
    minutes = siris.settings.meeting_prep_minutes
    if minutes <= 0 or getattr(siris, "calendar", None) is None or siris.second_brain is None:
        return []
    now = now or datetime.now(UTC)
    done = {k: v for k, v in (siris.state.get(DONE_KEY) or {}).items() if datetime.fromisoformat(v) > now - timedelta(days=1)}
    raised = []
    for event in siris.calendar.events_between(now, now + timedelta(minutes=minutes)):
        start, end = _when(event.get("start")), _when(event.get("end"))
        if start is None or not now <= start <= now + timedelta(minutes=minutes) or (end and end - start > LONGEST):
            continue
        title = (event.get("summary") or "").strip()
        key = f"{SOURCE}:{start.astimezone(UTC):%Y%m%dT%H%M}:{title.lower()[:60]}"
        if not title or key in done:
            continue
        done[key] = start.isoformat()
        found = gather(siris, event)
        if not (found["notes"] or found["tasks"] or any(p.get("notes") for p in found["people"])):
            continue   # nothing you don't already know
        local = start.astimezone(clock.get_zone(siris.settings.timezone))
        siris.attention.raise_item(key, "notice", f"{title} at {local:%-I:%M %p}".replace("AM", "am").replace("PM", "pm"),
                                   source=SOURCE, severity="info", body=page(event, found))
        raised.append(title)
    siris.state.set(DONE_KEY, done)
    for item in siris.attention.list():   # yesterday's prep is no use today
        if item["source"] == SOURCE and item["key"] in done and datetime.fromisoformat(done[item["key"]]) < now - timedelta(hours=2):
            siris.attention.close(item["id"], "done", "The meeting's over")
    return raised
