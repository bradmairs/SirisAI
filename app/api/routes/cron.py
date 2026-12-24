"""Cron routes.

    GET    /siris/cron_jobs              each job in each host's own crontab (unchanged)
    GET    /siris/cron_jobs/overview     per server: name, time offset, uptime; every
                                         job (its crontab and the system files) with
                                         the schedule in words, next and last run
    POST   /siris/cron_jobs/hosts        {"target": "brad@192.168.0.127", "pin": ...}: add a server
    DELETE /siris/cron_jobs/hosts/{label}  ?pin=...: stop watching one
    POST   /siris/cron_jobs/preview      a schedule in words, its next runs, and what would stop the command working
    POST   /siris/cron_jobs/edit         add, change, delete, enable, disable, watch or unwatch one job (4.59);
                                         4.63: also a system file's job (`file`) and Hermes Agent's own (`hermes_id`)

Adding or removing a server is a settings change (SIRISAI_CRON_HOSTS), so it
takes the PIN when one is set and is refused in guest mode. In chat, changing a
job is the cron_edit_job tool, which asks first. `/edit` is for an app where the
person pressed Save themselves: SirisOS asks for a fresh 2FA code before it calls it.
Every change is in the audit log, and guest mode refuses it.
"""

from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, SecretStr

from app.api.routes.settings import _guard
from app.core.auth import require_api_key
from app.core.siris import SirisAI, get_siris
from app.core.user_context import resolve_user_id
from app.cron import hosts as cron_hosts
from app.cron.client import CronHostError, CronHostsClient, _offset_minutes, advice, job_line
from app.cron.schedule import describe, next_run, valid
from app.ssh import sudo

router = APIRouter(
    prefix="/siris/cron_jobs", tags=["cron"], dependencies=[Depends(require_api_key), Depends(resolve_user_id)]
)


class AddHost(BaseModel):
    target: str = Field(..., max_length=300, description="user@host or user@host:port")
    pin: str | None = Field(None, max_length=32)


@router.get("")
def list_cron_jobs(siris: SirisAI = Depends(get_siris)) -> list[dict[str, Any]]:
    if siris.cron_client is None:
        return []
    return siris.cron_client.list_jobs()


