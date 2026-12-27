"""Receipts found among the photos on the iPhone: kept only when plainly a receipt, since the photo is deleted after."""
import asyncio
import json
import uuid
from datetime import UTC, date, datetime
from typing import Any

import pytest

from app.core.siris import SirisAI
from app.core.config import Settings
from app.documents import receipt_dupes
from app.documents import service as documents
from app.llm import local
from app.llm.base import LLMClient, LLMResponse
from app.things import from_photo
from app.things import service as things

NOW = datetime(2026, 12, 27, 9, tzinfo=UTC)
TAKEN = date(2026, 12, 26)


class Answers(LLMClient):
    def __init__(self, answer: dict[str, Any]) -> None:
        self.answer = answer

    async def generate(self, messages, *, tools=None, **kwargs) -> LLMResponse:  # type: ignore[no-untyped-def]
        return LLMResponse(text=json.dumps(self.answer))


@pytest.fixture
def kept(monkeypatch: pytest.MonkeyPatch, tmp_path: Any, client: Any) -> Any:
    monkeypatch.setattr(documents, "files_dir", lambda siris, doc_id=None: tmp_path / "receipts" / str(doc_id) if doc_id is not None else tmp_path / "receipts")
    siris = SirisAI(settings=Settings(timezone="UTC"))

    def send(text: str, **answer: Any) -> dict[str, Any]:
        full = {"is_receipt": True, "title": "", "shop": "", "date": None, "total": None, "car": None, "items": [], **answer}
        monkeypatch.setattr(local, "client", lambda s: Answers(full))
        return asyncio.run(from_photo.file(siris, "photo.txt", "text/plain", text.encode(), TAKEN, NOW))

    send.siris = siris  # type: ignore[attr-defined]
    return send


def test_a_receipt_is_kept_with_the_very_same_file_and_its_things(kept: Any) -> None:
    tag = uuid.uuid4().hex[:6]
    text = f"SHOP {tag} TAX INVOICE\n26/12/2026\nDrill 1,199.00\nTOTAL $1,199.00"
    got = kept(text, title=f"Drill {tag}", shop=f"Shop {tag}", date="2026-12-26", total=1199, items=[{"name": f"Drill {tag}", "price": 1199}])
    assert got["receipt"] and got["bought"] == "2026-12-26" and got["total"] == 1199 and got["things"] == [f"Drill {tag}"] and got["duplicate_of"] is None
    doc = got["document"]
    assert doc["kind"] == "receipt" and documents.file_path(kept.siris, doc["id"], doc["receipt_file"]).read_bytes() == text.encode()
    # The same photo sent again: the same document, and nothing added twice.
    again = kept(text, title="Something else", shop="Other", date="2026-12-26", total=1199)
    assert again["document"]["id"] == doc["id"] and again["things"] == [f"Drill {tag}"] and len(things.find(kept.siris, f"Drill {tag}")) == 1
    # A second photo of it is kept too, set aside behind the first.
    second = kept(text + "\n(second photo)", shop=f"Shop {tag} Pty Ltd", date="2026-12-26", total=1199)
    assert second["duplicate_of"] == doc["id"] and second["document"]["kind"] == receipt_dupes.DUPLICATE
    assert documents.file_path(kept.siris, second["document"]["id"], second["document"]["receipt_file"]).exists()
    assert receipt_dupes.restore(kept.siris, second["document"]["id"]) == 1
    things.delete(kept.siris, things.find(kept.siris, f"Drill {tag}")[0]["id"])  # the tests share one database


@pytest.mark.parametrize(("change", "why"), [
    ({"is_receipt": False}, "isn't a receipt"),
    ({"is_receipt": "yes"}, "isn't a receipt"),
    ({"shop": ""}, "who it's from"),
    ({"date": None}, "the date"),
    ({"total": None}, "the total"),
    ({"total": 82.4}, "the total"),               # a figure that isn't printed on it
    ({"date": "2027-01-26"}, "after the photo"),
    ({"date": "2025-12-26"}, "long before"),
])
def test_anything_unsure_is_not_kept(kept: Any, change: dict[str, Any], why: str) -> None:
    before = len(documents.list_documents(kept.siris, limit=5000))
    got = kept(f"AMPOL {uuid.uuid4().hex} 26/12/2026 TOTAL 80.40", **{"shop": "Ampol", "date": "2026-12-26", "total": 80.4, "car": "fuel", **change})
    assert got["receipt"] is False and why in got["why"] and got["unsure"] is ("isn't" not in why)
    assert len(documents.list_documents(kept.siris, limit=5000)) == before


def test_a_deleted_receipt_is_read_afresh_and_a_silent_model_decides_nothing(kept: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    text = f"BP {uuid.uuid4().hex} 26/12/2026 TOTAL 61.10"
    first = kept(text, shop="BP", date="2026-12-26", total=61.1, car="fuel")
    assert first["car"] == "fuel"
    documents.delete(kept.siris, first["document"]["id"])
    assert kept(text, shop="BP", date="2026-12-26", total=61.1)["shop"] == "BP"
    monkeypatch.setattr(local, "client", lambda s: None)
    with pytest.raises(from_photo.Busy):
        asyncio.run(from_photo.file(kept.siris, "x.txt", "text/plain", b"one two three four five", TAKEN, NOW))


def test_the_route(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    async def busy(*a: Any, **k: Any) -> None:
        raise from_photo.Busy("no")

    monkeypatch.setattr(from_photo, "file", busy)
    assert client.post("/siris/documents/receipts/photo", files={"file": ("a.jpg", b"x", "image/jpeg")}, data={"taken": "2026-12-26"}).status_code == 503
    assert client.post("/siris/documents/receipts/photo", files={"file": ("a.jpg", b"x", "image/jpeg")}, data={"taken": "Boxing Day"}).status_code == 422
