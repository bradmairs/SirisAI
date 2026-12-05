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
Leave out: who is doing what or by when, the programme, fees, people's opinions of each other, and project or client names.
Write each so it stands on its own, generalised (e.g. "Sewage rising mains need sewage-type air valves..." not "On this job we...").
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
            if len(topic) < 3 or len(learning) < 20:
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
            hits = brain.search(f"{item['topic']} {item['learning'][:200]}", limit=5)
        except Exception:  # noqa: BLE001
            hits = []
        candidates.append([h["title"] for h in hits if h.get("title")])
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


async def learn(siris: "SirisAI", title: str, date: str, project: str, minutes: str, transcript: str) -> dict[str, Any]:
    if siris.second_brain is None:
        raise RuntimeError("Siris (the second brain) isn't set up here.")
    learnings = await find_learning(siris, minutes, transcript)
    if not learnings:
        return {"filed": [], "skipped": 0}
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
    return {"filed": filed, "skipped": 0}