@router.get("/overview")
def cron_overview(cached: bool = False, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """`?cached=true` (6.38): the last overview SirisAI kept (the cron watch or the
    last visit), at once, for the Cron tab to show while it asks the servers."""
    from app.cron import watch

    if cached:
        kept = watch.cached(siris) if siris.cron_client is not None else None
        return {"hosts": (kept or {}).get("hosts") or [], "at": (kept or {}).get("at"), "cached": True,
                "public_key": cron_hosts.public_key()}
    hosts = watch.refresh(siris) if siris.cron_client is not None else []
    return {"hosts": hosts, "at": None, "cached": False, "public_key": cron_hosts.public_key()}


@router.post("/hosts")
def add_cron_host(body: AddHost, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    _guard(siris, body.pin)
    try:
        return cron_hosts.add(siris, body.target)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except ConnectionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@router.delete("/hosts/{label}")
def remove_cron_host(label: str, pin: str | None = None, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    _guard(siris, pin)
    try:
        return cron_hosts.remove(siris, label)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None


class Preview(BaseModel):
    schedule: str = Field(..., max_length=200)
    command: str = Field("", max_length=4000)
    host: str = Field("", max_length=300)


@router.post("/preview")
def preview_cron_job(body: Preview, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Nothing is changed and no server is asked: the time offset is the one last seen."""
    from app.cron import watch

    schedule = " ".join(body.schedule.split())
    if not valid(schedule):
        return {"valid": False, "description": None, "next_runs": [], "advice": [],
                "error": "That isn't a cron schedule: it needs five parts (minute, hour, day, month, weekday), like 0 3 * * *."}
    kept = next((h for h in ((watch.cached(siris) or {}).get("hosts") or []) if h.get("host") == body.host), {})
    offset = _offset_minutes(kept.get("utc_offset") or "")
    runs: list[str] = []
    at = datetime.now(UTC)
    while len(runs) < 3 and (upcoming := next_run(schedule, at, offset)):
        runs.append(upcoming.isoformat())
        at = upcoming + timedelta(seconds=1)
    never = not runs and schedule.lower() != "@reboot"
    return {"valid": not never, "description": describe(schedule), "next_runs": runs,
            "advice": advice(body.command, body.host.partition("@")[0]) if body.command.strip() else [],
            "error": "That date never comes, so it would never run." if never else None}


class Edit(BaseModel):
    action: Literal["add", "change", "delete", "enable", "disable", "watch", "unwatch", "run"]
    host: str = Field(..., max_length=300)
    line: str = Field("", max_length=5000, description="The job's exact `line` from the overview (all but add)")
    schedule: str | None = Field(None, max_length=200)
    command: str | None = Field(None, max_length=4000)
    name: str | None = Field(None, max_length=200, description="The comment above it")
    watch: bool = Field(False, description="add: say when a run fails")
    file: str | None = Field(None, max_length=300, description="4.63: a system job's file (/etc/crontab, /etc/cron.d/x)")
    hermes_id: str | None = Field(None, max_length=80, description="4.63: a Hermes Agent job's id")
    hermes_home: str | None = Field(None, max_length=300, description="4.63: the Hermes home it lives in (`home`)")
    prompt: str | None = Field(None, max_length=8000, description="4.63: a Hermes job's new prompt")
    sudo_password: SecretStr | None = Field(None, max_length=256, description="After a 403 'sudo_required' for a system file (app/ssh/sudo.py). Used once, never kept")


def _edit(client: CronHostsClient, body: Edit) -> dict[str, Any]:
    if body.hermes_id:
        if body.action not in ("change", "delete", "enable", "disable", "run"):
            raise ValueError(f"{body.action} isn't something a Hermes job can do.")
        return client.edit_hermes(body.host, body.hermes_home or "", body.hermes_id, body.action,
                                  body.schedule, body.prompt, body.name)
    if body.action == "run":
        raise ValueError("Only a Hermes job can be run from here.")
    if body.file:
        if not body.line.strip():
            raise ValueError("Which job? Its line is missing.")
        return client.edit_system(body.host, body.file, body.line, body.action, body.schedule, body.command)
    if body.action == "add":
        job_line(body.schedule or "", body.command or "")  # checked before the server is asked
        return client.add_job(body.host, body.schedule or "", body.command or "", body.name or "", watch=body.watch)
    if not body.line.strip():
        raise ValueError("Which job? Its line is missing.")
    if body.action == "change":
        return client.change_job(body.host, body.line, body.schedule, body.command, body.name)
    if body.action == "delete":
        return client.delete_job(body.host, body.line)
    if body.action in ("enable", "disable"):
        return client.set_job_enabled(body.host, body.line, body.action == "enable")
    return client.set_watched(body.host, body.line, body.action == "watch")


@router.post("/edit")
def edit_cron_job(body: Edit, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    from app.core import guest

    if guest.is_on(siris):
        raise HTTPException(status_code=403, detail="Cron jobs can't be changed in guest mode.")
    if siris.cron_client is None:
        raise HTTPException(status_code=409, detail="No cron servers are set up yet.")
    if any("\n" in (v or "") or "\r" in (v or "") for v in (body.line, body.schedule, body.command, body.name, body.file,
                                                             body.hermes_id, body.hermes_home)):
        raise HTTPException(status_code=422, detail="A job is one line.")
    asked = body.model_dump(exclude_none=True, exclude={"sudo_password"})   # kept in the audit log
    try:
        with sudo.given(body.sudo_password):
            out = _edit(siris.cron_client, body)
    except PermissionError as exc:
        siris.audit.record("cron_edit_job", asked, error=str(exc), trigger="app: cron jobs screen")
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except (ValueError, CronHostError) as exc:
        siris.audit.record("cron_edit_job", asked, error=str(exc), trigger="app: cron jobs screen")
        raise HTTPException(status_code=422 if isinstance(exc, ValueError) else 502, detail=str(exc)) from None
    siris.audit.record("cron_edit_job", asked, result=out, trigger="app: cron jobs screen")
    return out
