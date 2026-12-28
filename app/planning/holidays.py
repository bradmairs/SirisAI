"""Public holidays where you are (NEXT_VERSION), from the `holidays` package: worked out here, with nothing sent anywhere.

Which country's is told by the time zone, and in Australia which state's: Melbourne and Sydney don't share them all.
"""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from importlib import resources

_AU = {"Melbourne": ("VIC", "Victoria"), "Sydney": ("NSW", "New South Wales"), "Broken_Hill": ("NSW", "New South Wales"), "Brisbane": ("QLD", "Queensland"), "Lindeman": ("QLD", "Queensland"), "Adelaide": ("SA", "South Australia"),
       "Perth": ("WA", "Western Australia"), "Eucla": ("WA", "Western Australia"), "Hobart": ("TAS", "Tasmania"), "Currie": ("TAS", "Tasmania"), "Darwin": ("NT", "the Northern Territory"), "Canberra": ("ACT", "the ACT")}


@lru_cache(maxsize=8)
def where(timezone: str) -> tuple[str, str | None, str] | None:
    """(country, state, what it's called), or None when the time zone doesn't say."""
    region, _, city = timezone.partition("/")
    if region == "Australia":
        state = _AU.get(city)
        return ("AU", *state) if state else None
    try:
        table = resources.files("tzdata").joinpath("zoneinfo", "zone.tab").read_text(encoding="utf-8")
        names = dict(line.split("\t")[:2] for line in resources.files("tzdata").joinpath("zoneinfo", "iso3166.tab").read_text(encoding="utf-8").splitlines() if line and line[0] != "#")
    except (OSError, ModuleNotFoundError):
        return None
    country = next((p[0] for line in table.splitlines() if not line.startswith("#") and len(p := line.split("\t")) > 2 and p[2] == timezone), None)
    return (country, None, names.get(country, country)) if country else None


@lru_cache(maxsize=16)
def _year(country: str, state: str | None, year: int) -> tuple[tuple[date, str], ...]:
    import holidays

    found = holidays.country_holidays(country, subdiv=state, years=year, language="en_US" if country not in ("AU", "NZ", "GB", "IE", "US", "CA") else None)
    out = []
    for day, names in sorted(found.items()):
        name = names.split("; ")[0]
        extra = name.endswith(" (observed)")
        name = name.removesuffix(" (observed)").replace("ANZAC", "Anzac")
        out.append((day, f"the extra day for {name}" if extra else name))
    return tuple(out)


def between(timezone: str, first: date, last: date) -> list[dict[str, str]] | None:
    """[{date, name}], or None when it isn't known where this is."""
    place = where(timezone)
    if place is None:
        return None
    try:
        rows = [r for y in range(first.year, last.year + 1) for r in _year(place[0], place[1], y)]
    except NotImplementedError:   # a country the package doesn't have
        return None
    return [{"date": d.isoformat(), "name": n} for d, n in rows if first <= d <= last]
