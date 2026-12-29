"""Cortex (milestone 33): the single orchestration path a chat turn goes
through -- request -> context -> route -> plan/act -> tool execution ->
persist -> response.

A capstone, not a new subsystem: every piece already existed --
`ContextEngine` (milestone 16), the model router (milestone 20-ish), the
`Planner` (milestone 24), `SirisAI.run_tool()` (milestone 11). Before this
milestone, `POST /siris/chat` assembled all of that inline -- building
context, picking a model, branching on `use_planner`, executing a tool,
making the follow-up call -- with the HTTP route function itself as the
only thing that ever called through the whole pipeline. `Cortex` names and
owns that pipeline instead, decoupled from FastAPI/pydantic (it returns
plain dataclasses, not response models) so it's reusable from anywhere,
not just one route handler. The route in app/api/routes/siris.py is now a
thin adapter: build a `CortexResult`, then shape it into a `ChatResponse`
and raise the right HTTPException if `error` is set.

This is also what makes the LLM client "visibly swappable infrastructure":
callers of Cortex never touch an `LLMClient` directly, `SirisAI.model_router`
decides which one handles a given turn, and Cortex is the only thing that
calls `.generate()` on it.

Persona (a hardening pass, milestone 45): `SIRISAI_PERSONA`, when set, is
prepended as a system message on every turn Cortex drives -- `process()`,
`confirm()`, and the planner loop both feed through -- ahead of context
(16), which stays a separate, `use_context`-gated concern. Empty (the
default) means no persona message at all, the same raw-model-default
behavior as before this milestone existed.

Performance hardening pass: `SirisAI.run_tool()` and `ContextEngine.build()`
are both synchronous, blocking calls (a tool's own HTTP client, `psutil`
sampling, DB queries) -- this process runs a single uvicorn worker/event
loop (see the Dockerfile), so calling either directly from these `async
def` methods would block that one event loop for the call's full
duration, freezing every other concurrent request (another chat turn, a
voice satellite, a proactive check) regardless of what it's doing. Both
are run via `asyncio.to_thread()` instead, so the blocking work happens
on a worker thread and the event loop stays free to handle everything
else meanwhile -- see app/db/session.py's WAL-mode comment for why this
is safe to do concurrently against the same SQLite file.

Automatic memory extraction (a hardening pass, SIRISAI_AUTO_MEMORY_EXTRACTION_ENABLED):
`remember`/`remember_entity_fact`/etc. were already callable by the model
on its own initiative, mid-conversation -- the actual gap was structural,
not permissions. A normal (non-planner) turn gets exactly one tool call,
so a model already spending it on the user's actual request has no room
left to also save a memory in the same turn; "self-learning" would mean
the model choosing memory-keeping over helping, which it correctly never
does. `process()`/`confirm()` both wrap their real work and, once a real
answer comes back (`response` set, no `error`), run `_maybe_extract_memory()`
-- a *separate* small `Planner` run (recall existing memory, then decide
whether to save something new, or nothing), off the "fast" model role
when one's configured (app/llm/router.py) to keep the added cost down,
and using `Planner`'s own `trigger_template` so its audit trail honestly
reads "automatic memory extraction," never as if the user's own request
drove it. Its steps are never added to the visible conversation transcript
(`Planner.run()` itself never touches conversation persistence -- only
`Cortex._run_planned()` does, which this bypasses on purpose) -- an
internal side-process, not something that should show up replayed into
a later turn's messages. Best-effort throughout: any failure here is
swallowed and logged, never the reason a chat turn fails.
"""

import asyncio
import re
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from app.core import outcome, plain_errors, secrets_guard, taint
from app.context.engine import OPEN_QUESTION
from app.core.user_context import get_turn_question, get_turn_role, set_turn_question
from app.cortex import follow_up
from app.cortex import history as conversation_history
from app.cortex import ask_again, away, card_reply, carry_on, clarify, here, instant, later, mine, misheard, mixed, numbers, offer, persona, quick, reading, reworded, second_go, talk, taught, timings, trial, voiced, why, without_model
from app.cortex.guards import ERROR_NUDGE as _ERROR_NUDGE, failed as _failed, is_question, fallback_answer as _fallback_answer, for_model, real_name, refusal, settle_device
from app.home_assistant import came_true
from app.learning import from_chat, stumbles, to_model
from app.llm import cloud
from app.notify.confirmation import notify_confirmation_needed
from app.llm.streaming import EventCallback, generate_with_events, written_call
from app.planning.planner import Planner
from app.plugins.base import ConfirmationRequired, ToolPermission
from app.second_brain import dig, lookup
from app.upkeep import tool_usage

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

# Automatic memory extraction (a hardening pass): the only tools this
# internal pass is ever offered -- durable-fact storage/lookup, not
# log_event/recall_events (things that *happened*, a different concept
# from a fact worth keeping) and definitely nothing else this codebase
# can do. Restricting the toolset, not just the prompt, is the actual
# safety boundary: even a misbehaving extraction pass can't call
# anything but these six.
_MEMORY_EXTRACTION_TOOL_NAMES = {
    "recall",
    "remember",
    "recall_entity_facts",
    "remember_entity_fact",
    "recall_entity_relationships",
    "remember_entity_relationship",
}
_MEMORY_EXTRACTION_MAX_STEPS = 3
_MEMORY_EXTRACTION_SYSTEM_PROMPT = (
    "You just handled one exchange in an ongoing conversation. Decide whether the USER told you "
    "something worth saving to long-term memory for future conversations.\n\n"
    "Save something only if the user themselves stated it and it will still be true and useful weeks "
    "from now: a preference, a fact about them, their home or setup, or a named person/service/"
    "device/project. Save it in one short sentence.\n\n"
    "Never save: anything that came from a tool result, system status or the assistant's own reply "
    "(device lists, network details, CPU or disk figures, weather); what SirisAI is or can do; goals, "
    "routines or tasks that were just created; a one-off request or command; a current state or a "
    "passing remark (\"I'm going to bed\", \"turn it on\"); greetings and small talk. If unsure, save "
    "nothing.\n\n"
    "Before saving anything, use recall / recall_entity_facts / recall_entity_relationships to "
    "check it isn't already known -- don't save a duplicate of something already remembered. If "
    "nothing qualifies, don't call any tool at all -- just say so."
)

# A cheap pre-check before spending a whole extra LLM call on extraction:
# the user's message has to actually state something about themselves or
# their setup. Found live: extraction ran after almost every turn, re-saved
# the same fact (deduped, but still a wasted call) and stored things like the
# UniFi device list and "heading to bed" as long-term memories.
_STATEMENT_RE = re.compile(
    r"\b(i am|i'm|i\u2019m|i've|i\u2019ve|i have|i like|i love|i hate|i prefer|i work|i live|i use|i own|"
    r"i moved|i bought|i got|my [a-z' ]{1,30} (is|are|was|were)|remember (that|this)|call me|"
    r"from now on|always|never|next time|in (?:the )?future|i'd rather|i\u2019d rather|we (are|have|use|decided)|our [a-z' ]{1,30} (is|are))\b",
    re.IGNORECASE,
)


def _worth_extracting(user_text: str) -> bool:
    text = user_text.strip()
    return bool(text) and not text.endswith("?") and _STATEMENT_RE.search(text) is not None

# Follow-up synthesis nudge (a hardening pass, live-hit 2026-09-06): the
# non-planner path offers exactly one tool call per turn, so a compound
# question ("what routines AND goals do you have?") gets real data for
# only the part that tool covered -- confirmed live, a model asked this
# called list_routines, then confidently invented an answer about goals
# it never checked ("you have not set up any explicit, named goals"),
# rather than saying it hadn't looked. This is appended as the last
# message before the follow-up call in both _run_single_tool branches
# (success and tool-failure) -- closest to generation, where it has the
# most influence, not buried earlier in `messages`.
_SYNTHESIS_HONESTY_NUDGE = (
    "Answer the user's question from the tool result above: you did check it, so give what it says (an "
    "empty result means there is nothing, e.g. 'no bills are due', 'nothing is playing'). Use only facts and "
    "figures that are in the result. If their question also asked about something this result doesn't cover, "
    "say plainly that you haven't checked that part -- don't guess it."
)   # 4.48: the old wording made llama3.1 say "I haven't checked those yet" right after checking


@dataclass
class ToolCallOutcome:
    name: str
    arguments: dict[str, Any]
    result: Any


# Tools whose results are personal health data (SIRISAI_HEALTH_PRIVATE).
# A follow-up answer may ask for this many more tools in a row (6.7).
MAX_FOLLOW_UP_CALLS = 2
PRIVATE_TOOLS = frozenset({"health_summary", "health_overview", "health_measurements", "health_insights", "health_goals", "health_history", "gym_progress", "gym_sessions", "gym_compare", "gym_plan_week", "health_sleep_factors", "gym_month_report", "health_explain", "health_week", "health_sleep_tag", "notifications_lately", "look_back", "learning_status"})


def _local_client(siris: "SirisAI") -> Any:
    """A model that runs on this machine, if there is one: the general model
    when it's Ollama, else the fast one when that's Ollama."""
    if siris.settings.llm_provider == "ollama":
        return siris.llm
    if siris.settings.fast_llm_provider == "ollama":
        return getattr(siris.model_router, "_fast", None)
    return None


def _is_local(siris: "SirisAI", client: Any) -> bool:
    return client is None or siris.settings.llm_provider == "ollama" and client is siris.llm or (
        siris.settings.fast_llm_provider == "ollama" and client is getattr(siris.model_router, "_fast", None)
    )


def _may_leave(siris: "SirisAI") -> bool:
    """Whether any later turn could go to a model that isn't on this machine."""
    from app.llm import cloud

    s = siris.settings
    return s.llm_provider not in ("ollama", "none") or s.fast_llm_provider not in ("ollama", "none", "", None) or cloud.configured(siris)


def _health_text(siris: "SirisAI") -> str:
    from app.health import overview

    return overview.text(overview.build(siris))


