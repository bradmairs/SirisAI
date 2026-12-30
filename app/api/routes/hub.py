"""The hub contract, v1 (app/hub/contract.py): what SirisOS builds its home
screen, daily brief, search, inbox and controls on.

    GET  /siris/hub/v1                          who/what: user, guest mode, features
    GET  /siris/hub/v1/brief                    the day, as data (no LLM)
    GET  /siris/hub/v1/widgets                  car, parcels, energy, protocols, cameras, autonomy
    GET  /siris/hub/v1/search?q=                notes, past chats, memories
    GET  /siris/hub/v1/calendar?start=&end=     every event in a date range (up to 62 days)
    GET  /siris/hub/v1/forecast?days=7          the daily forecast at home, today first
    GET  /siris/hub/v1/attention                the attention feed
    GET  /siris/hub/v1/attention/stream         ...live (Server-Sent Events)
    POST /siris/hub/v1/attention/{id}/act       {"action": "approve"} etc.
    POST /siris/hub/v1/attention/{id}/dismiss
    GET  /siris/hub/v1/protocols                every protocol with its steps, and what a step can do (the editor)
    PUT  /siris/hub/v1/protocols/{name}         create or change one (a built-in's name saves your version)
    DELETE /siris/hub/v1/protocols/{name}       delete yours (a built-in you'd changed comes back)
    GET  /siris/hub/v1/protocols/{name}         what running it would do now
    POST /siris/hub/v1/protocols/{name}/run     {"confirmed": true}
    POST /siris/hub/v1/protocols/undo           {"confirmed": true}
    POST /siris/hub/v1/cameras/{camera}/look    {"question": "..."}
    POST /siris/hub/v1/llm/complete             a plain completion through the model router
    GET  /siris/hub/v1/presence                 home or away, from the last presence check, and the phones that count
    GET  /siris/hub/v1/home/watch               sensors worth watching: power, fridge/freezer, doors, leaks, water (4.36)
    GET  /siris/hub/v1/whereabouts              your Home Assistant zone and whether you're driving (4.36)
    POST /siris/hub/v1/fix                      {title, body, app}: Fix it on a SirisOS problem card (4.37)
    GET  /siris/hub/v1/done-for-you?days=7      what SirisAI did on its own, what can be undone, and fixes it learned (4.38)
    POST /siris/hub/v1/done-for-you/undo        {number}: undo one of them (within 2 hours)
    GET  /siris/hub/v1/register/drafts          entries SirisAI drafted for the work register (docs/work-register.md)
    POST /siris/hub/v1/register/drafts/{id}     {outcome, entry_id?, fields?}: what became of one
    GET  /siris/hub/v1/on-this-day?limit=5      Siris notes from this time a year ago (4.38)
    PUT  /siris/hub/v1/presence/phones          the phones added from SirisOS that count as home (4.4)
    GET  /siris/hub/v1/reminders                pending reminders ("remind me at 7")
    POST /siris/hub/v1/reminders/{id}/done      cancel one that's no longer needed
    POST /siris/hub/v1/reminders                {message, due_at}: set one (SirisOS's pay day, 6.71)
    GET  /siris/hub/v1/planned                  what it's been asked to do: once, when something happens, every time (4.95.0)
    PUT  /siris/hub/v1/planned/{id}             {on}: pause something that happens every time, or start it again
    DELETE /siris/hub/v1/planned/{id}           take one off
    GET  /siris/hub/v1/email/with?address=      latest emails from these people (meeting prep)
    GET  /siris/hub/v1/network                  UniFi gateway, switches, APs and clients with live rates (SirisOS house view)
    POST /siris/hub/v1/network/{mac}/block      {blocked}: block a client, or let it back in (SirisOS network alerts)
    POST /siris/hub/v1/network/{mac}/name       {name}: name a client in UniFi (SirisOS network watch)
    GET  /siris/hub/v1/energy/usage             Home Assistant's power sensors and kWh meters (SirisOS house view)
    GET  /siris/hub/v1/controls                 lights, garage doors, locks and scenes (SirisOS Home)
    POST /siris/hub/v1/controls/{entity}        {action, confirmed}: one of them (garage/unlock ask first)
    POST /siris/hub/v1/scenes/{id}/run          a Siris or Home Assistant scene
    GET  /siris/hub/v1/email/about?q=           latest emails with these words in the subject (project pages)
    GET  /siris/hub/v1/upkeep                   backups and whether an update is waiting
    GET  /siris/hub/v1/away                     what happens when everyone's out: off, ask or auto (5.63)
    PUT  /siris/hub/v1/away                     {mode}
    GET  /siris/hub/v1/tracking                 what SirisAI watches, and what you've stopped it tracking (5.51)
    PUT  /siris/hub/v1/tracking                 {kind, name, tracked, why?}
    GET  /siris/hub/v1/health/days?days=7       health metrics per day, oldest first (up to 400 days)
    PUT  /siris/hub/v1/health/sleep-plan        the 8-hour plan: on, target hours, wake-up time (4.49)
    GET  /siris/hub/v1/health/sleep-debt        the sleep debt settings: target hours, in readiness (4.60)
    PUT  /siris/hub/v1/health/sleep-debt        change them (the newer change wins); every kept readiness is scored again
    PUT  /siris/hub/v1/health/readiness/app     My SETSTRA's kept mornings, used as they are (4.63)
    GET  /siris/hub/v1/health/readiness/logged  what you logged that counts in readiness, by morning: drinks, how rested, a symptom's cap
    DELETE /siris/hub/v1/health/notes/{id}      take a health note back
    PUT  /siris/hub/v1/health/charge/app        My SETSTRA's charge today, which energy then shows (4.71)
    GET  /siris/hub/v1/health/tags              an evening's tags (late caffeine, alcohol, ...), yesterday's by default (4.63)
    PUT  /siris/hub/v1/health/tags              set them
    GET  /siris/hub/v1/health/tags/history      earlier evenings and the night that followed each, back a year
    PUT  /siris/hub/v1/health/tags/list         add a tag to the list, or turn a suggested one down (4.72)
    POST /siris/hub/v1/health/rested            how rested you feel this morning, 1 to 5 (4.49)
    GET  /siris/hub/v1/forecast/hourly          (7.3) hour by hour, sunrise and sunset, rain already fallen (past_days)
    GET  /siris/hub/v1/watch                    Plex on deck and new unwatched, Sonarr episodes and Radarr films coming up
    GET  /siris/hub/v1/containers               the last container update check; POST .../check runs one now
    POST /siris/hub/v1/containers/update        {containers?}: update in the background (with roll-back), as the feed's button
    GET  /siris/hub/v1/internet?days=30         speed tests and drops
    GET  /siris/hub/v1/sensors?ids=a,b          Home Assistant sensor readings (SirisOS's bedroom check)

Every response is validated against its contract model before it leaves.
Requests act as X-Siris-User like the rest of the API, so per-user health,
memories and chats follow whoever is signed in to SirisOS.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Callable
from datetime import date
from typing import Any, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.core import approvals
from app.core.auth import require_api_key
from app.core.siris import SirisAI, get_siris
from app.core.user_context import resolve_user_id
from app.hub import attention, compose
from app.hub import contract as c
from app.plugins.base import ConfirmationRequired

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/siris/hub/v1", tags=["hub"], dependencies=[Depends(require_api_key), Depends(resolve_user_id)])

KEEPALIVE_SECONDS = 15.0


def _client_name(request: Request) -> str:
    return request.headers.get("x-siris-client") or "the app"


@router.get("", response_model=c.HubInfo)
def hub_info(siris: SirisAI = Depends(get_siris)) -> c.HubInfo:
    return compose.info(siris)


@router.get("/brief", response_model=c.Brief)
async def hub_brief(siris: SirisAI = Depends(get_siris)) -> c.Brief:
    return await asyncio.to_thread(compose.brief, siris)


@router.get("/widgets", response_model=c.Widgets)
async def hub_widgets(siris: SirisAI = Depends(get_siris)) -> c.Widgets:
    return await asyncio.to_thread(compose.widgets, siris)


@router.get("/search", response_model=c.SearchResults)
async def hub_search(q: str = Query(min_length=2, max_length=200), limit: int = Query(8, ge=1, le=25), siris: SirisAI = Depends(get_siris)) -> c.SearchResults:
    return await asyncio.to_thread(compose.search, siris, q.strip(), limit)


@router.get("/calendar", response_model=c.CalendarRange)
async def hub_calendar(
    start: date = Query(description="First day, YYYY-MM-DD"),
    end: date = Query(description="The day after the last day, YYYY-MM-DD"),
    siris: SirisAI = Depends(get_siris),
) -> c.CalendarRange:
    if end <= start or (end - start).days > compose.MAX_CALENDAR_DAYS:
        raise HTTPException(status_code=422, detail=f"end must be after start, and at most {compose.MAX_CALENDAR_DAYS} days later.")
    return await asyncio.to_thread(compose.calendar_range, siris, start, end)


@router.get("/forecast", response_model=c.Forecast)
async def hub_forecast(days: int = Query(7, ge=1, le=7), siris: SirisAI = Depends(get_siris)) -> c.Forecast:
    return await asyncio.to_thread(compose.forecast, siris, days)


# -- attention ------------------------------------------------------------------


def _attention_list(siris: SirisAI, status: str | None) -> c.AttentionList:
    return c.AttentionList(items=siris.attention.list(status), counts=c.AttentionCounts(**siris.attention.counts()))


@router.get("/attention", response_model=c.AttentionList)
async def attention_list(status: str = Query("open", pattern="^(open|done|dismissed|all)$"), siris: SirisAI = Depends(get_siris)) -> c.AttentionList:
    await asyncio.to_thread(attention.sync_all, siris)
    return await asyncio.to_thread(_attention_list, siris, None if status == "all" else status)


@router.get("/attention/stream")
async def attention_stream(
    request: Request, max_events: int = Query(0, ge=0, le=1000), siris: SirisAI = Depends(get_siris)
) -> StreamingResponse:
    """A snapshot of every open item, then each change as it happens, as
    `data: <AttentionEvent JSON>` lines; a comment every 15 s keeps proxies
    from closing an idle stream. `max_events` (default 0 = forever) ends the
    stream after that many events, for a client that only wants a peek."""
    await asyncio.to_thread(attention.sync_all, siris)
    queue = siris.attention.subscribe()
    snapshot = await asyncio.to_thread(_attention_list, siris, "open")

    async def events() -> AsyncIterator[str]:
        try:
            first = c.AttentionEvent(type="snapshot", items=snapshot.items, counts=snapshot.counts)
            yield f"data: {first.model_dump_json()}\n\n"
            sent = 1
            last_sync = time.monotonic()
            while not max_events or sent < max_events:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), KEEPALIVE_SECONDS)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    if time.monotonic() - last_sync > 60:
                        last_sync = time.monotonic()
                        await asyncio.to_thread(attention.sync_all, siris)
                    continue
                yield f"data: {c.AttentionEvent(**event).model_dump_json()}\n\n"
                sent += 1
        finally:
            siris.attention.unsubscribe(queue)

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


LONG_ACTION_SECONDS = 20.0


def _report_late(siris: SirisAI, item: dict[str, Any] | None, action: str, task: "asyncio.Future[Any]") -> None:
    title = (item or {}).get("title") or "that"
    try:
        closed, _ = task.result()
        outcome = (closed or {}).get("outcome")
        siris.attention.raise_item(f"late:{(item or {}).get('id')}:{action}", "notice", f"Done: {title}", source="actions", severity="info",
                                   body=outcome or f"'{action}' finished.")
    except Exception as exc:  # noqa: BLE001 - say so; nobody is waiting on the request any more
        logger.warning("A slow attention action failed: %s", exc)
        siris.attention.raise_item(f"late:{(item or {}).get('id')}:{action}", "alert", f"That didn't work: {title}", source="actions",
                                   severity="attention", body=str(exc)[:300])


@router.post("/attention/{item_id}/act", response_model=c.AttentionActResult)
async def attention_act(item_id: int, body: c.AttentionActRequest, request: Request, siris: SirisAI = Depends(get_siris)) -> c.AttentionActResult:
    # A slow action (a reboot, a big update on a SirisAI that doesn't run it
    # in the background) answers after LONG_ACTION_SECONDS instead of holding
    # the request until the phone gives up ("Load failed"); it carries on,
    # and a notice says how it went (3.72).
    work = asyncio.ensure_future(asyncio.to_thread(attention.act, siris, item_id, body.action, _client_name(request), body.body, body.pin, body.sudo_password))
    done, _ = await asyncio.wait({work}, timeout=LONG_ACTION_SECONDS)
    if work not in done:
        before = siris.attention.get(item_id)
        work.add_done_callback(lambda t: _report_late(siris, before, body.action, t))
        return c.AttentionActResult(item=before, result={"pending": True, "message": "Still working on it; a notice will say how it went."})
    try:
        item, result = work.result()
    except approvals.ApprovalExpired as exc:
        raise HTTPException(status_code=410, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except attention.UnknownAction as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConfirmationRequired as exc:  # shouldn't happen (actions confirm), but never 500 on it
        raise HTTPException(status_code=409, detail=f"{exc} needs confirmation") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Attention action failed")
        from app.core import plain_errors
        from app.protocols.service import plain_error

        # 4.78.1: "Server error '502 Bad Gateway' for url 'http://...'" was shown on the card as it was.
        tool = str(siris.attention._payload(item_id).get("tool") or "")
        said = plain_errors.say(exc, tool) if isinstance(exc, httpx.HTTPStatusError) else plain_error(exc)
        raise HTTPException(status_code=502, detail=f"That didn't work: {said[:300]}") from exc
    return c.AttentionActResult(item=item, result=json.loads(json.dumps(result, default=str)))


@router.post("/attention/{item_id}/dismiss", response_model=c.AttentionActResult)
async def attention_dismiss(item_id: int, request: Request, siris: SirisAI = Depends(get_siris)) -> c.AttentionActResult:
    return await attention_act(item_id, c.AttentionActRequest(action="dismiss"), request, siris)


# -- away mode (5.63) ------------------------------------------------------------------


def _away(siris: SirisAI) -> c.AwayMode:
    st = siris.settings
    return c.AwayMode(mode=st.away_mode, protocol=st.away_protocol, away_after_minutes=float(st.presence_away_after_minutes))


@router.get("/away", response_model=c.AwayMode)
def away_mode(siris: SirisAI = Depends(get_siris)) -> c.AwayMode:
    return _away(siris)


@router.put("/away", response_model=c.AwayMode)
def away_mode_change(body: c.AwayModeChange, siris: SirisAI = Depends(get_siris)) -> c.AwayMode:
    """Off, ask or auto: kept like a change on the Settings page (it can be undone there too)."""
    from app.core import settings_overrides

    settings_overrides.update(siris, {"away_mode": body.mode})
    return _away(siris)


# -- tracking (5.51) ------------------------------------------------------------------


@router.get("/tracking", response_model=c.Tracking)
def tracking_list(siris: SirisAI = Depends(get_siris)) -> c.Tracking:
    from app.homelab import tracking

    return c.Tracking.model_validate(tracking.overview(siris))


@router.put("/tracking", response_model=c.Tracking)
def tracking_change(body: c.TrackingChange, siris: SirisAI = Depends(get_siris)) -> c.Tracking:
    """Stop (tracked: false) or start tracking something again."""
    from app.homelab import tracking

    try:
        if body.tracked:
            tracking.resume(siris, body.kind, body.name)
        else:
            tracking.stop(siris, body.kind, body.name, body.why)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return c.Tracking.model_validate(tracking.overview(siris))


# -- protocols ------------------------------------------------------------------


def _need_protocols(siris: SirisAI) -> None:
    if siris.tools.get("run_protocol") is None:
        raise HTTPException(status_code=404, detail="Protocols aren't available (Home Assistant isn't configured).")


def _preview(siris: SirisAI, name: str) -> c.ProtocolPreview:
    from app.protocols import service

    found = service.preview(siris, name)
    if not found.get("found"):
        raise HTTPException(status_code=404, detail=f"Unknown protocol: {name}")
    return c.ProtocolPreview(
        name=found["protocol"],
        description=found.get("description") or "",
        steps=[c.ProtocolStep(label=s["step"], tool=s["tool"], would_run=bool(s["will_run"]), reason=s.get("because") or None) for s in found["steps"]],
    )


@router.get("/protocols", response_model=c.ProtocolCatalogue)
def protocol_catalogue(siris: SirisAI = Depends(get_siris)) -> c.ProtocolCatalogue:
    from app.protocols import editor

    _need_protocols(siris)
    return c.ProtocolCatalogue.model_validate(editor.catalogue(siris))


@router.put("/protocols/{name}", response_model=c.ProtocolDef)
def protocol_save(name: str, body: c.ProtocolSave, siris: SirisAI = Depends(get_siris)) -> c.ProtocolDef:
    from app.protocols import editor

    _need_protocols(siris)
    try:
        saved = editor.save(siris, name, body.description, [s.model_dump(exclude_none=True) for s in body.steps])
    except editor.Invalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return c.ProtocolDef.model_validate(saved)


@router.put("/protocols/{name}/switches", response_model=c.ProtocolSwitched)
def protocol_switches(name: str, body: c.ProtocolSwitches, siris: SirisAI = Depends(get_siris)) -> c.ProtocolSwitched:
    """5.11: turn a protocol on or off, and its notifications on or off."""
    from app.protocols import service

    _need_protocols(siris)
    try:
        return c.ProtocolSwitched.model_validate(service.set_switches(siris, name, body.active, body.notify))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None


@router.delete("/protocols/{name}", response_model=c.ProtocolDeleted)
def protocol_delete(name: str, siris: SirisAI = Depends(get_siris)) -> c.ProtocolDeleted:
    from app.protocols import editor

    _need_protocols(siris)
    return c.ProtocolDeleted.model_validate(editor.delete(siris, name))


@router.get("/protocols/{name}", response_model=c.ProtocolPreview)
def protocol_preview(name: str, siris: SirisAI = Depends(get_siris)) -> c.ProtocolPreview:
    _need_protocols(siris)
    return _preview(siris, name)


@router.post("/protocols/undo", response_model=c.ProtocolRunResult)
async def protocol_undo(body: c.ProtocolRunRequest, request: Request, siris: SirisAI = Depends(get_siris)) -> c.ProtocolRunResult:
    _need_protocols(siris)
    if not body.confirmed:
        raise HTTPException(status_code=409, detail="Undoing a protocol changes locks, covers and modes: confirm first.")
    result = await asyncio.to_thread(
        siris.run_tool, "undo_last_protocol", {}, confirmed=True, trigger=f"hub: the user undid the last protocol in {_client_name(request)}"
    )
    if not result.get("undone"):
        raise HTTPException(status_code=409, detail=result.get("reason") or "Nothing to undo.")
    steps = result.get("steps") or []
    return c.ProtocolRunResult(
        name=str(result.get("protocol")),
        ran=[f"{s['tool']} {s['arguments'].get('service', '')}".strip() for s in steps if s["status"] == "ok"],
        failed=[f"{s['tool']}: {s.get('error')}" for s in steps if s["status"] != "ok"],
        can_undo=False,
    )


@router.post("/protocols/{name}/run", response_model=c.ProtocolRunResult)
async def protocol_run(name: str, body: c.ProtocolRunRequest, request: Request, siris: SirisAI = Depends(get_siris)) -> c.ProtocolRunResult:
    _need_protocols(siris)
    preview = _preview(siris, name)
    from app.protocols import service as protocol_service

    if not protocol_service.is_active(siris, preview.name):
        raise HTTPException(status_code=409, detail=f"{preview.name.replace('_', ' ').capitalize()} is turned off: turn it on first.")
    if not body.confirmed:
        raise HTTPException(status_code=409, detail={"message": "Protocols change locks, covers and modes: confirm first.", "preview": preview.model_dump()})
    result = await asyncio.to_thread(
        siris.run_tool, "run_protocol", {"name": preview.name}, confirmed=True, trigger=f"hub: the user ran protocol '{preview.name}' in {_client_name(request)}"
    )
    steps = result.get("steps") or []
    return c.ProtocolRunResult(
        name=result["protocol"],
        ran=[s["step"] for s in steps if s["status"] == "ok"],
        skipped=[f"{s['step']} ({s.get('reason')})" for s in steps if s["status"] == "skipped"],
        failed=[f"{s['step']}: {s.get('error')}" for s in steps if s["status"] == "error"],
        can_undo=bool(result.get("undo_available")),
    )


# -- home controls ------------------------------------------------------------------


@router.get("/network", response_model=c.Network)
async def hub_network(siris: SirisAI = Depends(get_siris)) -> c.Network:
    try:
        return await asyncio.to_thread(compose.network, siris)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"UniFi didn't answer: {str(exc)[:200]}") from exc


@router.post("/network/{mac}/block", response_model=c.NetworkBlockResult)
async def hub_network_block(mac: str, body: c.NetworkBlockRequest, request: Request, siris: SirisAI = Depends(get_siris)) -> c.NetworkBlockResult:
    trigger = f"hub: the user {'blocked' if body.blocked else 'unblocked'} {mac} in {_client_name(request)}"
    try:
        return await asyncio.to_thread(compose.block, siris, mac, body.blocked, trigger)
    except compose.ControlRefused as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"UniFi didn't do it: {str(exc)[:200]}") from exc


@router.post("/network/{mac}/name", response_model=c.NetworkNameResult)
async def hub_network_name(mac: str, body: c.NetworkNameRequest, request: Request, siris: SirisAI = Depends(get_siris)) -> c.NetworkNameResult:
    try:
        return await asyncio.to_thread(compose.rename, siris, mac, body.name, f"hub: the user named {mac} in {_client_name(request)}")
    except compose.ControlRefused as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"UniFi didn't do it: {str(exc)[:200]}") from exc


@router.get("/energy/usage", response_model=c.EnergyUsage)
async def hub_energy_usage(siris: SirisAI = Depends(get_siris)) -> c.EnergyUsage:
    try:
        return await asyncio.to_thread(compose.energy_usage, siris)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Home Assistant didn't answer: {str(exc)[:200]}") from exc


@router.get("/controls", response_model=c.Controls)
async def hub_controls(siris: SirisAI = Depends(get_siris)) -> c.Controls:
    try:
        return await asyncio.to_thread(compose.controls, siris)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Home Assistant didn't answer: {str(exc)[:200]}") from exc


@router.post("/controls/{entity_id}", response_model=c.ControlResult)
async def hub_control(entity_id: str, body: c.ControlRequest, request: Request, siris: SirisAI = Depends(get_siris)) -> c.ControlResult:
    trigger = f"hub: the user tapped {body.action.replace('_', ' ')} on {entity_id} in {_client_name(request)}"
    try:
        return await asyncio.to_thread(compose.control, siris, entity_id, body.action, body.confirmed, trigger)
    except compose.ControlRefused as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    except PermissionError as exc:  # SIRISAI_APPROVAL_PIN_TOOLS names Home Assistant: approve it in SirisAI
        raise HTTPException(status_code=403, detail=f"{exc}. Approve it in SirisAI.") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Home Assistant didn't do it: {str(exc)[:200]}") from exc


@router.post("/scenes/{scene_id}/run", response_model=c.ControlResult)
async def hub_scene(scene_id: str, request: Request, siris: SirisAI = Depends(get_siris)) -> c.ControlResult:
    try:
        return await asyncio.to_thread(compose.run_scene, siris, scene_id, f"hub: the user ran scene {scene_id} in {_client_name(request)}")
    except compose.ControlRefused as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=f"{exc}. Approve it in SirisAI.") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"The scene didn't run: {str(exc)[:200]}") from exc


# -- cameras ----------------------------------------------------------------------


@router.post("/cameras/{camera}/look", response_model=c.CameraLook)
async def camera_look(camera: str, body: c.CameraLookRequest, request: Request, siris: SirisAI = Depends(get_siris)) -> c.CameraLook:
    if siris.tools.get("frigate_look_at_camera") is None:
        raise HTTPException(status_code=404, detail="Looking at cameras needs Frigate and a vision model (SIRISAI_VISION_MODEL).")
    args: dict[str, Any] = {"camera": camera}
    if body.question:
        args["question"] = body.question
    try:
        result = await asyncio.to_thread(siris.run_tool, "frigate_look_at_camera", args, trigger=f"hub: the user asked to look at {camera} in {_client_name(request)}")
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Couldn't look at {camera}: {str(exc)[:300]}") from exc
    return c.CameraLook(camera=result.get("camera") or camera, description=str(result.get("description") or ""), question=result.get("question"))


# -- llm ------------------------------------------------------------------------------


@router.post("/llm/complete", response_model=c.LLMCompleteResult)
async def llm_complete(body: c.LLMCompleteRequest, siris: SirisAI = Depends(get_siris)) -> c.LLMCompleteResult:
    """One plain completion (no tools, no memory, no conversation) through
    SirisAI's model router, so other apps don't keep their own model
    connection. Recorded in the audit log under the caller's task name."""
    assert siris.model_router is not None
    role, llm = siris.model_router.pick(siris.llm, body.prompt, role=body.role)
    messages = ([{"role": "system", "content": body.system}] if body.system else []) + [{"role": "user", "content": body.prompt}]
    start = time.monotonic()
    try:
        response = await llm.generate(messages)
    except Exception as exc:
        siris.audit.record("hub_llm_complete", {"task": body.task, "role": role}, error=str(exc)[:500],
                           duration_ms=(time.monotonic() - start) * 1000, trigger=f"hub: {body.task} asked for a completion")
        raise HTTPException(status_code=502, detail=f"The model didn't answer: {str(exc)[:300]}") from exc
    text = (response.text or "").strip()
    siris.audit.record("hub_llm_complete", {"task": body.task, "role": role, "prompt_chars": len(body.prompt)}, result={"chars": len(text)},
                       duration_ms=(time.monotonic() - start) * 1000, trigger=f"hub: {body.task} asked for a completion")
    if not text:
        raise HTTPException(status_code=502, detail="The model returned nothing.")
    model = getattr(llm, "model", None) or getattr(getattr(llm, "_inner", None), "model", None)
    return c.LLMCompleteResult(text=text, role=role, model=str(model) if model else None)


