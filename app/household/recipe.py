"""Reading a recipe off a web page (NEXT_VERSION).

Recipe sites describe each recipe for search engines, as schema.org data in the page: its name, ingredients, steps, how
long and for how many. That's read as it is, so nothing is made up and no model is needed. A page without it isn't
guessed at. Everything read is someone else's text: tidied, cut to length, and only ever read out.

Also what a cook needs done to it: the amounts for more or fewer people, Fahrenheit in Celsius and ounces in grams, how
long a step says it takes, and what an ingredient is called on a shopping list.
"""

from __future__ import annotations

import html
import json
import re
from fractions import Fraction
from typing import Any
from urllib.parse import urlparse

MOST_INGREDIENTS, MOST_STEPS = 60, 60
_BLOCKS = re.compile(r"<script[^>]+type\s*=\s*[\"']?application/ld\+json[^>]*>(.*?)</script>", re.S | re.I)
_TAGS = re.compile(r"<[^>]*>")


def _text(value: Any, most: int = 6000) -> str:
    if isinstance(value, list):
        value = next((v for v in value if v), "")
    if isinstance(value, dict):
        value = value.get("text") or value.get("name") or ""
    # A site's own data is often escaped twice, and breaks lines with tags.
    text = _TAGS.sub(" ", html.unescape(html.unescape(str(value or ""))))
    return " ".join(text.replace("\u00a0", " ").split())[:most].strip()


def _parsed(block: str) -> Any:
    body = re.sub(r"^\s*(?:<!--|(?:/[/*]\s*)?<!\[CDATA\[(?:\s*\*/)?)|(?:-->|(?:/[/*]\s*)?\]\]>(?:\s*\*/)?)\s*$", "", block.strip())
    for text in (body, html.unescape(body), re.sub(r",\s*([}\]])", r"\1", body)):
        try:
            return json.loads(text, strict=False)   # real pages have line breaks inside their strings
        except ValueError:
            continue
    return None


def _is_recipe(node: dict[str, Any]) -> bool:
    kind = node.get("@type")
    return any(str(k).rpartition("/")[2].rpartition(":")[2].lower() == "recipe" for k in (kind if isinstance(kind, list) else [kind]))


def _nodes(found: Any, depth: int = 0) -> list[dict[str, Any]]:
    """Every recipe in it, wherever the site put it."""
    if depth > 8:
        return []
    if isinstance(found, list):
        return [n for f in found for n in _nodes(f, depth + 1)]
    if not isinstance(found, dict):
        return []
    mine = [found] if _is_recipe(found) and (found.get("recipeIngredient") or found.get("ingredients") or found.get("recipeInstructions")) else []
    return mine + [n for v in found.values() if isinstance(v, (dict, list)) for n in _nodes(v, depth + 1)]


def _lines(value: Any) -> list[str]:
    """Steps or ingredients that came as one piece of text."""
    text = html.unescape(html.unescape(str(value)))
    text = re.sub(r"</(?:p|li|div|h\d)>|<br\s*/?>|<li[^>]*>", "\n", text, flags=re.I)
    return [t for t in (_text(line) for line in re.split(r"[\r\n]+", text)) if t]


def _steps(value: Any, depth: int = 0) -> list[str]:
    if depth > 5 or not value:
        return []
    if isinstance(value, str):
        return _lines(value)
    if isinstance(value, list):
        return [s for v in value for s in _steps(v, depth + 1)]
    if not isinstance(value, dict):
        return []
    if inner := value.get("itemListElement") or value.get("steps"):
        return _steps(inner, depth + 1)
    if isinstance(value.get("item"), dict):
        return _steps(value["item"], depth + 1)
    text, name = _text(value.get("text") or value.get("description")), _text(value.get("name"))
    if not text:
        return [name] if name else []
    return _lines(value.get("text") or value.get("description"))


EACH = 320   # characters: more than that at once can't be followed by ear


def _by_ear(step: str) -> list[str]:
    """A step as long as a page, in pieces of a few sentences."""
    if len(step) <= EACH:
        return [step]
    out = [""]
    for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z\d])", step):
        if out[-1] and len(out[-1]) + len(sentence) > EACH:
            out.append("")
        out[-1] = f"{out[-1]} {sentence}".strip()
    return [s[:900] for s in out if s]


_STEP_NUMBER = re.compile(r"^(?:step\s*)?\d{1,2}\s*[.):\-]\s*(?=\D)|^step\s*\d{1,2}\s*", re.I)


