"""Cooking along (4.127.0): "let's cook pancakes", then "next" with your hands in the bowl.

A recipe is found on the web and read as its page gives it (app/household/recipe.py), so the amounts are the cook's and
not a model's. It's kept as the one being cooked: its steps are said one at a time, wherever you ask from, with the
amounts for as many people as you say, and what's missing goes on the shopping list. The last few are kept, so "let's
make the pancakes again" is the same recipe and needs no web.
"""

from __future__ import annotations

import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from app.household import recipe

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

NOW_KEY = "cooking:now"     # the recipe, with "at" (0 is before the first step), "by" (the amounts), "touched", "others"
BOOK_KEY = "cooking:book"   # the last ones cooked
BOOK = 30
PAGES = 6                   # looked at together
SECONDS = 12.0
KEPT_FOR = timedelta(hours=12)
_NO_RECIPES = re.compile(r"(?:^|\.)(?:youtube|youtu|pinterest|facebook|instagram|tiktok|reddit|amazon|ebay|wikipedia)\.", re.I)
_SMALL = frozenset("the a an some of with and in on for my our easy best simple quick homemade recipe recipes dinner good nice from how make cook ever perfect fluffy you only".split())


def _stems(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z]+", text.lower()):
        if w not in _SMALL and len(w) > 2:
            out.add(re.sub(r"(?:ies|y)$", "i", re.sub(r"(?<=[a-z]{3})(?:es|s)$", "", w) if not w.endswith("ies") else w))
    return out


def current(siris: "SirisAI", within: timedelta = KEPT_FOR) -> dict[str, Any] | None:
    now = siris.state.get(NOW_KEY)
    if not now or datetime.now(UTC) - datetime.fromisoformat(now["touched"]) > within:
        return None
    return now


def _keep(siris: "SirisAI", now: dict[str, Any]) -> None:
    from app.cortex import here

    room = here.room() or now.get("room")   # NEXT_VERSION: where it's being cooked, so "next" in another room isn't about it
    siris.state.set(NOW_KEY, {**now, "touched": datetime.now(UTC).isoformat(), **({"room": room} if room else {})})


def _clean(found: dict[str, Any]) -> dict[str, Any]:
    name = re.sub(r"\s*\|.*$|\s*[\[{(][^\])}]*[\])}]\s*$|\s+recipe$", "", found.get("name") or "", flags=re.I).strip(" -–:") or found.get("name")
    return {**{k: found.get(k) for k in ("name", "url", "site", "ingredients", "steps", "serves", "minutes")}, "name": name}


def book(siris: "SirisAI") -> list[dict[str, Any]]:
    return list(siris.state.get(BOOK_KEY) or [])


def _to_book(siris: "SirisAI", now: dict[str, Any]) -> None:
    mine = _clean(now)
    siris.state.set(BOOK_KEY, [mine, *(r for r in book(siris) if (r["name"], r["url"]) != (mine["name"], mine["url"]))][:BOOK])


def _about(row: dict[str, Any], wanted: set[str]) -> bool:
    """It's the dish that was asked for: "chicken curry" isn't a chicken pasta bake."""
    had = len(wanted & _stems(f"{row['name']} {urlparse(row['url']).path.replace('-', ' ')}"))
    if len(wanted) == 1:
        return _is_a(row, wanted)
    return had == len(wanted) if len(wanted) == 2 else had >= len(wanted) * 2 / 3


def _is_a(row: dict[str, Any], wanted: set[str]) -> bool:
    """Coffee cake isn't coffee, and a rice salad isn't rice: what it is comes last, before any "with"."""
    name = re.split(r"\s+(?:with|and|in|for|from|on|recipe)\b|[,(:|\u2013\u2014&]| - ", row["name"], flags=re.I)[0]
    words = [w for w in re.findall(r"[a-z]+", name.lower()) if _stems(w)]
    return bool(words) and _stems(words[-1]) <= wanted


