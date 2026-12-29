"""What a receipt came to, from its own words when its summary has no price."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.documents import receipt_total, service


@pytest.mark.parametrize(("text", "total"), [
    ("Item 1  $20.00\nSubtotal $20.00\nGST $2.00\nTotal $22.00", 22.0), ("Order Total: $1,249.00", 1249.0), ("Total (inc. GST)  $65.20", 65.2),
    ("Total\n$65.20", 65.2), ("Total AUD\n$65.20", 65.2), ("Grand total: A$12.50 AUD", 12.5), ("Total $50.00\nAmount paid $50.00", 50.0), ("Amount paid $45.00", 45.0),
    ("Total $500.00\nAmount paid $100.00", None), ("Total paid by gift card $10.00\nTotal $45.99", 45.99), ("Total $45.99\nTotal paid $35.99", None), ("Total (3 items) $45.99", 45.99),
    ("Item total $20.00\nOrder total $45.99", 45.99), ("| Total | $45.99 |", 45.99), ("Total this month $80.00", None), ("Total paid by gift card $10.00", None),
    ("Order Total:\n$45.99\nRefund by 3 Jan", 45.99), ("Total amount payable $45.99\nAmount paid $0.00", 45.99), ("Order total CA$20.00", None),
    ("Total $22.00\n...\nTotal $22.00", 22.0), ("Total: 45", None), ("Subtotal $20.00\nPay by 3 Jan", None), ("", None), ("Total savings $5.00", None),
    ("Total items: 3\nMilk $4.00", None), ("Total $10.00\nTotal $20.00", None), ("Order total US$12.00", None), ("Order total $12.00 USD", None), ("Total €12.00", None),
    ("Total GST $2.00\nThanks", None), ("Total $20.00 $22.00", None), ("Total excl GST $20.00", None), ("Total due $90.00", None), ("Total\nMilk $4.00", None),
    ("Your points total is worth $10.00", None)])
def test_only_a_total_the_receipt_states(text: str, total: float | None) -> None:
    assert receipt_total.labelled(text) == total


def test_the_summary_comes_first_and_a_refund_is_not_a_cost() -> None:
    assert receipt_total.of("Drill", "Hardware shop, 3 Dec 2026, $27.47", "Total $30.00") == {"total": 27.47, "total_from": "summary", "no_total": None}
    assert receipt_total.of("Drill", "Hardware shop, 3 Dec 2026", "Total $30.00") == {"total": 30.0, "total_from": "receipt", "no_total": None}
    for title in ("Return request received", "Your refund", "Return Received: headphones", "Your return of a lamp"):
        assert receipt_total.of(title, "A shop, 3 Dec 2026", "Refund total $30.00\nTotal $30.00")["no_total"] == "returned", title
    assert receipt_total.of("Return flights to Hobart", "An airline, 3 Dec 2026", "Total $300.00")["total"] == 300.0
    assert receipt_total.of("Lamp", "A shop, 3 Dec 2026", "Thanks!") == {"total": None, "total_from": None, "no_total": "not_found"}


def test_the_list_and_the_receipt_have_it(client: TestClient) -> None:
    from app.core.siris import get_siris

    siris: Any = client.app.dependency_overrides.get(get_siris, get_siris)()  # type: ignore[attr-defined]
    doc = service.keep_receipt(siris, "Zebra lamp", "Zebra shop", "Zebra shop, 3 Dec 2026", "Total $30.00", datetime(2026, 12, 3))
    try:
        assert doc["total"] == 30.0 and doc["total_from"] == "receipt"
        row = next(d for d in client.get("/siris/documents", params={"kind": "receipt", "q": "zebra"}).json() if d["id"] == doc["id"])
        assert row["total"] == 30.0 and "text" not in row
    finally:
        service.delete(siris, doc["id"])
