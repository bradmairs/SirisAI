"""Plants: what's in this photo, for SirisOS's Plants page. See app/plants/identify.py."""

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from app.core.auth import require_api_key
from app.core.siris import SirisAI, get_siris
from app.core.user_context import resolve_user_id
from app.plants import identify as plants

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/siris/plants", tags=["plants"], dependencies=[Depends(require_api_key), Depends(resolve_user_id)])


@router.post("/identify")
async def identify(file: UploadFile = File(...), siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """{name, species, sure, others, thirst, light, tip}: a guess by the local vision model, to check. Nothing is kept."""
    if siris.vision is None:
        raise HTTPException(status_code=409, detail="Reading photos needs a vision model (SIRISAI_VISION_MODEL).")
    image = await file.read(plants.MAX_BYTES + 1)
    if not image or len(image) > plants.MAX_BYTES:
        raise HTTPException(status_code=422, detail="Send one photo, under 15 MB.")
    try:
        return await asyncio.to_thread(plants.identify, siris.vision, image)
    except plants.NotAPlant as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("Identifying a plant failed: %s", exc)
        raise HTTPException(status_code=502, detail="The vision model didn't answer.") from exc
