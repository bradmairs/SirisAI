"""Price watch by chat (app/shopping/prices.py, NEXT_VERSION)."""

from typing import TYPE_CHECKING, Any

from app.plugins.base import Tool, ToolPermission

if TYPE_CHECKING:
    from app.core.siris import SirisAI


class PriceWatchTool(Tool):
    name = "price_watch"
    description = (
        "Watch the price of one product page and tell the user when it drops: 'tell me when this drops below $300' with a link. "
        "Needs the page's full address. Leave `below` out for any drop."
    )
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "The product page's full address, exactly as the user gave it."},
            "below": {"type": "number", "description": "Tell them once it's under this, e.g. 300."},
            "what": {"type": "string", "description": "What it is, if the user said."},
        },
        "required": ["url"],
    }

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, url: str = "", below: float | None = None, what: str = "", **kwargs: Any) -> Any:
        from app.shopping import prices

        return prices.create(self._siris, url.strip(), float(below) if below not in (None, "") else None, what)


class PriceWatchesTool(Tool):
    name = "price_watches"
    description = "The prices being watched and what each is now, or stop watching one (cancel_id)."
    permission = ToolPermission.SAFE_ACTION
    parameters = {"type": "object", "properties": {"cancel_id": {"type": "integer"}}, "required": []}

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, cancel_id: int | None = None, **kwargs: Any) -> Any:
        from app.shopping import prices

        if cancel_id is not None:
            return {"cancelled": prices.cancel(self._siris, int(cancel_id))}
        return [{k: w[k] for k in ("id", "what", "price", "lowest", "currency", "below", "url", "checked")} for w in prices.watches(self._siris)]


PRICE_TOOLS = (PriceWatchTool, PriceWatchesTool)
