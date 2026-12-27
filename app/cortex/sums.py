"""Sums, units and days to go, worked out rather than guessed (NEXT_VERSION).

"What's 15% of 80?", "what's 12 times 9?", "5 miles in km", "how many days until 14 March?". A small model often gets
these wrong and sounds sure of it.
"""

from __future__ import annotations

import ast
import operator
import re
from datetime import date, timedelta
from typing import Any

_ASK = re.compile(r"^(?:what(?:'s| is)|how much is|calculate|work out|convert)\s+", re.I)
_OPS: dict[type, Any] = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.USub: operator.neg}
_N = r"-?\d[\d,]*(?:\.\d+)?"
_PERCENT = re.compile(rf"^\$?(?P<p>{_N}) ?(?:%|percent) of (?P<money>\$?)(?P<n>{_N})$", re.I)
_OFF = re.compile(rf"^(?P<money>\$?)(?P<n>{_N}) (?P<way>less|minus|plus|with|add) (?P<p>{_N}) ?(?:%|percent)(?: off)?$|^(?P<p2>{_N}) ?(?:%|percent) off (?P<money2>\$?)(?P<n2>{_N})$", re.I)
_UNITS: dict[str, tuple[str, float, str]] = {}
for _kind, _rows in {
    "length": (("mm millimetre millimeter", .001, "mm"), ("cm centimetre centimeter", .01, "cm"), ("m metre meter", 1, "m"), ("km kilometre kilometer k", 1000, "km"),
               ("inch in inches", .0254, "inches"), ("foot ft feet", .3048, "feet"), ("yard yd", .9144, "yards"), ("mile mi", 1609.344, "miles")),
    "weight": (("g gram", 1, "g"), ("kg kilo kilogram", 1000, "kg"), ("oz ounce", 28.349523, "oz"), ("lb pound", 453.59237, "lb"), ("stone", 6350.29318, "stone"),
               ("tonne", 1_000_000, "tonnes")),
    "volume": (("ml millilitre milliliter", 1, "ml"), ("l litre liter", 1000, "litres"), ("cup", 250, "cups"), ("tablespoon tbsp", 20, "tablespoons"), ("teaspoon tsp", 5, "teaspoons")),
    "speed": (("km/h kmh kph", 1, "km/h"), ("mph", 1.609344, "mph"), ("knot", 1.852, "knots")),
}.items():
    for _names, _size, _shown in _rows:
        for _name in _names.split():
            _UNITS[_name] = _UNITS[_name + "s"] = (_kind, _size, _shown)
_CONVERT = re.compile(rf"^(?P<n>{_N}|an?) ?(?P<a>[a-z/°]+)(?: is)? (?:in|to|into|as) (?P<b>[a-z/°]+)$|^how many (?P<b2>[a-z/°]+) (?:are |is )?(?:there )?in (?P<n2>{_N}|an?) ?(?P<a2>[a-z/°]+)$", re.I)
_TEMP = {"c": "c", "°c": "c", "celsius": "c", "f": "f", "°f": "f", "fahrenheit": "f"}
_MONTHS = "january february march april may june july august september october november december".split()
_WEEKDAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
_UNTIL = re.compile(r"^(?:how (?:many days|long)(?: is it| are there| to go)?(?: until| till| to| before)|days (?:until|till|to)) (?P<when>.+)$", re.I)


def _num(text: str) -> float:
    return 1.0 if text.lower() in ("a", "an") else float(text.replace(",", ""))


def _show(value: float, money: str = "") -> str:
    if money:
        return f"${value:,.2f}"
    rounded = round(value, 2) if abs(value) >= 1 else float(f"{value:.3g}")
    return f"{rounded:,.0f}" if rounded == int(rounded) else f"{rounded:,.2f}".rstrip("0") if abs(value) >= 1 else f"{rounded:g}"


