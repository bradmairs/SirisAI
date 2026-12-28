"""Small questions that went to the model for no reason (NEXT_VERSION): your own age and birthday, feet and inches, a time in
another city, and picking one of several.
"""

from __future__ import annotations

import random
import re
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo, available_timezones

from app.cortex import sums
from app.cortex.instant import Instant, _clock, _day, _now, _rx

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan

_CITIES = {"new york": "America/New_York", "la": "America/Los_Angeles", "san francisco": "America/Los_Angeles", "seattle": "America/Los_Angeles", "las vegas": "America/Los_Angeles", "boston": "America/New_York", "miami": "America/New_York",
           "washington": "America/New_York", "dallas": "America/Chicago", "houston": "America/Chicago", "canberra": "Australia/Sydney", "geelong": "Australia/Melbourne", "the gold coast": "Australia/Brisbane", "gold coast": "Australia/Brisbane",
           "cairns": "Australia/Brisbane", "queensland": "Australia/Brisbane", "victoria": "Australia/Melbourne", "tasmania": "Australia/Hobart", "wa": "Australia/Perth", "western australia": "Australia/Perth", "south australia": "Australia/Adelaide",
           "new south wales": "Australia/Sydney", "nsw": "Australia/Sydney", "england": "Europe/London", "the uk": "Europe/London", "scotland": "Europe/London", "france": "Europe/Paris", "germany": "Europe/Berlin", "italy": "Europe/Rome",
           "spain": "Europe/Madrid", "japan": "Asia/Tokyo", "bali": "Asia/Makassar", "thailand": "Asia/Bangkok", "india": "Asia/Kolkata", "mumbai": "Asia/Kolkata", "delhi": "Asia/Kolkata", "china": "Asia/Shanghai", "beijing": "Asia/Shanghai",
           "new zealand": "Pacific/Auckland", "wellington": "Pacific/Auckland", "fiji": "Pacific/Fiji", "vietnam": "Asia/Ho_Chi_Minh", "hanoi": "Asia/Ho_Chi_Minh", "ireland": "Europe/Dublin", "greece": "Europe/Athens"}


def zone(place: str) -> ZoneInfo | None:
    place = place.strip().lower()
    if place in _CITIES:
        return ZoneInfo(_CITIES[place])
    hits = [z for z in sorted(available_timezones()) if "/" in z and not z.startswith("Etc/") and z.rsplit("/", 1)[-1].replace("_", " ").lower() == place]
    return ZoneInfo(hits[0]) if hits else None


_AT = r"(?P<h>\d{1,2})(?:[:.](?P<min>\d\d))? ?(?P<half>[ap])\.?m\.?"
_NOON = r"(?P<noon>noon|midday|midnight)"
_THERE = _rx(rf"(?:if|when) it(?:'s| is) (?:{_AT}|{_NOON}) (?:here|(?:in|for) (?P<a>[a-z][a-z \-]+?)),? what(?:'s| is)?(?: the)? time (?:is it |will it be |would it be )?(?:(?:in|for) (?P<b>[a-z][a-z \-]+?)|here)|what(?:'s| is| time is) (?:{_AT.replace('<h>', '<h2>').replace('<min>', '<min2>').replace('<half>', '<half2>')}) (?:in )?(?P<a2>[a-z][a-z \-]+?)(?: time)? (?P<here>here|my time|our time|in (?P<b2>[a-z][a-z \-]+?))")
_BETWEEN = _rx(r"what(?:'s| is) the time difference (?:between (?P<a>[a-z][a-z \-]+?) and (?P<b>[a-z][a-z \-]+?)|(?:to|with|from) (?P<b2>[a-z][a-z \-]+?))|how (?:far|many hours) (?P<way>ahead|behind) is (?P<b3>[a-z][a-z \-]+?)")
_SAVING = _rx(r"(?:is there|does|do they have|is it)(?: (?P<a>[a-z][a-z \-]+?))? (?:have |use |on )?daylight savings?(?: time)?(?: in (?P<b>[a-z][a-z \-]+?))?|when (?:does|do|is) (?:the )?(?:daylight savings?(?: time)?|the clocks?|clocks)(?: (?P<way>start|end|finish|change|go (?:back|forward)))?")
_FEET = _rx(r"(?:convert |what(?:'s| is) |how (?:tall|long) is )?(?P<ft>\d) ?(?:feet|foot|ft|') ?(?:and )?(?P<inch>\d{1,2}(?:\.\d)?) ?(?:inch(?:es)?|in|\")? (?:in|to|into) (?P<u>cm|centimet(?:re|er)s?|met(?:re|er)s?|m)")
_MY_AGE = _rx(r"how old am i(?: now)?|what(?:'s| is) my age|how old (?:will i be|do i turn|am i turning)(?: (?:this year|on my (?:next )?birthday|next))?")
_MY_DAY = _rx(r"(?:how (?:many days|long|many weeks)(?: is it)? (?:until|till|to)|when(?:'s| is)|what(?:'s| is)(?: the date of)?) my (?:next )?birthday")
_BORN = re.compile(rf"^(?:remember (?:that )?)?(?:my (?:birthday|bday|birth ?date|date of birth) (?:is|'s)(?: on)?|i was born(?: on)?) (?:the )?(?P<when>\d{{1,2}}(?:st|nd|rd|th)?(?: of)? (?:{'|'.join(sums._MONTHS)}|[a-z]{{3}})|(?:{'|'.join(sums._MONTHS)}) (?:the )?\d{{1,2}}(?:st|nd|rd|th)?),?(?: (?P<y>(?:19|20)\d\d))?$", re.I)  # noqa: SLF001
_TOLD = re.compile(r"^My birthday is (?P<d>\d{1,2}) (?P<m>[A-Z][a-z]+)(?: (?P<y>\d{4}))?\.?$")
_CHOOSE = _rx(r"(?:who should|who(?:'s| is) (?:going to|doing)|whose turn is it to) (?:[^,:]+[,:] (?P<who>(?:[a-z]+, )*[a-z]+,? or [a-z]+)|[^,:]+ (?P<who2>[a-z]+ or [a-z]+))|(?:pick|choose)(?: one| for me| for us)?(?: of| from| between)?[,:]? (?P<of>(?:[\w'\- ]+, )*[\w'\-]+(?: [\w'\-]+){0,3},? (?:or|and) [\w'\-]+(?: [\w'\-]+){0,3})")


