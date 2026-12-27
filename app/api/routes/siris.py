"""Routes for the SirisAI core service itself.

Kept separate from `health.py` on purpose: `/health` is an infra-level
liveness probe, `/siris/status` is app-level introspection (what's
registered, what backend is active) that will grow as the core does.
"""

import asyncio
import base64
import binascii
import contextlib
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi import Request
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field, SecretStr

from app.core import approvals
from app.core.auth import require_api_key
from app.core.siris import SirisAI, get_siris
from app.core.user_context import resolve_user_id
from app.cortex import here
from app.cortex.orchestrator import Cortex, CortexResult, ToolCallOutcome
from app.plugins.base import ConfirmationRequired
from app.ssh import sudo
from app.ssh.client import SshError

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/siris",
    tags=["siris"],
    dependencies=[Depends(require_api_key), Depends(resolve_user_id)],
)


@router.get("/status")
def status(siris: SirisAI = Depends(get_siris)) -> dict[str, object]:
    return siris.status()


class ToolInfo(BaseModel):
    name: str
    description: str
    parameters: dict[str, Any]
    permission: str


@router.get("/timings")
def turn_timings(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """How long chat turns take, per stage: typical (p50) and slow (p95)
    milliseconds over the last 200 turns, and the last 20 turns in full
    (app/cortex/timings.py)."""
    from app.cortex import timings

    return timings.summary(siris)


@router.get("/reliability")
def reliability_report(days: int = 7, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """How SirisAI held up: failed or slow jobs, failing tools, tool-choice
    accuracy and reply speed, with what to do (app/upkeep/reliability.py)."""
    from app.upkeep import reliability

    return reliability.build(siris, max(1, min(days, 60)))


@router.get("/timings/trial")
def speed_trial(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """The speed trial: today's arm, typical and slow times with and
    without 4.6's speed changes, the verdict, and suggested warm hours
    (app/cortex/trial.py)."""
    from app.cortex import trial

    return trial.report(siris)


@router.post("/timings/trial")
def start_speed_trial(days: int = 14, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    from app.cortex import trial

    trial.start(siris, days)
    return trial.report(siris)


@router.delete("/timings/trial")
def stop_speed_trial(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    from app.cortex import trial

    trial.stop(siris)
    return trial.report(siris)


@router.get("/scheduler/jobs")
def scheduler_jobs() -> list[dict[str, Any]]:
    """Each background job: when it last started, how long it took, its
    last error, and whether it's running now or running slow
    (app/core/scheduler.py)."""
    from app.core import scheduler

    return scheduler.job_status()


@router.get("/tools", response_model=list[ToolInfo])
def list_tools(siris: SirisAI = Depends(get_siris)) -> list[ToolInfo]:
    """Every registered tool, including skills -- full detail (description,
    parameters, permission), not just the bare names `/siris/status` lists.
    Developer/UI introspection (milestone 22); unlike `available_tool_specs`
    this doesn't hide disabled RESTRICTED tools, since the point here is
    showing what's actually installed, not what the model is currently
    allowed to call."""
    return [ToolInfo(**entry) for entry in siris.list_tools()]


@router.get("/skills", response_model=list[ToolInfo])
def list_skills(siris: SirisAI = Depends(get_siris)) -> list[ToolInfo]:
    """The subset of `/siris/tools` that are skills -- a multi-step
    workflow over other tools (app/skills/base.py) rather than a single
    action."""
    return [ToolInfo(**entry) for entry in siris.list_skills()]


@router.get("/capabilities")
def capabilities(siris: SirisAI = Depends(get_siris)) -> dict[str, list[str]]:
    """Registered tool names grouped by category, e.g.
    {"docker": ["docker_list_containers", ...], "weather": [...]}. Coarser
    than `/siris/tools` -- "what can SirisAI do" at a glance, the shape
    milestone 31 (capability gap detection) will compare a request
    against."""
    return siris.capabilities()


class EntityRelationshipInfo(BaseModel):
    id: int
    subject_entity: str
    relation: str
    object_entity: str
    created_at: str


class SystemStateResponse(BaseModel):
    entities: list[str]
    relationships: list[EntityRelationshipInfo]


@router.get("/system/state", response_model=SystemStateResponse)
def system_state(siris: SirisAI = Depends(get_siris)) -> SystemStateResponse:
    """The full world model (milestone 21): every known entity and every
    relationship between them. To ask about one entity specifically, use
    the recall_entity_relationships tool (POST /siris/tools/{name}/run)
    instead of filtering this."""
    return SystemStateResponse(**siris.system_state())


class GoalObjectiveInfo(BaseModel):
    id: int
    description: str
    done: bool


class GoalInfo(BaseModel):
    id: int
    title: str
    status: str
    created_at: str
    updated_at: str
    objectives: list[GoalObjectiveInfo]


@router.get("/goals", response_model=list[GoalInfo])
def list_goals(
    status: str | None = None, siris: SirisAI = Depends(get_siris)
) -> list[GoalInfo]:
    """Goals (milestone 23), most recently created first -- the direct-read
    equivalent of the list_goals tool, same relationship as
    GET /siris/events has to the recall_events tool."""
    return [GoalInfo(**g) for g in siris.goals.list_goals(status=status)]


class CapabilityGapInfo(BaseModel):
    id: int
    requested_capability: str
    suggested_integration: str | None
    suggested_tool_spec: dict[str, Any] | None
    status: str
    resolution_detail: str | None
    created_at: str


@router.get("/capability_gaps", response_model=list[CapabilityGapInfo])
def list_capability_gaps(
    limit: int = 50, status: str | None = None, siris: SirisAI = Depends(get_siris)
) -> list[CapabilityGapInfo]:
    """Every "SirisAI can't do this yet" the model has reported (milestone
    31, report_capability_gap tool), most recent first -- a development
    backlog someone (a human, Claude Code working this same repo, or now
    Hermes Agent via resolve_capability_gap) can act on. Optional `status`
    filters to one lifecycle state ('open', 'resolved', 'failed', or
    'dismissed')."""
    return [
        CapabilityGapInfo(**g)
        for g in siris.capability_gaps.list_gaps(limit=limit, status=status)
    ]


class LLMTokenSpendResponse(BaseModel):
    total_prompt_tokens: float
    total_completion_tokens: float
    total_tokens: float
    call_count: int


class PowerDrawResponse(BaseModel):
    latest_watts: float | None
    average_watts: float | None
    sample_count: int


class MetricsDashboardResponse(BaseModel):
    llm_tokens: LLMTokenSpendResponse
    # None entirely when SIRISAI_POWER_SENSOR_ENTITY_ID isn't configured
    # -- distinct from a configured sensor with zero samples yet
    # (sample_count: 0, latest/average: null), same "empty = feature not
    # engaged" convention as everywhere else optional in this codebase.
    power_draw: PowerDrawResponse | None


@router.get("/metrics/dashboard", response_model=MetricsDashboardResponse)
def metrics_dashboard(siris: SirisAI = Depends(get_siris)) -> MetricsDashboardResponse:
    """Cost/resource dashboard (milestone 47): LLM token spend
    (app/llm/metering.py, tracked automatically once an LLM backend is
    configured) and, if `SIRISAI_POWER_SENSOR_ENTITY_ID` is set, homelab
    power draw read from Home Assistant by server_health_check -- both
    direct reuse of MetricsStore's existing sample/baseline machinery
    (milestone 27), not a new store. Server-wide, not per-user (milestone
    46): infrastructure/cost data, not personal preference."""
    llm_tokens = LLMTokenSpendResponse(
        total_prompt_tokens=siris.metrics.total("llm_tokens_prompt"),
        total_completion_tokens=siris.metrics.total("llm_tokens_completion"),
        total_tokens=siris.metrics.total("llm_tokens_total"),
        call_count=siris.metrics.sample_count("llm_tokens_total"),
    )

    power_draw = None
    if siris.settings.power_sensor_entity_id:
        baseline = siris.metrics.baseline("power_draw_watts", min_samples=1)
        power_draw = PowerDrawResponse(
            latest_watts=siris.metrics.latest_value("power_draw_watts"),
            average_watts=baseline.mean if baseline else None,
            sample_count=siris.metrics.sample_count("power_draw_watts"),
        )

    return MetricsDashboardResponse(llm_tokens=llm_tokens, power_draw=power_draw)


@router.get("/integrations/health")
def integrations_health(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Reachability of every configured integration, plus which tools are
    currently paused for failing (see app/core/health.py)."""
    return siris.tools.get("integration_health").run()  # type: ignore[union-attr]


class CardContext(BaseModel):
    """The SirisOS card a message was typed on (4.70). One of SirisAI's own is looked up by `id`."""
    id: int | None = None
    title: str = Field(default="", max_length=300)
    body: str = Field(default="", max_length=2000)
    app: str = Field(default="", max_length=80)


class ChatRequest(BaseModel):
    prompt: str
    conversation_id: str | None = None
    use_tools: bool = True
    use_context: bool = True
    # Force a specific model router role (see app/llm/router.py), e.g.
    # "fast". Omit to let SIRISAI_MODEL_ROUTER_POLICY decide automatically.
    # An explicit role that isn't actually configured falls back to
    # "general" rather than erroring.
    model_role: str | None = None
    # Opt into the task planner (app/planning/planner.py, milestone 24):
    # lets this turn chain multiple tool calls (plan -> execute -> verify
    # -> ... -> respond) instead of at most one. False by default so
    # existing callers see no behavior change unless they ask for it.
    # None (default) = SIRISAI_DEFAULT_USE_PLANNER decides (on by default).
    use_planner: bool | None = None
    max_plan_steps: int = 5
    # A satellite's room (milestone 48, see app/satellites/service.py) --
    # when set, this counts as fresh activity in that room, so
    # SatelliteStore.current_room() (what speak_in_current_room targets)
    # reflects it. Omitted by non-satellite clients (the web UI, direct
    # API calls); nothing about the rest of this endpoint changes either
    # way.
    room: str | None = None
    # Photos attached to this message: base64 (a data: URL prefix is fine),
    # up to 4 images of 8MB each. Looked at by SIRISAI_VISION_MODEL.
    images: list[str] | None = None
    # The card in SirisOS this is a reply to (app/cortex/card_reply.py).
    card: CardContext | None = None


_MAX_IMAGES = 4
_MAX_IMAGE_BYTES = 8 * 1024 * 1024


def _decode_images(images: list[str] | None) -> list[bytes] | None:
    if not images:
        return None
    if len(images) > _MAX_IMAGES:
        raise HTTPException(status_code=422, detail=f"At most {_MAX_IMAGES} images per message.")
    decoded = []
    for image in images:
        data = image.split(",", 1)[1] if image.startswith("data:") else image
        try:
            raw = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(status_code=422, detail="An attached image isn't valid base64.") from None
        if len(raw) > _MAX_IMAGE_BYTES:
            raise HTTPException(status_code=422, detail="An attached image is larger than 8MB.")
        decoded.append(raw)
    return decoded


class ToolCallResult(BaseModel):
    name: str
    arguments: dict[str, Any]
    result: Any


class PendingToolCall(BaseModel):
    name: str
    arguments: dict[str, Any]
    # 4.85.0: what it does in plain words, with a trial run for a new automation or routine.
    description: str | None = None


class ChatResponse(BaseModel):
    conversation_id: str
    response: str | None = None
    tool_call: ToolCallResult | None = None
    # Set instead of tool_call when the model picked a CONFIRM_REQUIRED tool
    # (see app/plugins/base.py's ToolPermission). Nothing ran yet -- POST
    # the same name/arguments to /siris/chat/confirm to actually run it.
    confirmation_required: PendingToolCall | None = None
    # Which model router role actually handled this turn (see
    # app/llm/router.py) -- "general" unless a "fast" model is configured
    # and either requested or selected by the routing policy.
    model_role: str = "general"
    # Set instead of tool_call when request.use_planner was true (on
    # /siris/chat) or use_planner was true on a /siris/chat/confirm that
    # continued a plan past a confirmed step, and at least one call ran --
    # every tool call made this turn, in order (see
    # app/planning/planner.py). Empty/absent for a plan that produced a
    # final answer without needing any tool.
    plan: list[ToolCallResult] | None = None
    # Whether this turn ran through the planner. Send it back as `use_planner`
    # on /chat/confirm so a confirmed step continues the same plan.
    used_planner: bool = False


def _to_tool_call_result(outcome: ToolCallOutcome) -> ToolCallResult:
    return ToolCallResult(
        name=outcome.name, arguments=outcome.arguments, result=outcome.result
    )


async def _explained(siris: SirisAI, response: ChatResponse) -> ChatResponse:
    pending = response.confirmation_required
    if pending is not None:
        from app.automations import trial

        pending.description = await asyncio.to_thread(trial.describe, siris, pending.name, pending.arguments)
    return response


def _shape_response(result: CortexResult) -> ChatResponse:
    """Turn a Cortex result -- plain dataclasses, no HTTP awareness -- into
    the ChatResponse shape POST /chat and /chat/confirm both return,
    raising the appropriate HTTPException for the `error` case. This is the
    entire route/orchestration boundary: everything upstream of this
    function is Cortex's job, everything downstream is HTTP shaping."""
    if result.error:
        status_code = 403 if result.permission_denied else 502
        raise HTTPException(status_code=status_code, detail=result.error)

    return ChatResponse(
        conversation_id=result.conversation_id,
        response=result.response,
        tool_call=_to_tool_call_result(result.tool_call) if result.tool_call else None,
        confirmation_required=PendingToolCall(
            name=result.pending_confirmation[0],
            arguments=result.pending_confirmation[1],
        )
        if result.pending_confirmation
        else None,
        model_role=result.model_role,
        plan=[_to_tool_call_result(step) for step in result.plan] or None,
        used_planner=result.used_planner,
    )


def _resolve_conversation(siris: SirisAI, request: "ChatRequest") -> str:
    """The conversation_id a chat turn runs in: the one supplied if it
    exists, else (for a satellite) the room-handoff candidate, else a new
    one -- and, for a satellite, records this as fresh activity in its
    room. Shared by POST /chat and POST /chat/stream."""
    here.set_room(request.room)   # NEXT_VERSION: "the lights" are that room's
    conversation_id = request.conversation_id
    if conversation_id is None or not siris.conversation.conversation_exists(
        conversation_id
    ):
        handoff_id = None
        if request.room:
            handoff_id = siris.satellites.handoff_candidate(
                exclude_room=request.room,
                within_seconds=siris.settings.satellite_handoff_window_seconds,
            )
        conversation_id = handoff_id or siris.conversation.create_conversation()

    if request.room:
        siris.satellites.record_activity(request.room, conversation_id=conversation_id)
    return conversation_id


@router.post("/chat")
async def chat(
    request: ChatRequest, siris: SirisAI = Depends(get_siris)
) -> ChatResponse:
    """Call the configured LLM backend with tools offered, carrying prior
    turns of `conversation_id` as context.

    Pass the `conversation_id` a previous call returned to continue that
    conversation; omit it (or pass an unknown id) to start a new one -- the
    response always carries the id in play, new or continued.

    If the model chooses to call a tool, SirisAI executes it, feeds the
    result back to the model for a final natural-language answer (a second
    round-trip -- `response` carries that text, `tool_call` the raw
    call+result for transparency), and falls back to `tool_call` alone if
    that follow-up call fails or the model doesn't produce text -- unless
    the tool requires confirmation, in which case `confirmation_required` is
    set instead and nothing has run yet; see POST /siris/chat/confirm. Tool
    exchanges are persisted to the conversation (GET /siris/conversations/{id}
    for inspection) and replayed to the model as real chat history on later
    turns too (Cortex._load_messages), not just whatever text it produced
    about them -- so a later turn can reference a prior tool result
    directly.

    Unless `use_context` is false, a compact context package (current
    system status, recent events, memories relevant to the prompt -- see
    app/context/engine.py) is prepended as a system message on every call,
    recomputed fresh each time. It's not part of the persisted
    conversation history and doesn't hit the audit log -- it's
    background situational awareness, not a decision SirisAI made.

    If `SIRISAI_PERSONA` is set, it's also prepended as a system message
    on every call regardless of `use_context` -- tone/personality, a
    separate concern from situational context (see Cortex's own
    docstring, milestone 45). Unset by default, same raw-model behavior
    as before this existed.

    Which model actually handles the turn is decided by the model router
    (app/llm/router.py, `SIRISAI_MODEL_ROUTER_POLICY`) unless `model_role`
    forces a specific one; the response's `model_role` says which one ran.

    Pass `use_planner=true` to let this turn chain multiple tool calls
    (app/planning/planner.py, milestone 24) instead of at most one --
    `plan` carries every call+result made, in order, in place of
    `tool_call`. False by default: nothing above changes unless you ask
    for it.

    A satellite (milestone 48) passes its own `room` on every call --
    this counts as fresh activity in that room, so a later
    speak_in_current_room call (or anything else consulting
    SatelliteStore.current_room()) can push a reply to wherever the
    user most recently actually spoke from. Non-satellite clients omit
    it; nothing else here changes either way.

    Conversation handoff between rooms (milestone 75): a satellite's own
    conversation_id lives only in that satellite process's memory
    (satellite/siris_satellite/client.py), so the *first* request from a
    different room than the one you were just talking in always arrives
    with no conversation_id -- without this, that would silently start a
    brand-new conversation and lose whatever was just discussed. When a
    request carries `room` but no usable conversation_id, and some
    *other* room had activity within SIRISAI_SATELLITE_HANDOFF_WINDOW_SECONDS,
    that room's last conversation is resumed instead of starting fresh.
    Non-satellite clients (no `room`) are unaffected -- this only
    triggers for the exact case it's meant to fix.
    """
    assert siris.llm is not None
    images = _decode_images(request.images)
    conversation_id = _resolve_conversation(siris, request)

    result = await Cortex(max_plan_steps=request.max_plan_steps).process(
        siris,
        conversation_id,
        request.prompt,
        use_context=request.use_context,
        use_tools=request.use_tools,
        use_planner=siris.settings.default_use_planner if request.use_planner is None else request.use_planner,
        model_role=request.model_role,
        images=images,
        card=request.card.model_dump() if request.card else None,
    )
    return await _explained(siris, _shape_response(result))


@router.post("/ask", response_class=PlainTextResponse)
async def ask(request: Request, siris: SirisAI = Depends(get_siris)) -> PlainTextResponse:
    """Ask SirisAI something and get the answer back as plain text -- built
    for Apple Shortcuts ("Get Contents of URL" -> "Speak Text"), so "Hey Siri,
    ask SirisAI ..." works. Send `{"prompt": "..."}` (optionally with a
    `conversation_id` from the `X-Conversation-Id` header of a previous reply)
    or just the question as the raw request body; authenticate with the same
    `Authorization: Bearer <key>` header as every other route.

    An action that needs confirmation isn't run: the reply says so, and you
    approve it in the web UI."""
    assert siris.llm is not None
    raw = (await request.body()).decode("utf-8", errors="replace").strip()
    prompt, conversation_id = raw, None
    if raw.startswith("{"):
        try:
            body = json.loads(raw)
            prompt = str(body.get("prompt") or "").strip()
            conversation_id = body.get("conversation_id")
        except (ValueError, AttributeError):
            pass
    if not prompt:
        raise HTTPException(status_code=422, detail="Send a question as the body, or JSON with a 'prompt'.")

    chat_request = ChatRequest(prompt=prompt, conversation_id=conversation_id)
    conversation_id = _resolve_conversation(siris, chat_request)
    result = await Cortex().process(
        siris,
        conversation_id,
        prompt,
        use_planner=siris.settings.default_use_planner,
    )
    shaped = _shape_response(result)
    if shaped.confirmation_required is not None:
        pending = shaped.confirmation_required
        text = f"I need your OK before I run {pending.name.replace('_', ' ')}. Open SirisAI to approve it."
    else:
        text = shaped.response or "Done."
    return PlainTextResponse(text, headers={"X-Conversation-Id": conversation_id})


class ConfirmToolRequest(BaseModel):
    conversation_id: str
    tool_name: str
    arguments: dict[str, Any]
    # Set true when this confirmation came from a use_planner=true turn
    # that stopped mid-plan (the response that carried `confirmation_required`
    # also carried `plan`, not `tool_call`) -- continues the rest of the
    # plan after the confirmed step runs, instead of ending the turn there.
    # False by default: confirming a single non-planned tool call behaves
    # exactly as before.
    use_planner: bool = False
    max_plan_steps: int = 5
    # The approval PIN, when one is set and this is a high-risk tool (see
    # app/core/approvals.py). Without it: 403 "pin_required: ...".
    pin: str | None = None
    # The server account's password, after a 403 "sudo_required: ..." (app/ssh/sudo.py). Used once, never kept.
    sudo_password: SecretStr | None = Field(None, max_length=256)


def _check_pin(siris: SirisAI, tool_name: str, arguments: dict[str, Any], pin: str | None) -> bool:
    """403 unless the PIN is right (or not needed); True when it was checked."""
    if not approvals.tool_needs_pin(siris, tool_name, arguments):
        return False
    try:
        approvals.check_pin(siris, pin)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    return True


@router.post("/chat/confirm")
async def confirm_tool_call(
    request: ConfirmToolRequest, siris: SirisAI = Depends(get_siris)
) -> ChatResponse:
    """Actually run a tool call a previous /siris/chat response flagged as
    `confirmation_required` -- re-submit the exact name/arguments it
    returned. There's no server-side pending-action state to look up by id;
    the client is trusted to relay what it was shown (this is a single-user
    service behind SIRISAI_API_KEY, not a multi-tenant approval queue).

    Pass `use_planner: true` if the original response also carried `plan`
    (i.e. it came from a use_planner=true turn that stopped mid-plan for
    this confirmation) to continue the rest of the plan afterward instead
    of ending the turn after just this one step -- see Cortex.confirm()."""
    if not siris.conversation.conversation_exists(request.conversation_id):
        raise HTTPException(status_code=404, detail="Conversation not found.")
    verified = _check_pin(siris, request.tool_name, request.arguments, request.pin)
    with approvals.pin_verified() if verified else contextlib.nullcontext(), sudo.given(request.sudo_password):
        result = await Cortex(max_plan_steps=request.max_plan_steps).confirm(
            siris,
            request.conversation_id,
            request.tool_name,
            request.arguments,
            use_planner=request.use_planner,
        )
    return await _explained(siris, _shape_response(result))


# Background turn tasks are held here until they finish so a streaming
# client disconnecting mid-turn doesn't get its task garbage-collected (or
# cancelled) halfway through persisting the conversation / running a tool.
_running_turns: set["asyncio.Task[None]"] = set()

_SSE_KEEPALIVE_SECONDS = 15.0


def _sse(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event)}\n\n"


def _stream_turn(
    siris: SirisAI,
    run: Callable[[Callable[[dict[str, Any]], Awaitable[None]]], Awaitable[Any]],
) -> StreamingResponse:
    """Run one Cortex turn in the background and relay its progress events
    to the client as Server-Sent Events. `run` is handed the event callback
    to build its Cortex with. Events are the dicts Cortex/Planner emit
    (status, thinking, content, tool_start, tool_end), with the terminal
    `final` event (a CortexResult) shaped into the same ChatResponse
    POST /chat returns -- or an `error` event carrying the same HTTP status
    /chat would have raised -- so a streaming client and a non-streaming
    one always end up with the same answer."""
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    async def on_event(event: dict[str, Any]) -> None:
        await queue.put(event)

    async def runner() -> None:
        try:
            await run(on_event)
        except Exception:
            logger.exception("Streaming chat turn failed")
            await queue.put({"type": "error", "status": 500, "detail": "Chat turn failed."})
        finally:
            await queue.put(None)

    task = asyncio.create_task(runner())
    _running_turns.add(task)
    task.add_done_callback(_running_turns.discard)

    async def events() -> AsyncIterator[str]:
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=_SSE_KEEPALIVE_SECONDS)
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"
                continue
            if event is None:
                return
            if event["type"] == "final":
                try:
                    body = (await _explained(siris, _shape_response(event["result"]))).model_dump(mode="json")
                    event = {"type": "final", "response": body}
                except HTTPException as exc:
                    event = {"type": "error", "status": exc.status_code, "detail": exc.detail}
            yield _sse(event)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/chat/stream")
async def chat_stream(
    request: ChatRequest, siris: SirisAI = Depends(get_siris)
) -> StreamingResponse:
    """Same turn as POST /chat, streamed as Server-Sent Events so a client
    can show what SirisAI is doing while it works instead of nothing until
    the whole answer is ready. Each `data:` line is a JSON event:

    - `{"type": "status", "message": ...}` -- a stage ("Gathering context",
      "Thinking", "Writing answer").
    - `{"type": "thinking", "delta": ...}` -- the model's reasoning, as it
      produces it (models that expose it, e.g. Qwen3 via Ollama).
    - `{"type": "content", "delta": ...}` -- answer text as it's produced.
      Provisional: if the model then calls a tool, the real answer is
      written after the tool runs.
    - `{"type": "tool_start", "name", "arguments"}` /
      `{"type": "tool_end", "name", "status": "ok"|"error"|"needs_confirmation"}`.
    - `{"type": "final", "response": <ChatResponse>}` -- exactly what
      POST /chat would have returned; always the last event of a
      successful turn (memory extraction runs after it).
    - `{"type": "error", "status", "detail"}` -- what POST /chat would
      have raised as an HTTP error.

    Lines starting with `:` are keepalive comments. A client disconnecting
    mid-turn doesn't cancel the turn -- it still runs to completion, so
    the conversation is left consistent."""
    assert siris.llm is not None
    images = _decode_images(request.images)
    conversation_id = _resolve_conversation(siris, request)

    async def run(on_event: Callable[[dict[str, Any]], Awaitable[None]]) -> None:
        await Cortex(max_plan_steps=request.max_plan_steps, on_event=on_event).process(
            siris,
            conversation_id,
            request.prompt,
            use_context=request.use_context,
            use_tools=request.use_tools,
            use_planner=siris.settings.default_use_planner if request.use_planner is None else request.use_planner,
            model_role=request.model_role,
            images=images,
            card=request.card.model_dump() if request.card else None,
        )

    return _stream_turn(siris, run)


@router.post("/chat/confirm/stream")
async def confirm_tool_call_stream(
    request: ConfirmToolRequest, siris: SirisAI = Depends(get_siris)
) -> StreamingResponse:
    """POST /chat/confirm, streamed -- see POST /chat/stream for the event
    format."""
    if not siris.conversation.conversation_exists(request.conversation_id):
        raise HTTPException(status_code=404, detail="Conversation not found.")
    verified = _check_pin(siris, request.tool_name, request.arguments, request.pin)

    async def run(on_event: Callable[[dict[str, Any]], Awaitable[None]]) -> None:
        if verified:
            approvals.mark_verified()  # the turn runs in its own task
        with sudo.given(request.sudo_password):
            await Cortex(max_plan_steps=request.max_plan_steps, on_event=on_event).confirm(
                siris,
                request.conversation_id,
                request.tool_name,
                request.arguments,
                use_planner=request.use_planner,
            )

    return _stream_turn(siris, run)


class MessageResponse(BaseModel):
    role: str
    content: str | None
    tool_name: str | None
    tool_arguments: dict[str, Any] | None
    created_at: str


@router.get("/conversations")
def list_conversations(limit: int = 20, siris: SirisAI = Depends(get_siris)) -> list[dict[str, Any]]:
    """Recent conversations, newest first, for the web UI's history list."""
    return siris.conversation.recent_conversations(limit=max(1, min(limit, 50)))


@router.get("/conversations/search")
def search_conversations(
    q: str = "", since: str | None = None, until: str | None = None, limit: int = 20, siris: SirisAI = Depends(get_siris)
) -> list[dict[str, Any]]:
    """Conversations by words (title, summary or messages) and dates
    (YYYY-MM-DD or ISO times; `until` includes that whole day), newest
    first, each with its title, summary and matching lines
    (app/conversation/summaries.py)."""
    from app.conversation import summaries

    try:
        return summaries.search(siris, q, since, until, limit=max(1, min(limit, 50)))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Dates are YYYY-MM-DD: {exc}") from exc


@router.get("/conversations/{conversation_id}", response_model=list[MessageResponse])
def get_conversation(
    conversation_id: str, siris: SirisAI = Depends(get_siris)
) -> list[MessageResponse]:
    if not siris.conversation.conversation_exists(conversation_id):
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return [
        MessageResponse(**m) for m in siris.conversation.get_messages(conversation_id)
    ]


@router.get("/conversations/{conversation_id}/why")
def why_that_answer(conversation_id: str, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """What the last answer in a conversation was based on: tools, notes, memories (4.66, app/cortex/why.py)."""
    from app.cortex import why

    turn = why.last(siris, conversation_id)
    if turn is None:
        raise HTTPException(status_code=404, detail="Nothing kept for that conversation.")
    return {**turn, "text": why.explain(turn)}


class ActivityEntryResponse(BaseModel):
    id: int
    conversation_id: str | None
    tool_name: str
    arguments: dict[str, Any]
    result: Any
    error: str | None
    confirmation_required: bool
    duration_ms: float
    # Explainable autonomy (milestone 28) -- all three are None for calls
    # that predate this milestone, or that had nothing meaningful to
    # record (most plain READ lookups).
    trigger: str | None
    evidence: Any
    policy: str | None
    # Deterministic per-tool verification (a hardening pass) -- both None
    # unless the tool that ran defines Tool.verify() (see
    # app/plugins/builtin/docker.py's DockerRestartContainerTool for the
    # reference case); most tools don't, same as trigger/evidence/policy
    # being None for calls with nothing to say there.
    verified: bool | None
    verification_detail: str | None
    created_at: str


@router.get("/activity", response_model=list[ActivityEntryResponse])
def get_activity(
    limit: int = 50, id: int | None = None, siris: SirisAI = Depends(get_siris)
) -> list[ActivityEntryResponse]:
    """Recent tool executions (successful or not), most recent first.
    `?id=` (6.38): just that one, for the details link in what_did_you_do."""
    if id is not None:
        return [ActivityEntryResponse(**e) for e in siris.audit.list_recent(limit=500) if e["id"] == id][:1]
    return [
        ActivityEntryResponse(**entry) for entry in siris.audit.list_recent(limit=limit)
    ]


class RunToolRequest(BaseModel):
    arguments: dict[str, Any] = {}
    confirmed: bool = False
    # Report what the tool would do instead of actually doing it
    # (milestone 25, see Tool.dry_run()) -- ignores `confirmed`, since a
    # dry run has no effect to confirm. Not every tool supports this;
    # unsupported returns 501.
    dry_run: bool = False
    pin: str | None = None  # the approval PIN, for a high-risk tool
    # The server account's password, after a 403 "sudo_required: ..." (app/ssh/sudo.py). Used once, never kept.
    sudo_password: SecretStr | None = Field(None, max_length=256)


class RunToolResponse(BaseModel):
    tool_call: ToolCallResult | None = None
    confirmation_required: PendingToolCall | None = None


@router.post("/tools/{name}/run", response_model=RunToolResponse)
def run_tool_directly(
    name: str, request: RunToolRequest, siris: SirisAI = Depends(get_siris)
) -> RunToolResponse:
    """Invoke any registered tool -- including a skill, which is just a
    tool whose implementation calls other tools -- directly, without going
    through the LLM. Outside of a chat turn, so nothing is added to a
    conversation transcript; the call is still recorded to the audit log
    (GET /siris/activity) like any other tool invocation.

    Pass `dry_run: true` to preview instead of act -- bypasses
    SirisAI.run_tool() entirely (no permission gate, no audit entry: a
    dry run has no effect, so there's nothing to gate or audit), calling
    the tool's own `dry_run()` directly. 501 if the tool doesn't
    implement one."""
    tool = siris.tools.get(name)
    if tool is None:
        raise HTTPException(status_code=404, detail=f"Unknown tool: {name}")

    if request.dry_run:
        try:
            output = tool.dry_run(**request.arguments)
        except NotImplementedError:
            raise HTTPException(
                status_code=501, detail=f"Tool '{name}' does not support dry_run."
            ) from None
        except Exception:
            logger.exception("Tool '%s' dry_run failed", name)
            raise HTTPException(
                status_code=502, detail=f"Tool '{name}' dry_run failed."
            ) from None
        return RunToolResponse(
            tool_call=ToolCallResult(
                name=name, arguments=request.arguments, result=output
            )
        )

    verified = request.confirmed and _check_pin(siris, name, request.arguments, request.pin)
    try:
        with approvals.pin_verified() if verified else contextlib.nullcontext(), sudo.given(request.sudo_password):
            output = siris.run_tool(
                name,
                request.arguments,
                confirmed=request.confirmed,
                trigger="direct API request: a human explicitly asked for exactly this tool",
            )
    except ConfirmationRequired:
        return RunToolResponse(
            confirmation_required=PendingToolCall(
                name=name, arguments=request.arguments
            )
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except SshError as exc:   # which server, and why it couldn't be reached
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except Exception:
        logger.exception("Tool '%s' failed", name)
        raise HTTPException(status_code=502, detail=f"Tool '{name}' failed.") from None

    return RunToolResponse(
        tool_call=ToolCallResult(name=name, arguments=request.arguments, result=output)
    )
