"""Said another way (NEXT_VERSION).

SirisAI answers hundreds of everyday questions by itself, each in the few wordings its code knows. "How toasty is the
study?" is one of them in other words, and it used to go to the model with twenty tools, which is slow and sometimes
wrong. Here the code works out which known questions it could be, filling rooms, people and days in only from what was
said, and the model on this machine picks a number from that short list, or 0. It never writes the question itself, so
the worst it can do is pick a neighbour of the right one.

- Names, numbers and days that were said must all be in the question picked. "Not", "if", "every" and the like aren't
  tried at all: those change what's meant.
- A question is answered straight away. Something that does anything is asked about first ("Do you mean ...?").
- What was picked is kept, with the room, person or day left open, so next time no model is needed. "That's wrong"
  forgets it, and the checks page lists them all.
- It's only used once the model has passed a test on this machine (`exam`): the first night, again when the model or
  the questions change, and from the checks page.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.cortex.wordings import lines

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

KEY = "reworded"            # {said with its names left open: {said, means, at, times}}
NOT_KEY = "reworded:not"    # {plain words: when}: asked, and it was none of them
ASKED_KEY = "reworded:asked"   # {conversation: {said, means, at}}: waiting for a yes
EXAM_KEY = "reworded:exam"
MOST, KEEP_NOT = 300, timedelta(days=14)
SHOWN = 12                  # questions the model chooses from
WAIT = 6.0                  # seconds; after that the ordinary way is no slower
EXAMPLES = Path(__file__).resolve().parents[2] / "evals" / "rewordings.jsonl"
# To pass: hardly ever a wrong one, and right often enough to be worth the wait.
WRONG_AT_MOST, RIGHT_AT_LEAST, SLOWEST_MS = 0.05, 0.5, 3000

_DAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
_WHEN = re.compile(rf"\b(?:(?:on|for|by) )?(?P<w>last night|(?:tomorrow|yesterday)(?: morning| afternoon| evening| night)?|today|tonight|this (?:morning|afternoon|evening|week|weekend|month|year|{_DAY})|"
                   rf"(?:next|last) (?:week|weekend|month|year|{_DAY})|{_DAY})\b", re.I)
_PAST = re.compile(rf"^(?:last|yesterday|today|this (?:week|weekend|month|year|morning|afternoon)|{_DAY})", re.I)
_AHEAD = re.compile(rf"^(?:tomorrow|tonight|today|next|this|{_DAY})", re.I)
_NOW = re.compile(r"\b(?:right now|at the moment|currently|now|just now|at present)\b", re.I)
_TURNS = re.compile(r"\b(?:not|never|no longer|without|except|apart from|besides|other than|but|if|unless|until|till|every|each|always|before|after|because|than|instead|and|or|then|"
                    r"don'?t|doesn'?t|didn'?t|isn'?t|aren'?t|wasn'?t|won'?t|can'?t|haven'?t|hasn'?t|shouldn'?t|stop|cancel|delete|remove|unlock|disarm|open up)\b", re.I)
_MAKES = re.compile(r"^(?:please )?(?:write|explain|tell me (?:a|about how)|why|draft|translate|summari[sz]e (?:the|this)|compare|remember|remind|note|add|set|send|text|email|call|search|google|look up|look into|find out|imagine|suppose|define|describe|"
                    r"i (?:think|like|love|hate|bought|got|went|paid|had|saw)|we (?:went|had|got|bought|saw))\b", re.I)
_ABOUT = re.compile(r"\b(?:in|at|from|near|about|with|on|for|of|by|to) (?:(?:the|my|our|a|an|some) )?(?P<x>[a-z0-9][a-z0-9'\-]*)", re.I)
_ANYWHERE = frozenset("here there house home place moment now me us it this that them day days all everything anything something someone anyone morning afternoon evening night week weekend month year time "
                      "be do go get have know see make take wear bring look like hear eat watch today tonight tomorrow yesterday last next what which who whom how good bad much many most "
                      "outside inside people person mates friends plan plans work far going later soon".split())
_SMALL = frozenset("the a an my our your me i we us it is are was were be been am to in on of for and or at do does did has have had can could will would should there this that with any some much many "
                   "what what's whats how how's when when's where where's who who's which so just please siris hey ok okay up out about get got going go".split())
# Words that mean the same here, for finding which questions are near when there's no embedding model.
_SAME = {w: g[0] for g in (row.split() for row in (
    "temperature warm hot cold toasty chilly freezing degrees heat cool", "rain wet raining pouring umbrella brolly showers", "weather forecast outlook conditions out", "windy wind gale blowing breezy gusty", "uv sunscreen sunburn burnt burn sunburnt", "washing laundry clothes load", "spend spent blow blew cost splash drop dropped fork",
    "sleep slept kip shut-eye rest asleep", "steps walk walked walking", "bills bill invoices owing owe", "calendar schedule diary agenda appointments booked meeting meetings", "parcel parcels package packages delivery deliveries post",
    "tasks task to-do todo jobs chores", "email emails inbox mail messages", "internet net connection broadband", "power electricity juice energy watts", "devices gadgets connected", "missed miss fill", "lights light lamps lamp", "home around", "bin bins rubbish recycling trash garbage",
    "dinner tea supper eating", "empty unoccupied nobody", "server box machine", "weigh weight kilos heavy lighter heavier", "gym workout workouts train training lift lifting exercise", "money cash dollars budget", "playing song track music tune",
    "watch film movie telly tv show", "locked lock secure shut", "broken wrong failed errors problems stuffed dodgy", "warmest hottest warmer", "coldest coolest colder", "left leave leaving running", "park parked car", "alarm wake alarms", "shopping supermarket shops grocery", "overdue behind late", "sunset dark dusk", "sunrise dawn")) for w in g}


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^\w' \-]+", " ", (text or "").replace("\u2019", "'").lower()).split())


@dataclass
class Said:
    text: str                       # as said, plain
    open: str                       # with its names and day left open
    slots: dict[str, str] = field(default_factory=dict)
    names: list[str] = field(default_factory=list)   # every name that was in it


def _names(siris: "SirisAI") -> dict[str, list[str]]:
    """{slot: the names this house has}, the longest first."""
    from app.cortex import clarify, house_history

    states = clarify.states(siris)
    rooms = [r.lower() for r in house_history.rooms(siris)]
    people = {n for s in states if s["entity_id"].startswith("person.") for full in [clarify.label(s).lower()] for n in (full, full.split()[0])}
    things = [clarify.label(s).lower() for s in states if s["entity_id"].split(".", 1)[0] in ("light", "switch", "fan", "climate", "media_player")]
    return {k: sorted({n for n in v if len(n) > 1}, key=lambda n: -len(n)) for k, v in (("room", rooms), ("thing", [t for t in things if t not in rooms]), ("person", list(people)))}


def heard(siris: "SirisAI", text: str) -> Said | None:
    """What was said, with its names and its day found; None when it isn't one to try."""
    text = _plain(_NOW.sub(" ", text))
    if not 2 <= len(text.split()) <= 16 or len(text) > 110 or _TURNS.search(text) or _MAKES.match(text):
        return None
    whens = list(_WHEN.finditer(text))
    if len(whens) > 1:
        return None
    out = Said(text, text)
    try:
        known = _names(siris)
    except Exception:  # noqa: BLE001 - Home Assistant is away: the questions with no names still do
        known = {}
    for slot in ("thing", "room", "person"):
        for name in known.get(slot, []):
            if re.search(rf"\b{re.escape(name)}\b", out.open):
                out.names.append(name)
                if slot in out.slots:
                    return None   # two of them: which is which matters
                out.slots[slot] = name
                out.open = re.sub(rf"\b{re.escape(name)}\b", f"{{{slot}}}", out.open)
    if whens:
        when = whens[0].group("w").lower()
        out.slots["when"] = when
        out.open = re.sub(rf"\b{re.escape(when)}\b", "{when}", out.open)
    return out


