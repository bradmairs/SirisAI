"""Upkeep over HTTP (app/upkeep/): backups and the restore drill,
housekeeping, self-update, model trials."""

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.core.auth import require_api_key
from app.core.siris import SirisAI, get_siris
from app.core.user_context import resolve_user_id
from app.homelab import containers
from app.upkeep import backups, housekeeping, issues, models, updates

router = APIRouter(prefix="/siris/upkeep", tags=["upkeep"], dependencies=[Depends(require_api_key), Depends(resolve_user_id)])


class ModelRequest(BaseModel):
    model: str | None = None


class Top20(BaseModel):
    items: list[str] | None = Field(None, max_length=60)


class Stumble(BaseModel):
    said: str = Field(max_length=200)
    means: str | None = Field(None, max_length=400)


class Choice(BaseModel):
    """What to turn off (hide) and what to turn back on."""

    off: list[str] = Field(default=[], max_length=400)
    on: list[str] = Field(default=[], max_length=400)


class UpdateRequest(BaseModel):
    version: str | None = None


@router.get("")
def overview(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Backups, the last housekeeping reading, update state, the model in use."""
    history = siris.state.get(housekeeping.HISTORY_KEY) or []
    return {
        "backups": backups.list_backups(siris.settings)[:5],
        "backup_warning": backups.freshness(siris),
        "housekeeping": history[-1] if history else None,
        "update": updates.status(siris),
        "model": models.current_model(siris),
        "model_trials": (siris.state.get(models.TRIALS_KEY) or [])[-5:],
        "github_issues": {"repo": siris.settings.github_issues_repo or None, "mode": siris.settings.github_issues_mode, "configured": issues.configured(siris)},
    }


@router.post("/backup")
async def backup_now(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    return await asyncio.to_thread(backups.make_backup, siris)


@router.post("/restore-drill")
async def restore_drill_now(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    return await asyncio.to_thread(backups.restore_drill, siris)


@router.post("/housekeeping")
async def housekeeping_now(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    return await asyncio.to_thread(housekeeping.run, siris)


@router.get("/update")
def update_status(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    return updates.status(siris)


@router.post("/update/check")
async def update_check(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(updates.check, siris)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Couldn't check GitHub: {str(exc)[:300]}") from exc


@router.post("/update/apply")
async def update_apply(body: UpdateRequest, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Ask the updater (deploy/updater.sh) for a version; the latest release when none is given."""
    version = body.version
    if not version:
        try:
            version = (await asyncio.to_thread(updates.latest_release, siris))["version"]
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Couldn't check GitHub: {str(exc)[:300]}") from exc
    try:
        return await asyncio.to_thread(updates.request, siris, version, "asked over the API")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/models/trial")
async def model_trial(body: ModelRequest, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    if not body.model:
        raise HTTPException(status_code=422, detail="Name the model to try")
    try:
        return await asyncio.to_thread(models.trial, siris, body.model)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/models/switch")
def model_switch(body: ModelRequest, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Use a model from now on; no model (or SIRISAI_OLLAMA_MODEL's) reverts."""
    return models.switch(siris, body.model)


@router.get("/dashboard")
def upkeep_dashboard(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """SirisAI's own health on one page (6.58, app/upkeep/dashboard.py)."""
    from app.upkeep import dashboard

    return dashboard.build(siris)


@router.get("/tool-usage")
def tool_usage(days: int = 60, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Tools that ran and tools that never did (7.17, app/upkeep/tool_usage.py)."""
    from app.upkeep import tool_usage as usage

    return usage.report(siris, days)


@router.get("/setup")
def setup_check(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """What's set up, what isn't and what it would unlock, and settings that look wrong (7.6)."""
    from app.upkeep import setup_check as check

    return check.report(siris)


@router.post("/live-check")
async def live_check_now(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """One safe read from every service that's set up, with what's wrong and what to do (4.66, app/upkeep/live_check.py)."""
    from app.upkeep import live_check

    try:
        return await asyncio.to_thread(live_check.run, siris)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/live-check")
def live_check_last(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    from app.upkeep import live_check

    return live_check.last(siris) or {}


@router.get("/speed")
def speed(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Where a reply's time goes, the slowest recent questions and the slowest tools (4.66, app/cortex/timings.py)."""
    from app.cortex import timings

    return {**timings.summary(siris), "slow_tools": timings.slow_tools(siris)}


@router.get("/models/compare")
def comparison(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """The last model comparison, or how far the one running has got."""
    from app.evals import compare

    return compare.status(siris)


@router.post("/models/compare")
def compare_models(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Try each installed model on the eval cases and your own questions, in the background (app/evals/compare.py)."""
    from app.evals import compare

    try:
        return compare.start(siris)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/top20")
def top_20(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """The things you ask or say most, how each is answered and how it went last night (4.67, app/evals/favourites.py)."""
    from app.evals import favourites

    return favourites.summary(siris)


@router.put("/top20")
def top_20_save(body: Top20, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Change the list: the whole of it, in order. Null puts the starting twenty back."""
    from app.evals import favourites

    try:
        favourites.save(siris, body.items)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return favourites.summary(siris)


@router.post("/top20/test")
def top_20_test(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    from app.evals import favourites

    try:
        return favourites.start(siris)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/replays")
def replays(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Questions you marked wrong, asked again (4.67, app/evals/replay.py)."""
    from app.evals import replay

    return replay.summary(siris)


@router.get("/stumbles")
def stumbles_list(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """What SirisAI couldn't do or got wrong lately (4.102.0, app/learning/stumbles.py)."""
    from app.learning import stumbles

    return {"items": [{**r, "what": stumbles.WHY.get(r["why"], "")} for r in stumbles.every(siris)]}


@router.post("/stumbles")
def stumbles_settle(body: Stumble, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Teach what one should mean, or take it off the list (no `means`)."""
    from app.learning import stumbles

    message = ""
    if (body.means or "").strip():
        try:
            message = str(stumbles.teach(siris, body.said, str(body.means))["message"])
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    elif not stumbles.drop(siris, body.said):
        raise HTTPException(status_code=404, detail="That one isn't on the list any more.")
    return {**stumbles_list(siris), "message": message}


@router.get("/to-model")
def to_model_list(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """What still had to go to the model, the most waited for first (4.111.0, app/learning/to_model.py). Kept here only."""
    from app.learning import to_model

    return {"items": to_model.every(siris)}


@router.delete("/to-model")
def to_model_drop(said: str = "", siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Take one off the list, or all of them (no `said`)."""
    from app.learning import to_model

    if not to_model.drop(siris, said) and said:
        raise HTTPException(status_code=404, detail="That one isn't on the list any more.")
    return to_model_list(siris)


@router.get("/rewordings")
def rewordings_list(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Other wordings SirisAI has worked out, and how the model did in its test (NEXT_VERSION, app/cortex/reworded.py)."""
    from app.cortex import reworded

    exam = siris.state.get(reworded.EXAM_KEY) or None
    return {"items": [{**r, "means": r["means"].lstrip("!")} for r in reworded.every(siris)], "on": reworded.ready(siris), "wanted": siris.settings.understand_rewordings, "exam": exam}


@router.delete("/rewordings")
def rewordings_drop(said: str, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    from app.cortex import reworded

    if not reworded.forget(siris, said):
        raise HTTPException(status_code=404, detail="That one isn't on the list any more.")
    return rewordings_list(siris)


@router.post("/rewordings/test")
async def rewordings_test(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Test the model on wordings with known answers. It only picks from lists: nothing is looked up or done."""
    from app.cortex import reworded

    await reworded.exam(siris, budget=100.0)
    return rewordings_list(siris)


@router.get("/tools")
def tools_overview(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """The tools nobody uses, and the ones hidden from the chat model (4.67, app/upkeep/tool_usage.py)."""
    from app.upkeep import tool_usage as usage

    return usage.overview(siris)


@router.post("/tools")
def tools_choose(body: Choice, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    from app.upkeep import tool_usage as usage

    try:
        return usage.choose(siris, body.off, body.on)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/cards")
def cards_overview(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Which kinds of card you act on and which you don't (4.67, app/hub/cards.py)."""
    from app.hub import cards

    return cards.report(siris)


@router.post("/cards")
def cards_choose(body: Choice, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    from app.hub import cards

    try:
        return cards.choose(siris, body.off, body.on)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/containers")
def container_overview(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """4.32: the container updates for SirisOS's Home Lab: waiting, held, and the history with what each was on before."""
    return containers.overview(siris)


@router.post("/containers/{name}/{action}")
def container_action(name: str, action: str, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """`roll-back`: back to the version before its last update (held there); `update`: update it now (and release it)."""
    if action not in ("roll-back", "update") or not name.replace("-", "").replace("_", "").replace(".", "").isalnum():
        raise HTTPException(status_code=404, detail="Unknown action")
    try:
        return containers.run_one(siris, name, action)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except Exception as exc:  # noqa: BLE001 - no such container
        raise HTTPException(status_code=404, detail=f"No container called {name}") from exc