def _then(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    got, now = m.groupdict(), _now(siris)
    if noon := got.get("noon"):
        at = time(0) if noon.lower() == "midnight" else time(12)
    else:
        h, minute, half = got["h"] or got["h2"], got["min"] or got["min2"] or 0, (got["half"] or got["half2"]).lower()
        if not 1 <= int(h) <= 12 or int(minute) > 59:
            return None
        at = time(int(h) % 12 + 12 * (half == "p"), int(minute))
    names = [got.get("a") or got.get("a2"), got.get("b") or got.get("b2")]
    if not any(names):
        return None
    zones = [zone(n) if n else now.tzinfo for n in names]
    if None in zones:
        return None
    first = datetime.combine(now.astimezone(zones[0]).date(), at, zones[0])
    other = first.astimezone(zones[1])
    over = {1: " the next day", -1: " the day before"}.get((other.date() - first.date()).days, "")
    return Instant([], lambda: f"{_clock(first)}{' in ' + _title(names[0]) if names[0] else ''} is {_clock(other)}{over}{' in ' + _title(names[1]) if names[1] else ' here'}.")


def _title(place: str) -> str:
    return " ".join(w.upper() if w in ("uk", "la", "wa", "nsw") else w if w == "the" else w.capitalize() for w in place.lower().split())


def _difference(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    got, now = m.groupdict(), _now(siris)
    b = got.get("b") or got.get("b2") or got.get("b3")
    one, other = zone(got["a"]) if got.get("a") else now.tzinfo, zone(b) if b else None
    if one is None or other is None:
        return None
    gap = (now.astimezone(other).utcoffset() or timedelta()) - (now.astimezone(one).utcoffset() or timedelta())
    hours = abs(gap.total_seconds()) / 3600
    where = f" {_title(got['a'])}" if got.get("a") else " here"
    size = f"{hours:g} hour{'' if hours == 1 else 's'}"
    return Instant([], lambda: f"{_title(b)[0].upper()}{_title(b)[1:]} is {size} {'ahead of' if gap > timedelta() else 'behind'}{where}{'' if got.get('a') else ''} at the moment." if hours else f"{_title(b)[0].upper()}{_title(b)[1:]} is on the same time as{where}.")


def _saving(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    place, now = m.group("a") or m.group("b"), _now(siris)
    if place in ("it", "we"):
        place = None
    where = zone(place) if place else now.tzinfo
    if where is None or not isinstance(where, ZoneInfo):
        return None
    base = now.astimezone(where)
    changes = []
    for i in range(1, 370):
        a, b = base + timedelta(days=i - 1), base + timedelta(days=i)
        if a.utcoffset() != b.utcoffset():
            forward = (b.utcoffset() or timedelta()) > (a.utcoffset() or timedelta())
            changes.append((b.date(), forward))
    name = _title(place) if place else "here"
    if not changes:
        return Instant([], lambda: f"No, {name} doesn't have daylight saving." if place else "There's no daylight saving here.")
    on, forward = changes[0]
    wanted = (m.group("way") or "").lower()
    if wanted in ("start", "go forward") or wanted in ("end", "finish", "go back"):
        on, forward = next((c for c in changes if c[1] == (wanted in ("start", "go forward"))), changes[0])
    move = f"The clocks go {'forward' if forward else 'back'} an hour on {on:%A} {on.day} {on:%B}{f' {on.year}' if on.year != now.year else ''}"
    return Instant([], lambda: f"Yes. {move} there." if place else f"{move}.")


def _feet(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    ft, inch = int(m.group("ft")), float(m.group("inch"))
    if inch >= 12:
        return None
    cm = (ft * 12 + inch) * 2.54
    return Instant([], lambda: f"{ft} ft {inch:g} is {cm:.0f} cm." if m.group("u").lower().startswith("c") else f"{ft} ft {inch:g} is {cm / 100:.2f} m.")


def _birthday(siris: "SirisAI") -> tuple[int, int, int | None] | None:
    if siris.tools.get("recall") is None:
        return None
    for r in siris.memory.list_all():   # newest first
        if m := _TOLD.match(str(r.get("content") or "").strip()):
            return int(m.group("d")), sums._MONTHS.index(m.group("m").lower()) + 1, int(m.group("y")) if m.group("y") else None  # noqa: SLF001
    return None


def _next(born: tuple[int, int, int | None], today: date) -> date:
    d, month, _ = born
    for year in (today.year, today.year + 1):
        on = date(year, month, d) if (month, d) != (2, 29) or year % 4 == 0 else date(year, 3, 1)
        if on >= today:
            return on
    return on


_ASK_ME = "You haven't told me when your birthday is. Say \"my birthday is\" and the date, with the year if you'd like me to know your age."


def _my_age(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.core import guest

    if guest.is_on(siris) or siris.tools.get("remember") is None:
        return None
    born, today = _birthday(siris), _now(siris).date()
    if born is None:
        return Instant([], lambda: _ASK_ME)
    if born[2] is None:
        return Instant([], lambda: "I know your birthday, but not the year. Tell me the whole date and I'll know.")
    on = _next(born, today)
    turns = on.year - born[2]
    return Instant([], lambda: f"You're {turns} today. Happy birthday!" if on == today else f"You're {turns - 1}, and turn {turns} {_day(on, today)}." if (on - today).days < 7 else f"You're {turns - 1}, and turn {turns} on {on.day} {on:%B}.")


def _my_day(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.core import guest

    if guest.is_on(siris) or siris.tools.get("remember") is None:
        return None
    born, today = _birthday(siris), _now(siris).date()
    if born is None:
        return Instant([], lambda: _ASK_ME)
    on = _next(born, today)
    days = (on - today).days
    return Instant([], lambda: "It's today. Happy birthday!" if not days else f"{days} day{'' if days == 1 else 's'}: {sums._said(on, today)}.")  # noqa: SLF001


def _choose(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    said = m.group("who") or m.group("who2") or m.group("of")
    names = [n.strip() for n in re.split(r",? (?:or|and) |, ", said) if n.strip()]
    if len(names) < 2 or any(re.fullmatch(r"(?:it|that|this|them|one|something|anything|a|the)", n, re.I) for n in names):
        return None
    pick = random.SystemRandom().choice(names)
    if pick.lower() in ("me", "i"):
        return Instant([], lambda: "You, I'm afraid.")
    return Instant([], lambda: f"{pick[0].upper()}{pick[1:]}.")


def command(siris: "SirisAI", text: str) -> "QuickPlan | None":
    """"My birthday is 5 March 1990"."""
    from app.cortex.quick import QuickPlan

    m = _BORN.match(" ".join(text.replace("\u2019", "'").split()).strip(" .!"))
    if m is None or siris.tools.get("remember") is None:
        return None
    today = _now(siris).date()
    try:
        on = sums._the_day(f"{m.group('when')}{f' {m.group("y")}' if m.group('y') else ''}", today)  # noqa: SLF001
    except ValueError:
        return None
    if on is None or m.group("y") and on >= today:
        return None
    dated = f"{on.day} {on:%B}{f' {m.group("y")}' if m.group('y') else ''}"
    return QuickPlan("remember", {"content": f"My birthday is {dated}"}, f"I'll remember your birthday is {dated}.")


SHAPES: list[Any] = [("time there", _THERE, _then), ("time difference", _BETWEEN, _difference), ("daylight saving", _SAVING, _saving), ("feet and inches", _FEET, _feet),
                     ("my age", _MY_AGE, _my_age), ("my birthday", _MY_DAY, _my_day), ("choose", _CHOOSE, _choose)]

__all__ = ["SHAPES", "command", "zone"]
