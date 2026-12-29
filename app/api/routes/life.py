"""Life admin (4.6): the document inbox, bills and subscriptions found in
email, and trips in the calendar. See app/documents, app/bills and
app/travel."""

import asyncio
import mimetypes
from datetime import date
from typing import Any

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.core.auth import require_api_key
from app.core.siris import SirisAI, get_siris
from app.core.user_context import resolve_user_id

router = APIRouter(prefix="/siris", tags=["life"], dependencies=[Depends(require_api_key), Depends(resolve_user_id)])


@router.post("/documents")
async def add_document(file: UploadFile = File(...), siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """A PDF, photo or text file of a letter, bill or form: read, filed in
    Siris, and reminders set for anything due."""
    from app.documents import service

    data = await file.read(service.MAX_BYTES + 1)
    try:
        return await service.ingest(siris, file.filename or "document", file.content_type or "", data)
    except service.DocumentError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/documents/receipts")
async def add_receipt(file: UploadFile = File(...), siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """4.54: a receipt added by hand (a photo or PDF): kept with its file, and what was bought added to Things."""
    from app.documents import service
    from app.things import from_email

    data = await file.read(service.MAX_BYTES + 1)
    try:
        return await from_email.upload(siris, file.filename or "receipt", file.content_type or "", data)
    except service.DocumentError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/documents/receipts/photo")
async def add_photo_receipt(file: UploadFile = File(...), taken: str = Form(""), siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """4.110.0: a photo that may be a receipt (SirisOS's nightly look through Apple Photos). Kept only if it surely is
    one; otherwise `receipt` is false, with `why` and whether it's `unsure`. 503: the model is busy, try again later."""
    from app.documents import service
    from app.things import from_photo

    data = await file.read(service.MAX_BYTES + 1)
    try:
        day = date.fromisoformat(taken[:10]) if taken else None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="taken is a date, YYYY-MM-DD") from exc
    try:
        return await from_photo.file(siris, file.filename or "receipt.jpg", file.content_type or "", data, day)
    except service.DocumentError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (from_photo.Busy, httpx.HTTPError) as exc:
        raise HTTPException(status_code=503, detail="The local model didn't answer. Try again later.") from exc


@router.get("/documents")
def list_documents(q: str = "", limit: int = 30, kind: str = "", not_kind: str = "", siris: SirisAI = Depends(get_siris)) -> list[dict[str, Any]]:
    from app.documents import service

    return service.list_documents(siris, q, limit=max(1, min(limit, 300)), kind=kind, not_kind=not_kind)


@router.get("/documents/receipts/duplicates")
def receipt_duplicates(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """4.33.0: the purchases that have more than one receipt, which one would be kept, and how many are set aside."""
    from app.documents import receipt_dupes

    return {"plan": receipt_dupes.plan(siris), "set_aside": len(siris.state.get(receipt_dupes.STATE_KEY) or {})}


@router.post("/documents/receipts/dedupe")
def dedupe_receipts(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Keep the actual receipt of each purchase and set the others aside (not deleted; restore puts them back)."""
    from app.documents import receipt_dupes

    return receipt_dupes.dedupe(siris)


@router.post("/documents/receipts/restore")
def restore_receipts(doc_id: int | None = None, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    from app.documents import receipt_dupes

    return {"restored": receipt_dupes.restore(siris, doc_id)}


@router.get("/documents/{doc_id}/files/{name}")
def document_file(doc_id: int, name: str, siris: SirisAI = Depends(get_siris)) -> FileResponse:
    """A kept receipt's original. It came from an email, so nothing in it may run."""
    from app.documents import service

    try:
        path = service.file_path(siris, doc_id, name)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="No such file") from exc
    return FileResponse(path, media_type=mimetypes.guess_type(name)[0] or "application/octet-stream", headers={
        "Content-Disposition": "inline", "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:"})


@router.get("/documents/{doc_id}")
def get_document(doc_id: int, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    from app.documents import service

    try:
        return service.get(siris, doc_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="No such document") from exc


@router.delete("/documents/{doc_id}")
def delete_document(doc_id: int, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Removes it here (the note in Siris stays: delete that in Siris)."""
    from app.documents import service

    try:
        service.delete(siris, doc_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="No such document") from exc
    return {"deleted": doc_id}


@router.get("/bills")
def list_bills(all: bool = False, siris: SirisAI = Depends(get_siris)) -> list[dict[str, Any]]:
    """Renewals, trials ending, price rises and bills due, soonest first
    (`all`: include ones marked done or ignored, and past ones)."""
    from app.bills import service

    return service.upcoming(siris, include_closed=all)


@router.post("/bills/scan")
async def scan_bills(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    from app.bills import service

    return await asyncio.to_thread(service.scan, siris)


class BillStatus(BaseModel):
    status: str  # open, done, ignored


@router.post("/bills/{bill_id}/status")
def bill_status(bill_id: int, request: BillStatus, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    from app.bills import service

    if request.status not in ("open", "done", "ignored"):
        raise HTTPException(status_code=422, detail="status is open, done or ignored")
    try:
        bill = service.set_status(siris, bill_id, request.status)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="No such bill") from exc
    service.check(siris)
    return bill


@router.delete("/bills/{bill_id}")
def delete_bill(bill_id: int, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """4.61: deleted from Life Admin (kept as removed, so checking email again doesn't add it back)."""
    from app.bills import service

    try:
        service.remove(siris, bill_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="No such bill") from exc
    return {"deleted": bill_id}


class TripKey(BaseModel):
    key: str = Field(min_length=1, max_length=80)


@router.post("/travel/hide")
async def hide_trip(request: TripKey, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """4.61: a trip deleted from Life Admin. The calendar event is left as it is."""
    from app.travel import service

    await asyncio.to_thread(service.hide, siris, request.key)
    return {"hidden": request.key}


@router.get("/travel")
async def list_trips(siris: SirisAI = Depends(get_siris)) -> list[dict[str, Any]]:
    """Trips coming up, with the weather there, a packing list and a house list."""
    from app.travel import service

    return await asyncio.to_thread(service.upcoming, siris)


@router.post("/travel/away")
def travel_away(on: bool = True, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Turn "Away while I'm gone" on for the next trip (or off)."""
    from app.travel import service

    if not on:
        siris.state.set(service.AWAY_KEY, {})
        return {"away_mode": "as usual"}
    trips = service.find_trips(siris)
    if not trips:
        raise HTTPException(status_code=404, detail="No trip coming up in the calendar")
    return service.set_away(siris, trips[0])


# -- things you own (app/things, 5.0) -----------------------------------------


class ThingIn(BaseModel):
    name: str | None = None
    brand: str | None = None
    model: str | None = None
    room: str | None = None
    bought: str | None = None
    price: float | None = None
    shop: str | None = None
    warranty_months: int | None = None
    warranty_until: str | None = None
    return_until: str | None = None
    manual: str | None = None
    notes: str | None = None
    document_id: int | None = None  # 4.55: the kept receipt it came with


@router.get("/things")
def list_things(q: str = "", siris: SirisAI = Depends(get_siris)) -> list[dict[str, Any]]:
    from app.things import service

    service.link_receipts_once(siris)
    service.remove_named_fuel_once(siris)
    return service.find(siris, q, limit=500)


@router.get("/email/status")
def email_status(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    from app.things import from_email

    return from_email.status(siris)


@router.post("/things/from-email")
async def things_from_email(days: int = Query(30, ge=1, le=1825), max_read: int = Query(25, ge=1, le=500), siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Look through email for receipts: keep them, and add what was bought to Things."""
    from app.things import from_email

    return await from_email.scan(siris, days=days, max_read=max_read)


@router.post("/things/receipts/refresh")
async def refresh_receipts(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Redo receipts kept before 5.41, marking which file is the receipt itself. Read-only on the mailbox."""
    from app.things import from_email

    return await from_email.refresh(siris)


@router.post("/things")
def add_thing(request: ThingIn, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    from app.things import service

    try:
        return service.add(siris, request.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/things/{thing_id}/receipt")
async def attach_receipt(thing_id: int, file: UploadFile = File(...), siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """4.55: a photo or PDF kept as this thing's receipt."""
    from app.documents import service as documents
    from app.things import service

    data = await file.read(documents.MAX_BYTES + 1)
    try:
        return await asyncio.to_thread(service.attach_receipt, siris, thing_id, file.filename or "receipt", file.content_type or "", data)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="No such thing") from exc
    except documents.DocumentError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.put("/things/{thing_id}")
def update_thing(thing_id: int, request: ThingIn, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    from app.things import service

    try:
        return service.update(siris, thing_id, request.model_dump(exclude_unset=True))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="No such thing") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/things/{thing_id}")
def delete_thing(thing_id: int, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    from app.things import service

    try:
        service.delete(siris, thing_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="No such thing") from exc
    return {"deleted": thing_id}


# -- people (app/people, 5.0) -------------------------------------------------


class PersonIn(BaseModel):
    name: str | None = None
    relation: str | None = None
    birthday: str | None = None
    anniversary: str | None = None
    notes: str | None = None
    last_contact: str | None = None
    keep_in_touch_days: int | None = None


@router.get("/people")
def list_people(siris: SirisAI = Depends(get_siris)) -> list[dict[str, Any]]:
    """Everyone, soonest birthday or anniversary first."""
    from app.people import service

    return service.everyone(siris)


@router.post("/people")
def add_person(request: PersonIn, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    from app.people import service

    try:
        return service.add(siris, request.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.put("/people/{person_id}")
def update_person(person_id: int, request: PersonIn, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    from app.people import service

    try:
        return service.update(siris, person_id, request.model_dump(exclude_unset=True))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="No such person") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/people/{person_id}")
def delete_person(person_id: int, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    from app.people import service

    try:
        service.delete(siris, person_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="No such person") from exc
    return {"deleted": person_id}


@router.get("/people/{person_id}/gifts")
def person_gifts(person_id: int, siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    from app.people import service

    person = next((p for p in service.everyone(siris) if p["id"] == person_id), None)
    if person is None:
        raise HTTPException(status_code=404, detail="No such person")
    return {"ideas": service.gift_ideas(siris, person["name"]), "last_seen": service.last_seen(siris, person["name"])}


# -- news (app/news, 5.0) -----------------------------------------------------


@router.get("/news")
async def news(siris: SirisAI = Depends(get_siris)) -> dict[str, Any]:
    """Today's stories on your topics, new podcast episodes, and what came in overnight."""
    from app.news import service

    stories = await asyncio.to_thread(service.stories, siris)
    episodes = await asyncio.to_thread(service.episodes, siris)
    return {"stories": stories, "episodes": episodes, "overnight": service.overnight(siris)}