# -- the day ---------------------------------------------------------------------


@router.get("/presence", response_model=c.Presence)
async def hub_presence(siris: SirisAI = Depends(get_siris)) -> c.Presence:
    return await asyncio.to_thread(compose.presence, siris)


@router.put("/presence/phones", response_model=c.Presence)
async def hub_presence_phones(body: c.PresenceDevices, siris: SirisAI = Depends(get_siris)) -> c.Presence:
    """The phones added from SirisOS (4.4) that count as someone home, as a whole list."""
    from app.skills.builtin.presence import set_added

    set_added(siris, body.added)
    return await asyncio.to_thread(compose.presence, siris)


@router.get("/reminders", response_model=c.ReminderList)
async def hub_reminders(siris: SirisAI = Depends(get_siris)) -> c.ReminderList:
    return await asyncio.to_thread(compose.reminders, siris)


@router.post("/reminders", response_model=c.Reminder)
async def hub_reminder_create(body: c.ReminderCreate, siris: SirisAI = Depends(get_siris)) -> c.Reminder:
    """A reminder set by another Siris app (6.71): it's pushed when due, like one you asked for."""
    from datetime import UTC, datetime

    try:
        due = datetime.fromisoformat(body.due_at.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=422, detail="due_at isn't a date and time.") from None
    if due.tzinfo is None:
        raise HTTPException(status_code=422, detail="due_at needs its time zone (e.g. +11:00 or Z).")
    row = await asyncio.to_thread(siris.reminders.create, body.message, due.astimezone(UTC))
    stamp = str(row["due_at"])
    return c.Reminder(id=row["id"], message=row["message"], due_at=stamp if "+" in stamp or stamp.endswith("Z") else stamp + "Z", status="pending")


