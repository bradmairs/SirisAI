"""Sums, units and days to go, worked out rather than guessed (4.87.0).

"What's 15% of 80?", "what's 12 times 9?", "5 miles in km", "how many days until 14 March?". A small model often gets
these wrong and sounds sure of it.
"""

from __future__ import annotations

import ast
import math
import operator
import random
import re
from datetime import date, datetime, timedelta
from typing import Any

_ASK = re.compile(r"^(?:what(?:'?s| is)|how much is|calculate|work out|convert)\s+", re.I)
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


_WEEKS = re.compile(r"^how many weeks (?:is it |are there |to go )?(?:until|till|to|before) (?P<when>.+)$", re.I)
_WHAT_DAY = re.compile(r"^(?:what|which) (?:day|date)(?: of the week)? (?:is|does) (?P<when>.+?)(?: (?:on|fall on|fall))?$|^when(?:'s| is) (?P<when2>.+)$|^what(?:'s| is) the date (?:on |for |next )?(?P<when3>.+)$|^what(?:'s| is) (?P<when4>tomorrow)'?s date$", re.I)
_ROOT = re.compile(rf"^(?:the )?(?P<which>square|cube) root of (?P<n>{_N})$|^(?P<n2>{_N}) (?P<which2>squared|cubed)$", re.I)
_SPLIT = re.compile(rf"^(?:split|divide) (?P<money>\$?)(?P<n>{_N})(?: dollars)? (?:between|by|among|amongst|\d+ ways) ?(?P<by>\d{{1,3}})?(?: people| of us| ways)?$", re.I)
_TIP = re.compile(rf"^(?:an? )?(?P<p>{_N}) ?(?:%|percent) tip (?:on|for) \$?(?P<n>{_N})$", re.I)
_LEAP = re.compile(r"^is (?:it|this(?: year)?|(?P<year>\d{4})) a leap year$", re.I)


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


