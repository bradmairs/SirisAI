"""How SirisAI's own name should sound out loud, distinct from how it's
written. A direct user request: "Siris" read literally comes out wrong on
TTS, but the written name (chat replies, the UI, memory, docs) stays
"Siris"/"SirisAI" -- this only rewrites the text handed to speech
synthesis, right before that one call, never anything actually displayed,
stored, or spoken back into a transcript.

Order matters: "SirisAI" is matched (and replaced) before the bare
"Siris" pattern, so "SirisAI" doesn't first get shortened to "Cyrus" + a
dangling "AI" is deliberately produced instead, which is correct and
readable and would be lost if the two passes ran in the other order.
"""

import re

_SIRISAI_RE = re.compile(r"\bSirisAI\b", re.IGNORECASE)
_SIRIS_RE = re.compile(r"\bSiris\b", re.IGNORECASE)


def for_speech(text: str) -> str:
    text = _SIRISAI_RE.sub("Cyrus AI", text)
    text = _SIRIS_RE.sub("Cyrus", text)
    return measures(text)


# NEXT_VERSION: "1 1/2 tsp" and "350°F (175°C)" were read out as they're written.
_GLYPHS = {"½": "1/2", "¼": "1/4", "¾": "3/4", "⅓": "1/3", "⅔": "2/3", "⅛": "1/8"}
_PARTS = {"1/2": "a half", "1/4": "a quarter", "3/4": "three quarters", "1/3": "a third", "2/3": "two thirds", "1/8": "an eighth"}
_UNITS = {"tsp": "teaspoon", "tsps": "teaspoon", "tbsp": "tablespoon", "tbsps": "tablespoon", "tbs": "tablespoon", "g": "gram", "kg": "kilo", "mg": "milligram", "ml": "mil", "l": "litre", "cm": "centimetre", "mm": "millimetre",
          "km": "kilometre", "oz": "ounce", "lb": "pound", "lbs": "pound", "kwh": "kilowatt hour", "kw": "kilowatt", "w": "watt"}
_MEASURE = r"(?:tsps?|tbsps?|tbs|kg|mg|g|ml|l|cm|mm|km|oz|lbs?|kwh|kw|w)"
_AMOUNT = re.compile(rf"(?<![\w./$])(?P<n>\d+(?:[.,]\d+)?(?: \d/\d)?|\d/\d)(?P<to> ?[-–] ?\d+(?:\.\d+)?)?(?P<gap> ?)(?P<u>{_MEASURE})\b(?!/)(?=[\s,;:)!?.]|$)", re.I)
_FRACTION = re.compile(r"(?<![\w./$])(?:(?P<w>\d+) )?(?P<f>[1-3]/[2348])(?=\s+(?:an? |of |cups?|teaspoons?|tablespoons?|pounds?|ounces?|litres?|kilos?|pints?|onions?|lemons?|limes?|packets?|tins?|cans?|sticks?|inch))", re.I)


def _fraction(m: re.Match[str]) -> str:
    part = _PARTS.get(m.group("f"))
    if part is None:
        return m.group(0)
    return f"{m.group('w')} and {part}" if m.group("w") else part


def _unit(m: re.Match[str]) -> str:
    unit, n = m.group("u"), m.group("n")
    if unit == "G" and not m.group("gap"):   # 5G
        return m.group(0)
    word = _UNITS[unit.lower()]
    one = not m.group("to") and (n in ("1", "1.0") or "/" in n and " " not in n)
    to = f" to {m.group('to').strip(' -–')}" if m.group("to") else ""
    return f"{n}{to} {word}{'' if one else 's'}"


def measures(text: str) -> str:
    """Amounts, the way they're said: "1 and a half teaspoons", "175 degrees"."""
    for glyph, plain in _GLYPHS.items():
        text = re.sub(rf"(?<=\d) ?{glyph}", f" {plain}", text).replace(glyph, plain)
    text = re.sub(r"\d+ ?°F \((\d+) ?°C\)", r"\1 degrees", text)   # the one that's on the oven here
    text = re.sub(r"(\d+) ?°F\b", r"\1 degrees Fahrenheit", text)
    text = re.sub(r"(?<=\d) ?(?:°C\b|°)", " degrees", text)
    text = re.sub(r"(?<=\d) ?km/h\b", " kilometres an hour", text)
    return _FRACTION.sub(_fraction, _AMOUNT.sub(_unit, text))