def search(siris: "SirisAI", dish: str) -> list[dict[str, Any]]:
    """Recipes for it from the web, the best first: only pages with a whole recipe that's about what was asked."""
    client = getattr(siris, "web_client", None)
    if client is None:
        raise ValueError("Web search is turned off, so I can't look for recipes.")
    urls = []
    for row in client.search(f"{dish} recipe", limit=10):
        host = urlparse(row.get("url") or "").hostname or ""
        if host and not _NO_RECIPES.search(host) and row["url"] not in urls:
            urls.append(row["url"])
    urls = urls[:PAGES]
    if not urls:
        return []

    def one(url: str) -> dict[str, Any] | None:
        try:
            return recipe.read(client.page(url), url)
        except Exception:  # noqa: BLE001 - one site that's down or won't have us: there are others
            logger.debug("No recipe from %s", url, exc_info=True)
            return None

    pool = ThreadPoolExecutor(len(urls))
    jobs = [pool.submit(one, u) for u in urls]
    until = time.monotonic() + SECONDS
    wanted = _stems(dish)
    try:
        while True:
            done = [j.result() for j in jobs if j.done()]
            good = [r for r in done if r and _about(r, wanted)]
            waiting = [j for j in jobs if not j.done()]
            left = until - time.monotonic()
            if not waiting or left <= 0 or len(good) >= 3:
                break
            wait(waiting, timeout=min(left, 1.0))
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    order = {u: i for i, u in enumerate(urls)}
    return sorted(good, key=lambda r: (-len(wanted & _stems(r["name"])), not _is_a(r, wanted), max(0, len(_stems(r["name"]) - wanted) - 1) if len(wanted) == 1 else 0, order.get(r["url"], 99)))


def _tonight(siris: "SirisAI") -> str | None:
    """What's on the meal plan for tonight: SirisAI's own, then SirisOS's."""
    from app.core import clock
    from app.household import meals

    today = clock.now_local(siris.settings.timezone).date()
    mine = siris.state.get(meals.PLAN_KEY) or {}
    if mine.get("saved") and (today - datetime.fromisoformat(mine["saved"]).date()).days <= 7:
        for p in mine.get("plan") or []:
            if str(p.get("day") or "").lower().startswith(f"{today:%a}".lower()) and p.get("meal"):
                return str(p["meal"])
    tool = siris.tools.get("sirisos_facts")
    if tool is not None:
        try:
            theirs = tool.run(topic="meals")
            for p in [*(theirs.get("recent") or []), *(theirs.get("coming") or [])]:
                if p.get("date") == today.isoformat() and p.get("title"):
                    return str(p["title"])
        except Exception:  # noqa: BLE001 - SirisOS is off: nothing known about tonight
            logger.info("SirisOS didn't say what's for dinner", exc_info=True)
    return None


# ---- what's said ----

def lines(now: dict[str, Any]) -> list[str]:
    by = Fraction(now.get("by") or 1)
    return [recipe.metric(recipe.scaled(i, by)) for i in now["ingredients"]]


def _serves(now: dict[str, Any]) -> str:
    by = Fraction(now.get("by") or 1)
    if now.get("serves"):
        return f"serves {round(now['serves'] * by)}"
    return "" if by == 1 else f"{'half' if by == Fraction(1, 2) else 'double' if by == 2 else f'{float(by):g} times'} the amounts"


def _long(minutes: int) -> str:
    h, m = divmod(minutes, 60)
    return " ".join(p for p in (f"{h} hour{'s' if h != 1 else ''}" if h else "", f"{m} minutes" if m else "") if p)


AT_ONCE = 5   # ingredients said at a time, out loud


def _needs(now: dict[str, Any], start: int = 0) -> str:
    """All of them to read; a few at a time to listen to (NEXT_VERSION)."""
    from app.cortex import here

    rows = lines(now)
    if here.aloud() and len(rows) > AT_ONCE + 2:
        some = rows[start:start + AT_ONCE] if len(rows) - start > AT_ONCE + 2 else rows[start:]
        told = start + len(some)
        left = len(rows) - told
        now["told"] = told if left else None
        return ("You'll need:\n" if not start else "") + "\n".join(f"- {i}" for i in some) + (f"\n\nThat's {told} of {len(rows)}. Say \"go on\" for more." if left else "\n\nThat's all of them." if start else "")
    now["told"] = None
    return "You'll need:\n" + "\n".join(f"- {i}" for i in lines(now))


def needs(siris: "SirisAI") -> dict[str, Any]:
    now = _need(siris)
    said = _needs(now)
    _keep(siris, now)
    return {"message": said}