@dataclass
class CortexResult:
    conversation_id: str
    # Final natural-language answer, if one was produced.
    response: str | None = None
    # Set when exactly one tool ran this turn (the non-planner path).
    tool_call: ToolCallOutcome | None = None
    # Set when the planner ran -- every step it took, in order. Empty list
    # (not None) when the planner ran but needed no tool.
    plan: list[ToolCallOutcome] = field(default_factory=list)
    # Set instead of response/tool_call when a CONFIRM_REQUIRED tool was
    # chosen -- nothing ran. Re-submit via Cortex.confirm().
    pending_confirmation: tuple[str, dict[str, Any]] | None = None
    model_role: str = "general"
    # Set on failure -- the route layer maps this to an HTTP error. Never
    # raised as an exception: Cortex's own contract is "always return a
    # result", the same way run_tool()'s callers already have to handle
    # ConfirmationRequired/PermissionError/Exception as outcomes, not just
    # the model-choosing-a-tool case.
    error: str | None = None
    permission_denied: bool = False
    # 4.88.0: the model didn't answer; `error` says so in words for the person who asked (app/cortex/without_model.py).
    model_down: bool = False
    # Whether this turn ran through the planner (multi-step). The web UI
    # needs it to send `use_planner` back on /chat/confirm.
    used_planner: bool = False
    # Milliseconds per stage of this turn (app/cortex/timings.py).
    timings: dict[str, float] = field(default_factory=dict)
    # 7.27: set when the number check (app/cortex/numbers.py) added a correction.
    number_check: dict[str, Any] | None = None


# Phrases that claim a state change happened. Used by
# Cortex._check_action_claims: if the text says one of these but every tool
# that ran only read data, the answer is claiming something it didn't do
# (found live: "Memory entry confirmed and removed" after only `recall`).
# How an attached image's description is stored inside the user's message.
_IMAGE_NOTE_RE = re.compile(r"\[\[image: (.*?)\]\]", re.DOTALL)

_ACTION_CLAIM_RE = re.compile(
    r"\b(removed|deleted|forgotten|forgot|erased)\b|"
    r"\bturned (on|off)\b|"
    r"\b(i've|i have|has been|have been|is now) (saved|stored|created|sent|logged|recorded|set up|added)\b",
    re.IGNORECASE,
)