@router.post("/reminders/{reminder_id}/done", response_model=c.ReminderDone)
async def hub_reminder_done(reminder_id: int, siris: SirisAI = Depends(get_siris)) -> c.ReminderDone:
    if not await asyncio.to_thread(siris.reminders.done, reminder_id):
        raise HTTPException(status_code=404, detail="No pending reminder with that id.")
    return c.ReminderDone(id=reminder_id, status="cancelled")


# -- what it's been asked to do (4.95.0, app/cortex/plans.py) --------------------------------------


def _planned(siris: SirisAI) -> c.PlannedList:
    from app.core import guest
    from app.cortex import plans

    if guest.is_on(siris):
        return c.PlannedList(guest_mode=True)
    return c.PlannedList(planned=[c.Planned(**r) for r in plans.everything(siris)])


async def _plan_changed(siris: SirisAI, change: Any) -> c.PlannedList:
    from app.core import guest

    if guest.is_on(siris):
        raise HTTPException(status_code=403, detail="Not in guest mode.")
    try:
        done = await asyncio.to_thread(change)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=f"{exc}. Approve it in SirisAI.") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Home Assistant didn't do it: {str(exc)[:200]}") from exc
    if done is None:
        raise HTTPException(status_code=404, detail="That isn't on the list any more.")
    return await asyncio.to_thread(_planned, siris)


