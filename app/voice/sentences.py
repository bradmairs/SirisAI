"""Turn a stream of answer-text deltas into speakable sentences, so a voice
reply can start playing as soon as the first sentence exists instead of
after the whole answer is written (POST /siris/voice/converse).

Markdown is for the screen, not the speaker: headings, emphasis markers,
bullets, inline code and links are reduced to the words they carry, and
fenced code blocks are skipped entirely -- read aloud they're noise.
"""

import re

# A sentence ends at . ! ? (or an ellipsis), optionally followed by a closing
# quote/bracket, then whitespace. A blank line or a newline also ends one:
# list items and paragraphs arrive newline-separated with no full stop.
_BOUNDARY_RE = re.compile(r"(?<=[.!?…])[\"'”’)\]]*\s+|\n+")
_ABBREVIATIONS = {"e.g.", "i.e.", "etc.", "vs.", "dr.", "mr.", "mrs.", "ms.", "st.", "no.", "approx.", "min.", "max."}

_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:[^)]+)\)")
_URL_RE = re.compile(r"https?://\S+")
_INLINE_CODE_RE = re.compile(r"`([^`]*)`")
_EMPHASIS_RE = re.compile(r"(\*\*|__|\*|_|~~)(?=\S)(.+?)(?<=\S)\1")
_LINE_PREFIX_RE = re.compile(r"^\s*(#{1,6}\s+|>\s*|[-*+]\s+|\d+[.)]\s+)")
_TABLE_RULE_RE = re.compile(r"^\s*\|?\s*:?-{2,}")


def speakable(text: str) -> str:
    """One sentence/line of markdown reduced to plain words for TTS."""
    if _TABLE_RULE_RE.match(text):
        return ""
    text = _LINE_PREFIX_RE.sub("", text)
    text = _LINK_RE.sub(r"\1", text)
    text = _URL_RE.sub("a link", text)
    text = _INLINE_CODE_RE.sub(r"\1", text)
    text = _EMPHASIS_RE.sub(r"\2", text)
    text = text.replace("|", ", ").replace("#", "")
    return re.sub(r"\s+", " ", text).strip(" ,")


def strip_spoken_prefix(spoken: str, final: str) -> str:
    """The part of `final` not already covered by `spoken`, comparing
    without regard to whitespace (a planner's final text may be trimmed
    differently from the streamed deltas). If the two diverge, the rest of
    `final` from the start of the diverging word is returned."""
    i = j = 0
    target = re.sub(r"\s+", "", spoken)
    while j < len(target) and i < len(final):
        if final[i].isspace():
            i += 1
            continue
        if final[i] != target[j]:
            while i > 0 and not final[i - 1].isspace():
                i -= 1
            break
        i += 1
        j += 1
    return final[i:]


class SentenceChunker:
    """Feed answer text in arbitrary pieces; get back complete sentences
    (raw text, not yet `speakable()`) as soon as each one ends. `flush()`
    returns whatever is left once the answer is complete."""

    def __init__(self) -> None:
        self._buffer = ""
        self._in_code = False
        # Raw text already turned into sentences -- always a prefix of
        # everything fed, which is what lets a caller work out which part of
        # a final answer hasn't been spoken yet (strip_spoken_prefix).
        self.consumed = ""

    def feed(self, delta: str) -> list[str]:
        self._buffer += delta
        sentences: list[str] = []
        search_from = 0
        while True:
            match = _BOUNDARY_RE.search(self._buffer, search_from)
            if match is None:
                break
            candidate = self._buffer[: match.start()]
            last_word = candidate.rsplit(None, 1)[-1].lower() if candidate.strip() else ""
            if "\n" not in match.group() and last_word in _ABBREVIATIONS:
                search_from = match.end()
                continue
            self.consumed += self._buffer[: match.end()]
            self._buffer = self._buffer[match.end() :]
            search_from = 0
            sentences.extend(self._accept(candidate))
        return sentences

    def flush(self) -> list[str]:
        rest, self._buffer = self._buffer, ""
        self.consumed += rest
        return self._accept(rest)

    def _accept(self, raw: str) -> list[str]:
        out: list[str] = []
        for line in raw.split("\n"):
            if line.strip().startswith("```"):
                self._in_code = not self._in_code
                continue
            if self._in_code or not line.strip():
                continue
            out.append(line.strip())
        return out


