"""Fuel stays out of Things, whichever way its receipt came in; the receipt itself is kept."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest

from app.documents import service as documents
from app.things import from_photo, fuel
from app.things import service as things

DOCKET = "CORNER STREET PETROLEUM\nTAX INVOICE 28/12/2026\nPump 4\nUnleaded 91  36.24 L @ 179.9 c/L\nTotal $65.20"


@pytest.fixture
def siris(client: Any) -> Any:
    from app.core.siris import get_siris

    s = client.app.dependency_overrides.get(get_siris, get_siris)()
    made: list[int] = []
    s.keep = lambda **k: made.append(d := documents.keep_receipt(s, **{"summary": "", "when": datetime(2026, 12, 28), **k})["id"]) or d
    yield s
    for t in things.find(s, limit=500):
        if t["bought"] == "2026-12-28":
            things.delete(s, t["id"])
    for d in made:
        documents.delete(s, d)
    for key in ("default",):
        s.state.set(f"{things.FUEL_KEY}:{key}", None)


@pytest.mark.parametrize(("name", "yes"), [
    ("Unleaded 91", True), ("Fuel", True), ("Premium 98 (36.24 L)", True), ("Diesel", True), ("Ultimate Diesel", True), ("ULP 91", True), ("Petrol", True), ("E10", True),
    ("Fuel pump", False), ("Diesel generator", False), ("Petrol mower", False), ("Fuel can 10 L", False), ("Shell", False), ("Premium", False), ("Car", False), ("", False)])
def test_fuel_by_its_name(name: str, yes: bool) -> None:
    assert fuel.is_item(name) is yes


@pytest.mark.parametrize(("shop", "title", "text", "car", "yes"), [
    ("Corner Street", "Receipt", DOCKET, None, True), ("Ampol", "Tax invoice", "Unleaded 91 $65.20", None, True), ("Ampol", "Coffee", "Flat white $5.00", "fuel", False),
    ("7-Eleven", "Snacks", "Coke 1.25L $4.00", None, False), ("Corner Street", "Receipt", "Diesel $80.00", "fuel", True), ("Corner Street", "Receipt", "Torch $20", "fuel", False),
    ("Harbour Tools", "Diesel generator", "Diesel generator 5.5 L engine $900.00", None, False), ("Harbour Tools", "Harbour Tools: petrol mower", "Petrol mower $400", None, False),
    ("Chemist", "BP monitor", "BP monitor, premium $90", None, False), ("Corner Street", "Corner Street: unleaded", "", None, True)])
def test_a_fuel_receipt(shop: str, title: str, text: str, car: str | None, yes: bool) -> None:
    assert fuel.is_receipt(shop, title, text, car) is yes


def test_nothing_from_a_fuel_receipt_but_a_mower_stays_a_thing(siris: Any) -> None:
    docket = siris.keep(title="Corner Street: receipt", sender="Corner Street", text=DOCKET)
    got = things.from_receipt(siris, [{"name": "Unleaded 91"}, {"name": "Motor spirit"}], "2026-12-28", "Corner Street", docket)
    assert got == {"added": [], "already": [], "linked": []}
    assert next(d for d in documents.list_documents(siris, kind="receipt", limit=50) if d["id"] == docket)["fuel"] is True   # kept, and SirisOS is told
    mower = siris.keep(title="Harbour Tools: mower", sender="Harbour Tools", text="Petrol mower $400.00\nTotal $400.00")
    got = things.from_receipt(siris, [{"name": "Petrol mower"}, {"name": "Fuel"}], "2026-12-28", "Harbour Tools", mower)
    assert [t["name"] for t in got["added"]] == ["Petrol mower"]


def test_a_photo_of_a_docket_adds_no_thing(siris: Any) -> None:
    said = from_photo._keep(siris, "fuel-sha", "p.jpg", b"\xff\xd8\xff", DOCKET, {"car": "fuel", "items": [{"name": "Unleaded petrol 36.24 L"}, {"name": "Motor spirit"}]},
                            "Corner Street", datetime(2026, 12, 28).date(), 65.2)
    assert said["things"] == [] and said["document"]["fuel"] is True
    documents.delete(siris, said["document"]["id"])


def test_the_named_entry_goes_once_and_only_it(siris: Any) -> None:
    docket = siris.keep(title="Fuel", sender="Corner Street", text=DOCKET)
    one = things.add(siris, {"name": "Unleaded 91", "bought": "2026-12-28", "document_id": docket})
    other = things.add(siris, {"name": "Unleaded 91", "bought": "2026-12-20"})
    lamp = things.add(siris, {"name": "Lamp", "bought": "2026-12-28"})
    assert next(t for t in things.find(siris, limit=500) if t["id"] == other["id"])["fuel"] is True   # marked, so it can be seen
    assert [t["id"] for t in things.remove_named_fuel_once(siris)] == [one["id"]]
    left = {t["id"] for t in things.find(siris, limit=500)}
    assert {other["id"], lamp["id"]} <= left and one["id"] not in left
    assert documents.get(siris, docket)["title"] == "Fuel"   # its receipt stays
    again = things.add(siris, {"name": "Fuel", "bought": "2026-12-28"})
    assert things.remove_named_fuel_once(siris) == [] and again["id"] in {t["id"] for t in things.find(siris, limit=500)}
    things.delete(siris, other["id"])


def test_two_from_different_receipts_are_left(siris: Any) -> None:
    for n in range(2):
        things.add(siris, {"name": "Fuel", "bought": "2026-12-28", "document_id": siris.keep(title=f"Fuel {n}", sender="Corner Street", text=f"{DOCKET} {n}")})
    assert things.remove_named_fuel_once(siris) == []
