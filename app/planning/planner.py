"""Task planner (milestone 24): lets one chat turn chain multiple tool
calls -- request -> execute step -> verify -> execute next step -> ... ->
respond -- instead of the single-tool-call-per-turn flow
`POST /siris/chat` uses by default (see `_execute_tool_call` in
app/api/routes/siris.py). Opt-in via `ChatRequest.use_planner` on purpose:
this changes what a chat turn can do, so existing callers see no behavior
change unless they ask for it.

Verification here is intentionally the same mechanism that already drives
the loop, not a separate deterministic pass: after each tool result is
appended to the working messages, the next `generate()` call is the model
re-assessing the accumulated evidence against the original request -- if
it isn't satisfied, it calls another tool; if it is, it produces a final
answer. That's a real form of "don't just trust a 200 OK": the model sees
the actual tool result content on every step, not just whether the call
raised. What's explicitly NOT here: a deterministic, tool-specific
verifier that can say "this 200 OK doesn't actually mean the service is
healthy" independent of the model's own judgment -- that needs per-tool
success criteria this milestone doesn't define, and is honestly future
work rather than something this claims to solve.

Every step still goes through `SirisAI.run_tool()` -- full permission
gating, audit logging, and CONFIRM_REQUIRED handling apply exactly as they
do to a single tool call, per step. A plan can't launder its way around
those the same way a skill can't (see app/skills/base.py).

Performance hardening pass: each step's `run_tool()` call runs via
`asyncio.to_thread()`, not called directly -- see
app/cortex/orchestrator.py's module docstring for why (this process is a
single event loop; a blocking tool call made directly here would freeze
every other concurrent request for the call's duration, not just this
plan's own steps).

`trigger_template` (a hardening pass, automatic memory extraction) lets a
caller other than the user-visible chat flow reuse this same multi-step
tool-calling loop honestly -- Cortex._maybe_extract_memory() runs a
plan of its own (recall existing memory, then decide whether to save
something new) via this exact class, and needs its audit trail to say so
plainly rather than every step reading "planner: step N of an
in-progress plan" as if a user's own request drove it.
"""

import asyncio
import json
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from app.core import plain_errors
from app.cortex.guards import ERROR_NUDGE, failed, fallback_answer, for_model, real_name, refusal, settle_device
from app.llm.base import LLMClient, ToolCall
from app.llm.streaming import EventCallback, generate_with_events
from app.plugins.base import ConfirmationRequired, ToolPermission

if TYPE_CHECKING:
    from app.core.siris import SirisAI


@dataclass
class PlanStep:
    name: str
    arguments: dict[str, Any]
    result: Any


@dataclass
class PlanResult:
    steps: list[PlanStep] = field(default_factory=list)
    # The model's final natural-language answer, once it stops calling
    # tools. None if the plan was interrupted (pending_confirmation/error)
    # or ran out of steps without the model producing one.
    final_text: str | None = None
    # Set instead of final_text when a step hit a CONFIRM_REQUIRED tool --
    # steps executed before it are still in `steps`. Resuming the rest of
    # the plan after confirming is out of scope for this milestone; POST
    # /siris/chat/confirm runs just that one step, same as it already does
    # for a single (non-planned) tool call.
    pending_confirmation: tuple[str, dict[str, Any]] | None = None
    # Set instead of final_text when a step raised -- PermissionError
    # (a RESTRICTED tool that isn't enabled) or any other failure.
    # `steps` still holds whatever ran before it.
    error: str | None = None
    permission_denied: bool = False
    # 4.67: set instead when a step's device wasn't clear: ask which was meant (app/cortex/clarify.py).
    question: Any = None


_CHAT_TRIGGER = "planner: step {step} of an in-progress plan"


MOST_AT_ONCE = 4


def _only_reads(siris: "SirisAI", name: str) -> bool:
    registry = getattr(siris, "tools", None)
    tool = registry.get(name) if registry is not None else None
    return tool is not None and tool.permission is ToolPermission.READ


def _asked_already(siris: "SirisAI", call: ToolCall, steps: list[PlanStep]) -> bool:
    """The same lookup, with nothing changed since: it would find the same thing."""
    for step in reversed(steps):
        if (step.name, step.arguments) == (call.name, call.arguments):
            return _only_reads(siris, call.name)
        if not _only_reads(siris, step.name):
            return False
    return False


def _worth_running(siris: "SirisAI", calls: list[ToolCall], chat: bool) -> list[ToolCall]:
    """4.97.0: "what's the weather, and any parcels?" can come back as two calls at once. Only the first was run,
    and the other was forgotten or asked for again. Now the first runs, and so do the others that only look something up
    or do a plain thing in the house; anything more waits until the model has seen what the first one did."""
    from app.cortex.quick import LEARNABLE

    if not chat:
        return calls[:1]
    out = calls[:1]
    for call in calls[1:]:
        if len(out) < MOST_AT_ONCE and (_only_reads(siris, call.name) or call.name in LEARNABLE) and call not in out:
            out.append(call)
    return out