def _filled(line: str, said: Said) -> str | None:
    """The question with what was said put in; None when it needs something that wasn't said, or leaves something out."""
    when = said.slots.get("when")
    if "{day}" in line:
        if when is None or not _AHEAD.match(when):
            return None
        line = line.replace("{day}", when)
    elif "{past}" in line:
        if when is None or not _PAST.match(when):
            return None
        line = line.replace("{past}", when)
    if "{on}" in line:
        m = re.search(r"\b(?:on|for|at) (?:the |my )?(?P<on>[a-z][a-z' ]*?)(?= \{when\}|$)", said.open)
        if m is None or m.group("on") in _ANYWHERE:
            return None
        line = line.replace("{on}", m.group("on"))
    for slot in ("room", "person", "thing"):
        if f"{{{slot}}}" in line:
            if slot not in said.slots:
                return None
            line = line.replace(f"{{{slot}}}", said.slots[slot])
    words = set(re.findall(r"[a-z0-9']+", line.lower()))
    if when is not None and when not in line.lower():
        return None
    if any(n not in line.lower() for n in said.names) or any(d not in words for d in re.findall(r"\d+", said.text)):
        return None
    for m in _ABOUT.finditer(said.text):   # "in Paris", "about the boat": a thing of its own that it would leave out
        x = m.group("x").lower().removesuffix("'s")
        if x not in _ANYWHERE and not (when and x in when) and x not in words and _SAME.get(x) not in {_SAME.get(w, w) for w in words}:
            return None
    return line


