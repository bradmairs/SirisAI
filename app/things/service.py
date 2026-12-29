"""The things you own (SirisAI 5.0): warranties and manuals.

- **From receipts**: a receipt or invoice added to the document inbox (POST
  /siris/documents) has its items read by the local model: name, brand,
  model, price and warranty. Each becomes a Thing, linked to the receipt.
  You can also add them by hand (POST /siris/things) or from SirisOS.
  Every thing from a receipt carries it (4.55): one that was in the list already, with no receipt, is given this one,
  and `link_receipts` finds the receipt for things that have none.
- **From email** (5.21, app/things/from_email.py): receipts found in your email, the same way.
- **Warranties**: SIRISAI_WARRANTY_WARN_DAYS (30) before one runs out, the
  attention feed says so ("The dishwasher's warranty ends 12 Dec: anything
  to claim for?"). Checked daily.
- **Asking**: things_find answers "where's the dishwasher manual", "when
  did I buy the TV", "is the fridge still under warranty".

A warranty given in years or months is worked out from the purchase date;
Australian Consumer Law gives more than the warranty in many cases, so the
reminder says to check before assuming it's over.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import or_, select

from app.core import clock
from app.core.user_context import get_current_user_id
from app.db.models import Document, Thing
from app.things import fuel

if TYPE_CHECKING:
    from app.core.siris import SirisAI

FIELDS = ("name", "brand", "model", "room", "bought", "price", "shop", "warranty_until", "return_until", "manual", "document_id", "notes")
DATES = ("bought", "warranty_until", "return_until")
SAME_PURCHASE_DAYS = 14  # the same name bought within this many days is the same purchase
FUEL_KEY = "things_fuel_removed"
FUEL_DAY = "2026-12-28"
LINKED_KEY = "things_receipts_linked"  # the one look through everything already there (4.55)
RETURN_WARN_DAYS = 3  # the "last chance to return it" alert, this many days before
RECEIPT_ITEMS = (
    ' Also, if it is a receipt or invoice for things bought, add "items": [{"name": "<what it is, e.g. dishwasher>", '
    '"brand": "", "model": "", "price": <number or null>, "warranty_months": <number or null>}] for each item worth '
    'keeping track of (appliances, electronics, tools, furniture; not food or consumables). And "return_days": <how many '
    'days the receipt itself says you have to return or exchange what was bought, as a number, or null if it doesn\'t say>.'
)


def return_days(answer: dict[str, Any] | None) -> int | None:
    """The return window a receipt states (5.94), or None. Nothing is assumed when it doesn't say."""
    try:
        days = int((answer or {}).get("return_days") or 0)
    except (TypeError, ValueError):
        return None
    return days if 1 <= days <= 365 else None


def _months_after(start: date, months: int) -> date:
    year, month = divmod(start.month - 1 + months, 12)
    year += start.year
    month += 1
    for day in (start.day, 30, 29, 28):
        try:
            return date(year, month, day)
        except ValueError:
            continue
    return date(year, month, 28)


def _serialize(row: Thing, today: date | None = None) -> dict[str, Any]:
    out = {k: getattr(row, k) for k in FIELDS}
    out["id"] = row.id
    if row.warranty_until and today:
        left = (date.fromisoformat(row.warranty_until) - today).days
        out["warranty_days_left"] = left
        out["under_warranty"] = left >= 0
    if row.return_until and today:
        out["return_days_left"] = (date.fromisoformat(row.return_until) - today).days
    return out


def _today(siris: "SirisAI", now: datetime | None = None) -> date:
    return (now or datetime.now(UTC)).astimezone(clock.get_zone(siris.settings.timezone)).date()


def add(siris: "SirisAI", item: dict[str, Any]) -> dict[str, Any]:
    if not str(item.get("name") or "").strip():
        raise ValueError("A thing needs a name.")
    data = {k: item.get(k) for k in FIELDS if item.get(k) not in (None, "")}
    if item.get("warranty_months") and data.get("bought") and not data.get("warranty_until"):
        data["warranty_until"] = _months_after(date.fromisoformat(str(data["bought"])[:10]), int(item["warranty_months"])).isoformat()
    days = item.get("return_days") or (siris.settings.return_default_days or None)
    if days and data.get("bought") and not data.get("return_until"):
        data["return_until"] = (date.fromisoformat(str(data["bought"])[:10]) + timedelta(days=int(days))).isoformat()
    for key in DATES:
        if data.get(key):
            data[key] = date.fromisoformat(str(data[key])[:10]).isoformat()
    with siris.conversation._session_factory() as session:
        row = Thing(user_id=get_current_user_id(), **data)
        session.add(row)
        session.commit()
        return _serialize(row, _today(siris))


