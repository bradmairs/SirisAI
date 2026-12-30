"""Work decisions and advice already written in his Siris notes, for the register (NEXT_VERSION).

The notes in Work, what people advised (their notes in People), and the Decision Log's work decisions are read again when
they change, with the chats that have gone quiet. No model is involved: only plain wording counts ("Advice from Sam at the
council on 12/10/2026, ...", "Decided to ...", a line under a Decisions heading), so a draft is always his note's own
words. What a note only implies is missed rather than guessed.

Left out: pages Siris writes from other notes (topic pages, summaries, project pages), general guidance ("it's recommended
to ..."), chartership drafts, and notes made from the register's own spreadsheet. A thing two notes say is drafted once
(app/register/drafts.py), and so is one already drafted from a chat, completed or declined.
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.register import drafts

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

READ_KEY = "work_register_notes"   # {path: hash of the note when it was read}
SETTLE_SECONDS = 1800   # a note still being written is left until it's been quiet this long
MAX_TEXT = 900
PROJECTS = "Work/GVW/Projects/"
LOG = "Decision Log"

_MONTHS = "january february march april may june july august september october november december".split()
_DATES = (re.compile(r"\b(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})\b"), re.compile(r"\b(?P<d>\d{1,2})/(?P<m>\d{1,2})/(?P<y>\d{4})\b"),
          re.compile(r"\b(?P<d>\d{1,2})(?:st|nd|rd|th)? (?P<m>(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*) (?P<y>\d{4})\b", re.I))
_NAME = r"(?P<who>[A-Z][\w'-]*(?: [A-Z][\w'-]*){0,3})"
_AT = r"(?: (?:at|from|of) (?:the )?(?P<company>[A-Z][\w&'-]*(?: [A-Z][\w&'-]*){0,3}))?"
_ADVICE_FROM = re.compile(rf"\badvice (?:on [^.:]{{3,60}} )?from (?:the )?{_NAME}{_AT}")
_ADVICE_FROM_ANY = re.compile(r"^(?:based on |some more |more |further )?advice (?:on [^.:]{3,60} )?from (?:the |a |our )?(?P<who>[a-z][a-z ]{2,30}?)(?= on |[,:(]|$)", re.I)
_SAID = re.compile(rf"(?:^|[.;,] |\bthat )(?:the )?(?:{_NAME}{_AT}|(?P<they>[Hh]e|[Ss]he|[Tt]hey|council|client|contractor|consultant|designer)) "
                   r"(?:has |have |had |also |would |wouldn't |would not |doesn't |does not )*(?:advised|advises|recommend(?:ed|s)?|suggested|told (?:me|us))\b")
_ON_PERSON = re.compile(r"^(?:advised|recommended|suggested|told (?:me|us))\b", re.I)
_ADVICE_HEAD = re.compile(r"\b(?P<who>[A-Z][\w-]+(?: [A-Z][\w-]+)?)['\u2019]s advice\b")
_DECIDED_LABEL = re.compile(r"^(?:decided|decision)\s*:\s*(?=\S)", re.I)
_DECIDED = re.compile(r"^(?:(?:we|I|we've|I've|it was|it's been|[A-Z][\w-]+(?: [A-Z][\w-]+)?)(?: have| has| had| all)? )?(?:decided|agreed|chose|opted) (?:to|on|that|not to|against)\b"
                      r"|^(?:we're|we are|I'm) going with\b|^go with\b|[.!?)] (?:We|I|Go|We're|We've|It was) ?(?:have |are )?(?:decided to|decided on|agreed to|with|going with) ", re.I)
_DECISIONS_HEAD = re.compile(r"^(?:key )?decisions?(?: made)?$", re.I)
_COMPANY = re.compile(r"\b(?:Pty|Ltd|Limited|Pipes?|Water|Council|Group|Consulting|Consultants|Engineers|Engineering|Civil|Contractors|Constructions?|Surveys?|Authority|Services|Supplies)\b")
_PRONOUNS = {"i", "he", "she", "they", "we", "it", "this"}
_NOBODY = re.compile(r"(?:\w+'s|This|These|That|Those|There|What|Which|As|Is|Are|Was|Were|If|When|Where|Not|Also|Usually|Generally|Often|Typically|Always|Never)\b(?: |$)")   # "It's recommended to ..."
_HIS_OWN = re.compile(r"\b(?:I|[Ww]e)(?:'d| would)? (?:recommend|suggest|advise)")   # what he proposed, not what he was told
_AT_FIRST = re.compile(r"^(?:At|From) (?:the )?(?P<company>[A-Z][\w&'-]*(?: [A-Z][\w&'-]*){0,2}), ")
_PLACEHOLDER = re.compile(r"\bto be (?:written|confirmed later)\b|\bstill to\b|\bif (?:we|I|you)\b", re.I)
_FROM_REGISTER = re.compile(r"(?:decisions?|register)[^\"\n]*\.xls", re.I)
_NOT_JOBS = re.compile(r"\b(?:CPEng|chartership|competenc\w+)\b", re.I)


@dataclass
class Note:
    title: str
    path: str
    body: str
    created: str = ""
    tags: str = ""
    source: str = ""


@dataclass
class Found:
    kind: str
    text: str
    quote: str
    noted: str   # the day the note, or that update of it, was written
    details: dict[str, str] = field(default_factory=dict)


def parse(title: str, path: str, raw: str) -> Note:
    head, body = "", raw
    if raw.startswith("---\n") and "\n---" in raw[4:]:
        head, body = raw[4:].split("\n---", 1)

    def meta(key: str) -> str:
        m = re.search(rf"^{key}:(.*)$", head, re.M)
        return m.group(1).strip() if m else ""
    body = re.sub(r"<!-- siris:([\w-]+) -->.*?<!-- /siris:\1 -->", "", body, flags=re.S)   # what Siris wrote from other notes
    body = re.sub(r"```.*?(?:```|\Z)", "", body, flags=re.S)
    return Note(title, path, body, meta("created")[:10], meta("tags"), meta("source"))


def readable(line: str) -> str:
    line = re.sub(r"!\[\[.*?\]\]|!\[.*?\]\(.*?\)", "", line)
    line = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", line)
    line = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", line)
    line = re.sub(r"^\s*(?:>\s*)*(?:[-*+]|\d+[.)])?\s*(?:\[[ xX]\]\s*)?", "", line)
    return re.sub(r"\*\*|__|(?<!\w)[*_](?=\S)|(?<=\S)[*_](?!\w)|</?u>", "", line).replace("\u2019", "'").strip()


def written_day(text: str) -> str:
    """The one full date in a line, day first; "" with none, or with two."""
    found = set()
    for pattern in _DATES:
        for m in pattern.finditer(text):
            month = m["m"] if m["m"].isdigit() else next((i for i, name in enumerate(_MONTHS, 1) if name.startswith(m["m"].lower()[:3])), 0)
            try:
                found.add(date(int(m["y"]), int(month), int(m["d"])).isoformat())
            except ValueError:
                continue
    return found.pop() if len(found) == 1 else ""


def _following(lines: list[str], i: int) -> str:
    """What an opening line ("Advice from Sam:") leads to: the list, quote or paragraph under it."""
    out: list[str] = []
    for line in lines[i + 1:]:
        text = readable(line)
        if line.lstrip().startswith("#") or line.strip() == "---" or text.startswith("Source:"):
            break
        if not line.strip():
            if out:
                break
            continue
        if text:
            out.append(text if text[-1] in ".:;!?\"" else f"{text};")
        if sum(map(len, out)) > MAX_TEXT:
            break
    return _short(" ".join(out).rstrip(";"))


def _short(text: str) -> str:
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT].rsplit(" ", 1)[0] + "\u2026"


def _who(m: re.Match[str], people: dict[str, str]) -> dict[str, str]:
    groups = m.groupdict()
    who, company = (groups.get("who") or "").strip(), (groups.get("company") or "").strip()
    who = "" if who.lower() in _PRONOUNS else who   # who "he" is isn't said
    if who.lower() in people:
        return {"person": people[who.lower()], "company": company}
    if who and _COMPANY.search(who) and not company:
        return {"company": who}
    return {"person": who, "company": company}


def find(note: Note, projects: list[str], people: dict[str, str]) -> list[Found]:
    """The decisions and advice a note writes down."""
    if "topic-page" in note.tags or _FROM_REGISTER.search(note.source) or _NOT_JOBS.search(note.title):
        return []
    from app.register import notice

    work, person = note.path.startswith("Work/"), note.path.startswith("People/")
    out: list[Found] = []
    noted, section, skip = note.created, "", False
    lines = note.body.splitlines()

    def keep(kind: str, text: str, quote: str, **details: str) -> None:
        text, quote = _short(text), _short(quote)
        if len(text.split()) < 4 or text.endswith("?") or _PLACEHOLDER.search(text):
            return
        project = note.title if note.path.startswith(PROJECTS) else notice._project(quote, projects)
        if not work and not (notice.about_work(quote, projects) or any(p in quote for p in projects)):
            return
        topic = note.title if kind == "advice" and work and project != note.title else ""
        out.append(Found(kind, text, quote, noted, {k: v for k, v in {"project": project, "topic": topic, "date": written_day(quote), **details}.items() if v}))

    for i, raw in enumerate(lines):
        head = re.match(r"^#{1,6}\s+(.*)$", raw)
        if head:
            section = readable(head.group(1))
            skip = section.lower() in ("connections", "related", "sources")
            if day := re.match(r"\d{4}-\d{2}-\d{2}\b", section):
                noted = day.group(0)
            if (m := _ADVICE_HEAD.search(section)) and (body := _section(lines, i)):
                details = _who(m, people)
                if full := re.search(rf"\b{re.escape(m['who'])} [A-Z][\w'-]+", body):   # "Sam's advice", then "Talking to Sam Tester"
                    details["person"] = full.group(0)
                keep("advice", body, f"{section}: {body}", **details)
                skip = True   # all of it is that advice
            continue
        text = readable(raw)
        if skip or not text or raw.lstrip().startswith("|") or text.startswith("Source:"):
            continue
        if note.title == LOG:
            if m := re.match(r"(\d{4}-\d{2}-\d{2})\s+(.+)", text):
                noted = m.group(1)
                said = re.split(r"\s*(?:Why|Source):", m.group(2))[0].strip()
                keep("decision", said, text, date=noted)
            continue
        advice = _ADVICE_FROM.search(text) or _ADVICE_FROM.search(text[:1].lower() + text[1:]) or _ADVICE_FROM_ANY.search(text)
        if not advice and not _HIS_OWN.search(text) and (told := _SAID.search(text)) and not _NOBODY.match(told["who"] or ""):
            advice = told
        if advice or person and _ON_PERSON.search(text):
            more = _following(lines, i) if text.endswith(":") else ""
            if text.endswith(":") and not more:
                continue
            details = _who(advice, people) if advice else {"person": note.title}
            if (at := _AT_FIRST.match(text)) and not details.get("company"):
                details["company"] = at["company"]
            keep("advice", more or text, f"{text} {more}".strip(), **details)
        elif _DECIDED_LABEL.search(text):
            keep("decision", _DECIDED_LABEL.sub("", text), text)
        elif _DECIDED.search(text) or _DECISIONS_HEAD.match(section) and re.match(r"\s*[-*]", raw):
            keep("decision", text, text)
    return out


def _section(lines: list[str], i: int) -> str:
    said = []
    for line in lines[i + 1:]:
        if line.lstrip().startswith("#"):
            break
        if text := readable(line):
            said.append(text if text[-1] in ".:;!?\"" else f"{text};")
    return _short(" ".join(said).rstrip(";"))


def read(siris: "SirisAI") -> int:
    """Draft what's new in the notes that changed. Returns how many."""
    from app.register import notice

    brain = siris.second_brain
    if brain is None or not notice.on(siris) or not isinstance(getattr(brain, "path", None), Path):
        return 0
    try:
        every = brain.list_notes()
    except Exception:  # noqa: BLE001 - an older engine, or the vault being synced: next time
        logger.info("Couldn't list the notes for the register", exc_info=True)
        return 0
    projects = [n["title"] for n in every if str(n.get("path") or "").startswith(PROJECTS)]
    people = {name.lower(): n["title"] for n in every if str(n.get("path") or "").startswith("People/") for name in (n["title"], *(n.get("aliases") or []))}
    before: dict[str, Any] = dict(siris.state.get(READ_KEY) or {})
    seen: dict[str, Any] = {}
    added = 0
    for n in every:
        path = str(n.get("path") or "")
        if not (path.startswith(("Work/", "People/")) or n["title"] == LOG):
            continue
        try:
            file = brain.path / path
            raw = file.read_text(encoding="utf-8")
            digest = hashlib.sha256(raw.encode()).hexdigest()[:16]
            if digest == before.get(path):
                seen[path] = digest
                continue
            if time.time() - file.stat().st_mtime < SETTLE_SECONDS:
                if path in before:
                    seen[path] = before[path]
                continue
            for x in find(parse(n["title"], path, raw), projects, people):
                source = {"type": "note", "label": f"Your note, {n['title']}", "date": x.noted, "ref": n["title"]}
                added += drafts.add(siris, x.kind, {**x.details, drafts.KINDS[x.kind][0]: x.text}, x.quote, source) is not None
            seen[path] = digest
        except Exception:  # noqa: BLE001 - one note mustn't stop the rest
            logger.exception("Reading a note for the register failed")
    if seen != before:
        siris.state.set(READ_KEY, seen)
    return added