def more(siris: "SirisAI") -> dict[str, Any]:
    """The next few ingredients."""
    now = _need(siris)
    said = _needs(now, int(now.get("told") or 0))
    _keep(siris, now)
    return {"message": said}


def _opening(now: dict[str, Any]) -> str:
    from app.cortex import here

    facts = ", ".join(p for p in (_serves(now), f"about {_long(now['minutes'])} in all" if now.get("minutes") else "", f"{len(now['steps'])} step{'s' if len(now['steps']) != 1 else ''}") if p)
    where = f", from {now['site']}" if now.get("site") else ""
    if here.aloud() and len(now["ingredients"]) > AT_ONCE + 2:
        return f"{now['name']}{where}: {facts}, {len(now['ingredients'])} ingredients.\n\nSay \"ingredients\" to hear them, \"next\" for the first step, or \"add the ingredients to my list\"."
    return f"{now['name']}{where}: {facts}.\n\n{_needs(now)}\n\nSay \"next\" for the first step, or \"add the ingredients to my list\"."


def step_said(now: dict[str, Any]) -> str:
    n, of = now["at"], len(now["steps"])
    text = recipe.metric(now["steps"][n - 1])
    times = recipe.waits(text)
    timer = f"\n\nSay \"start the timer\" for {times[0]['said']}." if len(times) == 1 else f"\n\nSay \"start the timer\" for {' or '.join(t['said'] for t in times[:3])}." if times else ""
    other = " The amounts in the steps are the recipe's own, before I changed them." if n == 1 and Fraction(now.get("by") or 1) != 1 and re.search(r"\d", " ".join(now["steps"])) else ""
    return f"Step {n} of {of}: {text}{other}{timer}"


# ---- what can be done ----

def start(siris: "SirisAI", dish: str, new: bool = False) -> dict[str, Any]:
    dish = " ".join(dish.split())[:80]
    if not dish or dish.lower() in ("dinner", "tea", "tonight's dinner", "tonight"):
        dish = _tonight(siris) or ""
        if not dish:
            return {"found": False, "asked": True, "message": "Nothing's planned for dinner tonight. Tell me what you'd like to make, like \"let's cook pancakes\"."}
    wanted = _stems(dish)
    kept = next((r for r in book(siris) if wanted and wanted <= _stems(r["name"])), None)
    rows = [kept] if kept and not new else search(siris, dish)
    if not rows:
        return {"found": False, "message": f"I couldn't find a recipe for {dish} that I can read out."}
    now = {**_clean(rows[0]), "dish": dish, "at": 0, "by": "1", "others": [_clean(r) for r in rows[1:4]]}
    _keep(siris, now)
    return {"found": True, "name": now["name"], "source": now["url"], "again": kept is not None and not new, "message": _opening(now)}


def use(siris: "SirisAI", name: str, ingredients: list[str], steps: list[str], serves: int | None = None) -> dict[str, Any]:
    """A recipe the model or the person has given, to be cooked the same way."""
    ingredients, steps = [str(i).strip()[:200] for i in ingredients if str(i).strip()], [str(s).strip()[:900] for s in steps if str(s).strip()]
    if not ingredients or not steps:
        raise ValueError("Give the recipe's ingredients and its steps, each as a list.")
    now = {"name": (name or "Recipe").strip()[:120], "url": "", "site": "", "ingredients": ingredients[:recipe.MOST_INGREDIENTS], "steps": steps[:recipe.MOST_STEPS], "serves": serves, "minutes": None,
           "dish": name, "at": 0, "by": "1", "others": []}
    _keep(siris, now)
    return {"found": True, "name": now["name"], "message": _opening(now)}


def _need(siris: "SirisAI") -> dict[str, Any]:
    now = current(siris)
    if now is None:
        raise ValueError("There's no recipe open. Say \"let's cook\" and what.")
    return now


def go(siris: "SirisAI", to: int | None = None, by: int = 0) -> dict[str, Any]:
    now = _need(siris)
    n, of = (to if to is not None else now["at"] + by), len(now["steps"])
    if to is not None and not 1 <= to <= of:
        return {"message": f"There {'are' if of != 1 else 'is'} {of} step{'s' if of != 1 else ''}, and you're on {now['at'] or 'none of them yet'}."}
    if n > of:
        _to_book(siris, now)
        siris.state.set(NOW_KEY, None)
        return {"finished": True, "message": "That was the last step. Enjoy it. I'll keep the recipe, for the next time you make it."}
    now["at"], now["told"] = max(1, n), None
    _keep(siris, now)
    if now["at"] == 1 and by > 0:
        _to_book(siris, now)
    return {"step": now["at"], "of": of, "message": step_said(now)}


