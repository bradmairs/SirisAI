"""Life admin tools (4.6): the document inbox (app/documents), bills and
subscriptions from email (app/bills), and trips in the calendar
(app/travel)."""

from typing import TYPE_CHECKING, Any

from app.plugins.base import Tool, ToolPermission

if TYPE_CHECKING:
    from app.core.siris import SirisAI


class DocumentsSearchTool(Tool):
    name = "documents_search"
    description = (
        "Letters, bills and forms added to the document inbox, newest first, with who sent each, a summary and what's "
        "due. For 'what did the council letter say', 'when is the rego due', 'find the insurance renewal'. Give "
        "`id` to read one in full."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Words to look for (blank: the latest ones)."},
            "id": {"type": "integer", "description": "One document's id, to read its full text."},
        },
        "required": [],
    }

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, query: str = "", id: int | None = None, **kwargs: Any) -> Any:
        from app.documents import service

        if id:
            try:
                return service.get(self._siris, int(id))
            except KeyError:   # a made-up id: look for it by its words instead
                if not query:
                    return {"error": f"There's no document with id {id}. Search with a query first, then use an id from the results."}
        return service.list_documents(self._siris, query, limit=10)


class BillsUpcomingTool(Tool):
    name = "bills_upcoming"
    description = (
        "Subscriptions renewing, free trials ending, price rises and bills due, found in email, soonest first. For "
        "'what's renewing soon', 'any bills due', 'did anything go up in price'."
    )
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, **kwargs: Any) -> Any:
        from app.bills import service

        return [{k: b[k] for k in ("label", "kind", "service", "amount", "due_date")} for b in service.upcoming(self._siris)]


class BillPaidTool(Tool):
    """NEXT_VERSION: SirisAI's own list only. It can't pay anything."""

    name = "bill_paid"
    description = ("Mark a bill found in email as paid, or as not paid after all (paid: false). It only changes SirisAI's own list: it can't pay a bill. "
                   "For 'I paid the power bill'. Get bill_id from the name with `service` instead when you don't have it.")
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {
            "service": {"type": "string", "description": "Whose bill, e.g. 'City Power' or 'power'."},
            "bill_id": {"type": "integer", "description": "Its id, when known."},
            "paid": {"type": "boolean", "description": "False puts it back on the list."},
        },
        "required": [],
    }

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, service: str = "", bill_id: int | None = None, paid: bool = True, **kwargs: Any) -> Any:
        from app.bills import service as bills
        from app.cortex import owing

        if bill_id is None:
            rows = owing.named(self._siris, service, closed=not paid)
            if len(rows) != 1:
                raise ValueError(f"{'No' if not rows else 'More than one'} bill matches '{service}'." + (f" There's {', '.join(r['label'] for r in rows[:4])}." if rows else ""))
            bill_id = rows[0]["id"]
        try:
            row = bills.set_status(self._siris, int(bill_id), "done" if paid else "open")
        except KeyError as exc:
            raise ValueError("That bill isn't on the list any more.") from exc
        bills.check(self._siris)   # its card goes, or comes back
        return {"bill": row["service"], "due": row["due_date"], "paid": paid}


class TravelUpcomingTool(Tool):
    name = "travel_upcoming"
    description = (
        "Trips in the calendar over the next three weeks: where, when, how many nights, the weather there, what to "
        "pack and what to sort at home. For 'when am I away next', 'what should I pack for Sydney'."
    )
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, **kwargs: Any) -> Any:
        from app.travel import service

        return service.upcoming(self._siris)
