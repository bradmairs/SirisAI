"""Guards around a tool call in a chat turn (4.48), shared by the single-call path (app/cortex/orchestrator.py)
and the planner (app/planning/planner.py).

Found in a full test of SirisAI (2026-12-17): a tool that failed ended the turn with no answer at all (the
planner returned an error, and SirisOS showed nothing); after a lookup that found nothing, the model answered
anyway ("the living room light is off" from an error, with 8 lights on); a made-up tool name ("calendar_get_
calendar_events", "calculate") ended the turn; and a question ("What did we decide about the vision model?")
ran brain_record_decision and filed a made-up decision in Siris.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

ERROR_NUDGE = (
    "That tool call didn't do exactly what was asked: read its error and hint. Answer from anything it did "
    "return (such as a list of entities with their states), or call another tool that can answer (by its exact "
    "name from the list), or tell the user plainly that you couldn't check it and why. Never state a value, a "
    "state, a time or a fact that no tool result above contains."
)

# Tools that write something down. A question isn't a request to record anything.
RECORDING_TOOLS = frozenset({
    "brain_record_decision", "brain_learn", "remember", "remember_entity_fact", "remember_entity_relationship",
    "people_remember", "log_event", "career_log_cpd", "health_log", "health_log_meal", "things_add", "parcel_add",
    "brain_project_status",   # sets a project's status: "What's the status of SirisOS?" isn't asking to change it
})
_QUESTION_WORDS = frozenset(
    "what why when where who whom whose which how did do does is are was were have has can could should will would".split()
)
_ASKING = ("what's", "who's", "how's", "where's", "when's", "whats")
_TELLING = ("remember", "note", "log", "record", "save", "add", "learn", "keep", "file")


# NEXT_VERSION: "Fix it" on a card about Home Assistant's login offered to rebuild SirisAI, which couldn't have helped.
_REBUILD = re.compile(r"\b(re-?build|re-?start|re-?deploy|deploy|update|upgrade|reboot|new(?:est)? version|latest version)", re.I)


def _rebuild_was_asked_for(messages: list[dict[str, Any]] | None) -> bool:
    """The user's words, or SirisAI's offer they're answering ("Shall I rebuild now?" "Yes"), are about a rebuild."""
    talk = [m for m in messages or [] if m.get("role") in ("user", "assistant") and m.get("content")]
    last = next((i for i in range(len(talk) - 1, -1, -1) if talk[i]["role"] == "user"), None)
    return last is None or any(_REBUILD.search(str(m["content"])) for m in talk[max(0, last - 1): last + 1])


def is_question(text: str | None) -> bool:
    """Whether the user asked something, rather than told SirisAI something to keep."""
    words = (text or "").strip().lower().replace("\u2019", "'").split()
    if not words:
        return False
    first = words[0].strip(",.!")
    if first in _TELLING or first == "please" and len(words) > 1 and words[1].strip(",.!") in _TELLING:
        return False
    return (text or "").rstrip().endswith("?") or first in _QUESTION_WORDS or first.startswith(_ASKING)


def last_user_text(messages: list[dict[str, Any]] | None) -> str:
    return next((str(m.get("content") or "") for m in reversed(messages or []) if m.get("role") == "user"), "")


def tool_names(tools: list[dict[str, Any]] | None) -> list[str]:
    return [str((t.get("function") or t).get("name")) for t in (tools or []) if (t.get("function") or t).get("name")]


def refusal(siris: "SirisAI", name: str, messages: list[dict[str, Any]] | None, tools: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    """Why this call shouldn't run at all, as a result the model can read and recover from; None if it can run."""
    registry = getattr(siris, "tools", None)
    if registry is not None and registry.get(name) is None:
        return {"error": f"There's no tool called '{name}'.", "tools_you_can_use": tool_names(tools)}
    if name in RECORDING_TOOLS and is_question(last_user_text(messages)):
        return {"error": "Nothing was recorded: the user asked a question, they didn't ask for anything to be written "
                         "down. Look the answer up instead (e.g. brain_search) and answer it."}
    if name == "rebuild_and_restart" and not _rebuild_was_asked_for(messages):
        return {"error": "Nothing was rebuilt: the user didn't ask to update or restart SirisAI, and that only helps when SirisAI "
                         "itself needs a new version. Look into the problem they named, or say what they need to do."}
    return None


def settle_device(siris: "SirisAI", messages: list[dict[str, Any]] | None, name: str, arguments: dict[str, Any]) -> Any:
    """4.67: the device the user's words name, or a question when they fit several (app/cortex/clarify.py)."""
    from app.cortex import clarify

    if name not in clarify.GUARDED:
        return clarify.Settled(arguments)
    said = last_user_text(messages)
    talk = [str(m.get("content") or "") for m in messages or [] if m.get("role") in ("user", "assistant")]
    if said in talk:
        talk = talk[: len(talk) - 1 - talk[::-1].index(said)]
    try:
        return clarify.settle(siris, said, name, arguments, " ".join(talk[-4:]))
    except Exception:  # noqa: BLE001 - Home Assistant not answering: the call itself says so
        return clarify.Settled(arguments)


def failed(output: Any) -> bool:
    """A result that says it couldn't do what was asked ({"error": ...}, nothing found)."""
    return isinstance(output, dict) and bool(output.get("error")) and output.get("found") is not True


def fallback_answer(name: str, error: Any) -> str:
    """Plain words when the model couldn't write an answer after a failed tool, so the chat never stays empty."""
    detail = " ".join(str(error or "").split())[:200]
    return f"I couldn't get that: {detail}" if detail else f"I couldn't get that ({name.replace('_', ' ')} failed)."


def for_model(output: Any) -> str:
    """A tool's result as the model reads it. An empty one says plainly that the lookup worked and found none:
    given a bare [] for "what bills are due soon?", llama3.1 said it couldn't check and asked for the user's
    billing logins."""
    from app.core import secrets_guard

    if output == [] or output == {}:
        return json.dumps({"results": [], "meaning": "The lookup worked and found nothing: there are none to report."})
    return secrets_guard.redact(json.dumps(secrets_guard.redact_deep(output), default=str))   # 4.49: the model can't repeat a secret it never saw