@router.get("/planned", response_model=c.PlannedList)
async def hub_planned(siris: SirisAI = Depends(get_siris)) -> c.PlannedList:
    return await asyncio.to_thread(_planned, siris)


@router.put("/planned/{plan_id}", response_model=c.PlannedList)
async def hub_planned_switch(plan_id: str, body: c.PlannedChange, request: Request, siris: SirisAI = Depends(get_siris)) -> c.PlannedList:
    from app.cortex import plans

    return await _plan_changed(siris, lambda: plans.switch(siris, plan_id, body.on, f"hub: the user {'started' if body.on else 'paused'} {plan_id} in {_client_name(request)}"))


@router.delete("/planned/{plan_id}", response_model=c.PlannedList)
async def hub_planned_remove(plan_id: str, request: Request, siris: SirisAI = Depends(get_siris)) -> c.PlannedList:
    from app.cortex import plans

    return await _plan_changed(siris, lambda: plans.remove(siris, plan_id, f"hub: the user took {plan_id} off in {_client_name(request)}"))


# -- Home Assistant to-do lists (6.88) ---------------------------------------------------------

def _ha(siris: SirisAI):
    return getattr(siris, "_home_assistant_client", None)


def _ha_lists(siris: SirisAI) -> c.HomeLists:
    if compose._guest(siris)[0]:
        return c.HomeLists(guest_mode=True, lists=None)
    ha = _ha(siris)
    if ha is None:
        return c.HomeLists(guest_mode=False, available=False, lists=[])
    try:
        entities = ha.list_states("todo")
    except Exception:  # noqa: BLE001 - Home Assistant down: say so, never a 500
        return c.HomeLists(guest_mode=False, available=False, lists=[])
    from app.household import aisles, usuals

    try:
        shopping, mine = usuals._the_list(siris), aisles.own(siris)  # noqa: SLF001
    except Exception:  # noqa: BLE001 - the lists are still worth showing
        shopping, mine = None, {}
    out = []
    for e in entities:
        eid = e.get("entity_id", "")
        if not eid.startswith("todo."):
            continue
        name = (e.get("attributes") or {}).get("friendly_name") or eid.split(".", 1)[1].replace("_", " ").capitalize()
        try:
            items = ha.get_todo_items(eid, status=None)
        except Exception:  # noqa: BLE001 - one unreadable list doesn't hide the others
            continue
        todo = [i for i in items if i.get("status") != "completed"]
        done = [i for i in items if i.get("status") == "completed"][:10]
        shop = eid == shopping
        out.append(c.HomeList(entity_id=eid, name=name, items=[
            c.ListItem(summary=str(i.get("summary") or ""), status="completed" if i.get("status") == "completed" else "needs_action", due=i.get("due"),
                       section=aisles.section(str(i["summary"]), mine) if shop else None)
            for i in [*todo, *done] if i.get("summary")],
            sections=[s for s, _ in aisles.sort([str(i["summary"]) for i in todo if i.get("summary")], mine)] if shop else None))
    return c.HomeLists(guest_mode=False, lists=out)