_TRAILING = " \t\n\"'”’)]*_"
_SIGN_OFF = re.compile(r"\b(just say|say the word|let me know|just ask|if you('d)? like|happy to|either way|no rush)\b", re.I)


def expects_answer(response: str) -> bool:
    """Whether a reply ends by asking the user something, so a voice client
    should listen again: its last sentence is a question, or the one before a
    sign-off is ("Shall I turn them off? Just say the word."). A short
    sentence after a question that isn't a sign-off is usually its answer."""
    sentences = [s.rstrip(_TRAILING) for s in re.split(r"(?<=[.!?])\s+", response.strip()) if s.strip(_TRAILING)]
    if not sentences:
        return False
    if sentences[-1].endswith("?"):
        return True
    return len(sentences) >= 2 and sentences[-2].endswith("?") and bool(_SIGN_OFF.search(sentences[-1]))


# "Hey Siris" (5.8): how speech-to-text tends to write it. Plain "Siri" counts only after "hey",
# so talking to an iPhone in the room rarely wakes the HUD.
_WAKE = re.compile(
    r"^\W*(?:(?:hey|hi|ok|okay)\W+)?(?:siris|siri's|cyrus|sirius)\b\W*|^\W*(?:hey|hi|ok|okay)\W+siri\b\W*",
    re.IGNORECASE,
)


def strip_wake(transcript: str) -> str | None:
    """What was said after the wake phrase ("" for the phrase alone), or None if it didn't start with one."""
    match = _WAKE.match(transcript or "")
    if not match:
        return None
    rest = transcript[match.end():].strip()
    return rest[:1].upper() + rest[1:] if rest else ""


# 7.17: "stop", "never mind", "that's all" -- end the turn quietly, nothing sent to the model.
_STOP = re.compile(
    r"^\W*(?:(?:hey\s+)?siris\W+)?(?:stop|stop it|stop talking|be quiet|quiet|shush|hush|cancel|never ?mind|"
    r"forget it|that'?s all|that'?s enough|enough|ok(?:ay)? stop|thanks,? that'?s all|thank you,? that'?s all)\W*$",
    re.I,
)


def is_stop(transcript: str) -> bool:
    return bool(_STOP.match(transcript or ""))


# 4.51: a spoken conversation keeps listening after each answer until it ends. It ends when you close it ("thanks",
# "that's it", "goodnight") or SirisAI's reply is only a goodbye ("You're welcome, sir."), and never while it has just
# asked something. "Thanks, and what about tomorrow?" carries on: only a closing said on its own ends it.
_CLOSING = re.compile(
    r"^\W*(?:(?:ok(?:ay)?|great|perfect|awesome|lovely|cool|good|nice|brilliant|sweet|excellent|all good|no|nah|nope)\W+)*"
    r"(?:thanks|thank you|thank you very much|thanks a lot|cheers|ta|that'?s it|that'?s all|that'?s everything|"
    r"that'?s all for now|nothing else|no thanks|no thank you|all good|all done|i'?m done|i'?m good|we'?re done|"
    r"done|good ?night|night|bye|goodbye|bye bye|see you|see ya|talk (?:to you )?later|catch you later|later|"
    r"sounds good|got it|perfect|great|awesome|no|nope|nah)"
    r"(?:\W+(?:sir|siris|mate|buddy|then|again|for now|for that|so much|very much))*\W*$",
    re.I,
)
_FAREWELL = re.compile(
    r"^\W*(?:you'?re (?:very )?welcome|no worries|no problem|any ?time|my pleasure|of course|glad to help|"
    r"happy to help|good ?night|sleep well|sweet dreams|bye|goodbye|see you|talk soon|take care|have a good|enjoy|"
    r"always a pleasure)\b",
    re.I,
)


def ends_conversation(transcript: str, response: str | None) -> bool:
    """Whether a spoken conversation is over, so a voice client stops listening for a follow-up: you said a
    closing on its own, or SirisAI's whole answer is a goodbye. Never when it has just asked you something."""
    if response and expects_answer(response):
        return False
    if _CLOSING.match(transcript or "") or is_stop(transcript):
        return True
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", (response or "").strip()) if s.strip(_TRAILING)]
    return bool(sentences) and len(sentences) <= 2 and all(_FAREWELL.match(s) for s in sentences)