# ---- which ones it could be ----

def _stems(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9{}\-]+", text.lower().replace("'s", "").replace("'", "")):
        if w not in _SMALL:
            w = _SAME.get(w, w)
            out.add(w[:-1] if len(w) > 3 and w.endswith("s") else w)
    return out


_SHOW = {"{room}": "kitchen", "{person}": "Sam", "{thing}": "lamp", "{day}": "tomorrow", "{past}": "yesterday", "{when}": "tomorrow", "{on}": "groceries"}


def _shown(text: str) -> str:
    for slot, word in _SHOW.items():
        text = text.replace(slot, word)
    return text.lstrip("!")


class _Library:
    """The questions, and their embeddings once they've been worked out (in the background: nobody waits for them)."""

    def __init__(self) -> None:
        self.lines = lines()
        self.stems = [_stems(line) for line in self.lines]
        count: dict[str, int] = {}
        for s in self.stems:
            for w in s:
                count[w] = count.get(w, 0) + 1
        self.rare = {w: math.log(1 + len(self.lines) / n) for w, n in count.items()}
        self.vectors: list[list[float]] = []
        self._model = ""
        self._busy = threading.Lock()

    def learn(self, embedder: Any) -> bool:
        """Work out the embeddings, unless that's done or under way."""
        model = str(getattr(embedder, "model", "?"))
        if self.vectors and self._model == model:
            return True
        if not self._busy.acquire(blocking=False):
            return False
        try:
            found = embedder.embed_many([_shown(line) for line in self.lines])
            if len(found) == len(self.lines):
                self.vectors, self._model = found, model
        except Exception:  # noqa: BLE001 - by their words, then
            logger.info("Embedding the known questions failed", exc_info=True)
        finally:
            self._busy.release()
        return bool(self.vectors)


_library: _Library | None = None


def _lib() -> _Library:
    global _library
    if _library is None:
        _library = _Library()
    return _library