def _minutes(value: Any) -> int | None:
    m = re.fullmatch(r"-?P(?:(\d+(?:\.\d+)?)D)?(?:T(?:(\d+(?:\.\d+)?)H)?(?:(\d+(?:\.\d+)?)M)?(?:(\d+(?:\.\d+)?)S)?)?", str(value or "").strip().upper())
    if m is None:
        return None
    d, h, mins, s = (float(g or 0) for g in m.groups())
    total = round(d * 1440 + h * 60 + mins + s / 60)
    return total if 0 < total <= 60 * 72 else None


def _serves(value: Any) -> int | None:
    """How many people, only when it says people: "24" biscuits or "1 loaf" isn't."""
    for v in value if isinstance(value, list) else [value]:
        text = _text(v)
        m = re.search(r"\b(\d{1,2})\b", text)
        if m and 1 <= int(m.group(1)) <= 40 and (re.fullmatch(r"\d{1,2}(?:\s*(?:-|to)\s*\d{1,2})?", text) or re.search(r"serv|people|person|portion", text, re.I)):
            return int(m.group(1))
    return None


def _amounts_hold(raw: Any, ingredients: list[str]) -> bool:
    """Whether its amounts can be believed. Some pages leave them out ("flour, butter, sugar"), and one had cut its list
    at every full stop, so that "1.5 tsp salt" was "5 tsp salt": another page is better than a wrong amount."""
    if len(ingredients) >= 3 and not any(re.search(rf"\d|[{''.join(_VULGAR)}]|半|一", i) for i in ingredients) or len(ingredients) == 1 and "," in ingredients[0]:
        return False
    rows = [r for r in raw if isinstance(r, str)] if isinstance(raw, list) else []
    return not (len(rows) > 1 and any("\n" in r.strip() for r in rows) and sum(bool(re.match(r"(?:5|25|75) ", r.strip())) for r in rows[1:]) >= 2)


def read(page: str, url: str = "") -> dict[str, Any] | None:
    """{name, url, site, ingredients, steps, serves, minutes}, or None when the page has no whole recipe in it."""
    nodes = [n for block in _BLOCKS.findall(page) for n in _nodes(_parsed(block))]
    best: dict[str, Any] | None = None
    for node in nodes:
        raw = node.get("recipeIngredient") or node.get("ingredients") or []
        ingredients = [t for r in (raw if isinstance(raw, list) else [raw]) for t in (_lines(r) if isinstance(r, str) else [_text(r)]) if t]
        steps = [s for s in (_STEP_NUMBER.sub("", s).strip() for s in _steps(node.get("recipeInstructions"))) if len(s) > 2]
        # Some sites say each step twice, as its name and its text.
        steps = [part for i, s in enumerate(steps) if i == 0 or s != steps[i - 1] for part in _by_ear(s)]
        if not ingredients or not steps or not _amounts_hold(raw, ingredients):
            continue
        total = _minutes(node.get("totalTime")) or ((_minutes(node.get("prepTime")) or 0) + (_minutes(node.get("cookTime")) or 0)) or None
        found = {"name": _text(node.get("name"), 120) or "Recipe", "url": url, "site": (urlparse(url).hostname or "").removeprefix("www."),
                 "ingredients": [i[:200] for i in ingredients][:MOST_INGREDIENTS], "steps": steps[:MOST_STEPS],
                 "serves": _serves(node.get("recipeYield") or node.get("yield")), "minutes": total}
        if best is None or len(found["steps"]) + len(found["ingredients"]) > len(best["steps"]) + len(best["ingredients"]):
            best = found
    return best


# ---- amounts ----

_VULGAR = {"¼": "1/4", "½": "1/2", "¾": "3/4", "⅓": "1/3", "⅔": "2/3", "⅛": "1/8", "⅜": "3/8", "⅝": "5/8", "⅞": "7/8", "⅕": "1/5", "⅙": "1/6"}
_NUMBER = r"(?:\d+\s+\d+/\d+|\d+/\d+|\d+(?:\.\d+)?)"
_AMOUNT = re.compile(rf"(?<![\w/.])(?P<a>{_NUMBER})(?P<to>\s*(?:-|–|to)\s*(?P<b>{_NUMBER}))?(?P<gap>\s*)(?P<unit>[a-zA-Z]*)")
_WEIGHED = frozenset("g gram grams kg ml millilitre millilitres milliliters l litre litres liter liters cm mm".split())


