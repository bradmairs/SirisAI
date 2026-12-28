"""Check the numbers before answering (7.27).

A reply built on looked-up data ("it's 14 degrees", "3 parcels", "61% full")
can still get a number wrong: a small model rounds badly, mixes up two
readings or invents one. After a turn whose tools returned numbers, every
number in the reply must be found in that data (allowing for rounding, a
count of a list, or a fraction shown as a percent). If one isn't, the local
model is asked once, given the data, for a one-sentence correction, which
is added to the answer ("Correction: ...") -- so a spoken reply hears it
straight after. If the model says the numbers were right (worked out from
the data, say), nothing is added.

Numbers that need no checking are skipped: ones you said yourself, years,
dates, and small counts up to 10. Clock times have a check of their own
(`wrong_times`).
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, date, datetime, tzinfo
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

_NUMBER = re.compile(r"(?<![\w.:/-])-?\d+(?:[.,]\d+)?(?![\w:/])")
_SKIP = re.compile(r"\b\d{1,2}:\d{2}\b|\b\d{1,2}(?:am|pm)\b|\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b", re.I)
SUPPORTED_TOLERANCE = 0.01


def _numbers(text: str) -> list[float]:
    cleaned = _SKIP.sub(" ", text)
    out = []
    for m in _NUMBER.findall(cleaned):
        try:
            out.append(float(m.replace(",", "")))
        except ValueError:
            continue
    return out


def _data_numbers(value: Any, out: set[float]) -> None:
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        out.add(float(value))
    elif isinstance(value, str):
        out.update(_numbers(value))
    elif isinstance(value, dict):
        for v in value.values():
            _data_numbers(v, out)
    elif isinstance(value, (list, tuple)):
        out.add(float(len(value)))
        for v in value:
            _data_numbers(v, out)


def _supported(n: float, data: set[float]) -> bool:
    for d in data:
        if abs(n - d) <= max(0.5, abs(d) * SUPPORTED_TOLERANCE):
            return True
        if 0 < abs(d) <= 1 and abs(n - d * 100) <= 0.5:   # 0.61 shown as 61%
            return True
        if abs(d) >= 1000 and abs(n - d / 1000) <= 0.5:     # 2048 MB as 2 GB, 1500 m as 1.5 km
            return True
    return False


def unsupported(reply: str, results: list[Any], prompt: str = "") -> list[float]:
    """Numbers in `reply` that none of the tool `results` back up."""
    data: set[float] = set()
    for r in results:
        _data_numbers(r, data)
    if not data:
        return []
    asked = set(_numbers(prompt))
    out = []
    for n in _numbers(reply):
        if n in asked or (1900 <= n <= 2100 and n == int(n)) or (0 <= n <= 10 and n == int(n)):
            continue
        if not _supported(n, data) and n not in out:
            out.append(n)
    return out


# ---- times (4.97.0) ----
#
# "The dryer finishes at 8 pm" for a time that was 7 in the morning passed, since clock times weren't looked at. A time in
# the reply must be one in the data (in the house's own time), or one you said, or about now.

_CLOCK = re.compile(r"\b(?P<h>\d{1,2})(?:[:.](?P<m>[0-5]\d))? ?(?P<half>[ap])\.?m\b|\b(?P<h2>[01]?\d|2[0-3]):(?P<m2>[0-5]\d)(?!:?\d| ?[ap]\.?m)", re.I)
_CLOSE = 5   # minutes: "about 7"


def _clocks(text: str) -> list[tuple[str, set[int]]]:
    """[(as it was said, the minutes past midnight it can mean)]"""
    out = []
    for m in _CLOCK.finditer(text):
        if m.group("h"):
            hour = int(m.group("h"))
            if 1 <= hour <= 12:
                out.append((m.group(0), {(hour % 12 + (12 if m.group("half").lower() == "p" else 0)) * 60 + int(m.group("m") or 0)}))
        else:
            at = int(m.group("h2")) * 60 + int(m.group("m2"))
            out.append((m.group(0), {at, (at + 720) % 1440} if int(m.group("h2")) <= 12 else {at}))
    return out


def _data_clocks(value: Any, zone: tzinfo, out: set[int]) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            _data_clocks(str(k), zone, out)
            _data_clocks(v, zone, out)
    elif isinstance(value, (list, tuple)):
        for v in value:
            _data_clocks(v, zone, out)
    elif isinstance(value, str):
        try:
            at = datetime.fromisoformat(value.replace("Z", "+00:00")) if "T" in value or " " in value else None
        except ValueError:
            at = None
        if at is not None:
            for there in ([at.astimezone(zone)] if at.tzinfo else [at, at.replace(tzinfo=UTC).astimezone(zone)]):   # one with no zone may be either
                out.add(there.hour * 60 + there.minute)
            return
        for _, means in _clocks(value):
            out |= means


def wrong_times(reply: str, results: list[Any], zone: tzinfo, prompt: str = "", now: datetime | None = None) -> list[str]:
    """Clock times in `reply` that aren't in the data. Nothing when the data has no times: they were worked out."""
    said = _clocks(reply)
    if not said:
        return []
    known: set[int] = set()
    _data_clocks(results, zone, known)
    if not known:
        return []
    for _, means in _clocks(prompt):
        known |= means
    now = (now or datetime.now(UTC)).astimezone(zone)
    known.add(now.hour * 60 + now.minute)
    return [text for text, means in said if not any(min(abs(a - b), 1440 - abs(a - b)) <= _CLOSE for a in means for b in known)]


