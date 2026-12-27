"""4.100.0: your own numbers without the model, logging by voice, and when you last did something."""

import json
from datetime import date, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core import clock, undo
from app.cortex import here, quick
from app.household import done_log
from app.plugins.base import Tool, ToolPermission
from app.plugins.builtin.done_log import DidItTool, WhenLastTool
from app.plugins.builtin.health_data import HealthHistoryTool, HealthLogTool
from tests.test_round_nine import _house
from tests.test_round_thirteen import _say
from tests.test_six_467 import _Fixed


class _Facts(Tool):
    """SirisOS's facts, as apps/backend/app/assist/facts.py gives them."""

    name = "sirisos_facts"
    description = "SirisOS's own data."
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def __init__(self, today: date) -> None:
        self.today, self.asked, self.give = today, [], {}  # type: ignore[var-annotated]

    def run(self, topic: str = "", q: str = "", **more: Any) -> Any:
        self.asked.append({"topic": topic, **({"q": q} if q else {}), **more})
        given = self.give.get((topic, q), self.give.get(topic))
        if given is None:
            raise RuntimeError("SirisOS isn't answering")
        return given


@pytest.fixture
def home(client: TestClient) -> Any:
    siris, _ = _house()
    today = clock.now_local(siris.settings.timezone).date()
    facts = _Facts(today)
    for tool in (facts, DidItTool(siris), WhenLastTool(siris), HealthLogTool(siris), HealthHistoryTool(siris)):
        siris.tools._tools[tool.name] = tool  # noqa: SLF001

    def clean() -> None:
        siris.state.set("done_log", None)
        siris.state.set(undo.KEY, None)
        for metric in ("water_ml", "caffeine_mg", "alcohol_drinks", "mood", "weight_kg", "resting_heart_rate"):
            for day, _v in siris.health.series(metric, "2000-01-01"):
                siris.health.record({metric: 0}, day, source="manual")
        here.set_room(None)

    clean()
    yield siris, facts, today
    clean()


def _spend(today: date, **more: Any) -> dict[str, Any]:
    return {"period": "x", "from": today.replace(day=1).isoformat(), "to": today.isoformat(), "spent": 186.4, "count": 3, "by_line": [{"name": "Fuel", "spent": 186.4}],
            "by_shop": [{"name": "BP", "spent": 120}, {"name": "Ampol", "spent": 66.4}], "latest": [], "data_until": today.isoformat(), **more}


# ---- money ----

def test_spending_is_the_figure_sirisos_has(home: Any) -> None:
    siris, facts, today = home
    facts.give["spending"] = _spend(today)
    assert _say(siris, "what did I spend on Bunnings last month?") == ["$186.40 on Bunnings last month, over 3 payments. Mostly BP $120 and Ampol $66.40."]
    assert not siris.llm.sent and facts.asked == [{"topic": "spending", "q": "Bunning", "period": "last-month"}]   # found inside "BUNNINGS 4521"
    _say(siris, "how much have I spent this week?", "how much did we spend on groceries in March?", "what did I spend on coffees yesterday")
    year = today.year if today.month >= 3 else today.year - 1
    assert facts.asked[1:] == [{"topic": "spending", "period": "this-week"}, {"topic": "spending", "q": "grocerie", "start": f"{year}-03-01", "end": min(date(year, 3, 31), today).isoformat()},
                               {"topic": "spending", "q": "coffee", "start": (today - timedelta(days=1)).isoformat(), "end": (today - timedelta(days=1)).isoformat()}]


def test_petrol_and_fuel_are_the_same_line(home: Any) -> None:
    siris, facts, today = home
    facts.give[("spending", "petrol")] = _spend(today, spent=0, count=0, by_shop=[])
    facts.give[("spending", "fuel")] = _spend(today)
    assert _say(siris, "how much did I spend on petrol this month")[0].startswith("$186.40 on petrol this month")


def test_spending_says_when_the_bank_file_is_old(home: Any) -> None:
    siris, facts, today = home
    old = today - timedelta(days=12)
    facts.give["spending"] = _spend(today, spent=0, count=0, by_shop=[], data_until=old.isoformat())
    said = _say(siris, "what did I spend on fuel this month?")[0]
    assert said.startswith("Nothing on fuel this month that SirisOS can see. The bank file only goes to ") and str(old.day) in said
    facts.give["spending"] = _spend(today, spent=0, count=0, data_until=None)
    assert _say(siris, "what did I spend this month?") == ["SirisOS has no bank transactions yet, so I can't say."]