def _home_lists(siris: SirisAI) -> c.HomeLists:
    """Home Assistant's, and your own (4.130.0), which don't need it."""
    from app.household import own_lists

    out = _ha_lists(siris)
    if out.guest_mode:
        return out
    rows = sorted(own_lists.every(siris).items(), reverse=True)   # the newest first, and they stay put as they're ticked
    out.own = [c.OwnList(id=i, name=r["name"], items=[c.OwnListItem(text=x["text"], done=bool(x["done"])) for x in r["items"]], touched_at=r["touched"]) for i, r in rows]
    out.can_restore = ((siris.state.get(own_lists.GONE_KEY) or {}).get("row") or {}).get("name")
    return out


@router.get("/lists", response_model=c.HomeLists)
async def hub_lists(siris: SirisAI = Depends(get_siris)) -> c.HomeLists:
    """Home Assistant's to-do lists with their items (6.88)."""
    return await asyncio.to_thread(_home_lists, siris)


async def _own(siris: SirisAI, do: Callable[[], Any], list_id: str | None = None, moves: bool = False) -> c.HomeLists:
    from app.household import own_lists

    if compose._guest(siris)[0]:
        raise HTTPException(status_code=403, detail="Guest mode is on.")
    if list_id is not None and list_id not in own_lists.every(siris):
        raise HTTPException(status_code=404, detail="That list isn't there any more.")
    try:
        await asyncio.to_thread(own_lists.from_screen, siris, do, moves)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return await asyncio.to_thread(_home_lists, siris)


@router.post("/lists/own", response_model=c.HomeLists)
async def hub_own_list_make(body: c.OwnListMake, siris: SirisAI = Depends(get_siris)) -> c.HomeLists:
    """Start a list of your own. A packing list with nothing given starts with what the next trip needs."""
    from app.household import own_lists

    return await _own(siris, lambda: own_lists.make(siris, body.name, body.items))


@router.post("/lists/own/restore", response_model=c.HomeLists)
async def hub_own_list_restore(siris: SirisAI = Depends(get_siris)) -> c.HomeLists:
    """Bring back the one deleted last."""
    from app.household import own_lists

    return await _own(siris, lambda: own_lists.restore(siris))


@router.delete("/lists/own/{list_id}", response_model=c.HomeLists)
async def hub_own_list_delete(list_id: str, siris: SirisAI = Depends(get_siris)) -> c.HomeLists:
    from app.household import own_lists

    return await _own(siris, lambda: own_lists.delete(siris, list_id), list_id)


@router.post("/lists/own/{list_id}/again", response_model=c.HomeLists)
async def hub_own_list_again(list_id: str, siris: SirisAI = Depends(get_siris)) -> c.HomeLists:
    """Untick everything, to use it another time."""
    from app.household import own_lists

    return await _own(siris, lambda: own_lists.again(siris, list_id), list_id, moves=True)


@router.post("/lists/own/{list_id}/items", response_model=c.HomeLists)
async def hub_own_list_add(list_id: str, body: c.OwnListItemName, siris: SirisAI = Depends(get_siris)) -> c.HomeLists:
    from app.household import own_lists

    return await _own(siris, lambda: own_lists.add(siris, [body.item], list_id), list_id)


