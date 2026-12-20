"""What's worth keeping in Siris from a chat (4.58).

The nightly dream kept filing the answers to Brad's questions: "What did Dom
watch last?" became a note called "Dom's recent viewing", and a test run's
"When is Dom's birthday?" became one about her cake. The prompt already said
not to, and the local model did it anyway, so it's decided here instead:

- `statements()`: the part of what Brad typed or said that tells Siris
  something. Questions and requests aren't knowledge, and neither are
  SirisAI's answers (they came from a tool or from Siris in the first place).
- `pointless()`: a note that shouldn't be written whoever asks for it: what
  someone watched, "no record found", how the assistant should behave, a bare
  "Healthy.", or where a password is.
"""

from __future__ import annotations

import re
from typing import Any

# Conversations nobody had: the nightly self-test and the evals that replay a fixed set of questions.
_MACHINE_CONVERSATION = re.compile(r"^(self-test|eval|test|smoke|bench)[-_]", re.I)

# Voice transcripts often have no question mark, so a question is known by how it starts too.
_LEAD_IN = re.compile(r"^(?:(?:ok(?:ay)?|hey|hi|hello|so|and|but|no|yes|yeah|well|um+|oh|thanks|thank you|please|siris|cyrus|sars|"
                      r"i mean|actually)\b[\s,.!]*)+", re.I)
_QUESTION = re.compile(
    # "When I'm in Shepparton I sleep badly" and "Will and I met today" are statements, so those two need a verb after.
    r"^(?:when(?=(?:'s| is| are| was| were| do| does| did| will| can| should| has| have)\b)|will(?= (?:it|i|you|we|he|she|they|the|my|there|dom)\b)|"
    r"what|where|who|whom|whose|which|why|how|is|are|am|was|were|do|does|did|has|have|had|can|could|would|"
    r"should|shall|any|you're saying|you are saying|i (?:wonder|want to know)|tell me (?:if|what|when|who|why|how|about))(?:'s|n't)?\b", re.I)
_REQUEST = re.compile(
    r"^(?:turn|switch|set|play|pause|stop|start|restart|reboot|open|close|lock|unlock|dim|show|find|search|look up|look for|"
    r"check|list|read|give me|tell me|brief me|summari[sz]e|explain|translate|calculate|convert|add|remove|delete|cancel|"
    r"run (?=a |the |my |it\b)|test(?:ing)?|do it|go ahead|update|download|send|call|text|message|wake|shut|skip|next|repeat|say)\b", re.I)
_MIN_STATEMENT_WORDS = 4


def machine_conversation(conversation_id: Any) -> bool:
    return bool(_MACHINE_CONVERSATION.match(str(conversation_id or "")))


def statements(text: str) -> str:
    """The sentences that state something; "" for a turn that only asks or tells SirisAI to do something."""
    kept = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text or ""):
        bare = _LEAD_IN.sub("", sentence.strip())
        if not bare or bare.endswith("?") or _QUESTION.match(bare) or _REQUEST.match(bare):
            continue
        if len(re.findall(r"[A-Za-z0-9][\w'’]*", bare)) >= _MIN_STATEMENT_WORDS:
            kept.append(sentence.strip())
    return " ".join(kept)


_RULES: list[tuple[str, re.Pattern[str], bool]] = [
    # (why, pattern, short notes only)
    ("what someone watched is in Plex", re.compile(
        r"\b(recent(ly)?|latest)\s+(viewing|watched|plex activity)\b|\b(last|most recent)\s+(thing|movie|film|show|episode)\b.{0,20}\bwatched\b|"
        r"\bwatched\b.{0,30}\b(episodes?|last|recently|on plex)\b|\b(watch|viewing) history (shows|for)\b|\brecently watched\b|"
        r"\bwatching something\b|\b(hasn't|has not|haven't|have not) watched\b|\bplex recent activity\b", re.I | re.S), True),
    ("nothing was found", re.compile(
        r"\b(couldn't|could not|can't|cannot|didn't|did not) (find|see|locate)\b.{0,40}\b(record|note|notes|anything|information|mention)\b|"
        r"\bno (specific |relevant |matching |further )*(notes?|records?|information|results?)\b.{0,25}\b(found|available|for this)\b|"
        r"^\W*relevant notes?:", re.I | re.S), True),
    ("it's about how the assistant answers", re.compile(
        r"\bthe user (may|might)\b|\b(ask|asking) for (confirmation|clarification)\b|\bconfirm(s|ing)? assumptions\b|"
        r"\bprevious knowledge (was|is)\b|\bafter user correction\b", re.I), True),
    ("passwords belong in the password manager", re.compile(
        r"\[secret removed|\b(password|passcode|passphrase|username|user name)\b[^.\n]{0,40}\b(is|was|are)\b", re.I), True),
    ("it's a passing status", re.compile(r"^\W*(all )?(healthy|ok(ay)?|fine|good|running|online|offline|normal)\W*$", re.I), True),
]
_WATCH_TAGS = {"watch-history", "viewing-history"}


def pointless(item: dict[str, Any]) -> str | None:
    """Why this note isn't worth writing, or None if it is. Long notes are left alone: one of these phrases
    inside a real write-up doesn't make it pointless."""
    title, content = str(item.get("title") or ""), str(item.get("content") or "").strip()
    if _WATCH_TAGS & {str(t).lower() for t in item.get("tags") or []}:
        return "what someone watched is in Plex"
    for why, pattern, short_only in _RULES:
        if short_only and len(content) > 400:
            continue
        if pattern.search(content) or (title and pattern.search(title)):
            return why
    return None