def test_what_is_left_and_the_budget(home: Any) -> None:
    siris, facts, _ = home
    facts.give["budget"] = {"spent": 900, "lines": [{"name": "Groceries", "plan": 600, "spent": 450.5, "left": 149.5, "status": "ok"}, {"name": "Eating out", "plan": 200, "spent": 260, "left": -60, "status": "over"}]}
    assert _say(siris, "what's left in groceries?", "how much can I still spend on eating out?", "how's the budget going?", "are we over budget?") == [
        "$149.50 left for Groceries: $450.50 spent of $600.", "Eating out is $60 over: $260 spent of $200.",
        "$900 spent of $800 planned this month. Over on Eating out by $60.", "$900 spent of $800 planned this month. Over on Eating out by $60."]
    assert not siris.llm.sent
    _say(siris, "what's left in the fridge?")   # not a budget line: the model's
    assert siris.llm.sent


def test_subscriptions(home: Any) -> None:
    siris, facts, _ = home
    facts.give["subscriptions"] = {"subscriptions_per_month": 37.98, "items": [
        {"name": "Netflix", "amount": 25.99, "was": 22.99, "subscription": True, "status": None}, {"name": "Spotify", "amount": 11.99, "was": None, "subscription": True, "status": "keep"},
        {"name": "Old Gym", "amount": 50, "was": None, "subscription": True, "status": "cancelling"}, {"name": "Power", "amount": 200, "was": None, "subscription": False, "status": None}]}
    assert _say(siris, "what subscriptions do I have?") == ["2 subscriptions, about $38 a month: Netflix $25.99 and Spotify $11.99. Netflix went up from $22.99."]


