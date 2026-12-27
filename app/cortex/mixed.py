"""A command and a question in one breath (4.95.0).

"Turn on the kitchen light and what's the weather?" is two things SirisAI knows, which together went to the model. The
sentence is parted only where a new question or command begins, every part has to be known in full, and what would need
an OK is left as it was: the model asks about it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.instant import Instant
    from app.cortex.quick import QuickPlan

_ASKS = (r"(?:what|what's|who|who's|when|when's|where|where's|how|how's|is|are|was|were|did|does|do i|do we|have i|has|will|any|tell me (?:what|who|when|where|how|if|the)|can you tell me)")
_TELLS = r"(?:turn|switch|dim|brighten|set|make|open|close|shut|lock|play|pause|resume|stop|mute|unmute|skip|add|remind|run|activate|cancel|put|start|wake|restart|vacuum|dismiss)"
_CUT = re.compile(rf"(?:,? (?:and then|and also|and|then|also),? |[,.;?!] +(?:(?:and|then|also) )?)(?=(?:{_ASKS}|{_TELLS})\b)", re.I)


@dataclass
class Mixed:
    steps: list["QuickPlan"] = field(default_factory=list)
    questions: list["Instant"] = field(default_factory=list)


def plan(siris: "SirisAI", text: str) -> Mixed | None:
    from app.cortex import instant, later, quick, spoken

    text = " ".join(text.replace("\u2019", "'").split())
    if not siris.settings.quick_commands or len(text) > 200 or (len(text) > 12 and not _CUT.search(text)):
        return None
    parts = [p.strip(" ,.?!") for p in _CUT.split(text) if p.strip(" ,.?!")]
    if not 2 <= len(parts) <= 4:
        return None
    excluded = siris.restricted_tool_names_to_exclude() | siris._guest_hidden_tools()  # noqa: SLF001
    out = Mixed()
    for part in parts:
        planned: Any = quick.plan(siris, part)
        if planned is not None:
            steps = planned.steps if isinstance(planned, later.Several) else [planned]
            if not all(isinstance(s, quick.QuickPlan) and quick._allowed(siris, s, excluded) for s in steps):  # noqa: SLF001
                return None
            out.steps += steps
            continue
        asked = instant.match(siris, spoken.tidy(part))
        if asked is None:
            return None
        asked.offer = None   # one answer to "shall I?" wouldn't say which it's for
        out.questions.append(asked)
    if out.questions:
        return out if out.steps else None
    # NEXT_VERSION: "turn on the kitchen light and set a timer for 10 minutes": two commands of different kinds.
    if re.search(r"\b(?:when|whenever|if|unless|every|each|after|before)\b", text, re.I) or re.match(r"(?:in|at|tomorrow|tonight|remind|tell|say|announce|note|remember|message|text)\b", parts[0], re.I):
        return None   # what comes first may be about both: "at 7, turn on the lamp and play some music"
    waits = [s.tool == "do_later" for s in out.steps]
    return out if len(out.steps) > 1 and not (waits[-1] and not waits[0]) else None


__all__ = ["Mixed", "plan"]
