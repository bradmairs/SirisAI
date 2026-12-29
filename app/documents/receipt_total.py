"""What a kept receipt came to, when its summary doesn't say.

The summary ("JB Hi-Fi, 20 Oct 2026, $899.00") has the total the model read. Some have none, so the price was missing in
SirisOS. Then it's looked for in the receipt's own text, by rule and never guessed: only a figure in dollars that the
receipt itself labels as the total. Nothing is said when its totals disagree, when it's in another currency, or when the
email is about a return or refund (that figure is money back, not a cost).
"""

from __future__ import annotations

import re
from typing import Any

LOOK_AT = 60_000  # characters of a receipt looked through
_SUMMARY = re.compile(r"\$ ?(\d[\d,]{0,11}(?:\.\d\d?)?)")
_BACK = re.compile(r"\brefund|\breturn(?:s|ed)? (?:re\w*|label|started|approved|confirm\w*|authori\w*|drop|instructions|is)\b|\byour return\b", re.I)
# Best first: what was paid beats a plain "Total", which can be one of several.
_LABELS = tuple(re.compile(rf"^\W*(?:{words})\b(?P<rest>.*)$", re.I) for words in (
    r"(?:grand|order|invoice|purchase|receipt) total|total (?:amount )?(?:paid|charged|payable)|amount (?:paid|charged)|total for this order|you paid|total (?:amount|price|cost)",
    r"total"))
_NOT_THE_TOTAL = re.compile(r"\b(?:sav(?:ed|ings?)|discounts?|points?|items?|before|ex(?:cl\w*|\.)?|gst (?:amount|included)|tax|shipping|delivery|postage|refund(?:ed)?|due|owing|balance|weight|qty|quantity)\b", re.I)
_WITH_GST = re.compile(r"\(?\b(?:inc\w*|with)\.?\s*(?:of\s*)?(?:gst|tax(?:es)?)\b\)?", re.I)
_AMOUNT = re.compile(r"(?P<before>[A-Z]{1,3} ?)?\$ ?(?P<n>\d{1,3}(?:,\d{3})+(?:\.\d\d)?|\d+(?:\.\d\d)?)(?![\d,.]*\d)(?P<after> ?[A-Z]{3}\b)?")
_ONLY_AMOUNT = re.compile(r"^\W*(?:A|AU|AUD)? ?\$ ?[\d,]+(?:\.\d\d)?(?: ?AUD)?\W*$")


def _figure(text: str) -> tuple[float | None, bool]:
    """(the one dollar amount in this, or None; whether there's anything that says it can't be told)."""
    found = list(_AMOUNT.finditer(text))
    if len(found) != 1:
        return None, bool(found) or bool(re.search(r"[€£¥]\s?\d", text))
    m = found[0]
    if (m["before"] or "").strip() not in ("", "A", "AU", "AUD") or (m["after"] or "").strip() not in ("", "AUD"):
        return None, True   # US$, NZ$, $12.00 USD
    return round(float(m["n"].replace(",", "")), 2), False


def labelled(text: str) -> float | None:
    """The total the receipt itself states, or None when it doesn't, or states more than one."""
    lines = [" ".join(line.split()) for line in (text or "")[:LOOK_AT].splitlines()]
    lines = [line for line in lines if line]
    for label in _LABELS:
        amounts: set[float] = set()
        for i, line in enumerate(lines):
            m = label.match(line)
            if m is None:
                continue
            rest = _WITH_GST.sub(" ", m["rest"])
            if _NOT_THE_TOTAL.search(rest):
                continue
            if "$" not in rest and i + 1 < len(lines) and re.fullmatch(r"[\W\d]*(?:AUD)?\W*", rest) and _ONLY_AMOUNT.match(lines[i + 1]):
                rest = lines[i + 1]   # the figure is on the line under its label
            amount, unclear = _figure(rest)
            if unclear:
                return None
            if amount:
                amounts.add(amount)
        if amounts:
            return amounts.pop() if len(amounts) == 1 else None
    return None


def of(title: str, summary: str, text: str) -> dict[str, Any]:
    """`total`, and where it's from (`total_from`: summary or receipt) or why there's none (`no_total`: returned or not_found)."""
    if found := _SUMMARY.findall(summary or ""):
        return {"total": round(float(found[-1].replace(",", "")), 2), "total_from": "summary", "no_total": None}
    if _BACK.search(title or ""):
        return {"total": None, "total_from": None, "no_total": "returned"}
    total = labelled(text)
    return {"total": total, "total_from": "receipt" if total is not None else None, "no_total": None if total is not None else "not_found"}