def update(siris: "SirisAI", thing_id: int, changes: dict[str, Any]) -> dict[str, Any]:
    with siris.conversation._session_factory() as session:
        row = session.get(Thing, thing_id)
        if row is None or row.user_id != get_current_user_id():
            raise KeyError(thing_id)
        for key in FIELDS:
            if key in changes:
                value = changes[key]
                if key in DATES and value:
                    value = date.fromisoformat(str(value)[:10]).isoformat()
                setattr(row, key, value)
        session.commit()
        return _serialize(row, _today(siris))


def delete(siris: "SirisAI", thing_id: int) -> None:
    with siris.conversation._session_factory() as session:
        row = session.get(Thing, thing_id)
        if row is None or row.user_id != get_current_user_id():
            raise KeyError(thing_id)
        session.delete(row)
        session.commit()


def find(siris: "SirisAI", query: str = "", limit: int = 50) -> list[dict[str, Any]]:
    today = _today(siris)
    with siris.conversation._session_factory() as session:
        stmt = select(Thing).where(Thing.user_id == get_current_user_id())
        for word in [w for w in query.lower().split() if len(w) > 2 and w not in {"the", "my", "our", "manual", "warranty"}][:4]:
            like = f"%{word.rstrip('s')}%"
            stmt = stmt.where(or_(Thing.name.ilike(like), Thing.brand.ilike(like), Thing.model.ilike(like), Thing.room.ilike(like), Thing.notes.ilike(like)))
        rows = list(session.scalars(stmt.order_by(Thing.name).limit(limit)))
        ids = {r.document_id for r in rows if r.document_id is not None}
        words = {d.id: (d.title or "", d.text or "") for d in session.scalars(select(Document).where(Document.id.in_(ids)))} if ids else {}
        kept = {d.id: {"title": d.title, "sender": d.sender, "summary": d.summary}
                for d in session.execute(select(Document.id, Document.title, Document.sender, Document.summary).where(Document.id.in_(ids)))} if ids else {}
        return [{**_serialize(r, today), "document_id": r.document_id if r.document_id in kept else None, "receipt": kept.get(r.document_id),
                 **({"fuel": True} if fuel.is_item(r.name) or (r.document_id in words and fuel.is_receipt(r.shop, *words[r.document_id])) else {})} for r in rows]


def already_there(siris: "SirisAI", name: str, bought: str) -> dict[str, Any] | None:
    """The same thing from the same purchase: the same name, bought within two weeks of it."""
    day = date.fromisoformat(bought)
    for t in find(siris, name, limit=500):
        if t["name"].casefold() == name.casefold() and t.get("bought") and abs((date.fromisoformat(t["bought"]) - day).days) <= SAME_PURCHASE_DAYS:
            return t
    return None


def _words(siris: "SirisAI", document_id: int | None) -> tuple[str, str]:
    """A kept receipt's title and text."""
    with siris.conversation._session_factory() as session:
        doc = session.get(Document, document_id) if document_id is not None else None
        return (doc.title or "", doc.text or "") if doc is not None and doc.user_id == get_current_user_id() else ("", "")


def remove_named_fuel_once(siris: "SirisAI") -> list[dict[str, Any]]:
    """The one fuel entry Brad asked to have out of Things (29 Dec 2026), the first time Things is opened after
    NEXT_VERSION. Only the entry goes: its receipt stays, and so does any other fuel entry, for you to decide. When it
    isn't clear which one it is, nothing goes. What went is kept in the state."""
    key = f"{FUEL_KEY}:{get_current_user_id()}"
    if siris.state.get(key):
        return []
    with siris.conversation._session_factory() as session:
        rows = list(session.scalars(select(Thing).where(Thing.user_id == get_current_user_id(), Thing.bought == FUEL_DAY)))
        found = [r for r in rows if fuel.is_item(r.name)]
        if not found:  # its name doesn't say fuel, but its receipt does
            found = [r for r in rows if r.document_id is not None and fuel.is_receipt(r.shop, *_words(siris, r.document_id))]
            found = found if len(found) == 1 else []
        if len({r.document_id for r in found}) > 1:
            found = []
        gone = [_serialize(r) for r in found]
        for row in found:
            session.delete(row)
        session.commit()
    siris.state.set(key, {"removed": gone, "at": datetime.now(UTC).isoformat()})
    return gone