@router.post("/lists/own/{list_id}/items/done", response_model=c.HomeLists)
async def hub_own_list_done(list_id: str, body: c.ListItemChange, siris: SirisAI = Depends(get_siris)) -> c.HomeLists:
    """Tick an item (done: true) or untick it (done: false)."""
    from app.household import own_lists

    return await _own(siris, lambda: own_lists.change(siris, "tick" if body.done else "untick", [body.item], list_id), list_id)


@router.post("/lists/own/{list_id}/items/remove", response_model=c.HomeLists)
async def hub_own_list_remove(list_id: str, body: c.OwnListItemName, siris: SirisAI = Depends(get_siris)) -> c.HomeLists:
    from app.household import own_lists

    return await _own(siris, lambda: own_lists.change(siris, "remove", [body.item], list_id), list_id, moves=True)


@router.post("/lists/{entity_id}/items", response_model=c.HomeLists)
async def hub_list_add(entity_id: str, body: c.ListItemChange, siris: SirisAI = Depends(get_siris)) -> c.HomeLists:
    """Add an item to a Home Assistant list."""
    ha = _ha(siris)
    if ha is None or not entity_id.startswith("todo."):
        raise HTTPException(status_code=404, detail="No such list.")
    from app.household import shop

    await asyncio.to_thread(shop.put_on, ha, entity_id, body.item.strip())   # 4.136.0: not twice
    return await asyncio.to_thread(_home_lists, siris)


@router.post("/lists/{entity_id}/items/done", response_model=c.HomeLists)
async def hub_list_done(entity_id: str, body: c.ListItemChange, siris: SirisAI = Depends(get_siris)) -> c.HomeLists:
    """Tick an item off (done: true) or put it back (done: false)."""
    ha = _ha(siris)
    if ha is None or not entity_id.startswith("todo."):
        raise HTTPException(status_code=404, detail="No such list.")
    status = "completed" if body.done else "needs_action"
    item = await asyncio.to_thread(ha.todo_ref, entity_id, body.item, "needs_action" if body.done else "completed")
    await asyncio.to_thread(ha.call_service, "todo", "update_item", entity_id=entity_id, item=item, status=status)
    return await asyncio.to_thread(_home_lists, siris)


@router.get("/email/with", response_model=c.EmailWith)
async def hub_email_with(
    address: list[str] = Query(min_length=1, max_length=8),
    limit: int = Query(5, ge=1, le=10),
    siris: SirisAI = Depends(get_siris),
) -> c.EmailWith:
    try:
        return await asyncio.to_thread(compose.email_with, siris, [a.strip() for a in address if a.strip()], limit)
    except Exception as exc:
        logger.info("email_with failed", exc_info=True)
        raise HTTPException(status_code=502, detail=f"Email didn't answer: {str(exc)[:200]}") from exc


@router.get("/email/about", response_model=c.EmailWith)
async def hub_email_about(
    q: list[str] = Query(min_length=1, max_length=6),
    limit: int = Query(5, ge=1, le=10),
    siris: SirisAI = Depends(get_siris),
) -> c.EmailWith:
    try:
        return await asyncio.to_thread(compose.email_about, siris, [w.strip() for w in q if w.strip()], limit)
    except Exception as exc:
        logger.info("email_about failed", exc_info=True)
        raise HTTPException(status_code=502, detail=f"Email didn't answer: {str(exc)[:200]}") from exc


@router.get("/upkeep", response_model=c.Upkeep)
async def hub_upkeep(siris: SirisAI = Depends(get_siris)) -> c.Upkeep:
    return await asyncio.to_thread(compose.upkeep, siris)


@router.get("/health/overview", response_model=c.HealthOverview)
async def hub_health_overview(siris: SirisAI = Depends(get_siris)) -> c.HealthOverview:
    return await asyncio.to_thread(compose.health_overview, siris)


@router.put("/health/sleep-plan", response_model=c.SleepPlan)
def hub_health_sleep_plan(body: c.SleepPlanChange, siris: SirisAI = Depends(get_siris)) -> c.SleepPlan:
    """Change the 8-hour plan (4.49): on, target hours, wake-up time."""
    from app.health import sleep_plan

    if compose._guest(siris)[0]:  # noqa: SLF001
        return c.SleepPlan(guest_mode=True)
    changes: dict[str, Any] = {"on": body.on, "target_h": body.target_h}
    if body.clear_wake:
        changes["wake"] = None
    elif body.wake is not None:
        changes["wake"] = body.wake
    try:
        sleep_plan.save(siris, changes)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return c.SleepPlan(guest_mode=False, plan=compose.sleep_plan(siris))


@router.get("/health/sleep-debt", response_model=c.SleepDebtSettings)
def hub_health_sleep_debt(siris: SirisAI = Depends(get_siris)) -> c.SleepDebtSettings:
    """The sleep debt settings (4.60): the hours a night it's counted against, and whether it counts in readiness."""
    from app.health import sleep_debt

    if compose._guest(siris)[0]:  # noqa: SLF001
        return c.SleepDebtSettings(guest_mode=True)
    return c.SleepDebtSettings(guest_mode=False, **sleep_debt.settings(siris))


