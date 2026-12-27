"""What's said when the model isn't answering (4.88.0).

It was "LLM backend call failed." on the page and "Sorry, I couldn't do that" out loud: neither says what's wrong, or
that a good part of SirisAI doesn't need the model. For a question, the note that fits best is quoted as it is.
"""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

SAYS = "My model isn't answering right now, so I can't work that one out."
NOTE_SECONDS = 6
_WORKS = (("home_assistant_call_service", "the lights and heating"), ("set_reminder", "timers and reminders"), ("home_assistant_add_todo_item", "your lists"),
          ("calendar_upcoming_events", "your calendar"), ("weather_forecast", "the weather"))


def still_works(siris: "SirisAI") -> str:
    hidden = siris.restricted_tool_names_to_exclude() | siris._guest_hidden_tools()  # noqa: SLF001
    names = [said for tool, said in _WORKS if siris.tools.get(tool) is not None and tool not in hidden]
    if not siris.settings.quick_commands or not names:
        return ""
    return f" I can still help with {', '.join(names[:-1])} and {names[-1]}." if len(names) > 1 else f" I can still help with {names[0]}."


def _note(siris: "SirisAI", prompt: str) -> str:
    from app.core import guest
    from app.core.user_context import get_turn_role
    from app.cortex.guards import is_question
    from app.second_brain import lookup

    brain = getattr(siris, "second_brain", None)
    if brain is None or get_turn_role() in ("child", "guest") or guest.is_on(siris) or not is_question(prompt):
        return ""
    # The search asks the same machine what words mean, so when that's silent it's the answer without a note.
    pool = ThreadPoolExecutor(1)
    try:
        notes = pool.submit(lookup.from_notes, brain, prompt, 1).result(timeout=NOTE_SECONDS)
    except FutureTimeout:
        return ""
    finally:
        pool.shutdown(wait=False)
    for n in notes:
        text = " ".join(str(n.get("says") or next(iter(n.get("excerpts") or []), "")).split())
        text = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]|[*_#`]+", r"\1", text)
        if n.get("title") and text:
            return f" The closest of your notes is \"{n['title']}\": {text[:300].rstrip()}{'...' if len(text) > 300 else ''}"
    return ""


def say(siris: "SirisAI", prompt: str = "") -> str:
    try:
        return SAYS + (_note(siris, prompt) if prompt else "") + still_works(siris)
    except Exception:  # noqa: BLE001
        logger.info("Saying what still works failed", exc_info=True)
        return SAYS


__all__ = ["SAYS", "say", "still_works"]