def from_receipt(siris: "SirisAI", items: list[dict[str, Any]], bought: str | None, shop: str, document_id: int | None, notes: str = "",
                 return_days: int | None = None, car: str | None = None) -> dict[str, list[dict[str, Any]]]:
    """What's on a receipt, into Things, each with the receipt. `added`: the new ones. `already`: the ones there
    before; one of those with no receipt is given this one (4.55) and is in `linked` too. A fuel receipt adds nothing
    (NEXT_VERSION, app/things/fuel.py); `car` is the car cost the model said it is, if it was asked."""
    out: dict[str, list[dict[str, Any]]] = {"added": [], "already": [], "linked": []}
    items = [i for i in items if isinstance(i, dict) and not fuel.is_item(str(i.get("name") or ""))]
    if items and fuel.is_receipt(shop, *_words(siris, document_id), car):
        return out
    for item in items[:20]:
        if not isinstance(item, dict) or not str(item.get("name") or "").strip():
            continue
        name = str(item["name"]).strip()[:120]
        there = already_there(siris, name, bought) if bought else None
        if there is not None:
            out["already"].append(there)
            if there["document_id"] is None and document_id is not None:
                out["linked"].append(update(siris, there["id"], {"document_id": document_id}))
            continue
        try:
            out["added"].append(add(siris, {
                "name": name, "brand": str(item.get("brand") or "")[:80], "model": str(item.get("model") or "")[:80],
                "price": float(item["price"]) if item.get("price") not in (None, "") else None, "bought": bought, "shop": shop[:120],
                "warranty_months": int(item["warranty_months"]) if item.get("warranty_months") else None, "document_id": document_id, "notes": notes,
                "return_days": return_days,
            }))
        except (TypeError, ValueError):
            continue
    return out


def _squash(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9.]+", " ", (text or "").lower()).split())


def _match(thing: Thing, doc: Document) -> int:
    """How sure it is that `doc` is the receipt for `thing`, 0 if not. Two of these have to agree: its name is on the
    receipt, its price is, and it's from the same shop; and the dates can't be more than two weeks apart."""
    if thing.bought and doc.added_at and abs((date.fromisoformat(thing.bought) - doc.added_at.date()).days) > SAME_PURCHASE_DAYS:
        return 0
    text = f" {_squash(f'{doc.title} {doc.summary} {doc.text}')} "
    name, shop = _squash(thing.name), _squash(thing.shop or "")
    signs = int(bool(name) and f" {name} " in text)
    signs += int(bool(shop) and shop == _squash(doc.sender))
    if thing.price:
        signs += int(bool(re.search(rf"(?<![\d.,]){re.escape(f'{thing.price:.2f}')}(?!\d)", (doc.text or "").replace(",", ""))))
    return signs if signs >= 2 else 0


def link_receipts(siris: "SirisAI") -> int:
    """Things with no receipt, given the kept receipt they came from (4.55). Only a sure match: see `_match`."""
    linked = 0
    with siris.conversation._session_factory() as session:
        mine = get_current_user_id()
        bare = list(session.scalars(select(Thing).where(Thing.user_id == mine, or_(
            Thing.document_id.is_(None), Thing.document_id.not_in(select(Document.id))))))
        if not bare:
            return 0
        docs = list(session.scalars(select(Document).where(Document.user_id == mine, Document.kind.in_(("receipt", "bill", "statement")))))
        for thing in bare:
            scored = [(_match(thing, d), d) for d in docs]
            best = max((s for s, _ in scored), default=0)
            found = [d for s, d in scored if s == best]
            if best and len(found) == 1:  # two equally likely receipts: left for you to choose
                thing.document_id = found[0].id
                linked += 1
        session.commit()
    return linked


