"""Comparing days, weeks and months, and what was tidied beside it (4.137.0's round)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.core.siris import get_siris
from app.cortex import compare, instant, jot, sums
from app.household import shop

TODAY = date(2026, 12, 29)   # a Tuesday
ZONE = ZoneInfo("Australia/Melbourne")


@pytest.fixture
def siris(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Ten weeks of nights and days. A night is kept under the morning after."""
    s = get_siris()
    from app.cortex import trends

    monkeypatch.setattr(s.settings, "timezone", "Australia/Melbourne")
    now = datetime(2026, 12, 29, 10, 0, tzinfo=ZONE)
    for module in (compare, trends, instant):
        monkeypatch.setattr(module, "_now", lambda _s: now)
    nights, steps, weight, beds = {}, {}, {}, {}
    for i in range(70):
        on = TODAY - timedelta(days=i)
        weekend = (on - timedelta(days=1)).weekday() in (4, 5)
        nights[on.isoformat()] = {TODAY: 6.5, date(2026, 12, 28): 5.5, date(2026, 12, 27): 8.5}.get(on, 8.0 if weekend else 7.0)
        steps[on.isoformat()] = 12000 if on.weekday() == 5 else 9000 if on.month == 12 else 7000
        weight[on.isoformat()] = 78 + i * 0.05
        beds[on.isoformat()] = {"start": datetime.combine(on - timedelta(days=1), datetime.min.time(), ZONE).replace(hour=23).isoformat(), "end": datetime.combine(on, datetime.min.time(), ZONE).replace(hour=6, minute=30).isoformat()}
    data = {"sleep_hours": nights, "steps": steps, "weight_kg": weight}

    def rows(_s: Any, metric: str, start: date, end: date) -> list[tuple[str, float]]:
        return [(d, v) for d, v in sorted(data.get(metric, {}).items()) if start.isoformat() <= d <= end.isoformat()]

    monkeypatch.setattr(compare, "rows", rows)
    monkeypatch.setattr(trends, "rows", rows)
    monkeypatch.setattr(s.health, "sleep_times", lambda since: {d: v for d, v in beds.items() if d >= since})
    monkeypatch.setattr(compare, "_asks", lambda _s, *tools: "health_history" in tools)
    yield s


def _say(siris: Any, text: str) -> str | None:
    for _, shape, build in [*compare.SHAPES, *compare.LAST]:
        if (m := shape.match(text)) and (found := build(siris, m)) is not None:
            return found.say(*[{} for _ in found.calls])
    return None


@pytest.mark.parametrize(("asked", "said"), [
    ("did I sleep better last night than the night before", "Yes: 6 h 30 min last night, against 5 h 30 min the night before."),
    ("how did I sleep on saturday compared to sunday", "3 h more: 8 h 30 min on Saturday night, against 5 h 30 min on Sunday night."),
    ("compare last night with the night before", "1 h more: 6 h 30 min last night, against 5 h 30 min the night before."),
    ("did I walk more this month than last month", "Yes: 9,429 steps a day this month, against 7,667 steps last month."),
    ("did I walk less this month than last month", "No: 9,429 steps a day this month, against 7,667 steps last month."),
    ("do I weigh less than I did in november", "Yes: 78.2 kg over the last 7 days, against 80.2 kg in November."),
    ("do I sleep better on weekends", "Yes: 8 h 2 min a night at weekends, against 6 h 58 min on weeknights, over the last 10 weeks."),
    ("what day do I walk the most", "Saturdays: 12,000 steps on average, against 7,800 steps on Mondays, over the last 10 weeks."),
    ("what was my worst night this month", "5 h 30 min, Sunday night. That's the worst this month."),
    ("what was my best sleep this week", "6 h 30 min, last night. That's the best this week."),
    ("when did I last sleep more than 8 hours", "Saturday night: 8 h 30 min."),
    ("when did I last do 10k steps", "On Saturday: 12,000 steps."),
    ("when did I last do 20000 steps", "Not in the 70 days I have: 20,000 or more steps. The most was 12,000 steps."),
    ("what did I weigh on friday", "78.2 kg on Friday."),
    ("which month did I walk the most", "December: 9,429 steps a day, out of the 2 months I have."),
    ("what time did I go to bed on saturday", "You were asleep at 11 pm on Saturday night."),
    ("what time do I usually wake up", "Awake at about 6:30 am on average over the last fortnight, from 6:30 am to 6:30 am."),
])
def test_what_it_says(siris: Any, asked: str, said: str) -> None:
    assert _say(siris, asked) == said


@pytest.mark.parametrize("asked", [
    "how did you sleep last night", "how was the footy on saturday", "compare the hue and the lifx", "was it colder last week than this week", "how many steps did I do last night", "what should I do this weekend",
    "is the shop open on sundays", "who won on saturday", "how did Jo sleep last night", "how was work last week", "what did I do on saturday", "will I sleep better next week than last week"])
def test_what_it_leaves_alone(siris: Any, asked: str) -> None:
    assert _say(siris, asked) is None


def test_two_days_into_a_week_it_takes_seven(siris: Any) -> None:
    said = _say(siris, "compare this week with last week") or ""
    assert said == "Nothing much changed over the last 7 days. About the same: sleep, steps and weight."