def near(siris: "SirisAI", said: Said, wait: bool = False) -> list[tuple[str, str]]:
    """[(the question as kept, the question filled in)], the nearest first; [] when nothing's near."""
    from app.llm.embeddings import cosine_similarity

    lib = _lib()
    able = [(i, line, text) for i, line in enumerate(lib.lines) if (text := _filled(line, said)) is not None]
    mine = _stems(said.open.replace("{when}", " "))
    by_words = sorted(((sum(lib.rare.get(w, 0) for w in mine & lib.stems[i]) / (1 + 0.2 * len(lib.stems[i] - mine)), i) for i, _, _ in able), key=lambda p: -p[0])
    worded = [i for s, i in by_words[:SHOWN] if s > 0]
    alike: list[int] = []
    embedder = getattr(siris, "_embedding_client", None)
    if embedder is not None:
        if wait:
            lib.learn(embedder)
        elif not lib.vectors:
            threading.Thread(target=lib.learn, args=(embedder,), daemon=True, name="known-questions").start()
        if lib.vectors:
            try:
                asked = embedder.embed(_shown(said.open))
                alike = [i for _, i in sorted(((cosine_similarity(asked, lib.vectors[i]), i) for i, _, _ in able), key=lambda p: -p[0])[:SHOWN]]
            except Exception:  # noqa: BLE001 - by their words
                logger.info("Comparing by meaning failed", exc_info=True)
    texts = {i: (line, text) for i, line, text in able}
    out: dict[str, tuple[str, str]] = {}   # in turn, so neither way of looking crowds the other out
    for n in range(SHOWN):
        for found in (alike, worded):
            if n < len(found):
                out.setdefault(texts[found[n]][1], texts[found[n]])
    return list(out.values())[:SHOWN]


# ---- the model picks one ----

_ASK = ("You match what someone said to their home assistant with one of its known requests. Reply with the number of the one that asks for the same thing, "
        "so that its answer is exactly what they wanted. If none of them does, or one is only about the same subject, reply 0.")
_SHOTS = [
    ("Said: is it brass monkeys out there\n1. how windy is it\n2. what's the temperature outside\n3. when is sunset", 2),
    ("Said: how do I bleed a radiator\n1. what's the temperature inside\n2. which room is the coldest\n3. make it warmer", 0),
    ("Said: did anything turn up for me in the post\n1. any parcels coming\n2. any new emails\n3. what's on today", 1),
    ("Said: what's the capital of France\n1. what time is it\n2. what's the weather\n3. what can you do", 0),
]
_NUMBER = {"type": "object", "properties": {"number": {"type": "integer"}}, "required": ["number"]}


async def pick(llm: Any, said: str, options: list[str]) -> int | None:
    """Which one (from 0), -1 for none of them, None when it didn't answer properly."""
    messages: list[dict[str, Any]] = [{"role": "system", "content": _ASK}]
    for shot, number in _SHOTS:
        messages += [{"role": "user", "content": shot}, {"role": "assistant", "content": json.dumps({"number": number})}]
    messages.append({"role": "user", "content": "\n".join([f"Said: {said}", *(f"{n}. {o}" for n, o in enumerate(options, 1))])})
    settings: dict[str, Any] = {"temperature": 0, "num_predict": 16}
    if window := getattr(llm, "num_ctx", None):
        settings["num_ctx"] = window   # another size, and Ollama loads the model again
    extra: dict[str, Any] = {"format": _NUMBER, "options": settings}
    if getattr(llm, "think", None):
        extra["think"] = False
    reply = await asyncio.wait_for(llm.generate(messages, **extra), WAIT)
    m = re.search(r"-?\d+", str(reply.text or ""))
    n = int(m.group()) if m else None
    return None if n is None or not 0 <= n <= len(options) else n - 1


# ---- what's been learned ----

def every(siris: "SirisAI") -> list[dict[str, Any]]:
    return sorted((siris.state.get(KEY) or {}).values(), key=lambda r: r["at"], reverse=True)


def keep(siris: "SirisAI", said: Said, line: str, now: datetime | None = None) -> None:
    from app.core import guest, secrets_guard
    from app.learning.stumbles import _yours

    rows = dict(siris.state.get(KEY) or {})
    if not _yours() or guest.is_on(siris) or secrets_guard.redact(said.text) != said.text:
        return
    had = rows.pop(said.open, None) or {}
    rows[said.open] = {"said": said.open, "means": line, "at": (now or datetime.now(UTC)).isoformat(), "times": int(had.get("times") or 0) + 1}
    siris.state.set(KEY, dict(list(rows.items())[-MOST:]))


