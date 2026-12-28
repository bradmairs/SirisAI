"""Round forty-seven: keeping count of anything, a film's facts, and small questions that needn't reach the model."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.core import undo
from app.core.user_context import set_current_user_id
from app.cortex import counting, dated, films, instant, odds, sums
from app.household import tally
from app.media import title_facts
from app.people import gifts

MELB = ZoneInfo("Australia/Melbourne")
NOW = datetime(2026, 12, 30, 3, 0, tzinfo=UTC)   # Wednesday, 2 pm in Melbourne
TODAY = date(2026, 12, 30)


@pytest.fixture
def siris(client: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    from app.core import guest
    from app.core.siris import get_siris

    s = get_siris()
    monkeypatch.setattr(s.settings, "timezone", "Australia/Melbourne")
    monkeypatch.setattr(tally, "_today", lambda _s: TODAY)
    for module in (counting, odds):
        monkeypatch.setattr(module, "_now", lambda _s: NOW.astimezone(MELB))
    guest.set_mode(s, False)

    def clear() -> None:   # the other files share this database
        for key in ("tally", "tally:jo", gifts.KEY):
            s.state.set(key, None)

    clear()
    yield s
    clear()
    set_current_user_id("default")


def do(siris: Any, text: str) -> str:
    plan = counting.command(siris, text)
    assert plan is not None, text
    return str(siris.tools.get(plan.tool).run(**plan.arguments)["message"])


def ask(siris: Any, text: str, shapes: Any = counting.SHAPES) -> str | None:
    found = instant._find(siris, text, shapes)  # noqa: SLF001
    if found is None:
        return None
    return str(found.say(*[siris.tools.get(name).run(**arguments) for name, arguments in found.calls]))


# ---- counting ----

def test_it_adds_up_what_you_do(siris: Any) -> None:
    assert "30 push ups today" in do(siris, "I did 30 push ups")
    assert "That makes 45 push ups today" in do(siris, "I did another 15 push-ups")   # the same thing, written another way
    assert do(siris, "I did 10 pushups yesterday") == "Noted, 10 push ups yesterday."
    assert ask(siris, "how many push ups this week") == "55 push ups this week, over 2 days."
    assert ask(siris, "how many push ups have I done today") == "45 push ups today."
    assert ask(siris, "what's my best day for push ups") == "Your most is 45 push ups, on Wednesday 30 December."


def test_minutes_are_kept_as_time(siris: Any) -> None:
    assert "30 minutes of guitar" in do(siris, "I practised guitar for half an hour")
    do(siris, "I practised guitar for 45 minutes")
    assert ask(siris, "how much guitar this week") == "1 h 15 min of guitar this week."
    assert ask(siris, "how long have I practised guitar this week") == "1 h 15 min of guitar this week."


def test_a_target_says_whats_left(siris: Any) -> None:
    do(siris, "I did 30 push ups")
    assert "70 to go this week" in do(siris, "I want to do 100 push ups a week")
    assert "30 to go this week" in do(siris, "I did 40 push ups")
    assert "That's your weekly 100 push ups done." in do(siris, "I did 30 push ups")
    assert "target is 100 a week" in str(ask(siris, "what are you counting"))
    do(siris, "remove my push ups target")
    assert tally.report(siris, "push ups")["aim"] is None


def test_last_week_is_compared_by_the_same_day(siris: Any) -> None:
    for days, n in ((7, 20), (8, 10), (4, 500), (0, 40)):   # Saturday's 500 came later in that week
        tally.add(siris, "push ups", n, (TODAY - timedelta(days=days)).isoformat())
    assert ask(siris, "how many push ups this week") == "40 push ups this week, up from 30 by this day last week."


def test_undo_takes_back_one_and_a_whole_count(siris: Any) -> None:
    def back(arguments: dict[str, Any], result: Any) -> None:
        _, steps = undo.reverse("keep_count", arguments, result, None) or ("", [])
        assert steps
        for step in steps:
            siris.tools.get(step["tool"]).run(**step["arguments"])

    tool = siris.tools.get("keep_count")
    tool.run(what="push ups", number=30)
    tally.aim(siris, "push ups", 100)
    back({"what": "push ups", "number": 5}, tool.run(what="push ups", number=5))
    assert tally.report(siris, "push ups")["total"] == 30
    back({"action": "change", "number": 20}, tool.run(action="change", number=20))
    assert tally.report(siris, "push ups")["total"] == 30
    gone = counting.command(siris, "forget my push ups count")
    assert gone is not None
    result = tool.run(**gone.arguments)
    assert tally.report(siris)["counted"] == []
    back(gone.arguments, result)
    assert tally.report(siris, "push ups")["total"] == 30 and tally.report(siris, "push ups")["aim"]["n"] == 100


def test_what_belongs_elsewhere_is_left_alone(siris: Any) -> None:
    for text in ("I read 2 emails", "I did 2 sets of bench", "add 2 eggs", "I made 3 sandwiches", "I did 3 things", "I walked 5 km", "forget my coffee", "I read 20 pages?", "I did one of them", "log 2 coffees", "I did it"):
        assert counting.command(siris, text) is None, text
    assert ask(siris, "how many tasks today") is None
    assert ask(siris, "how much did I spend this week") is None


def test_each_person_has_their_own_and_guests_have_none(siris: Any) -> None:
    from app.core import guest
    from app.core.siris import _CATEGORY_NAMES

    tally.add(siris, "push ups", 30)
    set_current_user_id("jo")
    assert tally.report(siris)["counted"] == []
    set_current_user_id("default")
    assert all(guest.is_personal_tool(name, _CATEGORY_NAMES[name]) for name in ("keep_count", "counted"))


def test_a_number_that_makes_no_sense_is_refused(siris: Any) -> None:
    for n in (0, -4, 1e9):
        with pytest.raises(ValueError):
            tally.add(siris, "push ups", n)
    with pytest.raises(ValueError, match="hasn't happened"):
        tally.add(siris, "push ups", 5, (TODAY + timedelta(days=1)).isoformat())


# ---- films ----

DUNE = {"id": 7, "title": "Dune", "year": 2021, "runtime": 155, "overview": "A noble family takes over a desert planet. Then it all goes wrong for them.", "hasFile": True, "genres": ["Science Fiction"], "ratings": {"imdb": {"value": 8.0, "votes": 900000}}}
ANDOR = {"id": 3, "title": "Andor", "year": 2022, "runtime": 45, "status": "ended", "seasons": [{"seasonNumber": 0}, {"seasonNumber": 1}, {"seasonNumber": 2}], "statistics": {"episodeFileCount": 24}}


class Arr:
    def __init__(self, routes: dict[str, Any]) -> None:
        self.asked: list[str] = []

        def answer(request: httpx.Request) -> httpx.Response:
            self.asked.append(request.url.path)
            if routes.get("down"):
                raise httpx.ConnectError("away")
            return httpx.Response(200, json=routes.get(request.url.path, []))

        self._client = httpx.Client(base_url="http://arr", transport=httpx.MockTransport(answer))


@pytest.fixture
def shelf(siris: Any, monkeypatch: pytest.MonkeyPatch) -> tuple[Arr, Arr]:
    from app.plugins.builtin.title_facts import TitleFactsTool

    cast = [{"type": "cast", "personName": "Paul Example", "character": "The Heir", "order": 0}, {"type": "crew", "job": "Director", "personName": "Denis Example"}]
    radarr, sonarr = Arr({"/api/v3/movie": [DUNE], "/api/v3/credit": cast}), Arr({"/api/v3/series": [ANDOR]})
    monkeypatch.setattr(siris, "_radarr_client", radarr, raising=False)
    monkeypatch.setattr(siris, "_sonarr_client", sonarr, raising=False)
    monkeypatch.setattr(siris, "_library_titles", (0.0, frozenset()), raising=False)
    tool, get = TitleFactsTool(siris), siris.tools.get
    monkeypatch.setattr(siris.tools, "get", lambda name: tool if name == "title_facts" else get(name))
    return radarr, sonarr


def test_a_films_facts_come_from_the_library(siris: Any, shelf: Any) -> None:
    assert ask(siris, "how long is Dune", films.SHAPES) == "Dune (2021) runs for 2 hours and 35 minutes."
    assert ask(siris, "who's in Dune", films.SHAPES) == "Dune (2021) has Paul Example as The Heir."
    assert ask(siris, "who directed Dune", films.SHAPES) == "Dune (2021) was directed by Denis Example."
    assert "scores 8 out of 10 on IMDb" in str(ask(siris, "is Dune any good", films.SHAPES))
    assert "desert planet." in str(ask(siris, "what's Dune about", films.SHAPES))
    assert ask(siris, "how many seasons of Andor are there", films.SHAPES) == "Andor (2022) has finished, after 2 seasons."


def test_other_questions_that_look_the_same_arent_films(siris: Any, shelf: Any) -> None:
    for text in ("how long is the drive", "who's in the kitchen", "is the coffee any good", "what's this about"):
        assert ask(siris, text, films.SHAPES) is None, text
    assert shelf[0].asked.count("/api/v3/movie") <= 1   # one look, then kept


def test_a_radarr_thats_away_answers_no(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(siris, "_radarr_client", Arr({"down": True}), raising=False)
    monkeypatch.setattr(siris, "_sonarr_client", None, raising=False)
    monkeypatch.setattr(siris, "_library_titles", (0.0, frozenset()), raising=False)
    assert title_facts.known(siris, "Dune") is False


# ---- odds and ends ----

@pytest.mark.parametrize(("text", "said"), [
    ("what's 5 feet 11 in centimetres", "5 ft 11 is 180 cm."),
    ("if it's 3pm here what time is it in New York", "3 pm is 11 pm the day before in New York."),
    ("what's the time difference with London", "London is 11 hours behind here at the moment."),
    ("is there daylight saving in Queensland", "No, Queensland doesn't have daylight saving."),
    ("when do the clocks go back", "The clocks go back an hour on Sunday 4 April 2027."),
])
def test_places_and_sizes(siris: Any, text: str, said: str) -> None:
    assert ask(siris, text, odds.SHAPES) == said


def test_your_birthday_gives_your_age(siris: Any) -> None:
    plan = odds.command(siris, "my birthday is 5 March 1990")
    assert plan is not None and plan.arguments == {"content": "My birthday is 5 March 1990"}
    kept = siris.tools.get(plan.tool).run(**plan.arguments)
    try:
        assert ask(siris, "how old am I", odds.SHAPES) == "You're 36, and turn 37 on 5 March."
        assert str(ask(siris, "how many days until my birthday", odds.SHAPES)).startswith("65 days")
    finally:
        for r in siris.memory.list_all():
            if r["content"] == "My birthday is 5 March 1990":
                siris.memory.delete(r["id"])
    assert kept is not None
    assert odds.command(siris, "my birthday is 5 March 2090") is None


def test_a_birthday_on_29_february() -> None:
    assert odds._next((29, 2, 2000), TODAY) == date(2027, 3, 1)  # noqa: SLF001
    assert odds._next((29, 2, 2000), date(2028, 1, 5)) == date(2028, 2, 29)  # noqa: SLF001


def test_choosing_picks_a_person_and_not_the_job(siris: Any) -> None:
    for _ in range(12):
        assert ask(siris, "who should do the dishes, me or Sam", odds.SHAPES) in ("You, I'm afraid.", "Sam.")
        assert ask(siris, "who should cook tonight Jo or Sam", odds.SHAPES) in ("Jo.", "Sam.")
        assert ask(siris, "pick one: red, green or blue", odds.SHAPES) in ("Red.", "Green.", "Blue.")


@pytest.mark.parametrize(("text", "said"), [
    ("what's a third of 90", "A third of 90 is 30."), ("how many minutes in a day", "1,440."), ("how many days in February", "28 in February 2027."),
    ("how many days are there in a year", "365, or a day more in a leap year."), ("how many seconds in 2 hours", "7,200."), ("what season is it", "It's summer, until the end of February."),
    ("when does summer end", "Sunday 28 February 2027, in 60 days."), ("when does winter start", "Tuesday 1 June 2027, in 153 days."),
])
def test_known_things(text: str, said: str) -> None:
    assert sums.known(text, TODAY) == said


def test_the_season_through_the_year() -> None:
    for month, name, end in ((1, "summer", "February"), (3, "autumn", "May"), (8, "winter", "August"), (11, "spring", "November")):
        assert sums.known("what season is it", date(2026, month, 15)) == f"It's {name}, until the end of {end}."
    assert sums.known("what season is it", date(2026, 7, 1), south=False) == "It's summer, until the end of August."
    assert sums.known("when does summer end", date(2027, 1, 5)) == "Sunday 28 February, in 54 days."
    assert "February 2028" in str(sums.known("when does summer end", date(2027, 3, 5)))


def test_until_five_is_the_next_five() -> None:
    now = datetime(2026, 12, 30, 14, 0, tzinfo=MELB)
    assert sums.clock_left("how long is it until 5", now) == sums.clock_left("how long is it until 5pm", now)
    assert sums.clock_left("how long is it until 1", now) == sums.clock_left("how long is it until 1am", now)


def test_two_alarms_ask_which(siris: Any) -> None:
    from app.cortex.clarify import Question

    now = datetime.now(UTC)
    word = sorted(dated.ALARMS)[0]
    ids = [siris.reminders.create(word, now + timedelta(hours=h))["id"] for h in (9, 33)]
    try:
        asked = dated._stop_alarm(siris, "cancel my alarm")  # noqa: SLF001
        assert isinstance(asked, Question) and asked.text.startswith("Which alarm:") and len(asked.options) == 2
        assert [o.arguments["reminder_id"] for o in asked.options] == ids
    finally:
        for i in ids:
            siris.reminders.cancel(i)


def test_two_people_with_one_first_name(siris: Any) -> None:
    gifts.add(siris, "Sam Example", "a scarf")
    assert gifts.of(siris, "Sam")["ideas"] == ["a scarf"]
    gifts.add(siris, "Sam Sample", "a lamp")
    assert gifts.of(siris, "Sam")["ideas"] == ["a scarf (for Sam Example)", "a lamp (for Sam Sample)"]
    assert gifts.of(siris, "Sam Sample")["ideas"] == ["a lamp"]