def test_nothing_kept_is_not_the_same_as_the_same(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(compare, "rows", lambda *a: [])
    assert _say(siris, "did I sleep better last night than the night before") == "I have no sleep for either."
    assert _say(siris, "what was my worst night this month") == "I have no sleep this month."
    assert _say(siris, "compare november and december") == "I don't have enough from December and November to compare yet."


def test_totals_are_held_to_the_same_point() -> None:
    a, b = compare.Span(date(2026, 12, 1), date(2026, 12, 10), "this month", "month"), compare.Span(date(2026, 11, 1), date(2026, 11, 30), "last month", "month")
    cut = compare._by_then(a, b, date(2026, 12, 10))  # noqa: SLF001
    assert (cut.end, cut.label) == (date(2026, 11, 10), "by the same point last month")
    assert compare._by_then(a, b, date(2026, 12, 20)) is b  # noqa: SLF001


@pytest.mark.parametrize(("text", "today", "start", "end"), [
    ("last month", date(2027, 1, 5), date(2026, 12, 1), date(2026, 12, 31)), ("last weekend", date(2026, 12, 27), date(2026, 12, 19), date(2026, 12, 20)),
    ("last weekend", date(2026, 12, 29), date(2026, 12, 26), date(2026, 12, 27)), ("in november", date(2026, 3, 1), date(2025, 11, 1), date(2025, 11, 30)),
    ("on tuesday", date(2026, 12, 29), date(2026, 12, 22), date(2026, 12, 22)), ("the last 10 days", date(2026, 12, 29), date(2026, 12, 20), date(2026, 12, 29))])
def test_times(text: str, today: date, start: date, end: date) -> None:
    got = compare.spans(text, today)
    assert got is not None and [(s.start, s.end) for s in got[0]] == [(start, end)] and got[1] == ""


def test_the_month_before_goes_over_a_new_year() -> None:
    got = compare.spans("last month the month before", date(2027, 1, 5))
    assert got is not None and got[0][1].start == date(2026, 11, 1)


def test_guests_are_not_told(client: TestClient) -> None:
    s = get_siris()
    from app.core import guest

    guest.set_mode(s, True, None)
    try:
        assert instant.match(s, "did I sleep better last night than the night before") is None
        assert instant.match(s, "what's my sleep debt") is None
    finally:
        guest.set_mode(s, False, None)


@pytest.mark.parametrize(("asked", "said"), [
    ("how many grams in 2 cups of flour", "About 300 g."), ("how many grams in a cup and a half of rice", "About 300 g."), ("how much does a cup of sugar weigh", "About 220 g."),
    ("how many cups is 300 g of flour", "About 2 cups."), ("a tablespoon of butter in grams", "About 20 g."), ("how many grams in half a cup of sugar", "About 110 g."),
    ("how many grams in 1/2 cup of sugar", "About 110 g."), ("how many grams in 2 cups of gravel", None), ("how much is a cup of coffee", None)])
def test_cups(asked: str, said: str | None) -> None:
    assert sums.cups(asked) == said


def test_two_things_to_buy() -> None:
    assert jot.items("bread and butter") == ["bread", "butter"]
    assert jot.items("bread and butter pudding") == ["bread and butter pudding"]
    assert jot.items("salt and pepper") == ["salt and pepper"]


def test_a_timer_by_name(client: TestClient) -> None:
    s = get_siris()
    for text in ("start a 12 minute timer called pasta", "set a timer called pasta for 12 minutes"):
        made = jot.plan(s, text)
        assert made is not None and made.arguments["message"] == "Pasta timer finished" and made.arguments["in_minutes"] == 12


def test_a_trip_that_just_ended(client: TestClient) -> None:
    s = get_siris()
    try:
        s.state.set(shop.TRIP_KEY, None)
        s.state.set(shop.OVER_KEY, {"at": datetime.now(UTC).isoformat(), "left": ["Milk"]})
        assert shop.just_over(s) == ["Milk"]
        s.state.set(shop.OVER_KEY, {"at": (datetime.now(UTC) - timedelta(minutes=16)).isoformat(), "left": ["Milk"]})
        assert shop.just_over(s) is None
    finally:
        s.state.set(shop.OVER_KEY, None)


def test_actually_no_means_what_was_just_done(client: TestClient) -> None:
    from app.core import undo
    from app.cortex import quick

    s = get_siris()
    before = s.state.get(undo.KEY)
    try:
        c = s.conversation.create_conversation()
        s.conversation.add_message(c, "user", "turn on the kitchen light")
        undo.add(s, "turned on Kitchen", [])
        s.conversation.add_message(c, "assistant", "Done. The Kitchen is on.")
        assert (found := quick.plan(s, "actually no", c)) is not None and found.tool == "undo_last"
        s.conversation.add_message(c, "user", "what time is it")
        s.conversation.add_message(c, "assistant", "It's 10 am.")
        assert quick.plan(s, "actually no", c) is None
        other = s.conversation.create_conversation()
        s.conversation.add_message(other, "assistant", "Shall I turn them off?")
        assert quick.plan(s, "actually no", other) is None
    finally:
        s.state.set(undo.KEY, before)


def test_a_house_not_answering_after_a_trip_stops_nothing_else(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.cortex import quick, shopping
    from app.household import usuals

    s = get_siris()

    def down(*_a: Any) -> None:
        raise ValueError("I can't find a shopping list in Home Assistant.")

    monkeypatch.setattr(shopping, "_on_it", down)
    monkeypatch.setattr(usuals, "_the_list", down)
    monkeypatch.setattr(s, "_home_assistant_client", object(), raising=False)
    try:
        s.state.set(shop.OVER_KEY, {"at": datetime.now(UTC).isoformat(), "left": ["Milk"]})
        assert shopping.command(s, "set a timer for 5 minutes") is None
        found = quick.plan(s, "set a timer for 5 minutes")
        assert found is not None and found.tool == "set_reminder"
    finally:
        s.state.set(shop.OVER_KEY, None)
