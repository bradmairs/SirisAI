"""Technical learning from a meeting, filed in Siris (SirisAI 4.40, for SirisOS 12.17's meeting minutes).

SirisOS sends a meeting's transcript and its minutes. SirisAI:

1. reads the transcript a section at a time for **technical learning** worth keeping: design rules and limits,
   standards and what they require, methods and tricks, lessons learned, product and material notes, authority
   requirements, rules of thumb. Not who's doing what by when, the programme, fees or anything personal, and never
   client-confidential specifics: each piece is written so it stands on its own, generalised;
2. puts repeats together;
3. for each, searches Siris for the notes it might belong in and asks the model to pick one, or a new title;
4. files them with the engine's learn (an existing note gets a dated update; a new one is made), tagged
   meeting-learning, with where it came from.

Returns what was filed: [{topic, learning, note, action: "updated"|"created", path}].

4.43 (Brad, after the first real meeting): the learning went into notes it had nothing to do with ("GVW Dashboard – History",
"Digital Presence & Downtime Protocol", "Diving Works"), several "learnings" were really actions ("Investigate...", "Conduct a
hydraulic check..."), and minuting the same meeting twice could file it twice. Now:
- an existing note is only offered if it's a knowledge note (not a History log, a generated topic page, a software or home
  project, a person, a daily note or the inbox) AND its title shares a real subject word with the learning; otherwise the
  learning gets a new note of its own subject;
- anything that reads as an action or this project's own decision is dropped;
- a meeting's learning is filed once: the same meeting again skips what it already filed.
"""

from __future__ import annotations

import json
import logging
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

SECTION_CHARS = 9000
MAX_LEARNINGS = 12

FIND = """You keep an engineer's knowledge base (civil and water engineering in Australia). Below are a meeting's minutes and one
section of its transcript. List the technical learning worth keeping from THIS section: design rules and limits, what standards or
authorities require (with the clause or number when said), methods and tricks that worked, lessons learned from past jobs,
product and material notes, rules of thumb, calculations and their results as a method.
Leave out: who is doing what or by when, actions and next steps (never write "Investigate...", "Conduct...", "Update the design...",
"Consider..."), this project's own decisions, the programme, fees, people's opinions of each other, and project, site or client names.
Write each as a fact or rule that stands on its own, generalised (e.g. "A diesel standby generator typically takes 30 to 60 seconds
to start and switch over after mains power is lost." not "On this job we will install a generator").
If there's nothing technical worth keeping, return an empty list.
Answer with JSON only: {"learnings": [{"topic": "short subject, like a note title", "learning": "one to three sentences"}]}"""

PLACE = """You file pieces of technical learning into an engineer's Obsidian knowledge base. For each piece (numbered), choose
the existing note it belongs in from its candidates (only if the note is clearly about the same subject), or give a new note
title (short, the subject, Title Case, no dates or project names). Several pieces may go to the same note.
Answer with JSON only: {"placements": [{"n": 1, "note": "exact existing title or null", "new_title": "title if note is null"}]}"""


def _json(text: str) -> dict[str, Any]:
    text = (text or "").strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        out = json.loads(text)
    except ValueError:
        m = re.search(r"\{.*\}", text, re.S)
        out = json.loads(m.group(0)) if m else {}
    return out if isinstance(out, dict) else {}


def sections(transcript: str, size: int = SECTION_CHARS) -> list[str]:
    out, cur = [], ""
    for line in transcript.split("\n"):
        if cur and len(cur) + len(line) + 1 > size:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n{line}" if cur else line[:size]
    if cur.strip():
        out.append(cur)
    return out[:20]


ACTION_START = re.compile(r"(?:investigate|conduct|update|consider|check|discuss|confirm|review|share|send|provide|ensure|look into|"
                          r"follow up|arrange|organise|organize|prepare|schedule|ask|contact|liaise|engage|undertake|carry out)\b", re.I)
PROJECT_WORDS = re.compile(r"\b(?:this (?:project|site|job)|the (?:basis of design|high[- ]level zone|northern system|site)|on site|we will|we'll)\b", re.I)


def is_learning(item: dict[str, str]) -> bool:
    """A fact or rule worth keeping, not an action or this project's own decision."""
    text = item["learning"].strip()
    return not ACTION_START.match(text) and not ACTION_START.match(item["topic"].strip()) and not PROJECT_WORDS.search(text)


# Notes that are never the home for engineering learning, whatever the search says.
NOT_KNOWLEDGE_PATHS = ("04-Archive/", "01-Projects/", "People/", "00-Inbox/", "Daily/", "Journal/", "Templates/")
NOT_KNOWLEDGE_TAGS = {"topic-page", "history", "protocol", "person", "daily", "review", "weekly-review", "monthly-review",
                      "health", "habits", "mental-health", "routine", "recipe"}   # 4.64: generator talk went on the "Downtime" note about rest
GENERIC = frozenset("""and the for with from into of on in to a an or by at its design designs designing standard standards
guideline guidelines check checks assessment assessments risk risks type types general notes note engineering management
requirement requirements consideration considerations works work project projects system systems process option options
time times use using""".split())