@router.put("/health/sleep-debt", response_model=c.SleepDebtSettings)
def hub_health_sleep_debt_change(body: c.SleepDebtChange, siris: SirisAI = Depends(get_siris)) -> c.SleepDebtSettings:
    """Change the sleep debt settings (4.60), from SirisOS or My SETSTRA: the newer change wins, and a change scores
    every kept morning's readiness again, this morning's included."""
    from app.health import sleep_debt

    if compose._guest(siris)[0]:  # noqa: SLF001
        return c.SleepDebtSettings(guest_mode=True)
    try:
        kept = sleep_debt.save(siris, body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return c.SleepDebtSettings(guest_mode=False, **kept)


@router.get("/health/tags", response_model=c.SleepTags)
def hub_health_tags(date: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"), siris: SirisAI = Depends(get_siris)) -> c.SleepTags:
    """An evening's tags (4.63), yesterday's unless `date`: yours, or ticked from Apple Health where it knows."""
    from app.health import sleep_tags

    if compose._guest(siris)[0]:  # noqa: SLF001
        return c.SleepTags(guest_mode=True)
    day = sleep_tags.parse_day(date, siris)
    return c.SleepTags(guest_mode=False, date=day.isoformat(), **sleep_tags.page(siris, day))


@router.get("/health/tags/history", response_model=c.SleepTagsHistory)
def hub_health_tags_history(until: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"), days: int = Query(14, ge=1, le=62),
                            siris: SirisAI = Depends(get_siris)) -> c.SleepTagsHistory:
    """Earlier evenings with their tags and the night that followed (4.135.0), yesterday back unless `until`."""
    from app.health import overview, sleep_tags

    if compose._guest(siris)[0]:  # noqa: SLF001
        return c.SleepTagsHistory(guest_mode=True)
    try:
        day = min(sleep_tags.parse_day(until, siris), overview.today(siris))
    except ValueError:
        raise HTTPException(status_code=422, detail="That isn't a date.") from None
    first = sleep_tags.first_day(siris)
    return c.SleepTagsHistory(guest_mode=False, first=first.isoformat(), evenings=sleep_tags.history(siris, day, days) if day >= first else [])


@router.put("/health/tags", response_model=c.SleepTags)
def hub_health_tags_set(body: c.SleepTagsChange, siris: SirisAI = Depends(get_siris)) -> c.SleepTags:
    """Set an evening's tags (4.63); SirisAI weighs them against the next night's sleep (sleep factors)."""
    from app.health import sleep_tags

    if compose._guest(siris)[0]:  # noqa: SLF001
        return c.SleepTags(guest_mode=True)
    day = sleep_tags.parse_day(body.date, siris)
    try:
        sleep_tags.save(siris, day, body.tags)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return c.SleepTags(guest_mode=False, date=day.isoformat(), **sleep_tags.page(siris, day))


@router.put("/health/tags/list", response_model=c.SleepTags)
def hub_health_tags_list(body: c.SleepTagsListChange, siris: SirisAI = Depends(get_siris)) -> c.SleepTags:
    """Change which tags are asked about (4.72): add one, or turn a suggestion down so it's never offered again."""
    from app.health import sleep_tags

    if compose._guest(siris)[0]:  # noqa: SLF001
        return c.SleepTags(guest_mode=True)
    try:
        sleep_tags.change_list(siris, body.key, body.action)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    day = sleep_tags.parse_day(None, siris)
    return c.SleepTags(guest_mode=False, date=day.isoformat(), **sleep_tags.page(siris, day))


@router.get("/health/woke", response_model=c.WhatWokeYou)
def hub_health_woke(siris: SirisAI = Depends(get_siris)) -> c.WhatWokeYou:
    """What woke you up (4.84.0): your wake-ups against the bedroom's temperature, noise and movement."""
    from app.health import woke

    if compose._guest(siris)[0]:  # noqa: SLF001
        return c.WhatWokeYou(guest_mode=True)
    return c.WhatWokeYou(guest_mode=False, **woke.page(siris))


@router.put("/health/woke/sensors", response_model=c.WhatWokeYou)
def hub_health_woke_sensors(body: c.WokeSensors, siris: SirisAI = Depends(get_siris)) -> c.WhatWokeYou:
    """Choose the bedroom's sensors (4.84.0); the nights Home Assistant still has are read again with them."""
    from app.health import woke

    if compose._guest(siris)[0]:  # noqa: SLF001
        return c.WhatWokeYou(guest_mode=True)
    if _ha(siris) is None:
        raise HTTPException(status_code=409, detail="Home Assistant isn't connected.")
    try:
        woke.save_sensors(siris, body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except Exception as exc:
        logger.info("Choosing the bedroom's sensors failed", exc_info=True)
        raise HTTPException(status_code=502, detail="Home Assistant didn't answer.") from exc
    return c.WhatWokeYou(guest_mode=False, **woke.page(siris))


@router.put("/health/readiness/app", response_model=c.AppReadinessKept)
def hub_health_readiness_app(body: c.AppReadiness, siris: SirisAI = Depends(get_siris)) -> c.AppReadinessKept:
    """My SETSTRA's kept mornings (4.63): used as they are, so SirisOS and the app always show the same readiness."""
    from app.health import overview

    if compose._guest(siris)[0]:  # noqa: SLF001
        return c.AppReadinessKept(guest_mode=True)
    out = overview.keep_app_mornings(siris, [d.model_dump() for d in body.days], body.signature, body.app_version, body.rules)
    return c.AppReadinessKept(guest_mode=False, **out)


@router.get("/health/readiness/logged", response_model=c.LoggedMornings)
def hub_health_readiness_logged(siris: SirisAI = Depends(get_siris)) -> c.LoggedMornings:
    """What you logged that counts in readiness (4.86.0), for My SETSTRA to put on its own mornings by the same rule."""
    from app.health import logged, overview

    if compose._guest(siris)[0]:  # noqa: SLF001
        return c.LoggedMornings(guest_mode=True)
    return c.LoggedMornings(guest_mode=False, days=[c.LoggedMorning(**d) for d in logged.wire(siris, overview.today(siris))])


@router.delete("/health/notes/{note_id}", response_model=c.HealthNoteRemoved)
def hub_health_note_remove(note_id: int, siris: SirisAI = Depends(get_siris)) -> c.HealthNoteRemoved:
    """Take back a health note (4.86.0): a symptom logged by mistake would hold readiness down for days."""
    if compose._guest(siris)[0]:  # noqa: SLF001
        return c.HealthNoteRemoved(guest_mode=True)
    if not siris.health.delete_note(note_id):
        raise HTTPException(status_code=404, detail="That note has already gone.")
    return c.HealthNoteRemoved(guest_mode=False, removed=note_id)


@router.put("/health/charge/app", response_model=c.AppChargeKept)
def hub_health_charge_app(body: c.AppCharge, siris: SirisAI = Depends(get_siris)) -> c.AppChargeKept:
    """My SETSTRA's charge today (4.71): energy is worked out from it by the app's rule, so the two show the same number."""
    from app.health import battery

    if compose._guest(siris)[0]:  # noqa: SLF001
        return c.AppChargeKept(guest_mode=True)
    return c.AppChargeKept(guest_mode=False, **battery.keep_app_charge(siris, body.model_dump(mode="json")))


@router.post("/health/rested", response_model=c.RestedRecorded)
def hub_health_rested(body: c.RestedRating, siris: SirisAI = Depends(get_siris)) -> c.RestedRecorded:
    """How rested you feel this morning, 1 to 5 (4.49): kept as the day's "rested" metric."""
    from app.health import sleep_plan

    if compose._guest(siris)[0]:  # noqa: SLF001
        return c.RestedRecorded(guest_mode=True)
    done = sleep_plan.record_rested(siris, body.rating, body.date)
    return c.RestedRecorded(guest_mode=False, **done)


@router.get("/health/workouts", response_model=c.HealthWorkouts)
async def hub_health_workouts(days: int = Query(42, ge=1, le=400), siris: SirisAI = Depends(get_siris)) -> c.HealthWorkouts:
    return await asyncio.to_thread(compose.health_workouts, siris, days)


@router.get("/health/days", response_model=c.HealthDays)
async def hub_health_days(days: int = Query(7, ge=1, le=400), siris: SirisAI = Depends(get_siris)) -> c.HealthDays:
    return await asyncio.to_thread(compose.health_days, siris, days)


# -- 7.3: SirisOS's weekend planner, garden, watch tonight, container updates, internet history, bedroom ----------------

@router.get("/forecast/hourly", response_model=c.HourlyForecast)
async def hub_forecast_hourly(days: int = Query(4, ge=1, le=7), past_days: int = Query(0, ge=0, le=7),
                              siris: SirisAI = Depends(get_siris)) -> c.HourlyForecast:
    from app.hub import extras

    return await asyncio.to_thread(extras.forecast_hourly, siris, days, past_days)


@router.get("/watch", response_model=c.Watch)
async def hub_watch(days: int = Query(7, ge=1, le=14), siris: SirisAI = Depends(get_siris)) -> c.Watch:
    from app.hub import extras

    return await asyncio.to_thread(extras.watch, siris, days)


@router.get("/containers", response_model=c.ContainerUpdates)
async def hub_containers(siris: SirisAI = Depends(get_siris)) -> c.ContainerUpdates:
    from app.hub import extras

    return await asyncio.to_thread(extras.containers, siris)


@router.post("/containers/check", response_model=c.ContainerUpdates)
async def hub_containers_check(siris: SirisAI = Depends(get_siris)) -> c.ContainerUpdates:
    from app.hub import extras

    return await asyncio.to_thread(extras.check_containers, siris)


class ContainerUpdateRequest(BaseModel):
    containers: list[str] | None = Field(None, max_length=100)


@router.post("/containers/update", response_model=c.ContainerUpdateStarted)
async def hub_containers_update(body: ContainerUpdateRequest, siris: SirisAI = Depends(get_siris)) -> c.ContainerUpdateStarted:
    from app.hub import extras

    if compose._guest(siris)[0]:  # noqa: SLF001
        raise HTTPException(status_code=403, detail="Not in guest mode.")
    return await asyncio.to_thread(extras.update_containers, siris, body.containers)


@router.get("/internet", response_model=c.Internet)
async def hub_internet(days: float = Query(30, ge=1, le=90), siris: SirisAI = Depends(get_siris)) -> c.Internet:
    from app.hub import extras

    return await asyncio.to_thread(extras.internet, siris, days)


@router.get("/home/watch", response_model=c.HomeWatch)
async def hub_home_watch(siris: SirisAI = Depends(get_siris)) -> c.HomeWatch:
    from app.hub import homewatch

    return await asyncio.to_thread(homewatch.watch, siris)


@router.get("/whereabouts", response_model=c.Whereabouts)
async def hub_whereabouts(person: str | None = Query(default=None, max_length=120), siris: SirisAI = Depends(get_siris)) -> c.Whereabouts:
    from app.hub import homewatch

    return await asyncio.to_thread(homewatch.whereabouts, siris, person)


@router.post("/fix", response_model=c.FixResult)
async def hub_fix(body: c.FixRequest, request: Request, siris: SirisAI = Depends(get_siris)) -> c.FixResult:
    """Fix it on one of SirisOS's own cards (an app down or degraded): the same recipes as the feed's (app/hub/fixes.py)."""
    from app.hub import fixes

    trigger = f"fix it: the user tapped Fix it on '{body.title}' in {_client_name(request)}"
    out = await asyncio.to_thread(fixes.fix, siris, body.title, f"{body.app or ''}: {body.body}".strip(": "), trigger)
    return c.FixResult(fixed=out["fixed"], message=out["message"], steps=out.get("steps") or [], ask=out.get("ask"))


@router.get("/done-for-you", response_model=c.DoneForYou)
async def hub_done_for_you(days: int = Query(7, ge=1, le=14), siris: SirisAI = Depends(get_siris)) -> c.DoneForYou:
    """4.38: the autonomy timeline for `days`, each still-undoable action numbered, and what Fix it has learned."""
    from app.hub import compose, extras

    if compose._guest(siris)[0]:  # noqa: SLF001
        return c.DoneForYou(guest_mode=True)
    return await asyncio.to_thread(extras.done_for_you, siris, days)


@router.post("/done-for-you/undo", response_model=c.UndoResult)
async def hub_done_undo(body: c.UndoRequest, siris: SirisAI = Depends(get_siris)) -> c.UndoResult:
    from app.core import undo

    try:
        out = await asyncio.to_thread(undo.undo_last, siris, None, True, body.number)
    except Exception:  # noqa: BLE001 - what it would put back isn't answering
        logger.info("An undo from SirisOS failed", exc_info=True)
        return c.UndoResult(undone=None, message="I couldn't undo that just now. What it changes isn't answering.")
    return c.UndoResult(undone=out.get("undone"), message=out.get("message") or "")


@router.get("/on-this-day", response_model=c.OnThisDay)
async def hub_on_this_day(limit: int = Query(5, ge=1, le=20), siris: SirisAI = Depends(get_siris)) -> c.OnThisDay:
    from app.hub import compose

    if compose._guest(siris)[0]:  # noqa: SLF001
        return c.OnThisDay(guest_mode=True)
    if siris.second_brain is None:
        return c.OnThisDay(available=False)
    try:
        found = await asyncio.to_thread(siris.second_brain.on_this_day, limit)
    except Exception:  # noqa: BLE001 - an older engine, or the vault being synced
        return c.OnThisDay(available=False)
    return c.OnThisDay(notes=[c.OnThisDayNote(title=n.get("title", ""), when=n.get("date"), text=n.get("text", ""), ago=n.get("when")) for n in found or []])


@router.get("/sensors", response_model=c.SensorStates)
async def hub_sensors(ids: str = Query("", max_length=1200), siris: SirisAI = Depends(get_siris)) -> c.SensorStates:
    from app.hub import extras

    return await asyncio.to_thread(extras.sensors, siris, [i.strip() for i in ids.split(",") if i.strip()])


class MeetingLearnRequest(BaseModel):
    title: str = Field("Meeting", max_length=200)
    date: str = Field("", max_length=20)
    project: str = Field("", max_length=200)
    minutes: str = Field("", max_length=60_000)
    transcript: str = Field("", max_length=400_000)


@router.post("/meetings/learn")
async def hub_meetings_learn(body: MeetingLearnRequest, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """4.40: SirisOS's meeting minutes (12.17): the technical learning in a meeting, filed in Siris (app/hub/meetings.py)."""
    from app.hub import meetings

    if compose._guest(siris)[0]:  # noqa: SLF001
        raise HTTPException(status_code=409, detail="Guest mode is on: nothing is written to Siris.")
    from app.register import notice

    await asyncio.to_thread(notice.meeting, siris, body.title, body.date, body.project, body.minutes, body.transcript)
    if siris.second_brain is None:
        raise HTTPException(status_code=503, detail="Siris (the second brain) isn't set up.")
    try:
        return await meetings.learn(siris, body.title, body.date, body.project, body.minutes, body.transcript)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


@router.get("/register/drafts", response_model=c.RegisterDrafts)
def hub_register_drafts(status: Literal["waiting", "completed", "changed", "declined", "all"] = "waiting", siris: SirisAI = Depends(get_siris)) -> c.RegisterDrafts:
    """Work decisions, advice and learnings SirisAI noticed, newest first, for the register SirisOS keeps."""
    from app.register import drafts

    if compose._guest(siris)[0]:  # noqa: SLF001
        return c.RegisterDrafts(guest_mode=True)
    return c.RegisterDrafts(on=siris.settings.work_register, drafts=drafts.listing(siris, status))


@router.post("/register/drafts/{draft_id}", response_model=c.RegisterDraft)
def hub_register_answer(body: c.RegisterAnswer, draft_id: str = Path(max_length=40), siris: SirisAI = Depends(get_siris)) -> c.RegisterDraft:
    """What became of a draft, so the same thing isn't suggested again. Can be sent again: the last one counts."""
    from app.register import drafts

    if compose._guest(siris)[0]:  # noqa: SLF001
        raise HTTPException(status_code=403, detail="Not in guest mode.")
    done = drafts.answer(siris, draft_id, body.outcome, body.entry_id, body.fields)
    if done is None:
        raise HTTPException(status_code=404, detail="No such draft.")
    return c.RegisterDraft(**done)