def test_money_and_health_stay_out_of_what_a_hosted_model_reads(home: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.cortex import orchestrator

    siris, facts, today = home
    monkeypatch.setattr(orchestrator, "_may_leave", lambda s: True)
    facts.give["spending"] = _spend(today)
    assert "186.40" in _say(siris, "what did I spend on fuel this month?")[0]

    def said(*skip: str) -> str:   # without when it was said: a time ending in 290186 isn't the amount
        return json.dumps([{k: v for k, v in m.items() if k not in ("created_at", "id")} for m in siris.conversation.get_messages(siris.talk) if m["role"] not in skip], default=str)

    kept = said()
    assert "186" not in kept and "kept local" in kept
    assert _say(siris, "log 500ml of water", "log 250ml of water")[1] == "Logged 250 ml of water, 750 ml today."
    kept = said("user")
    assert "750" not in kept and "500" not in kept


# ---- the year ----

def test_goals_plan_day_and_walks(home: Any) -> None:
    siris, facts, _ = home
    facts.give["goals"] = {"goals": [{"title": "Run 500 km", "state": "behind", "value": 310.0, "target": 500, "unit": "km", "step": {"text": "Run 8 km this week: 1 run of about 8 km."}},
                                     {"title": "Read 12 books", "state": "on_track", "value": 11, "target": 12, "unit": ""}, {"title": "Paint the fence", "state": "open", "value": 0, "target": None}], "behind": []}
    assert _say(siris, "how are my goals going?") == ["3 goals: 1 on track and 1 behind. Behind: Run 500 km (310 of 500 km). Run 8 km this week: 1 run of about 8 km."]
    facts.give["plan"] = {"blocks": [{"start": "00:00", "end": "23:59", "title": "Write the report"}, {"start": "23:30", "end": "23:59", "title": "Call Sam"}], "left": [{"title": "x"}]}
    assert _say(siris, "what's my plan today?") == ["Write the report at 12 am then Call Sam at 11:30 pm. 1 task won't fit today."]
    facts.give["plan"] = {"blocks": [], "left": []}
    assert _say(siris, "what should I do today?") == ["Nothing's planned for the rest of today."]
    facts.give["day"] = {"events": [{"kind": "walk", "title": "Lake loop, 5 km"}, *[{"kind": "watch", "title": f"Episode {n}"} for n in range(5)]]}
    assert _say(siris, "what did I do yesterday?") == ["Yesterday: Lake loop, 5 km, Episode 0, Episode 1, Episode 2 and 2 more like that."]
    facts.give["walks"] = {"count": 4, "km": 21.5, "ascent_m": 1250}
    assert _say(siris, "how far have I walked this month?") == ["21.5 km over 4 walks this month, climbing 1,250 m."]
    assert not siris.llm.sent


def test_when_did_i_last_looks_in_sirisos(home: Any) -> None:
    siris, facts, today = home
    on = today - timedelta(days=4)
    facts.give[("search", "Bunnings")] = {"count": 4, "events": [{"day": (today - timedelta(days=n)).isoformat(), "title": t} for n, t in ((1, "Bunningsville walk"), (4, "Bunnings, $43.20"), (4, "Bunnings, $5"), (40, "Bunnings, $9"))]}
    said = _say(siris, "when did I last go to Bunnings?")[0]
    assert said.startswith(f"4 days ago, on {on:%A} {on.day}") and said.endswith(": Bunnings, $43.20. That's 2 days in the last year.")
    facts.give["search"] = {"count": 0, "events": []}
    _say(siris, "when did I last go to Narnia?")
    assert siris.llm.sent   # it may be in the notes or the calendar


def test_sirisos_being_down_goes_to_the_model(home: Any) -> None:
    siris, _, _ = home
    _say(siris, "how are my goals going?")
    assert siris.llm.sent


# ---- when you last did it ----

def test_a_job_is_kept_and_answered(home: Any) -> None:
    siris, _, today = home
    said = _say(siris, "I changed the water filter yesterday", "when did I last change the water filter?", "how long since I changed the water filter")
    day = today - timedelta(days=1)
    assert said == ["Noted: you changed the water filter yesterday.", "You last changed the water filter yesterday.", "You last changed the water filter yesterday."] and not siris.llm.sent
    assert done_log.every(siris)[0]["on"] == day.isoformat()
    assert _say(siris, "undo that")[0] and done_log.every(siris) == []


def test_usual_gap_and_overdue(home: Any) -> None:
    siris, _, today = home
    for back in (150, 120, 90):
        done_log.add(siris, "cleaned the range hood", (today - timedelta(days=back)).isoformat())
    done_log.add(siris, "mowed the lawn", (today - timedelta(days=5)).isoformat())
    said = _say(siris, "when did I last clean the range hood?", "how often do I clean the range hood?", "what jobs are overdue?", "when did I last mow the lawns")
    assert said[0].startswith("You last cleaned the range hood 3 months ago, on ") and said[0].endswith("It's usually about every 4 weeks.")
    assert said[1].startswith("About every 4 weeks, from 3 times. You last cleaned the range hood")
    assert said[2] == "1 thing overdue: you last cleaned the range hood 3 months ago, and it's usually every 4 weeks." and said[3].startswith("You last mowed the lawn 5 days ago")
    assert not siris.llm.sent


@pytest.mark.parametrize(("said", "what", "back"), [
    ("I've just mowed the lawn", "mowed the lawn", 0), ("we replaced the smoke alarm batteries 3 weeks ago", "replaced the smoke alarm batteries", 21),
    ("log that I gave the dog her tablet", "gave the dog her tablet", 0), ("I descaled the coffee machine today", "descaled the coffee machine", 0)])
def test_ways_of_saying_it(home: Any, said: str, what: str, back: int) -> None:
    siris, _, today = home
    plan = quick.plan(siris, said)
    assert plan is not None and plan.tool == "did_it" and plan.arguments["what"] == what  # type: ignore[union-attr]
    assert plan.arguments.get("on", today.isoformat()) == (today - timedelta(days=back)).isoformat()  # type: ignore[union-attr]


@pytest.mark.parametrize("said", ["I changed my mind", "I cleaned the kitchen but the sink is still blocked", "I changed the lights", "I checked the calendar and it's empty, why?", "what if I changed the filter",
                                  "I had a great day", "I had two meetings today", "I had a beer with Sam and we talked about work", "I had three kids over", "my energy bill is 5", "I washed my hands", "I changed the plan", "add a coffee", "I replaced the word cat with dog", "I weigh too much"])
def test_talk_is_not_logged(home: Any, said: str) -> None:
    siris, _, _ = home
    plan = quick.plan(siris, said)
    assert plan is None or getattr(plan, "tool", "") not in ("did_it", "health_log")


def test_an_answer_to_its_question_is_not_a_job(home: Any) -> None:
    siris, _, _ = home
    talk = siris.conversation.create_conversation()
    siris.conversation.add_message(talk, role="assistant", content="What have you tried so far?")
    assert quick.plan(siris, "I replaced the smoke alarm battery", talk) is None
    siris.conversation.add_message(talk, role="assistant", content="Try the reset button.")
    assert quick.plan(siris, "I replaced the smoke alarm battery", talk) is not None


# ---- health ----

def test_logging_reads_back_the_day(home: Any) -> None:
    siris, _, today = home
    assert _say(siris, "I had a coffee", "I've had two flat whites", "how much caffeine have I had today?", "log a glass of water", "add 1.5 litres of water", "how much water have I had?") == [
        "Logged 80 mg of caffeine.", "Logged 160 mg of caffeine, 240 mg today.", "240 mg of caffeine so far today, about 3 coffees.",
        "Logged 250 ml of water.", "Logged 1.5 L of water, 1.75 L today.", "1.75 litres of water so far today."]
    assert not siris.llm.sent
    _say(siris, "undo that")
    assert dict(siris.health.series("water_ml", today.isoformat()))[today.isoformat()] == 250


def test_weight_by_voice(home: Any) -> None:
    siris, _, today = home
    siris.health.record({"weight_kg": 84}, (today - timedelta(days=30)).isoformat(), source="manual")
    said = _say(siris, "I weigh 82.5", "what's my weight?")
    assert said[0] == "Logged 82.5 kg." and said[1].startswith("82.5 kg, today. That's 1.5 kg less than on ") and not siris.llm.sent
    assert "right" in _say(siris, "log my weight as 825.5")[0] or siris.llm.sent


@pytest.mark.parametrize(("said", "arguments"), [
    ("I took my vitamins", {"kind": "supplement", "text": "vitamins"}), ("I've just taken two panadol", {"kind": "medication", "text": "panadol"}),
    ("mood 4 out of 5", {"kind": "mood", "amount": 4}), ("log a headache", {"kind": "symptom", "text": "headache"}), ("I had a glass of red wine", {"kind": "alcohol", "amount": 1.0}),
    ("I had three beers tonight", {"kind": "alcohol", "amount": 3.0}), ("I'm 82.5 kilos", {"kind": "weight", "amount": 82.5}), ("my weight is 82 kg", {"kind": "weight", "amount": 82.0})])
def test_other_logging(home: Any, said: str, arguments: dict[str, Any]) -> None:
    siris, _, _ = home
    plan = quick.plan(siris, said)
    assert plan is not None and (plan.tool, plan.arguments) == ("health_log", arguments)  # type: ignore[union-attr]


def test_guests_and_children_dont_hear_your_money_or_health(home: Any) -> None:
    from app.core import guest

    siris, facts, today = home
    facts.give["spending"] = _spend(today)
    done_log.add(siris, "changed the water filter")
    guest.set_mode(siris, True)
    try:
        said = _say(siris, "what did I spend on fuel this month?", "how much water have I had?", "when did I last change the water filter?", "I had a coffee")
        assert said == ["Fine."] * 4 and facts.asked == []
    finally:
        guest.set_mode(siris, False)


# ---- the rest ----

def test_things_news_and_plex(home: Any) -> None:
    siris, _, today = home
    end = today + timedelta(days=200)
    siris.tools._tools["things_find"] = _Fixed("things_find", [{"name": "dishwasher", "bought": (today - timedelta(days=500)).isoformat(), "shop": "Harvey Norman", "price": 1299, "warranty_until": end.isoformat()}])  # noqa: SLF001
    siris.tools._tools["news_brief"] = _Fixed("news_brief", {"stories": [{"title": "Rain on the way."}, {"title": "Trains run late"}], "episodes": []})  # noqa: SLF001
    siris.tools._tools["plex_search"] = _Fixed("plex_search", [{"title": "Dune", "type": "movie", "year": 2021}, {"title": "Dune: Part Two", "type": "movie", "year": 2024}, {"title": "Dune Buggy", "type": "track"}])  # noqa: SLF001
    said = _say(siris, "is the dishwasher still under warranty?", "when did we buy the dishwasher?", "what's the news?", "is Dune on Plex?", "do we have Barbie on Plex")
    assert said[0] == f"Yes, the dishwasher is covered until {end.day} {end:%B %Y}, another 7 months."
    assert said[1].startswith("You bought the dishwasher 16 months ago") and said[1].endswith("from Harvey Norman for $1,299.")
    assert said[2] == "The headlines:\n- Rain on the way\n- Trains run late" and said[3] == "Yes: Dune (2021)." and said[4] == "No, I can't find Barbie on Plex."


def test_a_parcel_arrived(home: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    siris, _, _ = home

    class _Parcels:
        def active(self) -> list[dict[str, Any]]:
            return [{"id": 7, "label": "Running shoes"}, {"id": 8, "label": "Desk lamp"}]

    monkeypatch.setattr(siris, "parcels", _Parcels(), raising=False)
    siris.tools._tools["parcel_done"] = _Fixed("parcel_done", {})  # noqa: SLF001
    plan = quick.plan(siris, "my running shoes arrived")
    assert plan is not None and (plan.tool, plan.arguments) == ("parcel_done", {"parcel_id": 7})  # type: ignore[union-attr]
    assert quick.plan(siris, "my parcel arrived") is None   # which of the two?