def link_receipts_once(siris: "SirisAI") -> None:
    """The first time Things is opened after 4.55: the ones already there get their receipts."""
    if not siris.state.get(LINKED_KEY):
        siris.state.set(LINKED_KEY, {"linked": link_receipts(siris), "at": datetime.now(UTC).isoformat()})


def attach_receipt(siris: "SirisAI", thing_id: int, filename: str, content_type: str, data: bytes) -> dict[str, Any]:
    """A photo or PDF kept as this thing's receipt (4.55). Nothing else is added from it, and it's kept even when its
    words can't be read (a scanned PDF)."""
    from app.documents import service as documents

    if not data:
        raise documents.DocumentError("The file is empty.")
    if len(data) > documents.MAX_BYTES:
        raise documents.DocumentError("That file is over 20 MB.")
    if not (content_type.startswith("image/") or filename.lower().endswith((".pdf", ".jpg", ".jpeg", ".png", ".heic", ".webp")) or content_type == "application/pdf"):
        raise documents.DocumentError("Send a PDF or a photo (JPEG or PNG).")
    with siris.conversation._session_factory() as session:
        row = session.get(Thing, thing_id)
        if row is None or row.user_id != get_current_user_id():
            raise KeyError(thing_id)
        thing = _serialize(row)
    try:
        text = documents.read_text(siris, filename, content_type, data)
    except Exception:  # noqa: BLE001 - the picture is what matters
        text = ""
    when = date.fromisoformat(thing["bought"]) if thing["bought"] else _today(siris)
    shop = thing["shop"] or ""
    doc = documents.keep_receipt(
        siris, title=(f"{shop}: {thing['name']}" if shop else f"Receipt: {thing['name']}")[:120], sender=shop,
        summary=", ".join(x for x in (shop or thing["name"], when.strftime("%-d %b %Y"), f"${thing['price']:,.2f}" if thing["price"] else "") if x),
        text=text, when=datetime.combine(when, datetime.min.time()), files=[{"filename": filename or "receipt", "data": data}], receipt=filename or "receipt")
    return {**update(siris, thing_id, {"document_id": doc["id"]}), "receipt": {k: doc[k] for k in ("title", "sender", "summary")}}


def check(siris: "SirisAI", now: datetime | None = None) -> int:
    """Warranties ending within SIRISAI_WARRANTY_WARN_DAYS, and the last few days to return something (5.94)."""
    today = _today(siris, now)
    horizon = (today + timedelta(days=siris.settings.warranty_warn_days)).isoformat()
    wanted = []
    with siris.conversation._session_factory() as session:
        rows = list(session.scalars(select(Thing).where(Thing.warranty_until.is_not(None), Thing.warranty_until >= today.isoformat(),
                                                        Thing.warranty_until <= horizon)))
    for row in rows:
        ends = date.fromisoformat(row.warranty_until or today.isoformat())
        wanted.append({
            "key": f"warranty:{row.id}", "kind": "suggestion", "severity": "info",
            "title": f"The {row.name}'s warranty ends {ends.strftime('%a %-d %b')}",
            "body": "Anything wrong with it to claim for first? (Australian Consumer Law can cover it for longer than the "
                    "warranty, so check before assuming it's over.)" + (f" Manual: {row.manual}." if row.manual else ""),
        })
    soon = (today + timedelta(days=RETURN_WARN_DAYS)).isoformat()
    with siris.conversation._session_factory() as session:
        returns = list(session.scalars(select(Thing).where(Thing.return_until.is_not(None), Thing.return_until >= today.isoformat(),
                                                           Thing.return_until <= soon)))
    for row in returns:
        last = date.fromisoformat(row.return_until or today.isoformat())
        when = "today" if last == today else "tomorrow" if last == today + timedelta(days=1) else last.strftime("%a %-d %b")
        wanted.append({
            "key": f"return:{row.id}", "kind": "suggestion", "severity": "attention" if last <= today + timedelta(days=1) else "info",
            "title": f"Last day to return the {row.name}: {when}",
            "body": f"Bought {row.bought or 'recently'}" + (f" from {row.shop}" if row.shop else "") + ". Happy with it? If not, it can still go back.",
        })
    siris.attention.sync("things", wanted, outcome="Warranty passed")
    return len(wanted)
