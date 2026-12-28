"""Round forty: cooking along, everyday wordings, and failures that only reached the log."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from types import SimpleNamespace
from typing import Any

import pytest

from app.household import cooking, recipe

STEPS = ["Heat the oven to 350°F.", "Mix the flour and sugar.", "Bake for 25-30 minutes, then rest for 10 minutes."]
ITEMS = ["2 cups plain flour, sifted", "1 1/2 tsp baking powder", "3 eggs", "8 oz butter, softened", "Salt to taste"]


def _page(node: Any, before: str = "", after: str = "") -> str:
    return f'<html><head><script type="application/ld+json">{before}{json.dumps(node)}{after}</script></head><body>Hi</body></html>'


def _recipe(**more: Any) -> dict[str, Any]:
    return {"@type": "Recipe", "name": "Plain Butter Cake", "recipeIngredient": ITEMS, "recipeInstructions": STEPS, "recipeYield": "4 servings", "totalTime": "PT1H5M", **more}


# ---- reading a page ----

def test_a_recipe_is_read_however_the_page_holds_it() -> None:
    plain = recipe.read(_page(_recipe()), "https://www.example.com/cake")
    assert plain is not None and (plain["name"], plain["site"], plain["serves"], plain["minutes"]) == ("Plain Butter Cake", "example.com", 4, 65)
    assert plain["ingredients"] == ITEMS and plain["steps"] == STEPS
    how = [{"@type": "HowToSection", "name": "Cake", "itemListElement": [{"@type": "HowToStep", "text": s} for s in STEPS]}]
    for page in (_page({"@graph": [{"@type": "WebPage"}, _recipe(recipeInstructions=how)]}),
                 _page([_recipe(**{"@type": ["Recipe", "NewsArticle"]})]),
                 _page(_recipe(), "\n// <![CDATA[\n", "\n// ]]>\n"),
                 _page(_recipe(recipeInstructions="<ol>" + "".join(f"<li>{s}</li>" for s in STEPS) + "</ol>"))):
        found = recipe.read(page)
        assert found is not None and found["steps"] == STEPS, page[:200]
    assert recipe.read("<html><body>No recipe here</body></html>") is None
    assert recipe.read(_page(_recipe(recipeInstructions=[]))) is None


def test_a_page_whose_amounts_cannot_be_believed_is_passed_over() -> None:
    assert recipe.read(_page(_recipe(recipeIngredient=["flour", "butter", "sugar"]))) is None
    cut = ["3 Tbsp oil\n3 garlic cloves", "5 tsp ginger\n1 onion", "5 tsp salt\n1 cup broth"]   # "1.5 tsp salt", cut at the full stop
    assert recipe.read(_page(_recipe(recipeIngredient=cut))) is None
    assert recipe.read(_page(_recipe(recipeIngredient=["1.5 tsp salt", "5 eggs", "25 g butter"]))) is not None


@pytest.mark.parametrize(("line", "by", "said"), [
    ("2 cups flour", Fraction(1, 2), "1 cup flour"),
    ("1 cup flour", Fraction(2), "2 cups flour"),
    ("1½ tsp salt", Fraction(2), "3 tsp salt"),
    ("1 cup (150 g) flour", Fraction(2), "2 cups (300 g) flour"),
    ("2 x 400 g tins tomatoes", Fraction(2), "4 x 400 g tins tomatoes"),
    ("Salt to taste", Fraction(3), "Salt to taste"),
    ("1,5 kg potatoes", Fraction(2), "3 kg potatoes"),
    ("100 g sugar ((sifted))", Fraction(1), "100 g sugar (sifted)"),
])
def test_amounts_for_more_or_fewer(line: str, by: Fraction, said: str) -> None:
    assert recipe.scaled(line, by) == said


def test_shopping_names_and_waits() -> None:
    assert recipe.food("4 boneless, skinless chicken breasts") == "chicken breasts"
    assert recipe.food("1 white or yellow onion, diced").endswith("onion")
    assert ")" not in recipe.food("1 lb flank steak (about 1 (16 oz) steak)")
    assert "350°F (175°C)" in recipe.metric(STEPS[0])
    assert [w["minutes"] for w in recipe.waits(STEPS[2])] == [25, 10]


# ---- cooking ----

class _Web:
    def __init__(self, pages: dict[str, str]) -> None:
        self.pages, self.asked = pages, []

    def search(self, query: str, limit: int = 5) -> list[dict[str, str]]:
        self.asked.append(query)
        return [{"title": u, "url": u, "snippet": ""} for u in self.pages]

    def page(self, url: str) -> str:
        if self.pages[url] == "down":
            raise RuntimeError("503")
        return self.pages[url]


@pytest.fixture
def kitchen(client: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    from app.core.siris import get_siris

    siris = get_siris()
    web = _Web({"https://down.example/butter-cake": "down", "https://www.youtube.com/watch": _page(_recipe(name="A Video Butter Cake")),
                "https://salad.example/": _page(_recipe(name="Rice Salad")), "https://good.example/cake": _page(_recipe())})
    monkeypatch.setattr(siris, "web_client", web, raising=False)
    siris.state.set(cooking.NOW_KEY, None)
    siris.state.set(cooking.BOOK_KEY, [])
    yield SimpleNamespace(siris=siris, web=web)
    siris.state.set(cooking.NOW_KEY, None)
    siris.state.set(cooking.BOOK_KEY, [])


def _say(siris: Any, text: str) -> Any:
    from app.cortex import cooking as chat

    plan = chat.command(siris, text)
    if plan is None or not hasattr(plan, "tool") or plan.tool != "cook":
        return plan
    return siris.tools.get("cook").run(**plan.arguments)["message"]


def test_cooking_from_the_first_word_to_the_last_step(kitchen: Any) -> None:
    siris = kitchen.siris
    said = cooking.start(siris, "butter cake")["message"]
    assert "Plain Butter Cake, from good.example" in said and "serves 4" in said and "3 eggs" in said
    assert kitchen.web.asked == ["butter cake recipe"]   # only the dish goes out
    assert _say(siris, "next").startswith("Step 1 of 3: Heat the oven to 350°F (175°C).")
    assert _say(siris, "ok next").startswith("Step 2 of 3")
    assert _say(siris, "how much flour?") == "2 cups plain flour, sifted."
    assert _say(siris, "say that again").startswith("Step 2 of 3")
    assert _say(siris, "go back").startswith("Step 1 of 3")
    assert "Now it serves 8" in _say(siris, "make it for 8") and "6 eggs" in _say(siris, "what are the ingredients?")
    assert _say(siris, "step 3").startswith("Step 3 of 3")
    asked = _say(siris, "start the timer")
    assert [o.arguments["in_minutes"] for o in asked.options] == [25, 10] and "the least" in asked.options[0].reply
    assert "last step" in _say(siris, "next") and cooking.current(siris) is None
    assert cooking.start(siris, "butter cake")["again"] and len(kitchen.web.asked) == 1   # kept: no web needed


def test_short_words_mean_the_recipe_only_while_it_is_open(kitchen: Any) -> None:
    siris = kitchen.siris
    for text in ("next", "say that again", "double it", "start the timer", "how much flour?", "what's next?"):
        assert _say(siris, text) is None, text
    cooking.start(siris, "butter cake")
    for text in ("next song", "how much does bitcoin cost?", "turn on the kitchen light", "stop", "what do I need for tomorrow?", "how much petrol did I buy?"):
        assert _say(siris, text) is None, text
    siris.state.set(cooking.NOW_KEY, {**siris.state.get(cooking.NOW_KEY), "touched": (datetime.now(UTC) - timedelta(hours=3)).isoformat()})
    assert _say(siris, "next") is None and _say(siris, "next step").startswith("Step 1")   # left alone: only what can't mean anything else


def test_what_was_found_has_to_be_the_dish(kitchen: Any) -> None:
    assert not cooking.start(kitchen.siris, "rice")["found"]       # a rice salad isn't rice
    assert not cooking.start(kitchen.siris, "beef stew")["found"]
    assert cooking.current(kitchen.siris) is None


def test_ingredients_go_on_the_list_once(kitchen: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.household import meals

    added: list[str] = []
    ha = SimpleNamespace(get_todo_items=lambda _e: [{"summary": "Eggs"}], add_todo_item=lambda _e, item: added.append(item))
    monkeypatch.setattr(meals, "_ha", lambda _s: ha)
    monkeypatch.setattr(meals, "_find_list", lambda _s, _n, words: "todo.shopping" if "shopping" in words else None)
    cooking.start(kitchen.siris, "butter cake")
    said = cooking.shop(kitchen.siris)
    assert [a.lower() for a in added] == ["plain flour", "baking powder", "butter"] and "eggs" in said["message"]


@pytest.mark.parametrize(("text", "dish"), [
    ("how do I make pancakes?", "pancakes"), ("let's cook a lamb roast", "lamb roast"), ("find me a recipe for banana bread", "banana bread"),
    ("how to boil eggs", "eggs"), ("help me bake a chocolate cake", "chocolate cake"), ("find me a new lasagne recipe", None),
    ("how do I make a complaint?", ""), ("how do I make the lights brighter?", ""), ("let's make a plan", ""), ("I'm making dinner", ""), ("how do I make friends?", "")])
def test_what_asks_for_a_recipe(kitchen: Any, text: str, dish: str | None) -> None:
    from app.cortex import cooking as chat
    from app.cortex.spoken import tidy

    found = next((i for _, shape, build in chat.SHAPES for t in (text, tidy(text)) if (m := shape.match(t)) and (i := build(kitchen.siris, m))), None)
    if dish == "":
        assert found is None
    else:
        assert found is not None and (dish is None or found.calls[0][1]["dish"] == dish)


# ---- everyday wordings ----

@pytest.mark.parametrize(("text", "said"), [
    ("split 86 dollars between 4", "$21.50 each."), ("add 12.50 and 7.30", "12.50 + 7.30 is 19.80."), ("add 5, 6 and 7", "5 + 6 + 7 is 18."),
    ("what's 15% of 86 dollars", "15% of $86 is $12.90."), ("add milk and eggs", None), ("split 90 between 4", "22.5 each.")])
def test_sums(text: str, said: str | None) -> None:
    from app.cortex import sums

    assert sums.answer(text, datetime(2026, 12, 28).date()) == said


def test_where_things_are_kept_is_remembered_when_simply_said(kitchen: Any) -> None:
    from app.cortex import everyday

    plan = everyday._keep_note(kitchen.siris, "the spare batteries are in the laundry cupboard")
    assert plan is not None and plan.arguments == {"content": "The spare batteries are in the laundry cupboard"}
    for text in ("the kids are in the shed", "the car is in the shed", "the lights are in the cupboard", "the spare batteries are in the mail"):
        assert everyday._keep_note(kitchen.siris, text) is None, text


# ---- failures that only reached the log ----

def test_what_a_job_only_logged_counts_as_its_failure() -> None:
    from app.core import scheduler

    log = logging.getLogger("app.somewhere")

    def part(_s: Any) -> None:
        try:
            raise OSError("no route")
        except OSError:
            log.exception("Reading %s failed", "the calendar")

    ran = scheduler._run_job(scheduler.Job("odd", part, lambda _s: 60), None)  # type: ignore[arg-type]
    assert ran and "Reading the calendar failed" in ran[0] and "no route" in ran[0] and not ran.whole   # told, but not done again for it
    whole = scheduler._run_job(scheduler.Job("odd", lambda s: scheduler._quiet(s, "app.nowhere", "x"), lambda _s: 60), None)  # type: ignore[arg-type]
    assert whole and whole.whole
    assert not scheduler._run_job(scheduler.Job("fine", lambda _s: log.error("only words"), lambda _s: 60), None)  # type: ignore[arg-type]


def test_not_now_to_something_still_broken_is_asked_again(client: Any) -> None:
    from app.core.siris import get_siris
    from app.db.models import AttentionItem

    feed = get_siris().attention
    ask = lambda **k: feed.raise_item("forty:moved", "suggestion", "It moved", source="forty", reopen=False, **k)  # noqa: E731
    first = ask()
    feed.resolve_key("forty:moved", "Not now")
    assert first is not None and ask() is None and ask(again=timedelta(days=3)) is None
    with feed._session_factory() as session:
        row = session.get(AttentionItem, first["id"])
        row.updated_at = row.updated_at - timedelta(days=4)
        session.commit()
    assert ask() is None and ask(again=timedelta(days=3)) is not None
    feed.resolve_key("forty:moved", "Done")


def test_leaving_says_when_the_calendar_could_not_be_read(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.skills.builtin import departure

    class Tools:
        def get(self, name: str) -> Any:
            def run(**_k: Any) -> Any:
                raise OSError("down")
            return SimpleNamespace(run=run) if name == "calendar_upcoming_events" else None

    ha = SimpleNamespace(list_states=lambda: [{"entity_id": "lock.front", "state": "locked", "attributes": {}}])
    siris = SimpleNamespace(tools=Tools(), _home_assistant_client=ha, settings=SimpleNamespace(departure_event_window_hours=3, timezone="UTC", public_base_url=""))
    said = departure.DepartureCheckSkill().run(siris)["summary"]  # type: ignore[arg-type]
    assert said == "All good -- everything's closed up. I couldn't check your calendar."


def test_the_today_card_says_when_the_calendar_could_not_be_read(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.siris import get_siris
    from app.triage import today

    def down(*_a: Any) -> Any:
        raise OSError("down")

    siris = get_siris()
    monkeypatch.setattr(siris, "calendar", SimpleNamespace(events_between=down), raising=False)
    assert any(key == "unread:calendar" and "couldn't read your calendar" in line for key, line in today.gather(siris, datetime.now(UTC)))


def test_a_call_to_someone_is_kept_and_a_task_is_still_a_task(kitchen: Any) -> None:
    from app.cortex import mine

    assert mine.command(kitchen.siris, "I called mum today").arguments["what"].startswith("called mum")   # type: ignore[union-attr]
    for text in ("I called the bank", "I called it a day", "I called in sick", "I rang back"):
        assert mine.command(kitchen.siris, text) is None, text
