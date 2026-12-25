"""The servers on the home network over HTTP (app/servers/): their state,
and running the watch, update and disk checks now."""

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, SecretStr

from app.api.routes.settings import _guard
from app.core.auth import require_api_key
from app.core.siris import SirisAI, get_siris
from app.core.user_context import resolve_user_id
from app.servers import checks, power_cut, wake, watch
from app.ssh import sudo
from app.ssh.client import SshError

router = APIRouter(prefix="/siris/servers", tags=["servers"], dependencies=[Depends(require_api_key), Depends(resolve_user_id)])


def _need_ssh(siris: SirisAI) -> None:
    if siris.ssh_client is None:
        raise HTTPException(status_code=404, detail="No servers configured (SIRISAI_SSH_HOSTS).")


@router.get("")
def servers(siris: SirisAI = Depends(get_siris)) -> list[dict[str, Any]]:
    """Each server, whether the last check reached it, and its known MAC."""
    _need_ssh(siris)
    state = siris.state.get(watch.STATE_KEY) or {}
    return [
        {**host.describe(), "mac": wake.mac_for(siris, host), **{k: v for k, v in (state.get(host.name) or {}).items() if k in ("failures", "last_ok", "last_error")}}
        for host in siris.ssh_client.hosts  # type: ignore[union-attr]
    ]


@router.post("/watch")
async def run_watch(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    _need_ssh(siris)
    return await asyncio.to_thread(watch.check_health, siris)


@router.post("/updates")
async def run_updates(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    _need_ssh(siris)
    return await asyncio.to_thread(watch.check_updates, siris)


@router.post("/disks")
async def run_disks(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    _need_ssh(siris)
    return await asyncio.to_thread(watch.check_disks, siris)


class PowerCut(BaseModel):
    action: power_cut.Action
    ups: str = Field("ups", max_length=64, description="The UPS's name where it's shared")
    ups_host: str = Field("", max_length=253, description="The machine the UPS is plugged into")
    user: str = Field("monuser", max_length=64)
    password: SecretStr = Field(SecretStr(""), max_length=64, description="NUT's password there. Kept only in the server's own upsmon.conf")
    pin: str | None = Field(None, max_length=32)
    sudo_password: SecretStr | None = Field(None, max_length=256)


@router.get("/power-cut")
def power_cut_servers(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Which servers were set up to shut down in a power cut, and when each last practised (NEXT_VERSION)."""
    _need_ssh(siris)
    return power_cut.page(siris)


@router.post("/{name}/power-cut")
def power_cut_act(name: str, body: PowerCut, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Set one up, practise, or undo it (app/servers/power_cut.py). Takes up to three minutes."""
    _need_ssh(siris)
    _guard(siris, body.pin)
    try:
        with sudo.given(body.sudo_password):
            return power_cut.run(siris, name, body.action, body.ups, body.ups_host, body.user, body.password.get_secret_value())
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except SshError:  # not its words: they'd have the whole command in them
        raise HTTPException(status_code=502, detail=f"{name} didn't answer.") from None
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@router.get("/{name}/controls")
def server_controls(name: str, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """What can be restarted on one server: its services, failed ones first, and a restart or shutdown that's waiting."""
    _need_ssh(siris)
    try:
        host = siris.ssh_client.find(name)  # type: ignore[union-attr]
        out = siris.ssh_client.run(host.name, checks.SERVICES_COMMAND, timeout=10, keep=100_000)  # type: ignore[union-attr]
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except SshError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    return {"server": host.name, **checks.parse_controls(out["stdout"])}


@router.get("/{name}/timeline")
def server_timeline(name: str, days: int = 7, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """What happened to one server lately, newest first (6.38)."""
    from app.servers import timeline

    days = max(1, min(days, 30))
    return {"server": name, "days": days, "events": timeline.events(siris, name, days)}