def _easter(year: int) -> date:
    """Easter Sunday (the anonymous Gregorian way of working it out)."""
    a, (b, c) = year % 19, divmod(year, 100)
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    k = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    month, day = divmod(h + k - 7 * ((a + 11 * h + 22 * k) // 451) + 114, 31)
    return date(year, month, day + 1)


_EASTER = {"easter": 0, "easter sunday": 0, "good friday": -2, "easter saturday": -1, "easter monday": 1}


def _the_day(said: str, today: date) -> date | None:
    """The next one of a day with a name, a weekday or a date; None when it isn't one."""
    when = re.sub(r"^(?:the|my) |(?<=\d)(?:st|nd|rd|th)\b|\bof\b ?|,", "", said.lower()).strip()
    when = " ".join(when.split())
    fixed = {"christmas": (12, 25), "christmas day": (12, 25), "christmas eve": (12, 24), "boxing day": (12, 26), "new year": (1, 1), "new years": (1, 1), "new year's": (1, 1),
             "new year's day": (1, 1), "new year's eve": (12, 31), "halloween": (10, 31), "valentine's day": (2, 14), "valentines day": (2, 14), "anzac day": (4, 25), "waitangi day": (2, 6), "australia day": (1, 26)}
    if when == "tomorrow":
        return today + timedelta(days=1)
    if when in _EASTER:   # 4.101.0
        return next(d for y in (today.year, today.year + 1) if (d := _easter(y) + timedelta(days=_EASTER[when])) >= today)
    if when in _WEEKDAYS:
        return today + timedelta(days=(_WEEKDAYS.index(when) - today.weekday()) % 7 or 7)
    if when in _MONTHS:
        return date(today.year + (_MONTHS.index(when) + 1 <= today.month), _MONTHS.index(when) + 1, 1)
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
        return day


def _said(day: date, today: date) -> str:
    return f"{day:%A} {day.day} {day:%B}{f' {day.year}' if day.year != today.year else ''}"


def _dates(text: str, today: date) -> str | None:
    """"What day is Christmas?", "how many weeks until March?" (4.91.0)."""
    if m := _LEAP.match(text):
        year = int(m.group("year") or today.year)
        leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
        return f"{'Yes' if leap else 'No'}, {year} {'is' if leap else 'isn' + chr(39) + 't'} a leap year."
    if m := _WEEKS.match(text):
        day = _the_day(m.group("when"), today)
        if day is None or day < today:
            return None
        weeks, over = divmod((day - today).days, 7)
        return f"{weeks} week{'s' if weeks != 1 else ''}{f' and {over} day' + ('s' if over != 1 else '') if over else ''}: {_said(day, today)}."
    m = _WHAT_DAY.match(text)
    said = next((g for g in m.groups() if g), "") if m else ""
    day = _the_day(said, today) if said else None
    if day and said.lower().removeprefix("next ").removeprefix("this ") == f"{day:%A}".lower():
        return f"{_said(day, today)}."   # not "Friday is Friday 1 January"
    return f"{said[0].upper()}{said[1:]} is {_said(day, today)}." if day else None


def _until(text: str, today: date) -> str | None:
    m = _UNTIL.match(text)
    day = _the_day(m.group("when"), today) if m else None
    if day is None:
        return None
    days = (day - today).days
    if days < 0:
        return None
    if days == 0:
        return "That's today."
    weeks = f" ({days // 7} week{'s' if days // 7 != 1 else ''}{f' and {days % 7} day' + ('s' if days % 7 != 1 else '') if days % 7 else ''})" if days >= 14 else ""
    return f"{days} day{'s' if days != 1 else ''}{weeks}: {_said(day, today)}."


def chance(text: str) -> str | None:
    """A coin, dice or a number (4.91.0): a model's "random" pick is nearly always the same one."""
    pick = random.SystemRandom()
    text = text.strip(" ?.!").lower()
    if re.fullmatch(r"(?:flip|toss) a coin|heads or tails", text):
        return pick.choice(("Heads.", "Tails."))
    if m := re.fullmatch(r"roll (?:a |the |some )?(?:(\d|two) )?(?:dice|die)", text):
        n = {"two": 2}.get(m.group(1) or "", int(m.group(1)) if (m.group(1) or "").isdigit() else 1)
        rolls = [pick.randint(1, 6) for _ in range(max(1, n))]
        return f"{rolls[0]}." if len(rolls) == 1 else f"{', '.join(map(str, rolls[:-1]))} and {rolls[-1]}: {sum(rolls)}."
    if m := re.fullmatch(r"(?:pick|choose|give me|think of) a (?:random )?number (?:between|from) (\d{1,9}) (?:and|to) (\d{1,9})", text):
        low, high = sorted((int(m.group(1)), int(m.group(2))))
        return f"{pick.randint(low, high)}."
    return None


def clock_left(text: str, now: datetime) -> str | None:
    """"How long until 5pm?" (4.91.0): the next one."""
    m = re.fullmatch(r"how (?:long|many (?:hours|minutes))(?: is it)? (?:until|till|to|before) (?:(\d{1,2})(?:[:.](\d\d))? ?([ap])\.?m\.?|(midday|noon|midnight))", text.strip(" ?"), re.I)
    if m is None or m.group(1) and not 1 <= int(m.group(1)) <= 12:
        return None
    hour = (0 if m.group(4).lower() == "midnight" else 12) if m.group(4) else int(m.group(1)) % 12 + (12 if m.group(3).lower() == "p" else 0)
    minute = int(m.group(2) or 0)
    if minute > 59:
        return None
    then = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    then = then if then > now else then + timedelta(days=1)
    left = math.ceil((then - now).total_seconds() / 60)
    said = [f"{n} {w}{'' if n == 1 else 's'}" for n, w in ((left // 60, "hour"), (left % 60, "minute")) if n]
    return f"{' and '.join(said)}."


def answer(text: str, today: date) -> str | None:
    """`text` as app/cortex/spoken.py's `tidy` leaves it."""
    asked = text.strip()
    text = _ASK.sub("", asked).strip(" ?=")
    text = re.sub(r"(?<![\d.,$])(\d[\d,]*(?:\.\d+)?) (?:dollars|bucks)\b", r"$\1", text, flags=re.I)   # NEXT_VERSION: "split 86 dollars between 4" is $21.50
    if m := re.fullmatch(rf"add (?:up )?(\$?{_N}(?:(?:,| and|, and|,? \+) \$?{_N})+)", text, re.I):
        text = re.sub(r",? and |, (?=\$?\d)", " + ", m.group(1))
    if text == asked and re.fullmatch(r"[\d.,]+-[\d.,-]+", text):   # "2026-2027" is a range
        return None
    try:
        if (found := _dates(asked.strip(" ?"), today)) is not None:
            return found
    except ValueError:   # 31 February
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
        if m := _ROOT.match(text):
            n, which = _num(m.group("n") or m.group("n2")), (m.group("which") or m.group("which2")).lower()
            if which in ("square", "cube") and n < 0:
                return None
            value = {"square": math.sqrt, "cube": lambda x: round(x ** (1 / 3), 9), "squared": lambda x: x * x, "cubed": lambda x: x ** 3}[which](n)
            return f"{text[0].upper()}{text[1:]} is {_show(value)}."
        if (m := _SPLIT.match(text)) and m.group("by") and int(m.group("by")) > 0:
            return f"${_num(m.group('n')) / int(m.group('by')):,.2f} each." if m.group("money") or "." in m.group("n") else f"{_show(_num(m.group('n')) / int(m.group('by')))} each."
        if m := _TIP.match(text):
            tip = round(_num(m.group("p")) * _num(m.group("n")) / 100, 2)
            return f"${tip:,.2f}, so ${tip + _num(m.group('n')):,.2f} in all."
        if (found := _convert(text) or _until(text, today)) is not None:
            return found
        found = _sum(text)
        if found and "$" not in found and re.fullmatch(r"\d+\.\d\d(?: *[+-] *\d+\.\d\d)+", text) and re.search(r"\.\d$", found):
            found += "0"   # 12.50 + 7.30 is 19.80
        return f"{text} is {found}." if found else None
    except (ValueError, ZeroDivisionError, OverflowError, SyntaxError, RecursionError):
        return None


__all__ = ["answer", "chance", "clock_left"]