def forget(siris: "SirisAI", said: str, now: datetime | None = None) -> bool:
    """"That's wrong", or Remove on the checks page. It isn't tried again for a while either."""
    rows = dict(siris.state.get(KEY) or {})
    found = heard(siris, said)
    open_ = next((k for k in (_plain(said), said, found.open if found else "") if k in rows), None)
    if open_ is None:
        return False
    rows.pop(open_)
    siris.state.set(KEY, rows)
    _not(siris, open_, now)
    return True


def _not(siris: "SirisAI", open_: str, now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    kept = {k: at for k, at in (siris.state.get(NOT_KEY) or {}).items() if datetime.fromisoformat(at) > now - KEEP_NOT}
    kept.pop(open_, None)
    siris.state.set(NOT_KEY, dict(list({**kept, open_: now.isoformat()}.items())[-MOST:]))


# ---- a turn ----

@dataclass
class Meant:
    said: Said
    line: str     # as kept: "what's the temperature in the {room}"
    text: str     # filled in
    does: bool
    known: bool   # learned before: no need to ask


def ready(siris: "SirisAI") -> bool:
    exam = siris.state.get(EXAM_KEY) or {}
    return bool(siris.settings.quick_commands and siris.settings.understand_rewordings and exam.get("passed") and exam.get("key") == _exam_key(siris))


def _understood(siris: "SirisAI", text: str, conversation_id: str | None) -> bool:
    from app.cortex import instant, misheard, quick

    found = quick.plan(siris, text, conversation_id)
    if found is not None:
        return not misheard._risky(found) and not any(misheard._risky(o) for o in getattr(found, "options", []))  # noqa: SLF001
    return instant.match(siris, text, conversation_id) is not None


def learned(siris: "SirisAI", text: str, conversation_id: str | None = None) -> Meant | None:
    """A wording picked before."""
    rows = siris.state.get(KEY) or {}
    if not rows or not siris.settings.quick_commands or (said := heard(siris, text)) is None or (row := rows.get(said.open)) is None:
        return None
    filled = _filled(row["means"], said)
    if filled is None or not _understood(siris, filled.lstrip("!"), conversation_id):
        return None
    return Meant(said, row["means"], filled.lstrip("!"), filled.startswith("!"), True)


async def meant(siris: "SirisAI", text: str, conversation_id: str | None = None) -> Meant | None:
    """The known question this is in other words, or None: the model's."""
    from app.core.user_context import get_turn_role
    from app.llm import local

    if (had := await asyncio.to_thread(learned, siris, text, conversation_id)) is not None:
        return had
    if not ready(siris) or get_turn_role() == "self_test" or (llm := local.client(siris)) is None:
        return None
    said = await asyncio.to_thread(heard, siris, text)
    if said is None or said.open in (siris.state.get(NOT_KEY) or {}):
        return None
    options = await asyncio.to_thread(near, siris, said)
    if not options:
        return None
    chosen = await pick(llm, said.text, [t.lstrip("!") for _, t in options])
    if chosen is None:
        return None
    if chosen < 0:
        await asyncio.to_thread(_not, siris, said.open)
        return None
    line, filled = options[chosen]
    if not await asyncio.to_thread(_understood, siris, filled.lstrip("!"), conversation_id):
        return None
    return Meant(said, line, filled.lstrip("!"), line.startswith("!"), False)


def asking(siris: "SirisAI", conversation_id: str, m: Meant, now: datetime | None = None) -> None:
    """Asked "Do you mean ...?": a yes keeps the wording (`agreed`)."""
    kept = dict(list((siris.state.get(ASKED_KEY) or {}).items())[-20:])
    kept[conversation_id] = {"text": m.said.text, "open": m.said.open, "line": m.line, "at": (now or datetime.now(UTC)).isoformat()}
    siris.state.set(ASKED_KEY, kept)


def settled(siris: "SirisAI", conversation_id: str, yes: bool, now: datetime | None = None) -> None:
    """What came of "Do you mean ...?"."""
    kept = dict(siris.state.get(ASKED_KEY) or {})
    asked = kept.pop(conversation_id, None)
    if asked is None:
        return
    siris.state.set(ASKED_KEY, kept)
    now = now or datetime.now(UTC)
    if datetime.fromisoformat(asked["at"]) < now - timedelta(minutes=10):
        return
    if yes:
        keep(siris, Said(asked["text"], asked["open"]), asked["line"], now)
    else:
        _not(siris, asked["open"], now)


# ---- the test it has to pass ----

def _exam_key(siris: "SirisAI") -> str:
    import hashlib

    from app.llm import local

    llm = local.client(siris)
    return f"{getattr(llm, 'model', '')}:{hashlib.sha256(('|'.join(lines()) + _ASK).encode()).hexdigest()[:10]}"


def examples() -> list[dict[str, Any]]:
    return [json.loads(row) for row in EXAMPLES.read_text().splitlines() if row.strip()]


async def exam(siris: "SirisAI", now: datetime | None = None, budget: float = 240.0) -> dict[str, Any]:
    """Ask the model on this machine about wordings with known answers. Nothing is looked up or done."""
    from app.llm import local

    llm = local.client(siris)
    if llm is None:
        return {"passed": False, "tried": 0, "message": "This needs a model on this machine (Ollama)."}
    right, none, wrong, took = 0, [], [], []
    began = time.perf_counter()
    rows = examples()
    failures = 0
    for row in rows:
        if time.perf_counter() - began > budget or failures >= 5:
            break
        said = await asyncio.to_thread(heard, siris, row["say"])
        want = row["means"] if isinstance(row["means"], list) else [row["means"]] if row["means"] else []
        options = await asyncio.to_thread(near, siris, said, True) if said is not None else []
        if not options:
            (none.append(row["say"]) if want else None)
            right += not want
            continue
        start = time.perf_counter()
        try:
            chosen = await pick(llm, said.text, [t.lstrip("!") for _, t in options])   # type: ignore[union-attr]
        except Exception:  # noqa: BLE001 - too slow, or not there
            chosen = None
        took.append((time.perf_counter() - start) * 1000)
        failures += chosen is None
        got = options[chosen][1].lstrip("!") if chosen is not None and chosen >= 0 else None
        if got is None:
            (none.append(row["say"]) if want else None)
            right += not want and chosen is not None
        elif got in want:
            right += 1
        else:
            wrong.append({"said": row["say"], "took_it_as": got})
    tried = right + len(none) + len(wrong)
    typical = round(sorted(took)[len(took) // 2]) if took else 0
    whole = tried == len(rows) and failures < 5
    passed = whole and len(wrong) <= WRONG_AT_MOST * tried and right >= RIGHT_AT_LEAST * tried and typical <= SLOWEST_MS
    result = {"at": (now or datetime.now(UTC)).isoformat(), "key": _exam_key(siris), "model": str(getattr(llm, "model", "")), "passed": passed, "tried": tried, "of": len(rows),
              "right": right, "missed": none[:20], "wrong": wrong[:20], "typical_ms": typical}
    result["message"] = _verdict(result, whole)
    siris.state.set(EXAM_KEY, result)
    return result


def _verdict(r: dict[str, Any], whole: bool) -> str:
    if not whole:
        return f"The model didn't answer properly or was too slow, so this stays off ({r['tried']} of {r['of']} tried)."
    score = f"{r['right']} of {r['tried']} right, {len(r['wrong'])} wrong, {r['typical_ms'] / 1000:.1f} s each"
    return f"On: {score}." if r["passed"] else f"Off: {score}. It has to be nearly never wrong, right at least half the time, and quicker than {SLOWEST_MS // 1000} s."


def nightly(siris: "SirisAI", now: datetime) -> dict[str, Any]:
    """Only when the model or the questions have changed since the last one."""
    from app.core.scheduler import run_on_main_loop

    if (siris.state.get(EXAM_KEY) or {}).get("key") == _exam_key(siris) or not siris.settings.understand_rewordings:
        return {"skipped": "nothing has changed since the last one"}
    found = run_on_main_loop(exam(siris, now))
    return {"passed": found["passed"], "right": found.get("right"), "tried": found["tried"]}


__all__ = ["Meant", "Said", "asking", "every", "exam", "examples", "forget", "heard", "keep", "learned", "meant", "near", "nightly", "pick", "ready", "settled"]
