"""Fuel isn't a thing you own: a fuel receipt is kept with your receipts and goes no further here.

Every way in (an email, a photo, a file you add) ends in `service.from_receipt`, which asks here first. By rule, on the
receipt's own words, because the model reading it has listed "Unleaded 91" as something worth keeping track of. A
petrol mower or a diesel generator is still a thing: a fuel word alone is never enough.
"""

from __future__ import annotations

import re

_SELLER = re.compile(r"\b(ampol|caltex|bp|shell|mobil|7.?eleven|united petroleum|liberty (?:oil|petroleum)|puma energy|metro petroleum|coles express|reddy express"
                     r"|eg (?:fuel|australia)|costco fuel|otr|on the run|petroleum|petrol station|service station|servo|roadhouse)\b", re.I)
_GRADE = re.compile(r"\b(unleaded|ulp|e10|diesel|adblue|lpg autogas|(?:premium|pulp|vortex|ultimate|v.?power|supreme|extra) ?(?:9[158]|diesel))\b", re.I)
_LITRES = r"\d{1,3}\.\d{2,3} ?(?:l|lt|ltrs?|litres?)\b"
_PRICED = re.compile(r"\d(?:\.\d+)? ?(?:c|cents|¢) ?(?:/|per) ?l|\$ ?\d\.\d{{2,3}} ?(?:/|per) ?l|\bpump ?(?:no\.?|number|#|:)? ?\d", re.I)
# An item that is the fuel itself, all of it: "Unleaded 91", "Fuel", "Premium 98 (36.24 L)"; not "Fuel pump" or "Diesel generator".
_ITEM = re.compile(rf"^(?:(?:vehicle|car|motor|regular|premium|ultimate|vortex|v.?power|supreme|extra|special|bp|shell|ampol|e10|ulp|pulp|unleaded|diesel|petrol|gasoline"
                   rf"|fuel|adblue|purchase|9[1458]|ron|octane|{_LITRES}|\d+(?:\.\d+)? ?l(?:itres?)?)[\s,:()@/-]*)+$", re.I)
_FUEL_WORD = re.compile(r"\b(unleaded|ulp|pulp|e10|diesel|petrol|gasoline|fuel|adblue|9[158])\b", re.I)


def is_item(name: str) -> bool:
    """Is this the fuel itself, going by its name?"""
    name = " ".join((name or "").split())[:120]
    return bool(_ITEM.match(name) and _FUEL_WORD.search(name))


def is_receipt(shop: str, title: str, text: str, car: str | None = None) -> bool:
    """Is this receipt for fuel? `car`: what the model said it cost the car, believed only with fuel on the receipt."""
    text = (text or "")[:20_000]
    grade, priced = bool(_GRADE.search(text)), bool(_PRICED.search(text))
    metered = priced or bool(re.search(_LITRES, text, re.I))
    if _SELLER.search(f"{shop} {title}"):
        return grade or priced or bool(_FUEL_WORD.search(title or ""))
    if car == "fuel":
        return grade or metered
    return (grade and metered) or is_item((title or "").rsplit(":", 1)[-1])