def _value(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _value(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return float(_OPS[type(node.op)](_value(node.left), _value(node.right)))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_value(node.operand)
    raise ValueError


def _sum(text: str) -> str | None:
    said = text.lower()
    for words, sign in ((r"\bplus\b|\badd\b", "+"), (r"\bminus\b|\btake away\b", "-"), (r"\btimes\b|\bmultiplied by\b|(?<=\d) ?x ?(?=\d)|\u00d7", "*"), (r"\bdivided by\b|\bover\b|\u00f7", "/")):
        said = re.sub(words, sign, said)
    money = "$" if "$" in said else ""
    said = re.sub(r"(?<=\d),(?=\d{3})", "", said.replace("$", ""))
    if not re.fullmatch(r"[\d.+\-*/() ]{3,80}", said) or "**" in said or "//" in said or not re.search(r"\d *[+\-*/] *[\d(\-]", said):
        return None
    if re.fullmatch(r" *\d{1,4}([-/])\d{1,2}(\1\d{1,4})? *", said):   # 24/7, 12/3/2026
        return None
    return _show(_value(ast.parse(said.strip(), mode="eval")), money)


def _convert(text: str) -> str | None:
    m = _CONVERT.match(text)
    if m is None:
        return None
    n, a, b = _num(m.group("n") or m.group("n2")), (m.group("a") or m.group("a2")).lower(), (m.group("b") or m.group("b2")).lower()
    if a in _TEMP and b in _TEMP and _TEMP[a] != _TEMP[b]:
        return f"{_show(n)} °C is {_show(round(n * 9 / 5 + 32, 1))} °F." if _TEMP[a] == "c" else f"{_show(n)} °F is {_show(round((n - 32) * 5 / 9, 1))} °C."
    one, other = _UNITS.get(a), _UNITS.get(b)
    if one is None or other is None or one[0] != other[0] or one == other:
        return None
    shown = {"inches": "inch", "feet": "foot"}.get(one[2], one[2].removesuffix("s")) if n == 1 else one[2]
    return f"{_show(n)} {shown} is {_show(n * one[1] / other[1])} {other[2]}."


def _until(text: str, today: date) -> str | None:
    m = _UNTIL.match(text)
    if m is None:
        return None
    when = re.sub(r"^(?:the|my) |(?<=\d)(?:st|nd|rd|th)\b|\bof\b ?|,", "", m.group("when").lower()).strip()
    when = " ".join(when.split())
    fixed = {"christmas": (12, 25), "christmas day": (12, 25), "christmas eve": (12, 24), "boxing day": (12, 26), "new year": (1, 1), "new years": (1, 1), "new year's": (1, 1),
             "new year's day": (1, 1), "new year's eve": (12, 31), "halloween": (10, 31), "valentine's day": (2, 14), "anzac day": (4, 25), "waitangi day": (2, 6), "australia day": (1, 26)}
    if when in _WEEKDAYS:
        day = today + timedelta(days=(_WEEKDAYS.index(when) - today.weekday()) % 7 or 7)
    else:
        parts = re.fullmatch(r"(?:(\d{1,2}) ([a-z]+)|([a-z]+) (\d{1,2}))(?: (\d{4}))?", when)
        if when in fixed:
            month, number, year = *fixed[when], None
        elif parts:
            named = parts.group(2) or parts.group(3)
            months = [i for i, name in enumerate(_MONTHS, 1) if name == named or (len(named) == 3 and name.startswith(named))]
            if not months:
                return None
            month, number, year = months[0], int(parts.group(1) or parts.group(4)), int(parts.group(5)) if parts.group(5) else None
        else:
            return None
        day = date(year or today.year, month, number)
        if day < today and year is None:
            day = date(today.year + 1, month, number)
    days = (day - today).days
    if days < 0:
        return None
    if days == 0:
        return "That's today."
    weeks = f" ({days // 7} week{'s' if days // 7 != 1 else ''}{f' and {days % 7} day' + ('s' if days % 7 != 1 else '') if days % 7 else ''})" if days >= 14 else ""
    return f"{days} day{'s' if days != 1 else ''}{weeks}: {day:%A} {day.day} {day:%B}{f' {day.year}' if day.year != today.year else ''}."


def answer(text: str, today: date) -> str | None:
    """`text` as app/cortex/spoken.py's `tidy` leaves it."""
    asked = text.strip()
    text = _ASK.sub("", asked).strip(" ?=")
    if text == asked and re.fullmatch(r"[\d.,]+-[\d.,-]+", text):   # "2026-2027" is a range
        return None
    if not re.search(r"\d", text) and not _UNTIL.match(text) and not _CONVERT.match(text):
        return None
    try:
        if m := _PERCENT.match(text):
            return f"{text} is {_show(_num(m.group('p')) * _num(m.group('n')) / 100, m.group('money'))}."
        if m := _OFF.match(text):
            n, p, money = _num(m.group("n") or m.group("n2")), _num(m.group("p") or m.group("p2")), m.group("money") or m.group("money2") or ""
            up = (m.group("way") or "").lower() in ("plus", "add") or ((m.group("way") or "").lower() == "with" and not text.lower().endswith("off"))
            return f"{text} is {_show(n * (1 + p / 100 if up else 1 - p / 100), money)}."
        if (found := _convert(text) or _until(text, today)) is not None:
            return found
        found = _sum(text)
        return f"{text} is {found}." if found else None
    except (ValueError, ZeroDivisionError, OverflowError, SyntaxError, RecursionError):
        return None


__all__ = ["answer"]
