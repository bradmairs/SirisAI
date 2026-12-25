"""4.46.0: receipts and bills are kept as documents, not notes in Siris; a car service adds one line to Car Servicing."""
from typing import Any

from app.documents import service


class _Brain:
    def __init__(self, notes: set[str]) -> None:
        self.notes, self.learned = notes, []

    def get_note(self, title: str) -> dict | None:
        return {"title": title} if title in self.notes else None

    def learn(self, items: list[dict[str, Any]]) -> list[dict]:
        self.learned += items
        return [{"title": i["title"]} for i in items]


class _Siris:
    def __init__(self, brain: _Brain) -> None:
        self.second_brain = brain


def test_records_are_receipts_bills_and_anything_called_an_invoice() -> None:
    assert service.is_record({"kind": "receipt", "title": "Woolworths"})
    assert service.is_record({"kind": "other", "title": "TAX INVOICE", "summary": ""})
    assert not service.is_record({"kind": "letter", "title": "Council letter", "summary": "About the bins."})


def test_a_car_service_adds_one_line_and_fuel_adds_nothing() -> None:
    brain = _Brain({"Car Servicing"})
    siris = _Siris(brain)
    service_doc = {"kind": "bill", "title": "TAX INVOICE", "sender": "Alphington Automotive", "date": "2026-09-14",
                   "summary": "Tax invoice for 190,000KM Log Book Service, including labour, parts and materials.",
                   "due": [{"date": "2026-09-14", "what": "payment", "amount": 2597.06}]}
    assert service._note(siris, service_doc, "TAX INVOICE ... $2,597.06", None) == "Car Servicing"
    line = brain.learned[0]["content"]
    assert line == ("2026-09-14: Tax invoice for 190,000KM Log Book Service, including labour, parts and materials "
                    "(Alphington Automotive, $2,597.06).")
    fuel = {"kind": "receipt", "title": "Shell tax invoice", "sender": "EAGLE THORNBERY", "date": "2026-10-07",
            "summary": "Tax invoice for fuel purchase, 54.97 L of ULP.", "due": []}
    assert service._note(siris, fuel, "Shell ... $126.38", None) is None
    assert len(brain.learned) == 1


def test_letters_still_become_notes_and_no_car_note_means_no_line() -> None:
    brain = _Brain(set())
    letter = {"kind": "letter", "title": "Council rates notice", "sender": "Banyule Council", "summary": "Rates for Q3.", "due": []}
    assert service._note(_Siris(brain), letter, "text", None) == "Council rates notice"
    assert service._note(_Siris(brain), {"kind": "bill", "title": "Mechanic", "summary": "Car service.", "due": []}, "", None) is None


def test_a_record_with_no_date_of_its_own_gets_your_day_not_the_containers() -> None:
    from datetime import date

    brain = _Brain({"Car Servicing"})
    doc = {"kind": "bill", "title": "TAX INVOICE", "sender": "Alphington Automotive", "summary": "Log Book Service.", "due": []}
    assert service._note(_Siris(brain), doc, "TAX INVOICE", None, date(2027, 1, 1)) == "Car Servicing"
    assert brain.learned[0]["content"].startswith("2027-01-01: ")
