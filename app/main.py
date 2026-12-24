"""FastAPI application entrypoint."""

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import psutil
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.routes import (
    brain,
    career,
    cameras,
    cron,
    evals,
    health_data,
    hub,
    hud,
    events,
    health,
    integrations,
    learning,
    life,
    upkeep,
    memory,
    plants,
    proactive,
    routines,
    satellites,
    servers,
    scenes,
    settings as settings_routes,
    siris,
    voice,
    web,
)
from app import __version__
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core import scheduler
from app.core import plain_errors
from app.core.siris import get_siris
from app.db.base import Base
from app.db.migrate import apply_column_patches, apply_index_patches
from app.db.session import engine
from app.second_brain.client import SecondBrainError

settings = get_settings()
configure_logging(settings.log_level)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Make sure the sqlite file's parent directory exists before SQLAlchemy
    # tries to open it.
    if settings.database_url.startswith("sqlite:///"):
        db_path = Path(settings.database_url.removeprefix("sqlite:///"))
        db_path.parent.mkdir(parents=True, exist_ok=True)

    Base.metadata.create_all(bind=engine)
    apply_column_patches(engine)
    apply_index_patches(engine)
    # Primes psutil's internal last-call state (a performance hardening
    # pass) so SystemInfoTool's non-blocking psutil.cpu_percent(interval=
    # None) -- called on nearly every chat turn via ContextEngine.build()
    # -- has something to diff against on its very first real call,
    # instead of returning a meaningless 0.0.
    psutil.cpu_percent()
    # Warm the shared SirisAI instance (and its tool registry) at boot
    # rather than on first request.
    siris = get_siris()

    scheduler.MAIN_LOOP = asyncio.get_running_loop()   # for model calls from other threads, with or without the scheduler
    scheduler_task = None
    if settings.scheduler_enabled:
        scheduler_task = asyncio.create_task(scheduler.run(siris, settings.scheduler_interval_seconds))

    yield

    if scheduler_task is not None:
        scheduler_task.cancel()
        try:
            await scheduler_task
        except asyncio.CancelledError:
            pass
    await siris.aclose()


def create_app() -> FastAPI:
    app = FastAPI(title=settings.app_name, version=__version__, lifespan=lifespan)
    if not settings.api_key:
        # 6.59: the code is public, so anyone who can reach this port knows every route. Without a key only this machine gets in (6.68).
        logging.getLogger("sirisai").warning(
            "SIRISAI_API_KEY isn't set: only this machine can use the /siris routes "
            "(or anyone, with SIRISAI_ALLOW_UNAUTHENTICATED=true). Set it (openssl rand -hex 32), or run deploy/setup.sh, which makes one.")

    @app.exception_handler(OverflowError)
    async def _too_big(_request: Request, _exc: OverflowError) -> JSONResponse:
        return JSONResponse({"detail": "A number in that request is far too big."}, status_code=422)

    # 4.66.2: "2026-02-30" looks like a date, so it got past the checks on its shape and failed as a bare 500.
    @app.exception_handler(ValueError)
    async def _no_such_date(request: Request, exc: ValueError) -> JSONResponse:
        if not re.search(r"day is out of range|day \d+ must be in range|month must be in|Invalid isoformat string|does not match format '%Y", str(exc)):
            raise exc
        logging.getLogger("sirisai").warning("%s %s: %s", request.method, request.url.path, exc)
        return JSONResponse({"detail": "There's no such date or time."}, status_code=422)

    @app.exception_handler(SecondBrainError)
    async def _vault_failed(_request: Request, exc: SecondBrainError) -> JSONResponse:
        logging.getLogger("sirisai").error("Siris's engine failed: %s", exc)
        return JSONResponse({"detail": "Siris couldn't do that just now."}, status_code=502)

    # 4.65.0: Docker, ntfy or the model failing was a bare 500, as if SirisAI itself had broken.
    @app.exception_handler(httpx.HTTPError)
    @app.exception_handler(json.JSONDecodeError)
    async def _service_failed(request: Request, exc: Exception) -> JSONResponse:
        logging.getLogger("sirisai").error("%s %s: a service failed", request.method, request.url.path, exc_info=exc)
        return JSONResponse({"detail": plain_errors.say(exc)}, status_code=502)

    app.include_router(health.router)
    app.include_router(siris.router)
    app.include_router(memory.router)
    app.include_router(events.router)
    app.include_router(proactive.router)
    app.include_router(learning.router)
    app.include_router(servers.router)
    app.include_router(settings_routes.router)
    app.include_router(career.router)
    app.include_router(upkeep.router)
    app.include_router(routines.router)
    app.include_router(scenes.router)
    app.include_router(cron.router)
    app.include_router(cameras.router)
    app.include_router(health_data.router)
    app.include_router(life.router)
    app.include_router(plants.router)
    app.include_router(hud.router)
    app.include_router(hub.router)
    app.include_router(evals.router)
    app.include_router(satellites.router)
    app.include_router(integrations.router)
    app.include_router(voice.router)
    app.include_router(brain.router)
    app.include_router(web.router)

    return app


app = create_app()