def _stems(text: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[a-z]+", text.lower()) if len(w) > 2 and w not in GENERIC}


def fits(hit: dict[str, Any], item: dict[str, str]) -> bool:
    """4.43: whether a search result could really be this learning's note."""
    path, title = str(hit.get("path") or ""), str(hit.get("title") or "")
    tags = {str(t).lower() for t in hit.get("tags") or []}
    if path.startswith(NOT_KNOWLEDGE_PATHS) or title.endswith("History") or tags & NOT_KNOWLEDGE_TAGS or hit.get("type") in ("project", "person", "daily"):
        return False
    return bool(_stems(title) & _stems(f"{item['topic']} {item['learning']}"))


def _key(topic: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", topic.lower()).strip()


async def find_learning(siris: "SirisAI", minutes: str, transcript: str) -> list[dict[str, str]]:
    found: dict[str, dict[str, str]] = {}
    for part in sections(transcript) or [""]:
        reply = await siris.llm.generate([
            {"role": "system", "content": FIND},
            {"role": "user", "content": f"Minutes:\n{minutes[:6000]}\n\nTranscript section:\n{part}"},
        ], format="json")
        for item in _json(reply.text).get("learnings") or []:
            if not isinstance(item, dict):
                continue
            topic, learning = str(item.get("topic") or "").strip()[:120], str(item.get("learning") or "").strip()[:1200]
            if len(topic) < 3 or len(learning) < 20 or not is_learning({"topic": topic, "learning": learning}):
                continue
            k = _key(topic)
            if k in found:  # the same subject again: keep both sentences
                if learning not in found[k]["learning"]:
                    found[k]["learning"] = f"{found[k]['learning']} {learning}"[:2000]
            else:
                found[k] = {"topic": topic, "learning": learning}
    return list(found.values())[:MAX_LEARNINGS]


async def place(siris: "SirisAI", learnings: list[dict[str, str]]) -> list[str]:
    """The note each piece goes in: an existing title, or a new one."""
    brain = siris.second_brain
    candidates: list[list[str]] = []
    for item in learnings:
        try:
            hits = brain.search(f"{item['topic']} {item['learning'][:200]}", limit=8)
        except Exception:  # noqa: BLE001
            hits = []
        candidates.append([h["title"] for h in hits if h.get("title") and fits(h, item)][:5])
    listing = "\n".join(f"{i}. {x['topic']}: {x['learning'][:300]}\n   candidates: {'; '.join(c) or '(none)'}"
                        for i, (x, c) in enumerate(zip(learnings, candidates), 1))
    reply = await siris.llm.generate([{"role": "system", "content": PLACE}, {"role": "user", "content": listing}], format="json")
    picks = {int(p.get("n") or 0): p for p in _json(reply.text).get("placements") or [] if isinstance(p, dict)}
    out = []
    for i, (item, cands) in enumerate(zip(learnings, candidates), 1):
        p = picks.get(i) or {}
        note = str(p.get("note") or "").strip()
        if note and note in cands:  # only a note that's really there
            out.append(note)
        else:
            out.append((str(p.get("new_title") or "").strip() or item["topic"])[:120])
    return out


FILED_KEY = "meeting_learning_filed"   # {meeting key: [learning keys]}: a meeting minuted twice files once


def _meeting_key(title: str, date: str) -> str:
    return f"{_key(title)}|{date}"


async def learn(siris: "SirisAI", title: str, date: str, project: str, minutes: str, transcript: str) -> dict[str, Any]:
    if siris.second_brain is None:
        raise RuntimeError("Siris (the second brain) isn't set up here.")
    learnings = await find_learning(siris, minutes, transcript)
    filed_before: dict[str, list[str]] = dict(siris.state.get(FILED_KEY) or {})
    done = filed_before.get(_meeting_key(title, date), [])
    fresh = [x for x in learnings if _key(x["topic"]) not in done and not any(_alike_text(x["learning"], d) for d in done)]
    skipped = len(learnings) - len(fresh)
    learnings = fresh
    if not learnings:
        return {"filed": [], "skipped": skipped}
    notes = await place(siris, learnings)
    source = f"meeting: {title}{f' ({date})' if date else ''}"
    items = [{"title": note, "content": f"{x['learning']}\n\nFrom the meeting \"{title}\"{f' on {date}' if date else ''}.",
              "tags": ["meeting-learning", "engineering"], "source": source, "type": "auto"} for x, note in zip(learnings, notes)]
    import asyncio

    results = await asyncio.to_thread(siris.second_brain.learn, items)
    filed = []
    for x, note, r in zip(learnings, notes, results or []):
        filed.append({"topic": x["topic"], "learning": x["learning"], "note": (r or {}).get("title") or note,
                      "action": (r or {}).get("action") or "created", "path": (r or {}).get("path") or ""})
    filed_before[_meeting_key(title, date)] = [*done, *(_key(x["topic"]) for x in learnings), *(x["learning"][:200] for x in learnings)][-400:]
    siris.state.set(FILED_KEY, dict(list(filed_before.items())[-200:]))
    return {"filed": filed, "skipped": skipped}


def _alike_text(a: str, b: str) -> bool:
    wa, wb = _stems(a), _stems(b)
    return bool(wa) and bool(wb) and len(wa & wb) / min(len(wa), len(wb)) >= 0.8