class Planner:
    def __init__(self, max_steps: int = 5, on_event: EventCallback | None = None) -> None:
        self.max_steps = max_steps
        # Optional live-progress callback (see app/llm/streaming.py and
        # POST /siris/chat/stream): reasoning/answer text as it's produced,
        # plus tool_start/tool_end around each step. None (default) = silent,
        # exactly as before.
        self.on_event = on_event

    async def run(
        self,
        siris: "SirisAI",
        conversation_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        llm_client: LLMClient,
        *,
        trigger_template: str = "planner: step {step} of an in-progress plan",   # = _CHAT_TRIGGER
    ) -> PlanResult:
        working_messages = list(messages)
        steps: list[PlanStep] = []

        last_error: tuple[str, str] | None = None
        stuck = False
        for _ in range(self.max_steps):
            result = await generate_with_events(llm_client, working_messages, self.on_event, tools=tools)

            if not result.tool_calls:
                text = result.text or (fallback_answer(*last_error) if last_error else None)
                return PlanResult(steps=steps, final_text=text)

            calls = _worth_running(siris, result.tool_calls, trigger_template == _CHAT_TRIGGER)
            for call in calls:
                if trigger_template == _CHAT_TRIGGER:
                    call = replace(call, name=real_name(siris, call.name, tools))
                    if _asked_already(siris, call, steps):   # 4.97.0: it used to go round up to five times
                        stuck = True
                        break
                step_number = len(steps) + 1
                # Evidence (milestone 28) is every prior step's result -- the
                # accumulated data that led the model to choose this next
                # call, not just this one call's own arguments.
                evidence = [{"tool": s.name, "result": s.result} for s in steps] or None
                if trigger_template == _CHAT_TRIGGER:   # 4.67: the model chose the device; is it the one that was named?
                    settled = await asyncio.to_thread(settle_device, siris, messages, call.name, call.arguments)
                    if settled.question is not None:
                        return PlanResult(steps=steps, question=settled.question)
                    if settled.arguments != call.arguments:
                        call = replace(call, arguments=settled.arguments)
                if self.on_event is not None:
                    await self.on_event({"type": "tool_start", "name": call.name, "arguments": call.arguments})
                # 4.48: a made-up tool, or a recording tool for a question, isn't run; the model reads why and goes on.
                output: Any = None if trigger_template != _CHAT_TRIGGER else refusal(siris, call.name, working_messages, tools, call.arguments)
                if output is not None:
                    await self._emit_tool_end(call.name, "error")
                else:
                    try:
                        output = await asyncio.to_thread(
                            siris.run_tool,
                            call.name,
                            call.arguments,
                            conversation_id=conversation_id,
                            confirmed=False,
                            trigger=trigger_template.format(step=step_number),
                            evidence=evidence,
                        )
                    except ConfirmationRequired:
                        await self._emit_tool_end(call.name, "needs_confirmation")
                        return PlanResult(steps=steps, pending_confirmation=(call.name, call.arguments))
                    except PermissionError as exc:
                        await self._emit_tool_end(call.name, "error")
                        return PlanResult(steps=steps, error=str(exc), permission_denied=True)
                    except Exception as exc:
                        # 4.48: a failed step used to end the plan with no answer at all (SirisOS showed nothing for
                        # "What's on my calendar this week?"). Now the model reads the error and tries another way.
                        await self._emit_tool_end(call.name, "error")
                        output = {"error": plain_errors.say(exc, call.name)}
                    else:
                        await self._emit_tool_end(call.name, "error" if failed(output) else "ok")

                steps.append(PlanStep(name=call.name, arguments=call.arguments, result=output))
                working_messages = [
                    *working_messages,
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{"function": {"name": call.name, "arguments": call.arguments}}],
                    },
                    {"role": "tool", "content": for_model(output, siris)},
                ]
                if failed(output):
                    last_error = (call.name, str(output.get("error")))
                    working_messages.append({"role": "system", "content": ERROR_NUDGE})
            if stuck or len(steps) >= self.max_steps:
                break

        # Ran out of steps (or went round in a circle) without a final answer: one last call with no tools, so the user
        # still gets words for what was found (4.48; before, the turn ended with nothing to say).
        try:
            closing = await generate_with_events(llm_client, working_messages, self.on_event)
            text = closing.text if closing.text and not closing.tool_calls else None
        except Exception:  # noqa: BLE001
            text = None
        return PlanResult(steps=steps, final_text=text or (fallback_answer(*last_error) if last_error else None))

    async def _emit_tool_end(self, name: str, status: str) -> None:
        if self.on_event is not None:
            await self.on_event({"type": "tool_end", "name": name, "status": status})