class Cortex:
    """One request -> response orchestration path for a chat turn. See
    module docstring."""

    def __init__(self, max_plan_steps: int = 5, on_event: EventCallback | None = None) -> None:
        self.max_plan_steps = max_plan_steps
        # Optional live-progress callback for POST /siris/chat/stream: called
        # with small dicts ({"type": "status" | "thinking" | "content" |
        # "tool_start" | "tool_end" | "final", ...}) as the turn progresses.
        # None (default) = silent, and every code path below behaves exactly
        # as it did before this existed.
        self._listener = on_event
        self.on_event: EventCallback | None = self._relay if on_event is not None else None
        # 4.69: what the model was asked this turn and by which client, when it was offered tools.
        self._offered: tuple[list[dict[str, Any]], Any, list[dict[str, Any]]] | None = None
        # 4.102.0: "that's wrong", and the answer it's about (app/cortex/second_go.py).
        self._doubted: tuple[second_go.Before, second_go.Asked] | None = None
        self._reworded: Callable[[str], str] | None = None
        # How long each part of the current turn took (app/cortex/timings.py).
        self.timer = timings.TurnTimer()

    async def _relay(self, event: dict[str, Any]) -> None:
        if event.get("type") == "content" and event.get("delta"):
            self.timer.mark("first_word")
        assert self._listener is not None
        await self._listener(event)

    async def _emit(self, event: dict[str, Any]) -> None:
        if self.on_event is not None:
            await self.on_event(event)

    async def process(
        self,
        siris: "SirisAI",
        conversation_id: str,
        prompt: str,
        *,
        use_context: bool = True,
        use_tools: bool = True,
        use_planner: bool = False,
        model_role: str | None = None,
        images: list[bytes] | None = None,
        card: dict[str, Any] | None = None,
    ) -> CortexResult:
        """request -> context -> route -> plan/act -> response, for a new
        user turn. Persists the user's prompt immediately, and whatever
        tool/assistant messages the rest of the pipeline produces. Once a
        real answer comes back, runs automatic memory extraction (see
        module docstring) as a side effect before returning it."""
        from app.home_assistant.client import one_reading

        with one_reading():   # 4.130.0: the house is read once for a turn, not for every question about it
            return await self._process(siris, conversation_id, prompt, use_context=use_context, use_tools=use_tools, use_planner=use_planner,
                                       model_role=model_role, images=images, card=card)

    async def _process(
        self, siris: "SirisAI", conversation_id: str, prompt: str, *, use_context: bool, use_tools: bool, use_planner: bool,
        model_role: str | None, images: list[bytes] | None, card: dict[str, Any] | None,
    ) -> CortexResult:
        self.timer = timings.TurnTimer()
        self._offered = None
        self._doubted = None
        self._not_so = ""
        self._bad: list[str] = []
        second_go.begin()
        as_said = prompt
        if use_tools and not images and card is None:   # 4.98.0: "movie time" is what you taught it to mean
            try:
                prompt = await asyncio.to_thread(taught.meaning, siris, prompt) or prompt
            except Exception:  # noqa: BLE001 - as it was said, then
                logger.info("Looking for taught phrases failed", exc_info=True)
        set_turn_question("")
        card_reply.begin(siris, card)   # 4.70: typed on a card in SirisOS
        outcome.begin()   # 4.107.0: whether what it did really happened
        why.begin()   # 4.66: what this answer is based on, for "why did you say that?"
        result = await self._process_inner(
            siris,
            conversation_id,
            prompt,
            use_context=use_context,
            use_tools=use_tools,
            use_planner=use_planner,
            model_role=model_role,
            images=images,
            as_said=as_said,
        )
        # The answer is complete here -- tell a streaming client now, so it
        # doesn't sit waiting on memory extraction (a whole extra LLM pass)
        # to see it.
        if result.model_role == "why":   # read back from the record: nothing to check, time or remember
            await self._emit({"type": "final", "result": result})
            return result
        said = result.response
        # 4.67: a question of its own, or an answer worded from the data itself, has nothing to rescue or check.
        by_code = result.model_role in ("instant", "clarify", "card", "dig")   # "dig" checks its own
        # 4.90.2: nor has a quick command's own reply. "45 minutes left" was right, and the model "corrected" it.
        worded = by_code or self.timer.path == "quick"
        if not worded and await self._do_it_now(siris, conversation_id, prompt, result):   # 4.97.0
            said = result.response
        rescued = False if worded else await self._rescue(siris, prompt, result)
        if not rescued and not worded:
            await self._say_it_plainly(siris, conversation_id, result)   # 4.69
        if not rescued and not worded:   # 4.57: before "I couldn't find that", look in the notes
            await numbers.check(siris, result, prompt)   # 7.27: the numbers must be in the data
        if said and result.response and result.response != said:
            siris.conversation.replace_answer(conversation_id, said, result.response)
        self._finalize(siris, result)
        self._learn_quick(siris, prompt, result)
        await self._note_stumble(siris, conversation_id, as_said, result)
        ran = set(self._tools_run(result)) & card_reply.SAVERS
        if ran and not result.error and not self._failed_saves(result) and not self._failed_checks(sorted(ran)):
            await asyncio.to_thread(card_reply.saved, siris)   # 4.70: answered, and it's really in the notes: the card goes
        try:
            why.keep(siris, conversation_id, prompt, result, self.timer.path, rescued)
        except Exception:  # noqa: BLE001 - never in the way of an answer
            logger.info("Keeping what the answer was based on failed", exc_info=True)
        self.timer.question = prompt
        self.timer.tools = [o.name for o in [*result.plan, *([result.tool_call] if result.tool_call else [])]]
        if not by_code and get_turn_role() == "adult":
            try:   # 4.67: a hidden tool that was just used is wanted after all
                await asyncio.to_thread(tool_usage.bring_back, siris, self.timer.tools)
            except Exception:  # noqa: BLE001
                logger.info("Offering a hidden tool again failed", exc_info=True)
        result.timings = timings.record(siris, self.timer)
        if not result.error and not result.pending_confirmation and result.model_role != "clarify":   # 4.111.0
            try:
                await asyncio.to_thread(to_model.note, siris, as_said, self.timer.path, float(result.timings.get("total") or 0), self.timer.tools)
            except Exception:  # noqa: BLE001 - never in the way of an answer
                logger.info("Keeping what went to the model failed", exc_info=True)
        await self._emit({"type": "final", "result": result})
        if not by_code:   # 4.67: nothing about the user in a reading, and it may be private
            await self._maybe_extract_memory(siris, conversation_id, prompt, result)
        try:   # 7.6: after the reply, so it never slows one
            await conversation_history.refresh_summary(siris, conversation_id, self._raw_messages(siris, conversation_id))
        except Exception:
            logger.info("History summary failed", exc_info=True)
        return result

    async def _rescue(self, siris: "SirisAI", prompt: str, result: CortexResult) -> bool:
        if result.error or result.pending_confirmation or not result.response:
            return False
        try:
            better = await lookup.rescue(siris, get_turn_question() or prompt, result.response)
        except Exception:  # noqa: BLE001 - the first answer stands
            logger.exception("Looking in the notes before giving up failed")
            return False
        if not better:
            return False
        result.response = better
        return True

    async def _do_it_now(self, siris: "SirisAI", conversation_id: str, prompt: str, result: CortexResult) -> bool:
        """The model said it had done something, or was about to, and called nothing; or gave up on something the tools
        it wasn't shown may do. It's told, and gets one more go with tools (app/cortex/talk.py). 4.97.0."""
        asked = self._offered
        if asked is None or result.error or result.pending_confirmation or not result.response:
            return False
        messages, llm_client, tools = asked
        ran = self._tools_run(result)
        about = get_turn_question() or prompt
        wanted = talk.wants_done(prompt)
        looked = [*result.plan, *([result.tool_call] if result.tool_call else [])]
        if siris.settings.health_private and not _is_local(siris, llm_client) and any(o.name in PRIVATE_TOOLS for o in looked):
            return False   # what was found mustn't be sent again to a model that isn't on this machine
        broke = next((str(o.result["error"]) for o in reversed(looked) if self._changes(siris, o.name) and _failed(o.result)), "")
        # NEXT_VERSION: what it tried failed and nothing else worked, so however it was asked, "Done" isn't so. "Tag Sunday
        # night with late meal and stressed" doesn't look like a request, and "the tags are late meal and stressed" doesn't look like a claim.
        lied = not self._changed(siris, looked) and (wanted and talk.claims(result.response) or bool(broke) and (talk.claims(result.response) or not talk.owns_up(result.response)))
        half = [] if lied or not wanted else talk.unbacked(result.response, self._did(siris, looked))   # 4.136.0: two things asked for, one done, both claimed
        if lied or (not ran and talk.promises(result.response)):
            nudge = talk.FAILED if broke else talk.NOW
        elif half:
            nudge = talk.PARTLY.format(what=" or ".join(half))
        elif not ran and talk.gave_up(result.response) and talk.about_something(about):
            offered = [str((t.get("function") or t).get("name")) for t in tools]
            tools = await asyncio.to_thread(siris.other_tool_specs, about, offered)
            nudge = talk.OTHERS
            if not tools:
                return False
        else:
            return False
        first = result.response
        again = [*messages]
        for step in looked:
            again += [{"role": "assistant", "content": "", "tool_calls": [{"function": {"name": step.name, "arguments": step.arguments}}]},
                      {"role": "tool", "content": for_model(step.result, siris)}]
        again += [{"role": "assistant", "content": first}, {"role": "system", "content": nudge}]
        await self._emit({"type": "status", "message": "Doing it now" if lied else "Checking", "again": True})   # what was said so far doesn't stand
        siris.conversation.drop_answer(conversation_id, first)
        if result.model_role == "cloud":
            cloud.count(siris)
        live = self.on_event

        async def quietly(event: dict[str, Any]) -> None:   # its words are shown (and spoken) once they've been checked
            if live is not None and event.get("type") not in ("content", "thinking"):
                await live(event)

        self.on_event = quietly if live is not None else None
        try:
            with self.timer.stage("model"):
                second = await self._run_planned(siris, conversation_id, again, tools, llm_client, result.model_role)
        finally:
            self.on_event = live
        did = self._tools_run(second)
        if half:
            now = self._did(siris, [*looked, *second.plan])
            if not second.pending_confirmation and (not second.response or talk.unbacked(second.response, now)):   # still claiming it
                if second.response:
                    siris.conversation.drop_answer(conversation_id, second.response)
                kept = talk.without(first, half)
                result.response = f"{kept} I haven't done anything about {' or '.join(half)}: ask me for that by itself.".strip()
                result.plan, result.tool_call = [*looked, *second.plan], None
                siris.conversation.add_message(conversation_id, role="assistant", content=result.response)
                return True
            result.response, result.pending_confirmation = second.response, second.pending_confirmation
            result.plan, result.tool_call, result.used_planner = [*looked, *second.plan], None, True
            return True
        if second.pending_confirmation or second.response and (self._changed(siris, second.plan) if lied else did):
            result.response, result.pending_confirmation = second.response, second.pending_confirmation
            result.plan, result.tool_call, result.used_planner = [*looked, *second.plan], None, True
            return True
        if second.response:
            siris.conversation.drop_answer(conversation_id, second.response)
        if lied:   # what it says instead, as long as that isn't the same claim again
            honest = second.response and not talk.claims(second.response) and not talk.promises(second.response) and (not broke or talk.owns_up(second.response))
            result.response = str(second.response) if honest else _fallback_answer("", broke) if broke else talk.NOT_DONE
            result.plan, result.tool_call = [*looked, *second.plan], None
        siris.conversation.add_message(conversation_id, role="assistant", content=result.response)
        return lied

    def _changed(self, siris: "SirisAI", outcomes: list[ToolCallOutcome]) -> bool:
        """Something that changes things ran, and didn't come back with an error."""
        return bool(self._did(siris, outcomes))

    def _did(self, siris: "SirisAI", outcomes: list[ToolCallOutcome]) -> list[str]:
        return [o.name for o in outcomes if self._changes(siris, o.name) and not _failed(o.result)]

    @staticmethod
    def _changes(siris: "SirisAI", name: str) -> bool:
        tool = siris.tools.get(name)
        return tool is not None and tool.permission is not ToolPermission.READ

    async def _say_it_plainly(self, siris: "SirisAI", conversation_id: str, result: CortexResult) -> None:
        """4.69: offered tools, a small model sometimes says "none of these functions can answer that", or that it
        searched when it didn't. When nothing ran, it's asked once more without any (app/cortex/talk.py)."""
        asked = self._offered
        if asked is None or result.error or result.pending_confirmation or self._tools_run(result):
            return
        messages, llm_client, _ = asked
        if not talk.stuck(result.response, messages):
            return
        try:
            with self.timer.stage("answer"):
                again = await llm_client.generate([*messages[:-1], {"role": "system", "content": talk.ALONE}, messages[-1]])
        except Exception:  # noqa: BLE001 - the first answer stands
            logger.info("Asking again without tools failed", exc_info=True)
            return
        if again.text and not again.tool_calls and written_call(again.text) is None:
            result.response = again.text

    async def _learn_from_chat(self, siris: "SirisAI", conversation_id: str, prompt: str) -> CortexResult | None:
        """"Learn from this": read the conversation back and file what it showed (app/learning/from_chat.py)."""
        if not from_chat.asked(prompt) or get_turn_role() != "adult":
            return None
        if len(siris.conversation.get_messages(conversation_id)) < 3:
            return None   # nothing before it to learn from; the model can ask what they mean
        self.timer.path = "learn"
        await self._emit({"type": "tool_start", "name": "learn_from_conversation", "arguments": {}})
        await self._emit({"type": "status", "message": "Reading back over this conversation"})
        try:
            kept = await from_chat.learn(siris, conversation_id)
        except Exception:  # noqa: BLE001
            logger.exception("Learning from the conversation failed")
            kept = None
        await self._emit({"type": "tool_end", "name": "learn_from_conversation", "status": "ok" if kept is not None else "error"})
        text = from_chat.reply(kept) if kept is not None else (
            "I couldn't save that just now: something went wrong while I was reading back over the conversation. I'll read it "
            "again by itself once we've finished talking.")
        text = voiced.put(siris.settings, text)
        siris.conversation.add_message(conversation_id, role="assistant", content=text)
        await self._emit({"type": "content", "delta": text})
        return CortexResult(conversation_id=conversation_id, response=text, model_role="learn")

    async def _card_answer(self, siris: "SirisAI", conversation_id: str, prompt: str) -> CortexResult | None:
        """An answer typed on the day's question, saved as it was said (app/cortex/card_reply.py)."""
        if get_turn_role() != "adult" or not siris.tools.get("brain_learn"):
            return None
        try:
            unchanged = await asyncio.to_thread(card_reply.still_right, siris, prompt)
        except Exception:  # noqa: BLE001 - then it's saved as an answer below
            logger.exception("Noting that a fact still holds failed")
            unchanged = False
        if unchanged:
            self.timer.path = "quick"
            text = "Good, I'll leave it as it is."
            text = voiced.put(siris.settings, text)
            siris.conversation.add_message(conversation_id, role="assistant", content=text)
            await self._emit({"type": "content", "delta": text})
            return CortexResult(conversation_id=conversation_id, response=text, model_role="card")
        item = card_reply.answers(siris, prompt)
        if item is None:
            return None
        await self._emit({"type": "tool_start", "name": "brain_learn", "arguments": item})
        try:
            with self.timer.stage("tool"):
                done = await asyncio.to_thread(siris.run_tool, "brain_learn", item, conversation_id=conversation_id,
                                               trigger="chat: the user answered Siris's question on its card")
        except Exception:  # noqa: BLE001 - the model can still answer, and try again
            logger.exception("Saving the answer to a question failed")
            done = None
        ok = isinstance(done, dict) and bool(done.get("saved"))
        await self._emit({"type": "tool_end", "name": "brain_learn", "status": "ok" if ok else "error"})
        if not ok:
            return None
        self.timer.path = "quick"
        siris.conversation.add_message(conversation_id, role="tool", content=json.dumps(done, default=str), tool_name="brain_learn", tool_arguments=item)
        text = f"Thanks. That's in Siris now, on {done.get('title') or item['title']}."
        text = voiced.put(siris.settings, text)
        siris.conversation.add_message(conversation_id, role="assistant", content=text)
        await self._emit({"type": "content", "delta": text})
        return CortexResult(conversation_id=conversation_id, response=text, model_role="card",
                            tool_call=ToolCallOutcome(name="brain_learn", arguments=item, result=done))

    async def _why(self, siris: "SirisAI", conversation_id: str, prompt: str) -> CortexResult | None:
        """"Why did you say that?" (4.66): read back from the turn's record (app/cortex/why.py)."""
        from app.core import guest

        if not why.asked(prompt) or get_turn_role() != "adult" or guest.is_on(siris):
            return None
        turn = why.last(siris, conversation_id)
        if turn is None and any(m["role"] == "assistant" for m in siris.conversation.get_messages(conversation_id)):
            return None   # an answer from before 4.66: the model does what it can
        self.timer.path = "why"
        text = why.explain(turn) if turn else "I haven't answered anything in this chat yet, so there's nothing to explain."
        siris.conversation.add_message(conversation_id, role="assistant", content=text)
        await self._emit({"type": "content", "delta": text})
        return CortexResult(conversation_id=conversation_id, response=text, model_role="why")

    async def _dig(self, siris: "SirisAI", conversation_id: str, prompt: str) -> CortexResult | None:
        """"Dig deeper": the question in parts, each looked up in the notes (app/second_brain/dig.py)."""
        from app.core import guest

        if siris.second_brain is None or get_turn_role() in ("child", "guest") or guest.is_on(siris):
            return None
        question = dig.asked(prompt, siris.conversation.get_messages(conversation_id))
        if question is None:
            return None
        self.timer.path = "dig"
        if question:
            async def step(message: str) -> None:
                await self._emit({"type": "status", "message": message})

            await self._emit({"type": "tool_start", "name": "dig_deeper", "arguments": {"question": question}})
            try:
                with self.timer.stage("answer"):
                    dug = await dig.dig(siris, question, step)
            except Exception:  # noqa: BLE001 - the model went away, say
                logger.exception("Digging deeper failed")
                dug = None
            await self._emit({"type": "tool_end", "name": "dig_deeper", "status": "ok" if dug is not None and not dug.failed else "error"})
        else:
            dug = dig.Dug("")
        text = dig.reply(dug) if dug is not None else "Something went wrong while I was digging into that. Try again in a minute."
        if dug is not None:
            why.saw("notes", dug.notes)
        siris.conversation.add_message(conversation_id, role="assistant", content=text)
        await self._emit({"type": "content", "delta": text})
        return CortexResult(conversation_id=conversation_id, response=text, model_role="dig")

    async def _house_away(self, siris: "SirisAI", conversation_id: str, prompt: str, exc: BaseException | None) -> CortexResult | None:
        """4.107.0: Home Assistant isn't there, and the model can't reach it either."""
        told = await asyncio.to_thread(away.answer, siris, conversation_id, prompt, exc) if exc is not None else None
        if told is None:
            return None
        self.timer.path = "quick"
        told = voiced.put(siris.settings, told)
        siris.conversation.add_message(conversation_id, role="assistant", content=told)
        await self._emit({"type": "content", "delta": told})
        return CortexResult(conversation_id=conversation_id, response=told, model_role="instant")

    async def _model_down(self, siris: "SirisAI", conversation_id: str, model_role: str, prompt: str) -> CortexResult:
        """4.88.0: what's wrong and what still works. 4.132.0: for a question, with an offer to answer it when the model is back."""
        if (joke := await asyncio.to_thread(without_model.instead, siris, prompt)) is not None:
            siris.conversation.add_message(conversation_id, role="assistant", content=joke)
            await self._emit({"type": "content", "delta": joke})
            return CortexResult(conversation_id=conversation_id, response=joke, model_role="instant")
        said = await asyncio.to_thread(without_model.say, siris, prompt)
        if not await asyncio.to_thread(ask_again.can, siris, conversation_id, prompt):
            return CortexResult(conversation_id=conversation_id, model_role=model_role, model_down=True, error=said)
        await asyncio.to_thread(offer.make, siris, conversation_id, [quick.QuickPlan("answer_when_back", {"question": prompt, "conversation_id": conversation_id}, None)])
        aloud = without_model.SAYS if here.aloud() else said
        text = voiced.put(siris.settings, f"{aloud} Shall I answer it when it's back?")
        siris.conversation.add_message(conversation_id, role="assistant", content=text)
        await self._emit({"type": "content", "delta": text})
        return CortexResult(conversation_id=conversation_id, response=text, model_role=model_role, model_down=True)

    async def _quick(self, siris: "SirisAI", conversation_id: str, prompt: str) -> CortexResult | None:
        """A plain home command answered without the model (app/cortex/quick.py)."""
        try:
            planned = await asyncio.to_thread(quick.plan, siris, prompt, conversation_id)
            if planned is None and (gone := await asyncio.to_thread(away.looks, siris, prompt)) is not None:
                raise gone
        except Exception as exc:  # noqa: BLE001 - fall back to the model
            told = await self._house_away(siris, conversation_id, prompt, exc)
            if told is None:
                logger.exception("Quick command check failed")
            return told
        if planned is None:
            return None
        if isinstance(planned, clarify.Question):
            return await self._ask_which(siris, conversation_id, planned)
        self.timer.path = "quick"
        if isinstance(planned, later.Several):
            return await self._several(siris, conversation_id, planned)
        result = await self._run_single_tool(
            siris, conversation_id, planned.tool, planned.arguments,
            confirmed=False, trigger="chat: quick command (no model needed)",
        )
        if result.tool_call is not None and not result.error:
            reply = planned.reply
            if reply is None:
                output = result.tool_call.result
                reply = ((output or {}).get("message") or (output or {}).get("text")) if isinstance(output, dict) else None
                reply = reply or "Done."
            reply = quick.told(reply, result.tool_call.result)
            if (check := outcome.take(planned.tool)) is not None:   # 4.107.0: not "Done" when it isn't
                reply = f"{outcome.instead(reply, check)} {outcome.promise(self._again(siris, planned.tool, planned.arguments))}"
            if not (isinstance(result.tool_call.result, dict) and result.tool_call.result.get("as_is")):   # a recipe's words are the cook's
                reply = voiced.put(siris.settings, reply)
            result.response = reply
            hidden = planned.tool in mine.PRIVATE and siris.settings.health_private and _may_leave(siris)
            siris.conversation.add_message(conversation_id, role="assistant", content="[Logged in Health; kept local.]" if hidden else reply)
            await self._emit({"type": "content", "delta": reply})
        return result

    @staticmethod
    def _again(siris: "SirisAI", name: str, arguments: dict[str, Any]) -> bool:
        """It's sent once more by itself if it doesn't take (app/core/followup.py)."""
        if name == "home_assistant_media_control":
            return arguments.get("action") in ("off", "volume")
        return came_true.repeatable(str(arguments.get("domain") or ""), str(arguments.get("service") or ""), arguments.get("service_data"))

    async def _several(self, siris: "SirisAI", conversation_id: str, several: later.Several) -> CortexResult:
        """Quick commands said together, one after another (4.85.0, app/cortex/later.py)."""
        said, ran, failed, only = await self._steps(siris, conversation_id, several.steps)
        if only is not None:
            return only
        text = several.reply if several.reply and not failed else later.together([s for s in said if s.strip()])   # a step with nothing to say for itself
        if self._not_so:
            if several.reply and not failed:   # its own words cover all the steps, and the steps' aren't for saying
                text = f"{'Sorry. ' if several.reply.startswith('Sorry') else ''}{' '.join(self._bad)}"
            text = f"{text} {outcome.promise(self._not_so == 'again')}"
        text = voiced.put(siris.settings, text)
        siris.conversation.add_message(conversation_id, role="assistant", content=text)
        await self._emit({"type": "content", "delta": text})
        return CortexResult(conversation_id=conversation_id, response=text, model_role="instant", plan=ran)

    async def _steps(self, siris: "SirisAI", conversation_id: str, steps: list[quick.QuickPlan]) -> tuple[list[str], list[ToolCallOutcome], int, CortexResult | None]:
        """(what to say for each, what ran, how many didn't, and the whole result when the only thing there was didn't run)."""
        said: list[str] = []
        ran: list[ToolCallOutcome] = []
        failed = 0
        self._not_so, self._bad = "", []
        for step in steps:
            result = await self._run_single_tool(
                siris, conversation_id, step.tool, step.arguments, confirmed=False, trigger="chat: quick command (no model needed)")
            if result.tool_call is None or result.error or result.pending_confirmation:
                if not ran and step is steps[-1]:
                    return said, ran, failed, result
                failed += 1
                what = re.sub(r"^(?:Done, |Okay, I'll |I'll )|(?: (?:is|are) \S+)?\.$", "", step.reply or step.tool.replace("_", " "))
                said.append(f"That didn't work for {what}.")
                continue
            ran.append(result.tool_call)
            output = result.tool_call.result
            if (check := outcome.take(step.tool)) is not None:
                said.append(outcome.instead(step.reply or "", check))
                self._bad.append(check.detail)
                self._not_so = "again" if self._again(siris, step.tool, step.arguments) or self._not_so == "again" else "look"
                continue
            said.append(quick.told(step.reply or (str(output["message"]) if isinstance(output, dict) and output.get("message") else "Done."), output))
        return said, ran, failed, None

    async def _mixed(self, siris: "SirisAI", conversation_id: str, prompt: str) -> CortexResult | None:
        """"Turn on the kitchen light and what's the weather?" (4.95.0, app/cortex/mixed.py)."""
        try:
            both = await asyncio.to_thread(mixed.plan, siris, prompt)
        except Exception:  # noqa: BLE001 - the model does it
            logger.info("Parting a command from a question failed", exc_info=True)
            return None
        if both is None:
            return None
        self.timer.path = "quick"
        said, ran, _, only = await self._steps(siris, conversation_id, both.steps)
        if only is not None:
            return only
        answers: list[str] = []
        private = siris.settings.health_private and _may_leave(siris)
        hidden = False
        for found in both.questions:
            text, looked = await asyncio.to_thread(instant.answer, siris, found, lambda name, arguments: siris.run_tool(
                name, arguments, conversation_id=conversation_id, trigger="chat: everyday question (no model needed)"))
            answers.append(text or "I couldn't find out the other part. Ask me that by itself.")
            for name, arguments, output in looked:
                mine = private and name in PRIVATE_TOOLS | mine.PRIVATE | {"bills_upcoming", "bill_paid"}
                hidden = hidden or mine
                siris.conversation.add_message(conversation_id, role="tool", content=json.dumps({"private": f"{name} result kept on this computer"} if mine else output),
                                               tool_name=name, tool_arguments=arguments)
                ran.append(ToolCallOutcome(name=name, arguments=arguments, result=output))
        done = later.together(said) + (f" {outcome.promise(self._not_so == 'again')}" if self._not_so else "")
        done = voiced.put(siris.settings, done)
        text = " ".join([done, *answers])
        siris.conversation.add_message(conversation_id, role="assistant", content=f"{done} [The rest was answered from private data; kept local.]" if hidden else text)
        await self._emit({"type": "content", "delta": text})
        return CortexResult(conversation_id=conversation_id, response=text, model_role="instant", plan=ran)

    async def _second_go(self, siris: "SirisAI", conversation_id: str, prompt: str) -> CortexResult | None:
        """"Try again", "that's wrong" (4.102.0, app/cortex/second_go.py). None with `_doubted` set: the model's, with
        the question put back; None without it: not that, or nothing to try again."""
        said = second_go.asked(prompt)
        was = await asyncio.to_thread(second_go.before, siris, conversation_id) if said is not None else None
        if said is None or was is None:
            return None
        changed = [name for name, _, output in was.ran if self._changes(siris, name) and not _failed(output)]
        if changed and said.kind == "wrong" and said.short and set(changed) <= {"set_reminder", "change_reminder", "calendar_create_event"}:   # "that's not right, I said 6"
            return await self._quick(siris, conversation_id, f"actually, make that {said.more}")
        if changed:   # it did something: only a home command that does no harm twice
            if said.kind != "again" or set(changed) != {"home_assistant_call_service"} or re.search(r"\btoggle\b", json.dumps([a for _, a, _ in was.ran])):
                return None
            planned = await asyncio.to_thread(quick.plan, siris, was.request)
            return await self._quick(siris, conversation_id, was.request) if isinstance(planned, quick.QuickPlan) else None
        if said.kind == "wrong":
            await asyncio.to_thread(stumbles.note, siris, was.request, "wrong")
            await asyncio.to_thread(reworded.forget, siris, was.request)
            if was.goes >= second_go.MOST:
                self.timer.path = "quick"
                text = second_go.enough(was)
                text = voiced.put(siris.settings, text)
                siris.conversation.add_message(conversation_id, role="assistant", content=text)
                await self._emit({"type": "content", "delta": text})
                return CortexResult(conversation_id=conversation_id, response=text, model_role="instant")
            if said.more:   # "no, I asked about the bathroom", "no, I asked how humid it is"
                for whole in await asyncio.to_thread(second_go.instead, siris, was, said):
                    found = await self._instant(siris, conversation_id, whole)
                    if found is not None:
                        return found
            second_go.block(was)
        else:
            failed = second_go.failed(was)
            if failed and (done := await self._quick(siris, conversation_id, was.request)) is not None:
                return done
            self._reworded = lambda text: second_go.compared(was, text)
            try:
                found = await self._instant(siris, conversation_id, was.request)
            finally:
                self._reworded = None
            if found is not None:
                return found
            if not was.ran and not failed:   # "try again" after a joke: another joke
                return None
        self._doubted = (was, said)
        return None

    async def _note_stumble(self, siris: "SirisAI", conversation_id: str, said: str, result: CortexResult) -> None:
        """Keeps what it couldn't do, and offers to learn the words when saying it another way worked (app/learning/stumbles.py)."""
        easy = self.timer.path == "quick" and result.model_role != "clarify"
        try:
            ask = await asyncio.to_thread(stumbles.after, siris, conversation_id, said, result, easy)
        except Exception:  # noqa: BLE001 - never in the way of an answer
            logger.info("Noting what couldn't be done failed", exc_info=True)
            return
        if ask and result.response:
            answer = result.response
            result.response = f"{answer} {ask}"
            siris.conversation.replace_answer(conversation_id, answer, result.response)
            await self._emit({"type": "content", "delta": f" {ask}"})

    async def _carry_on(self, siris: "SirisAI", conversation_id: str, prompt: str) -> CortexResult | None:
        """"A bit brighter", "make that 30 minutes", "and eggs" (4.119.0, app/cortex/carry_on.py)."""
        try:
            meant = await asyncio.to_thread(carry_on.whole, siris, conversation_id, prompt)
        except Exception:  # noqa: BLE001 - the model reads the conversation, then
            logger.info("Working out what a short message follows on from failed", exc_info=True)
            return None
        if meant is None:
            return None
        if isinstance(meant, later.Several):
            self.timer.path = "quick"
            return await self._several(siris, conversation_id, meant)
        return await self._quick(siris, conversation_id, meant) or await self._instant(siris, conversation_id, meant)

    async def _misheard(self, siris: "SirisAI", conversation_id: str, prompt: str) -> CortexResult | None:
        """"Turn of the launch lamp" (4.99.0, app/cortex/misheard.py)."""
        try:
            meant = await asyncio.to_thread(misheard.mend, siris, prompt, conversation_id)
        except Exception:  # noqa: BLE001 - the model does it
            logger.info("Working out what was misheard failed", exc_info=True)
            return None
        if meant is None:
            return None
        if isinstance(meant, clarify.Question):
            return await self._ask_which(siris, conversation_id, meant)
        return await self._quick(siris, conversation_id, meant) or await self._instant(siris, conversation_id, meant)

    async def _other_words(self, siris: "SirisAI", conversation_id: str, prompt: str) -> CortexResult | None:
        """"How toasty is the study?" (4.112.0, app/cortex/reworded.py)."""
        try:
            with self.timer.stage("wording"):
                found = await reworded.meant(siris, prompt, conversation_id)
            if found is None:
                return None
            if found.does and not found.known:
                planned = await asyncio.to_thread(quick.plan, siris, found.text, conversation_id)
                if not isinstance(planned, quick.QuickPlan):
                    return None
                await asyncio.to_thread(reworded.asking, siris, conversation_id, found)
                return await self._ask_which(siris, conversation_id, clarify.Question(
                    [clarify.Option(found.text, planned.tool, planned.arguments, planned.reply)], text=f"Do you mean \"{found.text}\"?"))
            answer = await self._quick(siris, conversation_id, found.text) if found.does else None
            answer = answer or await self._instant(siris, conversation_id, found.text) or await self._quick(siris, conversation_id, found.text)
        except Exception:  # noqa: BLE001 - the ordinary way, then
            logger.info("Working out another wording failed", exc_info=True)
            return None
        if answer is not None and not answer.error and not answer.pending_confirmation:
            await asyncio.to_thread(reworded.keep, siris, found.said, found.line)
        return answer

    async def _ask_which(self, siris: "SirisAI", conversation_id: str, question: clarify.Question) -> CortexResult:
        """"Did you mean the Lounge Lamp or the Lounge Strip?" (4.67, app/cortex/clarify.py)."""
        self.timer.path = "quick"
        text = clarify.ask(siris, conversation_id, question)
        text = voiced.put(siris.settings, text)
        siris.conversation.add_message(conversation_id, role="assistant", content=text)
        await self._emit({"type": "content", "delta": text})
        return CortexResult(conversation_id=conversation_id, response=text, model_role="clarify")

    async def _offered_yes(self, siris: "SirisAI", conversation_id: str, prompt: str) -> CortexResult | None:
        """The answer to "Shall I turn them off?" (4.88.0, app/cortex/offer.py)."""
        was_teaching = offer.teaching(siris, conversation_id)
        steps = await asyncio.to_thread(offer.answered, siris, conversation_id, prompt)
        if steps is None:
            return None
        self.timer.path = "quick"
        if steps:
            return await self._several(siris, conversation_id, later.Several(steps))
        text = "Okay, I won't." if was_teaching else "Okay, I'll leave them."
        text = voiced.put(siris.settings, text)
        siris.conversation.add_message(conversation_id, role="assistant", content=text)
        await self._emit({"type": "content", "delta": text})
        return CortexResult(conversation_id=conversation_id, response=text, model_role="instant")

    async def _which_one(self, siris: "SirisAI", conversation_id: str, prompt: str) -> CortexResult | None:
        """The answer to "Did you mean...?": do that one, or both, or neither."""
        chosen = clarify.answered(siris, conversation_id, prompt)
        if chosen is None:
            return None
        self.timer.path = "quick"
        options, phrase = chosen
        await asyncio.to_thread(reworded.settled, siris, conversation_id, bool(options))
        said: list[str] = []
        ran: list[ToolCallOutcome] = []
        for option in options:
            result = await self._run_single_tool(
                siris, conversation_id, option.tool, option.arguments, confirmed=False, trigger="chat: you said which one you meant",
            )
            if result.pending_confirmation or result.error or result.tool_call is None:
                return result
            ran.append(result.tool_call)
            told = result.tool_call.result.get("message") if option.reply is None and isinstance(result.tool_call.result, dict) else None
            if (check := outcome.take(option.tool)) is not None:   # 4.107.0
                said.append(f"{outcome.instead(option.reply or '', check)} {outcome.promise(self._again(siris, option.tool, option.arguments))}")
                continue
            said.append(quick.told(option.reply if option.reply and option.reply != "Done." else str(told) if told else f"Done, the {option.label}.", result.tool_call.result))
        if len(options) == 1 and phrase:
            try:
                quick.learn(siris, phrase, options[0].tool, options[0].arguments)
            except Exception:  # noqa: BLE001
                logger.debug("Learning which one was meant failed", exc_info=True)
        text = " ".join(said) or "Okay, I've left them alone."
        text = voiced.put(siris.settings, text)
        siris.conversation.add_message(conversation_id, role="assistant", content=text)
        await self._emit({"type": "content", "delta": text})
        return CortexResult(conversation_id=conversation_id, response=text, model_role="clarify",
                            tool_call=ran[0] if len(ran) == 1 else None, plan=ran if len(ran) > 1 else [])

    async def _instant(self, siris: "SirisAI", conversation_id: str, prompt: str) -> CortexResult | None:
        """An everyday question read straight from its tool and worded without the model (4.67, app/cortex/instant.py)."""
        try:
            found = await asyncio.to_thread(instant.match, siris, prompt, conversation_id)
        except Exception:  # noqa: BLE001 - Home Assistant down, say: the model explains
            logger.info("Recognising an everyday question failed", exc_info=True)
            quiet = away.who_is_silent(siris)
            if quiet is None or "Home Assistant" in quiet or not is_question(prompt):   # that one's _house_away's
                return None
            told = away.cannot_tell(quiet)   # 4.132.0
            found = instant.Instant([], lambda: told)
        if found is None:
            return None
        for i, (name, arguments) in enumerate(found.calls):
            if i not in found.skipped:
                await self._emit({"type": "tool_start", "name": name, "arguments": arguments})
        with self.timer.stage("tool"):
            text, ran = await asyncio.to_thread(instant.answer, siris, found, lambda name, arguments: siris.run_tool(
                name, arguments, conversation_id=conversation_id, trigger="chat: everyday question (no model needed)"))
        for i, (name, _) in enumerate(found.calls):
            if i not in found.skipped:
                await self._emit({"type": "tool_end", "name": name, "status": "ok" if any(r[0] == name for r in ran) else "error"})
        if text is None:   # 4.131.0: it was understood, and what knows the answer isn't there: the model can't reach it either
            quiet = await asyncio.to_thread(away.who_is_silent, siris)
            if quiet is None:
                return None
            text = away.cannot_tell(quiet)
        if self._reworded is not None:
            text = self._reworded(text)
        if found.offer is not None:
            try:
                steps, asks = await asyncio.to_thread(found.offer)
                if steps:
                    text = f"{text} {asks}"
                    await asyncio.to_thread(offer.make, siris, conversation_id, steps)
            except Exception:  # noqa: BLE001 - the answer stands without the offer
                logger.info("Offering to turn things off failed", exc_info=True)
        text = text if found.as_is else voiced.put(siris.settings, text)
        set_turn_question(prompt)   # "Cleanuparr removed 3" answers a question: it isn't SirisAI saying it did something
        self.timer.path = "quick"
        # Health and money aren't kept in the conversation when a later question could send it to a hosted model
        # (as _private_answer does for the model's own answers).
        private = [n for n, _, _ in ran if n in PRIVATE_TOOLS | mine.PRIVATE | {"bills_upcoming", "bill_paid"}] if siris.settings.health_private and _may_leave(siris) else []
        for name, arguments, output in ran:
            kept = {"private": f"{name} result kept on this computer"} if name in private else output
            siris.conversation.add_message(conversation_id, role="tool", content=json.dumps(kept), tool_name=name, tool_arguments=arguments)
        siris.conversation.add_message(conversation_id, role="assistant", content=f"[Answered from private data with {private[0]}; kept local.]" if private else text)
        await self._emit({"type": "content", "delta": text})
        outcomes = [ToolCallOutcome(name=n, arguments=a, result=r) for n, a, r in ran]
        return CortexResult(conversation_id=conversation_id, response=text, model_role="instant",
                            tool_call=outcomes[0] if len(outcomes) == 1 else None, plan=outcomes if len(outcomes) > 1 else [])

    def _learn_quick(self, siris: "SirisAI", prompt: str, result: CortexResult) -> None:
        """A short request the model answered with one home action: count it
        towards a learned quick command (app/cortex/quick.py)."""
        if self.timer.path == "quick" or result.error or result.pending_confirmation or self._doubted is not None:
            return
        outcomes = [o for o in [*result.plan, *( [result.tool_call] if result.tool_call else [])] if o.name in quick.LEARNABLE]
        if len(outcomes) != 1:
            return
        try:
            quick.learn(siris, prompt, outcomes[0].name, outcomes[0].arguments)
        except Exception:  # noqa: BLE001
            logger.debug("Learning a quick command failed", exc_info=True)

    async def _process_inner(
        self,
        siris: "SirisAI",
        conversation_id: str,
        prompt: str,
        *,
        use_context: bool = True,
        use_tools: bool = True,
        use_planner: bool = False,
        model_role: str | None = None,
        images: list[bytes] | None = None,
        as_said: str | None = None,
    ) -> CortexResult:
        assert siris.llm is not None
        assert siris.model_router is not None

        image_note: str | None = None
        if images:
            await self._emit({"type": "status", "message": "Looking at the image"})
            image_note = await self._describe_images(siris, prompt, images)
        stored_prompt = (as_said or prompt) if image_note is None else f"{prompt}\n\n[[image: {image_note}]]"
        siris.conversation.add_message(conversation_id, role="user", content=stored_prompt)
        taint.begin_turn("", prompt)   # again below with the background context, when it's the model's
        if use_tools and card_reply.current() is not None:   # the shortcuts below read a message by itself
            kept = await self._card_answer(siris, conversation_id, prompt)
            if kept is not None:
                return kept
        elif use_tools and not images:
            learned = await self._learn_from_chat(siris, conversation_id, prompt)
            if learned is not None:
                return learned
            explained = await self._why(siris, conversation_id, prompt)
            if explained is not None:
                return explained
            dug = await self._dig(siris, conversation_id, prompt)
            if dug is not None:
                return dug
            agreed = await self._offered_yes(siris, conversation_id, prompt)
            if agreed is not None:
                return agreed
            settled = await self._which_one(siris, conversation_id, prompt)
            if settled is not None:
                return settled
            quick_result = await self._quick(siris, conversation_id, prompt)
            if quick_result is not None:
                return quick_result
            once_more = await self._second_go(siris, conversation_id, prompt)
            if once_more is not None:
                return once_more
            known = await self._instant(siris, conversation_id, prompt) if self._doubted is None else None
            if known is not None:
                return known
            if self._doubted is not None:   # "that's wrong": the model gets the question again, not those two words
                as_said, prompt = as_said or prompt, second_go.question(*self._doubted)
            two = await self._mixed(siris, conversation_id, prompt) if self._doubted is None else None
            if two is not None:
                return two
            gone = await self._house_away(siris, conversation_id, prompt, away.silent(siris))   # 4.131.0
            if gone is not None:
                return gone
            carried = await self._carry_on(siris, conversation_id, prompt) if self._doubted is None else None
            if carried is not None:
                return carried
            put_right = await self._misheard(siris, conversation_id, prompt) if self._doubted is None else None
            if put_right is not None:
                return put_right
        messages = self._load_messages(siris, conversation_id)
        if as_said is not None and as_said != prompt:   # the conversation keeps "movie time"; the model gets what it means
            for m in reversed(messages):
                if m.get("role") == "user":
                    m["content"] = prompt
                    break
        # 4.57: "and tomorrow?" or "who watched it?" says little by itself: tools, memories and notes are looked up
        # with the question it follows on from.
        about = follow_up.in_full(prompt, messages) if self._doubted is None else prompt
        set_turn_question(about)

        chatting = use_tools and not images and self._doubted is None and card_reply.current() is None and talk.chatting(prompt, messages)   # 4.69: no tools for just talking

        if use_tools and not images and not chatting and self._doubted is None and card_reply.current() is None and about == prompt:   # 4.112.0
            other_words = await self._other_words(siris, conversation_id, prompt)
            if other_words is not None:
                return other_words

        # Choosing tools doesn't depend on the context, so it runs alongside
        # gathering it (4.6) instead of after.
        tools_task: asyncio.Task | None = None
        if use_tools:
            recent_tools = [
                call["function"]["name"]
                for m in messages[-10:]
                for call in (m.get("tool_calls") or [])
            ]

            async def choose_tools() -> list[dict[str, Any]]:
                with self.timer.stage("tools"):
                    return await asyncio.to_thread(siris.available_tool_specs, about, recent_tools)

            tools_task = asyncio.create_task(choose_tools())

        # Persona (a hardening pass, milestone 45) comes before context --
        # "who you are" ahead of "here's what's currently relevant" -- and
        # applies regardless of use_context, a separate concern (tone, not
        # situational data).
        #
        # The context block (the time, live system load, memories matched to
        # this message) changes every turn, so it goes just before the newest
        # message rather than at the top (4.6): Ollama reuses its cached work
        # for the longest unchanged start of the prompt, and with the context
        # first that was only ever the persona.
        system_messages: list[dict[str, Any]] = []
        context_messages: list[dict[str, Any]] = []
        context_text: str | None = None
        if persona_text := persona.system_text(siris.settings):  # 6.7: the style, then your own instructions
            system_messages.append({"role": "system", "content": persona_text})
        if use_context:
            await self._emit({"type": "status", "message": "Gathering context"})
            with self.timer.stage("context"):
                context_text = await asyncio.to_thread(siris.context.build, siris, about)
            if context_text and OPEN_QUESTION in context_text:
                chatting = False   # a few words may be the answer to today's question, which is saved with a tool
            if context_text:
                context_messages.append({"role": "system", "content": f"Context (may or may not be relevant):\n{context_text}" + (f"\n\n{talk.TALKING}" if chatting else "")})
        user_text = "\n".join(_IMAGE_NOTE_RE.sub("", m["content"] or "") for m in messages if m.get("role") == "user")
        taint.begin_turn(context_text if use_context else "", f"{user_text}\n{prompt}")
        # What an image says is the image's words, not the user's: text read
        # off a photo (a sign, a screen) mustn't count as something they said.
        for note in _IMAGE_NOTE_RE.findall("\n".join(m["content"] or "" for m in messages if m.get("role") == "user")):
            taint.add_untrusted(note)
        if trial.arm(siris) == "old":  # an "old" day of the speed trial (app/cortex/trial.py)
            messages = [*system_messages, *context_messages, *messages]
        else:
            messages = [*system_messages, *messages[:-1], *context_messages, *messages[-1:]]

        if self._doubted is not None:
            messages.append({"role": "system", "content": second_go.nudge(*self._doubted)})
        tools = await tools_task if tools_task is not None else None
        if chatting:
            tools = None
        # 4.69: a short follow-up isn't a simple question: the model is picked by the question it follows on from.
        resolved_role, llm_client = siris.model_router.pick(siris.llm, about, role=model_role)
        if model_role is None and (hosted := cloud.choose(siris, prompt)) is not None:
            # 7.27: a hard question, and a hosted model is allowed for it (app/llm/cloud.py)
            resolved_role, llm_client = "cloud", hosted
            cloud.count(siris)

        if tools:
            self._offered = (messages, llm_client, tools)

        if use_planner:
            self.timer.path = "planner"
            with self.timer.stage("model"):
                planned = await self._run_planned(siris, conversation_id, messages, tools, llm_client, resolved_role)
            planned.used_planner = True
            return planned

        await self._emit({"type": "status", "message": "Thinking"})
        try:
            with self.timer.stage("model"):
                result = await generate_with_events(llm_client, messages, self.on_event, tools=tools)
        except Exception:
            logger.exception("LLM generate() failed")
            hosted = cloud.fallback(siris, prompt) if resolved_role != "cloud" else None
            if hosted is None:
                return await self._model_down(siris, conversation_id, resolved_role, prompt)
            try:   # 7.27: the local model is down; the hosted one answers (SIRISAI_CLOUD_LLM_WHEN)
                cloud.count(siris)
                with self.timer.stage("model"):
                    result = await generate_with_events(hosted, messages, self.on_event, tools=tools)
                resolved_role, llm_client = "cloud", hosted
            except Exception:
                logger.exception("Hosted model fallback failed too")
                return await self._model_down(siris, conversation_id, resolved_role, prompt)

        if result.tool_calls:
            call = result.tool_calls[0]
            return await self._run_single_tool(
                siris,
                conversation_id,
                call.name,
                call.arguments,
                confirmed=False,
                model_role=resolved_role,
                messages=messages,
                llm_client=llm_client,
                trigger="chat: model chose this tool while responding to the user's request",
                tools=tools,
            )

        siris.conversation.add_message(conversation_id, role="assistant", content=result.text)
        return CortexResult(conversation_id=conversation_id, response=result.text, model_role=resolved_role)

    async def confirm(
        self, siris: "SirisAI", conversation_id: str, name: str, arguments: dict[str, Any], *, use_planner: bool = False
    ) -> CortexResult:
        """Actually run a tool call a previous result flagged as
        `pending_confirmation` -- the human has now explicitly approved it.
        Once a real answer comes back, runs automatic memory extraction
        (see module docstring, and process()) as a side effect before
        returning it -- a confirmed real action is, if anything, more
        likely to be worth remembering than idle chat.

        `use_planner` is for when that confirmation came from a planner run
        that stopped mid-plan (the original response carried `plan` rather
        than `tool_call` -- see `PlanResult.pending_confirmation`): rather
        than this turn ending after just the one confirmed step, the
        confirmed tool's result is fed into the same kind of loop that
        stopped for it, and `Planner.run()` picks up from there -- further
        tool calls, another `pending_confirmation` if one of those also
        needs approval, or a final answer. `plan` on the result returned is
        the confirmed step followed by whatever the continuation executed
        (this turn's work, same as `process()`'s `plan` is this turn's --
        the earlier steps from before the confirmation are still visible
        via GET /siris/conversations/{id}, not repeated here).

        Without `use_planner` (default), behavior is unchanged from before
        this: the confirmed tool runs, gets one follow-up call for a final
        answer, and the turn ends there -- same as confirming a single
        non-planned tool call always has."""
        outcome.begin()
        result = await self._confirm_inner(siris, conversation_id, name, arguments, use_planner=use_planner)
        self._finalize(siris, result)
        await self._emit({"type": "final", "result": result})
        await self._maybe_extract_memory(siris, conversation_id, f"(user confirmed: {name})", result)
        return result

    async def _confirm_inner(
        self, siris: "SirisAI", conversation_id: str, name: str, arguments: dict[str, Any], *, use_planner: bool = False
    ) -> CortexResult:
        messages = self._load_messages(siris, conversation_id)
        if persona_text := persona.system_text(siris.settings):
            messages = [{"role": "system", "content": persona_text}, *messages]
        confirmed = await self._run_single_tool(
            siris,
            conversation_id,
            name,
            arguments,
            confirmed=True,
            messages=None if use_planner else messages,
            llm_client=None if use_planner else siris.llm,
            trigger="chat: user explicitly confirmed a previously-proposed action",
        )
        if not use_planner or confirmed.error or confirmed.tool_call is None or siris.llm is None:
            confirmed.used_planner = use_planner
            return confirmed

        continuation_messages = [
            *messages,
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"function": {"name": name, "arguments": arguments}}],
            },
            {"role": "tool", "content": json.dumps(confirmed.tool_call.result)},
        ]
        # 7.17: the tools for what was asked, not all ~250 (a small model loses its way in them).
        asked = next((str(m.get("content") or "") for m in reversed(messages) if m.get("role") == "user"), "")
        tools = siris.available_tool_specs(asked, [name]) if asked else siris.available_tool_specs()
        rest = await self._run_planned(siris, conversation_id, continuation_messages, tools, siris.llm, "general")
        return CortexResult(
            conversation_id=conversation_id,
            response=rest.response,
            plan=[confirmed.tool_call, *rest.plan],
            pending_confirmation=rest.pending_confirmation,
            model_role=rest.model_role,
            error=rest.error,
            permission_denied=rest.permission_denied,
            used_planner=True,
        )

    @staticmethod
    async def _describe_images(siris: "SirisAI", prompt: str, images: list[bytes]) -> str:
        """What the vision model sees in the attached images, framed by the
        user's question -- stored with their message (see _IMAGE_NOTE_RE) so
        later turns can still refer to the picture."""
        count = f"{len(images)} images" if len(images) > 1 else "an image"
        if siris.vision is None:
            return f"the user attached {count}, but image understanding isn't set up (SIRISAI_VISION_MODEL), so it couldn't be looked at"
        question = (
            f"The user sent this with the message: {prompt!r}\n"
            "Describe the image in detail, focusing on what's relevant to that message. "
            "Transcribe any visible text exactly."
        )
        try:
            description = await asyncio.to_thread(siris.vision.describe, images, question)
        except Exception:
            logger.exception("Vision model call failed")
            return f"the user attached {count}, but the vision model failed to look at it"
        return f"the user attached {count}; a vision model described it as: {description}"

    @staticmethod
    def _raw_messages(siris: "SirisAI", conversation_id: str) -> list[dict[str, Any]]:
        """The whole conversation, uncompacted (for the background summary)."""
        out: list[dict[str, Any]] = []
        for m in siris.conversation.get_messages(conversation_id):
            if m["role"] == "tool":
                out.append({"role": "assistant", "content": "", "tool_calls": [{"function": {"name": m["tool_name"], "arguments": m["tool_arguments"] or {}}}]})
                out.append({"role": "tool", "content": m["content"]})
            elif m["role"] in ("user", "assistant"):
                out.append({"role": m["role"], "content": m["content"]})
        return out

    @staticmethod
    def _load_messages(siris: "SirisAI", conversation_id: str) -> list[dict[str, Any]]:
        """Replay persisted history as real chat messages -- user/assistant
        text verbatim, and a persisted "tool" row expanded back into the
        same assistant-tool_calls + tool-result pair this module builds
        in-turn (_run_single_tool's follow_up_messages, _run_planned's
        working_messages), so a tool call from a prior turn is real
        context on later turns too, not just whatever text the model
        produced about it. This was milestone 10's explicitly-flagged gap
        ("persisted but not yet replayed... full tool-result round-
        tripping remains future work") -- closing it here."""
        history = siris.conversation.get_messages(conversation_id)
        messages: list[dict[str, Any]] = []
        for m in history:
            if m["role"] == "tool":
                messages.append(
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{"function": {"name": m["tool_name"], "arguments": m["tool_arguments"] or {}}}],
                    }
                )
                messages.append({"role": "tool", "content": reading.again(siris, m["content"] or "")})
            elif m["role"] in ("user", "assistant"):
                messages.append({"role": m["role"], "content": m["content"]})
        return conversation_history.compact(siris, conversation_id, messages)   # 7.6: within what the model can read

    async def _run_single_tool(
        self,
        siris: "SirisAI",
        conversation_id: str,
        name: str,
        arguments: dict[str, Any],
        *,
        confirmed: bool,
        model_role: str = "general",
        messages: list[dict[str, Any]] | None = None,
        llm_client: Any = None,
        trigger: str,
        hops: int = 0,
        tools: list[dict[str, Any]] | None = None,
    ) -> CortexResult:
        """Run one tool through SirisAI.run_tool() (full permission gating
        and audit logging), persist the exchange, and -- when a
        messages/llm_client are given -- feed the result back to the model
        for a final natural-language answer (a second round-trip). Falls
        back to the tool-call-only result if that follow-up call fails or
        produces no text; a raw tool result is already an acceptable
        answer, the follow-up is a best-effort upgrade."""
        if messages is not None and not confirmed:   # 4.67: the model chose the device; is it the one that was named?
            name = real_name(siris, name, tools)
            settled = await asyncio.to_thread(settle_device, siris, messages, name, arguments)
            if settled.question is not None:
                return await self._ask_which(siris, conversation_id, settled.question)
            arguments = settled.arguments
        await self._emit({"type": "tool_start", "name": name, "arguments": arguments})
        refused = None if confirmed else refusal(siris, name, messages, tools, arguments)
        if refused is not None:
            await self._emit({"type": "tool_end", "name": name, "status": "error"})
            return await self._recover(siris, conversation_id, name, arguments, refused, model_role=model_role,
                                       messages=messages, llm_client=llm_client, tools=tools, hops=hops)
        try:
            with self.timer.stage("tool"):
                output = await asyncio.to_thread(
                    siris.run_tool, name, arguments, conversation_id=conversation_id, confirmed=confirmed, trigger=trigger
                )
        except ConfirmationRequired:
            await self._emit({"type": "tool_end", "name": name, "status": "needs_confirmation"})
            return CortexResult(conversation_id=conversation_id, pending_confirmation=(name, arguments), model_role=model_role)
        except PermissionError as exc:
            await self._emit({"type": "tool_end", "name": name, "status": "error"})
            return CortexResult(conversation_id=conversation_id, model_role=model_role, error=str(exc), permission_denied=True)
        except Exception as exc:
            await self._emit({"type": "tool_end", "name": name, "status": "error"})
            logger.exception("Tool '%s' failed", name)
            # Same follow-up-synthesis treatment as a successful result
            # (below) rather than a bare error straight to the client --
            # live-hit case: unifi_list_clients always raises (the cloud
            # API it talks to has no client-listing endpoint at all), and
            # surfacing that as a raw "Tool 'unifi_list_clients' failed."
            # is exactly the kind of implementation detail the plain-
            # English-only chat UI (see app/web/static/index.html) isn't
            # supposed to show. Falls back to the old hard-error shape
            # only if synthesis itself isn't available or fails too.
            return await self._recover(siris, conversation_id, name, arguments, {"error": plain_errors.say(exc, name)}, model_role=model_role,
                                       messages=messages, llm_client=llm_client, tools=tools, hops=hops)

        await self._emit({"type": "tool_end", "name": name, "status": "ok"})
        if _failed(output) and tools and llm_client is not None and messages is not None:
            return await self._recover(siris, conversation_id, name, arguments, output, model_role=model_role,
                                       messages=messages, llm_client=llm_client, tools=tools, hops=hops)
        if name in PRIVATE_TOOLS and siris.settings.health_private and not _is_local(siris, llm_client):
            return await self._private_answer(siris, conversation_id, name, arguments, output, messages, model_role)
        # What you log about your health is kept out of a talk a hosted model may read later (4.100.0).
        hidden = llm_client is None and name in mine.PRIVATE and siris.settings.health_private and _may_leave(siris)
        siris.conversation.add_message(
            conversation_id, role="tool", content=json.dumps({"private": f"{name} result kept on this computer"} if hidden else output),
            tool_name=name, tool_arguments={} if hidden else arguments
        )
        tool_call = ToolCallOutcome(name=name, arguments=arguments, result=output)

        if llm_client is not None and messages is not None:
            follow_up_messages = [
                *messages,
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"function": {"name": name, "arguments": arguments}}],
                },
                {"role": "tool", "content": for_model(output, siris)},
                {"role": "system", "content": _SYNTHESIS_HONESTY_NUDGE},
            ]
            await self._emit({"type": "status", "message": "Writing answer"})
            try:
                # No `tools` offered here on purpose -- this call is meant
                # to produce a final text answer, not choose another tool.
                with self.timer.stage("answer"):
                    follow_up = await generate_with_events(llm_client, follow_up_messages, self.on_event)
            except Exception:
                logger.exception("Follow-up LLM call after tool '%s' failed", name)
            else:
                repeat = bool(follow_up.tool_calls) and (follow_up.tool_calls[0].name, follow_up.tool_calls[0].arguments) == (name, arguments)
                if follow_up.tool_calls and hops < MAX_FOLLOW_UP_CALLS and not repeat:
                    # 6.7: the answer asked for one more tool ("let me check the note"): run it and answer from both.
                    nxt = follow_up.tool_calls[0]
                    chained = await self._run_single_tool(
                        siris, conversation_id, nxt.name, nxt.arguments, confirmed=False, model_role=model_role,
                        messages=follow_up_messages[:-1], llm_client=llm_client,
                        trigger="chat: model chose this tool while answering", hops=hops + 1, tools=tools,
                    )
                    if chained.response or chained.pending_confirmation or chained.error:
                        return chained
                if follow_up.text:
                    siris.conversation.add_message(conversation_id, role="assistant", content=follow_up.text)
                    return CortexResult(
                        conversation_id=conversation_id, response=follow_up.text, tool_call=tool_call, model_role=model_role
                    )

        return CortexResult(conversation_id=conversation_id, tool_call=tool_call, model_role=model_role)

    async def _recover(
        self,
        siris: "SirisAI",
        conversation_id: str,
        name: str,
        arguments: dict[str, Any],
        error_payload: Any,
        *,
        model_role: str,
        messages: list[dict[str, Any]] | None,
        llm_client: Any,
        tools: list[dict[str, Any]] | None,
        hops: int,
    ) -> CortexResult:
        """4.48: a tool failed, didn't exist, wasn't allowed for a question, or found nothing. The model sees why,
        gets the turn's tools again to try another way (up to MAX_FOLLOW_UP_CALLS more calls), and is told not to
        answer over the gap. Whatever happens, the turn ends with words: the chat never stays empty."""
        siris.conversation.add_message(
            conversation_id, role="tool", content=json.dumps(error_payload), tool_name=name, tool_arguments=arguments
        )
        error_text = str(error_payload.get("error") if isinstance(error_payload, dict) else error_payload)
        if llm_client is None or messages is None:
            return CortexResult(conversation_id=conversation_id, model_role=model_role, error=_fallback_answer(name, error_text))
        follow_up_messages = [
            *messages,
            {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]},
            {"role": "tool", "content": json.dumps(error_payload)},
            {"role": "system", "content": _ERROR_NUDGE},
        ]
        can_retry = bool(tools) and hops < MAX_FOLLOW_UP_CALLS
        await self._emit({"type": "status", "message": "Writing answer"})
        try:
            with self.timer.stage("answer"):
                follow_up = await generate_with_events(
                    llm_client, follow_up_messages, self.on_event, **({"tools": tools} if can_retry else {})
                )
        except Exception:
            logger.exception("Follow-up LLM call after tool '%s' failed", name)
            follow_up = None
        if follow_up is not None and follow_up.tool_calls and can_retry:
            nxt = follow_up.tool_calls[0]
            if (nxt.name, nxt.arguments) != (name, arguments):
                chained = await self._run_single_tool(
                    siris, conversation_id, nxt.name, nxt.arguments, confirmed=False, model_role=model_role,
                    messages=follow_up_messages[:-1], llm_client=llm_client,
                    trigger="chat: model chose this tool after another one failed", hops=hops + 1, tools=tools,
                )
                if chained.response or chained.pending_confirmation or chained.permission_denied:
                    return chained
        text = (follow_up.text if follow_up is not None else None) or _fallback_answer(name, error_text)
        siris.conversation.add_message(conversation_id, role="assistant", content=text)
        return CortexResult(conversation_id=conversation_id, response=text, model_role=model_role)

    async def _private_answer(
        self, siris: "SirisAI", conversation_id: str, name: str, arguments: dict[str, Any], output: Any,
        messages: list[dict[str, Any]] | None, model_role: str,
    ) -> CortexResult:
        """Health data never goes to a cloud model (SIRISAI_HEALTH_PRIVATE): a
        local model writes the answer when one is set up, else SirisAI's own
        summary is the answer. The conversation keeps a placeholder instead of
        the numbers, so later turns sent to the cloud model don't carry them."""
        local = _local_client(siris)
        text = None
        if local is not None and messages is not None:
            follow_up_messages = [
                *messages,
                {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]},
                {"role": "tool", "content": for_model(output, siris)},
                {"role": "system", "content": _SYNTHESIS_HONESTY_NUDGE},
            ]
            await self._emit({"type": "status", "message": "Writing answer (on this computer)"})
            try:
                text = (await generate_with_events(local, follow_up_messages, self.on_event)).text
            except Exception:
                logger.exception("Local model failed on a private health answer")
        if not text:
            text = output.get("text") if isinstance(output, dict) and output.get("text") else _health_text(siris)
        siris.conversation.add_message(
            conversation_id, role="tool", content=json.dumps({"private": f"{name} result kept on this computer"}), tool_name=name, tool_arguments=arguments
        )
        siris.conversation.add_message(conversation_id, role="assistant", content=f"[Answered from private health data with {name}; kept local.]")
        tool_call = ToolCallOutcome(name=name, arguments=arguments, result=output)
        return CortexResult(conversation_id=conversation_id, response=text, tool_call=tool_call, model_role="local" if local else model_role)

    async def _run_planned(
        self,
        siris: "SirisAI",
        conversation_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        llm_client: Any,
        model_role: str,
    ) -> CortexResult:
        if tools and siris.settings.health_private and not _is_local(siris, llm_client):
            # A plan feeds every result straight back to the model, so health
            # data (SIRISAI_HEALTH_PRIVATE) isn't offered to a cloud one here.
            tools = [t for t in tools if (t.get("function") or t).get("name") not in PRIVATE_TOOLS]
        try:
            plan_result = await Planner(max_steps=self.max_plan_steps, on_event=self.on_event).run(
                siris, conversation_id, messages, tools, llm_client
            )
        except Exception:
            logger.exception("Planner's LLM generate() failed")
            return await self._model_down(siris, conversation_id, model_role, get_turn_question())

        for step in plan_result.steps:
            siris.conversation.add_message(
                conversation_id, role="tool", content=json.dumps(step.result), tool_name=step.name, tool_arguments=step.arguments
            )
        plan = [ToolCallOutcome(name=s.name, arguments=s.arguments, result=s.result) for s in plan_result.steps]

        if plan_result.pending_confirmation:
            name, arguments = plan_result.pending_confirmation
            return CortexResult(
                conversation_id=conversation_id, plan=plan, pending_confirmation=(name, arguments), model_role=model_role
            )

        if plan_result.error:
            return CortexResult(
                conversation_id=conversation_id,
                plan=plan,
                model_role=model_role,
                error=plan_result.error,
                permission_denied=plan_result.permission_denied,
            )

        if plan_result.question is not None:
            asked = await self._ask_which(siris, conversation_id, plan_result.question)
            asked.plan = plan
            return asked

        if plan_result.final_text:
            siris.conversation.add_message(conversation_id, role="assistant", content=plan_result.final_text)

        return CortexResult(conversation_id=conversation_id, response=plan_result.final_text, plan=plan, model_role=model_role)

    @staticmethod
    def _tools_run(result: "CortexResult") -> list[str]:
        outcomes = list(result.plan)
        if result.tool_call is not None:
            outcomes.append(result.tool_call)
        return [o.name for o in outcomes]

    @staticmethod
    def _failed_saves(result: "CortexResult") -> bool:
        ran = [*result.plan, *([result.tool_call] if result.tool_call else [])]
        return any(o.name in card_reply.SAVERS and (_failed(o.result) or (isinstance(o.result, dict) and o.result.get("saved") is False)) for o in ran)

    def _finalize(self, siris: "SirisAI", result: "CortexResult") -> None:
        """Make sure what the user is told matches what actually happened.

        - No answer text but tools ran: say what ran, rather than letting a
          client show a bare "Done." (found live: a lookup-only turn ended
          "Done." and the light never changed).
        - Answer claims a change ("removed", "turned on", "saved") but every
          tool that ran only read data: append a correction.
        - A tool call is waiting on confirmation: push a notification with a
          one-tap Confirm button (same as a routine's action needing one --
          app/notify/confirmation.py), since the user may not be looking at
          the app right when this happens.
        """
        if result.response:
            result.response = secrets_guard.redact(result.response)   # 4.49: never said back, whatever slipped through
        if result.error:
            return
        if result.pending_confirmation:
            name, arguments = result.pending_confirmation
            try:
                notify_confirmation_needed(siris, "SirisAI", name, arguments)
            except Exception:
                logger.exception("Confirmation-needed notification failed")
            return
        ran = self._tools_run(result)

        if not result.response:
            if ran:
                if any(self._changes(siris, n) for n in ran):
                    result.response = f"I ran {', '.join(ran)} but didn't get a written answer back, so I can't confirm the outcome."
                else:
                    result.response = (
                        f"I looked things up ({', '.join(ran)}) but couldn't put together an answer, "
                        "and I haven't changed anything."
                    )
            return

        # 4.97.0: only for a request. "When did the lamp go off?" "It was turned off at 10" isn't a claim.
        claimed = _ACTION_CLAIM_RE.search(result.response) and not is_question(get_turn_question())
        if claimed and not any(self._changes(siris, n) for n in ran):
            looked = f" (I only ran: {', '.join(ran)})" if ran else ""
            result.response += f"\n\nNote: I haven't actually changed anything{looked}. Ask me to do it and I'll run the action."
            return

        # Check after acting: a tool's own verify() said the change didn't
        # take (a device that's offline, a container that didn't come back).
        # Say so, rather than leaving "Done" standing.
        failed = self._failed_checks(ran)
        if failed:
            result.response += "\n\nHeads up: I checked afterwards and " + "; ".join(failed) + "."

    @staticmethod
    def _failed_checks(ran: list[str]) -> list[str]:
        """Only this turn's (4.107.0): one that failed earlier in the conversation used to be brought up again."""
        out = []
        for row in outcome.failed(set(ran)):
            detail = row["check"].detail.rstrip(".")
            out.append(detail[0].lower() + detail[1:] if detail else f"{row['tool']} didn't take effect")
        return out[:3]

    async def _maybe_extract_memory(
        self, siris: "SirisAI", conversation_id: str, context_label: str, result: "CortexResult"
    ) -> None:
        """Automatic memory extraction (see module docstring). `context_label`
        is the user's original prompt for process(), or a short stand-in
        describing what was confirmed for confirm() -- either way, just
        something to show the extraction pass what prompted `result.response`.

        Best-effort and silent: nothing here ever raises out to the caller,
        and it never touches `result` -- a turn's own response reaches the
        user exactly as it would if this didn't exist."""
        if not siris.settings.auto_memory_extraction_enabled:
            return
        taint.begin_turn("", "")
        if not _worth_extracting(context_label):
            return
        if result.error or not result.response or siris.llm is None or siris.model_router is None:
            return

        try:
            exclude = {t.name for t in siris.tools.list()} - _MEMORY_EXTRACTION_TOOL_NAMES
            tools = siris.tools.specs(exclude=exclude)
            if not tools:
                return
            _, llm_client = siris.model_router.pick(siris.llm, context_label, role="fast")
            messages = [
                {"role": "system", "content": _MEMORY_EXTRACTION_SYSTEM_PROMPT},
                {"role": "user", "content": f"User: {context_label}\n\nSirisAI: {result.response}"},
            ]
            await Planner(max_steps=_MEMORY_EXTRACTION_MAX_STEPS).run(
                siris,
                conversation_id,
                messages,
                tools,
                llm_client,
                trigger_template="automatic memory extraction: post-turn review (step {step})",
            )
        except Exception:
            logger.exception("Automatic memory extraction failed")