def plain(line: str) -> str:
    """Its fractions as figures: "1½ cups" is "1 1/2 cups"."""
    for sign, figures in _VULGAR.items():
        line = re.sub(rf"(\d)\s*{sign}", rf"\1 {figures}", line).replace(sign, figures)
    line = re.sub(r"(?<=\d)\s*⁄\s*(?=\d)", "/", line)
    line = re.sub(r"(?<![\d.,])(\d{1,2}),(\d)(?=\s)", r"\1.\2", line)   # "1,5 El" is one and a half
    if re.search(r"\(\s*\(", line):   # one site in ten writes "((sifted))"
        line = re.sub(r"\)(?:\s*\))+", ")", re.sub(r"\((?:\s*\()+\s*", "(", line))
    return re.sub(r"(?<![\d.])(\d+)\.0+(?=\s|$)", r"\1", line)


def _value(text: str) -> Fraction:
    return sum((Fraction(p) for p in text.split()), Fraction(0))


def _shown(value: Fraction, weighed: bool) -> str:
    if weighed or value >= 20:
        n = float(value)
        return f"{round(n)}" if n >= 10 or n == round(n) else f"{n:.1f}".rstrip("0").rstrip(".")
    whole = int(value)
    near = min((Fraction(0), Fraction(1, 4), Fraction(1, 3), Fraction(1, 2), Fraction(2, 3), Fraction(3, 4), Fraction(1)), key=lambda f: abs(f - (value - whole)))
    if whole == 0 and near == 0:
        near = Fraction(1, 8) if value < Fraction(3, 16) else Fraction(1, 4)
    if near == 1:
        whole, near = whole + 1, Fraction(0)
    return " ".join(p for p in (str(whole) if whole else "", f"{near.numerator}/{near.denominator}" if near else "") if p)


def scaled(line: str, by: Fraction) -> str:
    """The line for more or fewer people. Only its amounts change: the first, and what follows it in brackets or after a
    slash or a plus ("1 cup (150 g)"), never a size ("2 x 400 g tins" is more tins, not bigger ones)."""
    line = plain(line)
    if by == 1:
        return line
    first = _AMOUNT.search(line)
    if first is None or first.start() > 12:
        return line
    tins = re.match(r"\s*(?:x|×)\s*\d", line[first.end("a"):]) or re.match(rf"\s*\(?\s*{_NUMBER}[ -]*(?:g|kg|ml|l|oz|ounces?|grams?)\b\)?[ -]*(?:tins?|cans?|packets?|packs?|jars?|tubs?|blocks?|bottles?|pkg|packages?|fillets?|steaks?|sticks?)", line[first.end("a"):], re.I)

    def change(m: re.Match[str]) -> str:
        if m.start() != first.start():
            before = line[first.end():m.start()]
            if tins or not re.search(r"(?:[(/+]|\bplus|\bor)\s*$", before) or not m.group("unit"):
                return m.group(0)
        weighed = m.group("unit").lower() in _WEIGHED
        out = _shown(_value(m.group("a")) * by, weighed)
        if m.group("b"):
            out += f"-{_shown(_value(m.group('b')) * by, weighed)}"
        unit = m.group("unit")
        most = _value(m.group("b") or m.group("a")) * by
        if unit.lower() in ("cups", "teaspoons", "tablespoons", "cloves", "cans", "tins", "slices") and most <= 1:
            unit = unit[:-1]
        elif unit.lower() in ("cup", "teaspoon", "tablespoon", "clove", "can", "tin", "slice") and most > 1:
            unit += "s"
        return f"{out}{m.group('gap')}{unit}"

    return _AMOUNT.sub(change, line)


_F = re.compile(r"(?P<n>\d{3})\s*(?:°|º|degrees?|deg\.?)?\s*(?:F\b|Fahrenheit)", re.I)
_OZ = re.compile(rf"(?P<n>{_NUMBER})(?P<gap>[ -]?)(?P<u>oz\b\.?|ounces?|lbs?\b\.?|pounds?)", re.I)


def metric(text: str) -> str:
    """Fahrenheit and ounces with what they are here, unless the recipe has said."""
    text = plain(text)
    if not re.search(r"\d\s*(?:°|º|degrees?)?\s*C\b|celsius", text):
        text = _F.sub(lambda m: f"{m.group(0)} ({round((int(m.group('n')) - 32) / 1.8 / 5) * 5}°C)", text)
    if not re.search(r"\d\s*(?:k?g|grams?|ml)\b", text, re.I) and not re.search(r"fl(?:uid)?\.? ?oz|fluid ounce", text, re.I):
        def grams(m: re.Match[str]) -> str:
            g = float(_value(m.group("n"))) * (28.35 if m.group("u").lower().startswith("o") else 453.6)
            return f"{m.group(0)} ({f'{g / 1000:.1f} kg' if g >= 1000 else f'{round(g / 5) * 5 or round(g)} g'})"

        text = _OZ.sub(grams, text)
    return text


