"""Money in another currency (4.104.0), at the European Central Bank's daily rate from Frankfurter
(https://frankfurter.dev): free, no key or account. Only the two currency codes are sent, never the amount.
"""

from __future__ import annotations

import threading
import time
from typing import Any

import httpx

from app.plugins.base import Tool, ToolPermission

KEEP_SECONDS = 6 * 3600   # the rates change once a working day


class CurrencyConvertTool(Tool):
    name = "currency_convert"
    description = (
        "Convert an amount between currencies at the latest daily rate ('how much is 50 US dollars in Australian "
        "dollars', 'what's the yen worth'). from_currency and to_currency are three-letter codes such as USD."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "amount": {"type": "number", "description": "How much. Defaults to 1."},
            "from_currency": {"type": "string", "description": "Three-letter code, e.g. USD."},
            "to_currency": {"type": "string", "description": "Three-letter code. Defaults to the home currency."},
        },
        "required": ["from_currency"],
    }

    def __init__(self, base_url: str, home: str, transport: httpx.BaseTransport | None = None) -> None:
        self._client = httpx.Client(base_url=base_url.rstrip("/"), timeout=10.0, transport=transport)
        self._home = home.strip().upper()
        self._kept: dict[tuple[str, str], tuple[float, float, str]] = {}
        self._lock = threading.Lock()

    def _rate(self, one: str, other: str) -> tuple[float, str]:
        with self._lock:
            kept = self._kept.get((one, other))
        if kept is not None and time.monotonic() - kept[0] < KEEP_SECONDS:
            return kept[1], kept[2]
        response = self._client.get("/v1/latest", params={"base": one, "symbols": other})
        if response.status_code in (400, 404, 422):
            raise ValueError(f"There's no rate for {one} to {other}.")
        response.raise_for_status()
        found = response.json()
        rate, date = (found.get("rates") or {}).get(other), str(found.get("date") or "")
        if not rate:
            raise ValueError(f"There's no rate for {one} to {other}.")
        with self._lock:
            self._kept[(one, other)] = (time.monotonic(), float(rate), date)
        return float(rate), date

    def run(self, from_currency: str = "", to_currency: str = "", amount: float = 1, **kwargs: Any) -> Any:
        one, other = from_currency.strip().upper(), (to_currency or self._home).strip().upper()
        if not (len(one) == len(other) == 3 and one.isalpha() and other.isalpha()):
            raise ValueError("Give the currencies as three-letter codes, such as USD and AUD.")
        rate, date = (1.0, "") if one == other else self._rate(one, other)
        amount = float(amount if amount is not None else 1)
        return {"amount": amount, "from": one, "to": other, "rate": rate, "result": round(amount * rate, 2), "date": date}
