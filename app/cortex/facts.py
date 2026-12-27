"""Small facts, worked out or looked up rather than guessed (4.104.0).

The week's number, the moon, money in another currency, and who people are: "what week is it?", "when's the next full moon?",
"how much is 50 US dollars?", "Sam's birthday is 3 March 1990", "Sam is my brother", "how old is Sam?".
"""

from __future__ import annotations

import math
import re
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _day, _Miss, _now, _rows, _rx

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan

# ---- the week ----

_WEEK = _rx(r"what week(?: number)?(?: of the year)? (?:is (?:it|this)|are we in|are we up to)(?: now)?|what(?:'s| is) the week number|which week (?:is (?:it|this)|are we in)")


def _week(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say() -> str:
        today = _now(siris).date()
        monday = today - timedelta(days=today.weekday())
        sunday = monday + timedelta(days=6)
        start = f"{monday:%-d %B}" if monday.month != sunday.month else f"{monday.day}"
        return f"Week {today.isocalendar().week}: Monday {start} to Sunday {sunday:%-d %B}."

    return Instant([], say)


# ---- the moon ----

_MOON = _rx(r"(?:what(?:'s| is) the moon (?:like |doing |phase )?(?:tonight|today|now|at the moment|like)?|what (?:phase|stage) (?:is the moon|of the moon is it)(?: in)?(?: (?:tonight|today|now))?|what(?:'s| is) the (?:moon phase|phase of the moon)(?: (?:tonight|today|now))?|is (?:it|there) a (?P<is>full|new) moon(?: (?:tonight|today))?|is the moon (?P<is2>full|new)(?: (?:tonight|today))?)")
_NEXT_MOON = _rx(r"when(?:'s| is) (?:the )?(?:next )?(?P<k>full|new) moon|how long (?:until|till) the (?:next )?(?P<k2>full|new) moon")


def _phase_time(k: float) -> datetime:
    """The moment of the new moon numbered `k` (0 was 6 January 2000), or the full moon at k + 0.5: Meeus, Astronomical
    Algorithms, chapter 49, with its main terms (good to a few minutes)."""
    t = k / 1236.85
    jde = 2451550.09766 + 29.530588861 * k + 0.00015437 * t * t
    e = 1 - 0.002516 * t - 0.0000074 * t * t
    sun = math.radians(2.5534 + 29.10535670 * k)
    moon = math.radians(201.5643 + 385.81693528 * k + 0.0107582 * t * t)
    f = math.radians(160.7108 + 390.67050284 * k - 0.0016118 * t * t)
    node = math.radians(124.7746 - 1.56375588 * k)
    full = abs(k % 1 - 0.5) < 0.1
    a, b, c, d = (-0.40614, 0.17302, 0.01614, 0.01043) if full else (-0.40720, 0.17241, 0.01608, 0.01039)
    jde += a * math.sin(moon) + b * e * math.sin(sun) + c * math.sin(2 * moon) + d * math.sin(2 * f)
    jde += 0.0073 * e * math.sin(moon - sun) - 0.0051 * e * math.sin(moon + sun) + 0.0021 * e * e * math.sin(2 * sun) - 0.0011 * math.sin(moon - 2 * f) - 0.00017 * math.sin(node)
    return datetime(2000, 1, 1, 12, tzinfo=UTC) + timedelta(days=jde - 2451545.0, seconds=-70)   # 70: from dynamical time


def _moons(now: datetime, half: float) -> tuple[datetime, datetime]:
    """The last and the next new (0) or full (0.5) moon."""
    k = math.floor((now - datetime(2000, 1, 6, 18, 14, tzinfo=UTC)).total_seconds() / 86400 / 29.530588861) - 1 + half
    times = [_phase_time(k + i) for i in range(5)]
    return max(t for t in times if t <= now), min(t for t in times if t > now)


def _next_moon(siris: "SirisAI", m: re.Match[str]) -> Instant:
    kind = (m.group("k") or m.group("k2")).lower()

    def say() -> str:
        now = _now(siris)
        at, today = _moons(now, 0.5 if kind == "full" else 0.0)[1].astimezone(now.tzinfo), now.date()
        far = f", {at:%A %-d %B}, in {(at.date() - today).days} days" if (at.date() - today).days > 6 else f", {at:%-d %B}" if (at.date() - today).days > 1 else ""
        return f"The next {kind} moon is {_day(at.date(), today)}{far}." if not far.startswith(f", {at:%A}") else f"The next {kind} moon is {at:%A %-d %B}, in {(at.date() - today).days} days."

    return Instant([], say)


def _moon(siris: "SirisAI", m: re.Match[str]) -> Instant:
    asked = (m.group("is") or m.group("is2") or "").lower()

    def say() -> str:
        now = _now(siris)
        today = now.date()
        for half, kind in ((0.5, "full"), (0.0, "new")):
            for at in _moons(now, half):
                if at.astimezone(now.tzinfo).date() == today:
                    return f"{'Yes, it' if asked == kind else 'It'}'s a {kind} moon today."
        new, coming = _moons(now, 0.0)
        full = _moons(now, 0.5)[1].astimezone(now.tzinfo)
        age = (now - new) / (coming - new)
        lit = round(50 * (1 - math.cos(2 * math.pi * age)))
        name = "a thin new crescent" if age < 0.2 else "about half, and growing" if age < 0.3 else "more than half, and growing" if age < 0.5 else "more than half, and shrinking" if age < 0.7 else "about half, and shrinking" if age < 0.8 else "a thin old crescent"
        then = f"full {_day(full.date(), today)}" if (full.date() - today).days <= 6 else f"full on {full:%-d %B}"
        if asked == "new":
            new_on = coming.astimezone(now.tzinfo)
            return f"No, the next new moon is on {new_on:%A %-d %B}."
        return f"{'No, it' if asked else 'It'}'s {name}: {lit}% lit. It's {then}."

    return Instant([], say)


# ---- money ----

# The plain "dollars" and "pounds" are left to be settled by what they're turned into.
_CODES = {
    "AUD": "australian dollars?|aussie dollars?|aud|au ?\\$", "USD": "u\\.?s\\.? dollars?|american dollars?|usd|us ?\\$|us bucks", "NZD": "(?:new zealand|nz|kiwi) dollars?|nzd|nz ?\\$",
    "CAD": "canadian dollars?|cad", "SGD": "singapore(?:an)? dollars?|sgd", "HKD": "hong kong dollars?|hkd", "GBP": "british pounds?|pounds? sterling|quid|gbp|\u00a3", "EUR": "euros?|eur|\u20ac",
    "JPY": "(?:japanese )?yen|jpy|\u00a5", "CNY": "(?:chinese )?yuan|renminbi|rmb|cny", "INR": "(?:indian )?rupees?|inr", "THB": "(?:thai )?baht|thb", "IDR": "(?:indonesian )?rupiah|idr", "KRW": "(?:korean )?won|krw",
    "CHF": "swiss francs?|chf", "SEK": "swedish kron(?:a|or)|sek", "NOK": "norwegian kroner?|nok", "DKK": "danish kroner?|dkk", "ZAR": "(?:south african )?rand|zar", "PHP": "philippine pesos?|php", "MYR": "(?:malaysian )?ringgit|myr",
    "MXN": "mexican pesos?|mxn", "BRL": "brazilian rea(?:l|is)|brl", "TRY": "turkish lira|try",
}
_NAMES = {"AUD": "Australian dollars", "USD": "US dollars", "NZD": "New Zealand dollars", "CAD": "Canadian dollars", "SGD": "Singapore dollars", "HKD": "Hong Kong dollars", "GBP": "pounds", "EUR": "euros", "JPY": "yen",
          "CNY": "yuan", "INR": "rupees", "THB": "baht", "IDR": "rupiah", "KRW": "won", "CHF": "Swiss francs", "SEK": "Swedish kronor", "NOK": "Norwegian kroner", "DKK": "Danish kroner", "ZAR": "rand", "PHP": "Philippine pesos",
          "MYR": "ringgit", "MXN": "Mexican pesos", "BRL": "reais", "TRY": "Turkish lira"}
_ANY = "|".join(f"(?:{words})" for words in _CODES.values()) + "|dollars?|bucks|pounds?"
_N = r"\d[\d,]*(?:\.\d+)?"
_CONVERT = _rx(rf"(?:how much (?:is|are|would)|what(?:'s| is| are)|convert|change)? ?(?:(?P<s>[$\u00a3\u20ac\u00a5]) ?)?(?P<n>{_N}|a|one)(?P<k> ?k| thousand| million)? ?(?P<a>{_ANY})?(?: (?:worth|be))? ?(?:(?:in|to|into|as|in to) (?P<b>{_ANY}))?")
_RATE = _rx(rf"what(?:'s| is) (?:the )?(?:current )?(?:exchange|conversion) rate (?:for|of|on|from|between|to) (?:the )?(?P<a>{_ANY})(?: (?:to|and|in|against) (?:the )?(?P<b>{_ANY}))?|(?:how much|what)(?:'s| is) the (?P<a2>{_ANY}) (?:worth|at|doing)(?: (?:now|today|at the moment|right now))?(?: in (?P<b2>{_ANY}))?")


def _code(said: str | None) -> str | None:
    if not said:
        return None
    return next((code for code, words in _CODES.items() if re.fullmatch(words, said.strip(), re.I)), None)


def _pair(siris: "SirisAI", one: str | None, other: str | None) -> tuple[str, str] | None:
    """The two currencies. Plain dollars are the ones at home, unless that's both of them: then they're American."""
    home = siris.settings.home_currency.strip().upper()
    plain = re.compile(r"(?:dollars?|bucks)", re.I)

    def settled(said: str | None) -> str | None:
        return _code(said) or (home if said and plain.fullmatch(said.strip()) and home in ("AUD", "USD", "NZD", "CAD", "SGD", "HKD") else "GBP" if said and re.fullmatch(r"pounds?", said.strip(), re.I) else None)

    a, b = settled(one), settled(other) if other else home
    if a is None or b is None or a == b:
        return None
    return a, b


def _amount(value: float, code: str) -> str:
    if value == 1:
        return f"1 {'Brazilian real' if code == 'BRL' else _NAMES.get(code, code).removesuffix('s')}"
    whole = code in ("JPY", "KRW", "IDR") or value == round(value)
    return f"{value:,.0f} {_NAMES.get(code, code)}" if whole else f"{value:,.2f} {_NAMES.get(code, code)}"


def _converted(siris: "SirisAI", number: float, pair: tuple[str, str]) -> Instant:
    def say(found: Any) -> str:
        if found is None:
            return "I couldn't get today's exchange rates, and I'd rather not guess."
        on = ""
        if found.get("date"):
            day, today = date.fromisoformat(found["date"]), _now(siris).date()
            on = f", at the rate from {_day(day, today) if (today - day).days < 7 else f'{day:%-d %B}'}" if day != today else ", at today's rate"
        result = float(found["result"]) if found["result"] >= 0.1 else float(found["amount"]) * float(found["rate"])
        said = _amount(result, pair[1]) if result >= 0.1 else f"{result:.3g} {_NAMES.get(pair[1], pair[1])}"
        return f"{_amount(number, pair[0])} is about {said}{on}."

    return Instant([("currency_convert", {"amount": number, "from_currency": pair[0], "to_currency": pair[1]})], say, optional=True)


def _convert(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    sign = {"\u00a3": "GBP", "\u20ac": "EUR", "\u00a5": "JPY", "$": "dollars"}.get(m.group("s") or "")
    one, other = m.group("a") or sign, m.group("b")
    if one is None or not other and re.fullmatch(r"dollars?|bucks|pounds?", one.strip(), re.I) and not (sign and sign != "dollars"):
        return None   # "what's 30 pounds?" is a weight as likely as not
    pair = _pair(siris, one, other)
    if pair is None:
        return None
    said = m.group("n").lower()
    number = 1.0 if said in ("a", "one") else float(said.replace(",", ""))
    number *= {"k": 1000, "thousand": 1000, "million": 1_000_000}.get((m.group("k") or "").strip().lower(), 1)
    return _converted(siris, number, pair)


def _rate(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    pair = _pair(siris, m.group("a") or m.group("a2"), m.group("b") or m.group("b2"))
    if pair is None:
        return None
    return _converted(siris, 10000.0 if pair[0] in ("IDR", "KRW") else 100.0 if pair[0] in ("JPY", "INR", "THB", "PHP") else 1.0, pair)


# ---- people ----

_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
_NAME = r"[a-z](?:[a-z'\-]*[a-z])(?: [a-z](?:[a-z'\-]*[a-z]))?"
_MONTH = "|".join(f"{m[:3]}(?:{m[3:]})?" if m != "may" else "may" for m in _MONTHS)
_BORN = _rx(rf"(?:remember (?:that )?|note (?:that )?|don't forget (?:that )?)?(?P<n>{_NAME}?)(?:(?:'s|'|\u2019s|\u2019) (?:birthday|bday)(?:'s| is|:)?(?: on)?| was born(?: on)?) (?:the )?(?:(?P<d>\d{{1,2}})(?:st|nd|rd|th)?(?: of)? (?P<m>{_MONTH})|(?P<m2>{_MONTH}) (?:the )?(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?)(?:,? (?P<y>(?:19|20)\d\d))?")
_KIN = (r"(?:(?:step|half)[- ]?)?(?:brother|sister|mum|mother|dad|father|son|daughter)(?:[- ]in[- ]law)?|wife|husband|partner|girlfriend|boyfriend|fiancee?|cousin|aunt(?:y|ie)?|uncle|nephew|niece|grandma|grandmother|nan|nanna|grandpa|grandfather|pop"
        r"|(?:best )?(?:friend|mate)|boss|manager|neighbour|housemate|flatmate|roommate|dentist|doctor|physio|accountant|mechanic|hairdresser|barber|landlord|coach|trainer|colleague")
_IS_MY = _rx(rf"(?:remember (?:that )?|note (?:that )?)?(?P<n>{_NAME}?)(?:'s| is) my (?P<r>{_KIN})")
_MY_IS = _rx(rf"(?:remember (?:that )?|note (?:that )?)?my (?P<r>{_KIN})(?:'s name is|(?:'s| is) called|'s called| is named) (?P<n>{_NAME})")
_HOW_OLD = _rx(rf"how old(?:'s| is| will)? (?P<n>{_NAME}?)(?: (?:be|turning|turn|now|going to be)(?: .*)?)?|what age is (?P<n2>{_NAME})")
_WHO = _rx(rf"who(?:'s| is) (?P<n>{_NAME})")
_WHO_MY = _rx(rf"(?:who(?:'s| is)|what(?:'s| is)) my (?P<r>{_KIN})(?:'s name)?")
_NOT_A_NAME = frozenset("it he she they that this who what where there here my your his her our their the a an today tomorrow yesterday everyone someone nobody monday tuesday wednesday thursday friday saturday sunday i we you home".split())


def _person_named(said: str) -> str | None:
    words = [w for w in said.strip().split() if w]
    if not words or any(w.lower() in _NOT_A_NAME for w in words):
        return None
    return " ".join(w if any(c.isupper() for c in w) else w[0].upper() + w[1:] for w in words)


def command(siris: "SirisAI", text: str) -> "QuickPlan | None":
    """Someone's birthday, or who they are to you, for app/cortex/quick.py."""
    from app.cortex.quick import QuickPlan

    if siris.tools.get("people_remember") is None:
        return None
    m = _BORN.match(text)
    if m is not None:
        name = _person_named(m.group("n"))
        month = next(i for i, full in enumerate(_MONTHS, 1) if full.startswith((m.group("m") or m.group("m2")).lower()))
        day = int(m.group("d") or m.group("d2"))
        year = int(m.group("y")) if m.group("y") else None
        try:
            on = date(year or 2000, month, day)
        except ValueError:
            return None
        if name is None or year and on > _now(siris).date():
            return None
        return QuickPlan("people_remember", {"name": name, "birthday": on.isoformat() if year else f"{month:02d}-{day:02d}"}, f"Got it: {name}'s birthday is {on:%-d %B}{f' {year}' if year else ''}. I'll remind you when it's coming up.")
    m = _IS_MY.match(text) or _MY_IS.match(text)
    name = _person_named(m.group("n")) if m is not None else None
    if m is None or name is None:
        return None
    return QuickPlan("people_remember", {"name": name, "relation": m.group("r").lower()}, f"Got it, {name} is your {m.group('r').lower()}.")


def _known(siris: "SirisAI", name: str) -> dict[str, Any] | None:
    from app.people import service

    first = name.lower().split()[0]
    found = [p for p in service.everyone(siris) if p["name"].lower() == name.lower()] or [p for p in service.everyone(siris) if p["name"].lower().split()[0] == first and (" " not in name.strip())]
    return found[0] if len(found) == 1 else None


def _how_old(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    person = _known(siris, m.group("n") or m.group("n2")) if siris.tools.get("people_upcoming") is not None else None
    if person is None or not person.get("birthday"):
        return None
    name = person["name"]

    def say(found: Any) -> str:
        row = next((p for p in _rows(found) if p["name"] == name), None)
        if row is None:
            raise _Miss
        if row.get("turning") is None:
            return f"I know {name}'s birthday, but not the year. Tell me: \"{name}'s birthday is 3 March 1990\"."
        on, days = date.fromisoformat(row["next_birthday"]), int(row["days_to_birthday"])
        if days == 0:
            return f"{name} is {row['turning']} today."
        return f"{name} is {row['turning'] - 1}, and turns {row['turning']} {_day(on, _now(siris).date()) if days < 7 else f'on {on:%-d %B}'}."

    return Instant([("people_upcoming", {"name": name})], say)


def _who(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    person = _known(siris, m.group("n")) if siris.tools.get("people_upcoming") is not None else None
    if person is None or not person.get("relation"):
        return None
    name = person["name"]

    def say(found: Any) -> str:
        row = next((p for p in _rows(found) if p["name"] == name), None)
        if row is None or not row.get("relation"):
            raise _Miss
        on = date.fromisoformat(row["next_birthday"]) if row.get("next_birthday") else None
        return f"{name} is your {row['relation']}." + (f" Birthday: {on:%-d %B}." if on else "") + (f" {str(row['notes']).rstrip('.')}." if row.get("notes") else "")

    return Instant([("people_upcoming", {"name": name})], say)


def _who_my(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.people import service

    if siris.tools.get("people_upcoming") is None:
        return None
    wanted = m.group("r").lower()
    names = [p["name"] for p in service.everyone(siris) if str(p.get("relation") or "").lower() == wanted]
    if not names:
        return None
    from app.cortex.instant import _join

    return Instant([("people_upcoming", {"name": names[0]})], lambda _: f"{_join(names)}.")


SHAPES = [("week", _WEEK, _week), ("moon", _MOON, _moon), ("next moon", _NEXT_MOON, _next_moon), ("rate", _RATE, _rate), ("money", _CONVERT, _convert), ("how old", _HOW_OLD, _how_old), ("who my", _WHO_MY, _who_my), ("who", _WHO, _who)]

__all__ = ["SHAPES", "command"]