def amounts(siris: "SirisAI", people: int | None = None, times: str | None = None) -> dict[str, Any]:
    now = _need(siris)
    if people:
        if not now.get("serves"):
            return {"message": "The recipe doesn't say how many it serves. Say \"double it\" or \"halve it\" instead."}
        by = Fraction(max(1, min(int(people), 60)), now["serves"])
    else:
        by = Fraction(now.get("by") or 1) * Fraction(times or "1")
        if not Fraction(1, 10) <= by <= 20:
            return {"message": "That's further than the recipe will stretch."}
    now["by"] = str(by)
    said, needs = _serves(now), _needs(now)
    _keep(siris, now)
    return {"message": f"Now it {said}. {needs}" if said.startswith("serves") else f"That's {said or 'the recipe as it was written'}. {needs}"}


def of(siris: "SirisAI", what: str) -> dict[str, Any] | None:
    """The lines about one ingredient, or None when the recipe has none."""
    now = _need(siris)
    wanted = _stems(what)
    rows = [i for i in lines(now) if wanted and wanted <= _stems(i)]
    if not rows:
        return None
    _keep(siris, now)
    return {"message": f"{'; '.join(rows[:4])}."}


def shop(siris: "SirisAI") -> dict[str, Any]:
    """What isn't in the pantry list or on the shopping list already, onto the shopping list."""
    from app.household import meals

    now = _need(siris)
    client, to = meals._ha(siris), meals._find_list(siris, siris.settings.shopping_list, ("shopping", "groceries", "grocery"))  # noqa: SLF001
    if client is None or not to:
        raise ValueError("There's no shopping list in Home Assistant to add them to.")
    unread: list[str] = []
    have = [_stems(i) for i in meals._items(siris, meals._find_list(siris, siris.settings.pantry_list, meals._PANTRY_WORDS), unread)]  # noqa: SLF001
    listed = [_stems(str(i.get("summary") or "")) for i in client.get_todo_items(to)]
    added, had = [], []
    for item in recipe.to_buy(now["ingredients"]):
        words = _stems(item)
        if words and any(h and h <= words for h in [*have, *listed]):
            had.append(item)
            continue
        client.add_todo_item(to, item)
        added.append(item)
    _keep(siris, now)
    if not added:
        return {"added": [], "message": "You have it all, or it's on the list already."}
    left = f" Already there or in the pantry: {', '.join(h.lower() for h in had)}." if had else ""
    return {"added": added, "message": f"Added {len(added)} thing{'s' if len(added) != 1 else ''} to the shopping list: {', '.join(a.lower() for a in added)}.{left} {"I couldn't read the pantry list, so take" if unread else 'Take'} off what you have."}


def another(siris: "SirisAI") -> dict[str, Any]:
    now = _need(siris)
    others = list(now.get("others") or [])
    if not others:
        return {"message": f"I have no other recipe for {now.get('dish') or 'that'}. Say it another way and I'll look again."}
    nxt = {**others[0], "dish": now.get("dish"), "at": 0, "by": "1", "others": [*others[1:], _clean(now)]}
    _keep(siris, nxt)
    return {"found": True, "name": nxt["name"], "source": nxt["url"], "message": _opening(nxt)}


def stop(siris: "SirisAI") -> dict[str, Any]:
    now = current(siris)
    if now is not None and now["at"]:
        _to_book(siris, now)
    siris.state.set(NOW_KEY, None)
    return {"message": f"Okay, I've put the {now['name']} recipe away." if now else "There's no recipe open."}


def show(siris: "SirisAI") -> dict[str, Any]:
    now = _need(siris)
    steps = "\n".join(f"{i}. {recipe.metric(s)}" for i, s in enumerate(now["steps"], 1))
    return {"name": now["name"], "source": now["url"], "on_step": now["at"], "message": f"{now['name']}, {_serves(now) or 'as written'}.\n\n{_needs(now)}\n\nSteps:\n{steps}"}