# ---- how long a step takes ----

_TIME = re.compile(rf"(?P<a>{_NUMBER})(?:\s*(?:-|–|to|or)\s*(?P<b>{_NUMBER}))?\s*(?:-\s*)?(?P<u>hours?|hrs?|minutes?|mins?|seconds?|secs?)\b(?:\s*(?:and\s*)?(?P<more>\d{{1,2}})\s*(?:minutes?|mins?)\b)?", re.I)
_NOT_A_WAIT = re.compile(r"(?:every|each|per|last|final|after|another way|within|up to)\s*(?:the\s+)?$", re.I)


def waits(step: str) -> list[dict[str, Any]]:
    """The times in a step worth a timer: [{"minutes", "said"}]. "10 to 12 minutes" is 10: it's easier to give it more."""
    step, out = plain(step), []
    for m in _TIME.finditer(step):
        if _NOT_A_WAIT.search(step[:m.start()]):
            continue
        n = float(_value(m.group("a")))
        unit = m.group("u").lower()[0]
        minutes = n * 60 + float(m.group("more") or 0) if unit == "h" else n if unit == "m" else n / 60
        if 0.5 <= minutes <= 24 * 60:
            out.append({"minutes": round(minutes, 2), "said": " ".join(m.group(0).split())})
    return out


# ---- its name on a shopping list ----

_UNITS = (r"(?:cups?|c|tablespoons?|tbsps?|tbs|tb|teaspoons?|tsps?|grams?|g|kgs?|kilograms?|kilos?|ml|mls|millilit(?:re|er)s?|l|lit(?:re|er)s?|oz|ounces?|lbs?|pounds?|pints?|quarts?|fl|fluid|pinch(?:es)?|dash(?:es)?|"
          r"handfuls?|cloves?|sticks?|slices?|tins?|cans?|packets?|packs?|packages?|pkg|jars?|bunch(?:es)?|sprigs?|stalks?|heads?|knobs?|pieces?|rashers?|sheets?|bags?|bottles?|tubs?|punnets?|blocks?|cm|inch(?:es)?|drops?|splash(?:es)?|drizzles?|glugs?)")
_SIZES = r"(?:large|medium|small|big|heaped|level|scant|generous|good|extra|about|approx(?:imately)?\.?|a|an|of|x|×|fresh|freshly|ground|finely|roughly|coarsely|thinly|chopped|diced|sliced|grated|minced|crushed|peeled|cooked|uncooked|softened|melted|cold|warm|room temperature|ripe|heaping|packed|lightly|boneless|skinless|free[- ]range|unsalted|salted|plus|more|few|half|quarter|dried|raw)"
_COLOURS = frozenset("white yellow red green brown black purple orange light dark sweet plain".split())
ALWAYS_IN = frozenset("water salt pepper ice".split())


def food(line: str) -> str:
    """"2 large free-range eggs, lightly beaten" is "eggs"."""
    text = plain(line).lower()
    while (inner := re.sub(r"\([^()]*\)|\[[^\]]*\]", " ", text)) != text:
        text = inner
    for part in re.split(r",|;| - | – |\bfor (?:the |serving|dusting|greasing|frying|garnish)|\bto (?:serve|taste|garnish|decorate|drizzle)|\bplus extra|\bor\b|\bsuch as|\bat room|\bcut into|/ ", text):
        part = re.sub(rf"{_NUMBER}(?:\s*(?:-|–|to)\s*{_NUMBER})?\s*-?\s*", " ", part)
        words = " ".join(re.sub(r"[*/()]", " ", part).split())
        before = None
        while words != before:
            before = words
            words = re.sub(rf"^(?:{_UNITS}|{_SIZES})\b\.?\s*", "", words).strip(" .-–:")
        if words and words not in _COLOURS:   # "boneless, skinless chicken thighs", "white or yellow onion"
            return words[:60].strip()
    return ""


def to_buy(ingredients: list[str]) -> list[str]:
    """What to put on a list: each food once, without what comes out of the tap or is always there."""
    out: dict[str, str] = {}
    for line in ingredients:
        name = food(line)
        words = set(re.findall(r"[a-z]+", name))
        if name and not words <= ALWAYS_IN | {"and", "sea", "black", "white", "table", "kosher", "freshly", "ground", "coarse", "fine", "boiling", "hot", "iced", "cubes", "flakes", "cracked"}:
            out.setdefault(name, name[0].upper() + name[1:])
    return list(out.values())
