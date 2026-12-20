"""Questions that lean on the one before (4.57).

"And tomorrow?", "who watched it?", "what about Dom?": on their own they say too little to choose a tool, or to find
a memory or a note, by. `in_full` puts the question they follow in front, for looking things up only; the model still
reads the conversation as it was said.
"""

from __future__ import annotations

import re
from typing import Any

_OPENERS = re.compile(r"^\W*(and|also|but|so|then|what about|how about|what else|why|who|when|where|which|how come|really|are you sure|same for)\b", re.I)
_LEANS = re.compile(r"\b(it|its|it's|that|that's|this|they|them|their|he|she|him|her|his|hers|there|one|ones|those|these|both|either|same|again|else|instead)\b", re.I)
# "What time is it?", "is it raining?": the "it" here isn't anything said before.
_IDIOM = re.compile(r"\b(?:time|day|date|month|year) is it\b|\b(?:is|was|will) it (?:be )?(?:going to )?(?:rain\w*|cold|hot|warm|sunny|windy|wet|dry|storm\w*)\b|\bwhat's it like\b|\bis there\b|\bare there\b", re.I)
MAX_WORDS = 9


def leans(prompt: str) -> bool:
    words = prompt.split()
    if not words or len(words) > MAX_WORDS:
        return False
    prompt = _IDIOM.sub(" ", prompt.replace("\u2019", "'"))
    return bool(_LEANS.search(prompt)) or (len(words) <= 4 and bool(_OPENERS.search(prompt)))


def in_full(prompt: str, messages: list[dict[str, Any]]) -> str:
    """The prompt, after the question it follows when it leans on one."""
    if not leans(prompt):
        return prompt
    earlier = [str(m.get("content") or "").strip() for m in messages if m.get("role") == "user" and (m.get("content") or "").strip()]
    if earlier and earlier[-1].startswith(prompt.strip()):
        earlier.pop()   # this turn's own message
    for said in reversed(earlier[-3:]):
        if not leans(said):
            return f"{said[:300]} {prompt}"
    return prompt