_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MONTH_NAMES = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
_M = rf"(?P<m>{'|'.join(f'{m[:3]}(?:{m[3:]})?' if m[3:] else m for m in _MONTH_NAMES)}|sept)"
_DAY_AND_DATE = [re.compile(rf"\b(?P<w>{'|'.join(_WEEKDAYS)}|mon|tues?|wed|thur?s?|fri|sat|sun)(?P<gap>,? (?:the )?){date_}(?:,? (?P<y>20\d\d))?\b(?!:)", re.I)
                 for date_ in (rf"(?P<d>\d{{1,2}})(?:st|nd|rd|th)?(?: of)? {_M}", rf"{_M} (?P<d>\d{{1,2}})(?:st|nd|rd|th)?")]
_ISO = re.compile(r"\b(20\d\d-\d\d-\d\d)(T\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:?\d\d)?)?")


def right_days(reply: str, results: list[Any], zone: tzinfo, now: datetime | None = None) -> str:
    """"Wednesday 1 January", when the first is a Friday (NEXT_VERSION): a model reads the date out of the data and guesses the
    weekday. The date stays and the weekday is put right, but only for a date that is in the data."""
    today = (now or datetime.now(zone)).astimezone(zone).date()
    known: set[date] = set()
    for whole, time in _ISO.findall(json.dumps(results, default=str)):
        try:
            known.add(date.fromisoformat(whole))
            if time:
                at = datetime.fromisoformat((whole + time).replace("Z", "+00:00"))
                known.add((at if at.tzinfo else at.replace(tzinfo=UTC)).astimezone(zone).date())
        except ValueError:
            continue

    def put(m: re.Match[str]) -> str:
        month, day = next(i for i, n in enumerate(_MONTH_NAMES, 1) if n.startswith(m.group("m")[:3].lower())), int(m.group("d"))
        years = [int(m.group("y"))] if m.group("y") else [today.year, today.year + 1, today.year - 1]
        said = next(i for i, n in enumerate(_WEEKDAYS) if n.startswith(m.group("w")[:3].lower()))
        fits = [d for d in known if d.month == month and d.day == day and d.year in years]
        if len(fits) != 1 or fits[0].weekday() == said:
            return m.group(0)
        right = _WEEKDAYS[fits[0].weekday()]
        word = right if m.group("w").lower() in _WEEKDAYS else right[:3]
        return (word.title() if m.group("w")[0].isupper() else word) + m.group(0)[len(m.group("w")):]

    for shape in _DAY_AND_DATE:
        reply = shape.sub(put, reply)
    return reply


def _fmt(n: float) -> str:
    return f"{n:g}"


async def check(siris: "SirisAI", result: Any, prompt: str) -> None:
    """Add a correction to `result.response` when its numbers aren't in the data."""
    if not siris.settings.check_numbers or result.error or not result.response:
        return
    outcomes = list(result.plan) + ([result.tool_call] if result.tool_call is not None else [])
    results = [o.result for o in outcomes if o.result is not None]
    if not results:
        return
    from app.core.clock import get_zone
    from app.cortex import reading

    zone = get_zone(siris.settings.timezone)
    try:
        result.response = right_days(result.response, results, zone)
    except Exception:  # noqa: BLE001 - the answer stands as it was
        logger.info("Checking the weekdays failed", exc_info=True)
    missing = unsupported(result.response, results, prompt)
    times = wrong_times(result.response, results, zone, prompt)
    if not missing and not times or siris.llm is None:
        return
    data = json.dumps([reading.for_turn(siris, r) for r in results], default=str)[:6000]
    # 4.48: the answer is rewritten from the data rather than given a "Correction: ..." tail. The tail made
    # replies contradict themselves ("324 GB left. Correction: 490 GB free"), and the checker's own sentence was
    # sometimes the wrong one. The rewrite is used only when its numbers check out better; otherwise the answer
    # stays as it was.
    ask = [
        {"role": "system", "content": "You fix answers so every figure matches the data. Be exact and brief."},
        {"role": "user", "content": (
            f"Question: {prompt}\n\nData: {data}\n\nAnswer given: {result.response}\n\n"
            f"These {'numbers' if missing else 'times'} in the answer weren't found in the data: {', '.join([_fmt(n) for n in missing] + times)}. "
            "If the answer is right (for example they were worked out correctly from the data), reply exactly OK. "
            "Otherwise reply with the whole answer rewritten, in the same voice, using only figures from the data "
            "(say so plainly where the data doesn't have one). Reply with the rewritten answer only."
        )},
    ]
    try:
        reply = await siris.llm.generate(ask)
    except Exception:
        logger.warning("Number check failed", exc_info=True)
        return
    text = clean(reply.text)
    if not text or text.upper().rstrip(".!") == "OK" or text.upper().startswith("OK"):
        return
    still = len(unsupported(text, results, prompt)) + len(wrong_times(text, results, zone, prompt))
    noted = {"unsupported": missing, **({"times": times} if times else {})}
    if still >= len(missing) + len(times):
        result.number_check = {**noted, "corrected": False}
        return
    result.response = text
    result.number_check = {**noted, "corrected": True}


def clean(text: str | None) -> str:
    """The model's words without a leaked role name or a preamble ("assistant\n\n...", "Rewritten answer: ...")."""
    out = (text or "").strip()
    out = re.sub(r"^(?:assistant|rewritten answer|corrected answer|answer)\s*:?\s*\n*", "", out, flags=re.I).strip()
    return out.strip('"').strip()
