"""NEXT_VERSION: the calendar is remembered, so the pages that wait for it are quick."""

import threading
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.calendar.client import CalendarClient, CalendarSet
from app.calendar.remember import FRESH_SECONDS, STALE_SECONDS, RememberedCalendar
from app.plugins.builtin.calendar import CalendarCreateEventTool
from app.plugins.builtin.home_assistant import HomeAssistantGetTodoItemsTool
from app.weather.client import WeatherClient

NOW = datetime.now(UTC).replace(microsecond=0)


def _event(name, start, hours=1):
    return {"summary": name, "start": start.isoformat(), "end": (start + timedelta(hours=hours)).isoformat(), "calendar": "Home"}


class Source:
    name = "iCloud"

    def __init__(self, events):
        self.events, self.reads, self.broken = list(events), 0, False

    def events_between(self, start, end):
        self.reads += 1
        if self.broken:
            raise ConnectionError("iCloud is down")
        return list(self.events)

    def create_event(self, summary, start, end, **kw):
        self.events.append(_event(summary, start))
        return {"summary": summary}


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def _until(check):
    for _ in range(200):
        if check():
            return True
        time.sleep(0.01)
    return False


def test_one_read_answers_every_question_in_the_window():
    src = Source([_event("Dentist", NOW + timedelta(hours=3)), _event("Holiday", NOW + timedelta(days=40)), _event("Last week", NOW - timedelta(days=7))])
    cal = RememberedCalendar(src, clock=Clock())
    assert [e["summary"] for e in cal.events_between(NOW, NOW + timedelta(days=1))] == ["Dentist"]
    assert [e["summary"] for e in cal.events_between(NOW, NOW + timedelta(days=60))] == ["Dentist", "Holiday"]
    assert [e["summary"] for e in cal.events_between(NOW - timedelta(days=10), NOW)] == ["Last week"]
    assert src.reads == 1


def test_an_older_answer_comes_at_once_and_is_refreshed_behind():
    clock, src = Clock(), Source([_event("Old", NOW + timedelta(hours=1))])
    cal = RememberedCalendar(src, clock=clock)
    cal.events_between(NOW, NOW + timedelta(days=1))
    src.events = [_event("New", NOW + timedelta(hours=1))]
    clock.now += FRESH_SECONDS + 1
    assert [e["summary"] for e in cal.events_between(NOW, NOW + timedelta(days=1))] == ["Old"]
    assert _until(lambda: [e["summary"] for e in cal.events_between(NOW, NOW + timedelta(days=1))] == ["New"])


def test_a_calendar_that_stays_down_is_an_error_once_the_answer_is_too_old():
    clock, src = Clock(), Source([_event("Dentist", NOW + timedelta(hours=1))])
    cal = RememberedCalendar(src, clock=clock)
    cal.events_between(NOW, NOW + timedelta(days=1))
    src.broken = True
    clock.now += STALE_SECONDS - 1
    assert cal.events_between(NOW, NOW + timedelta(days=1))
    clock.now += 2
    with pytest.raises(ConnectionError):
        cal.events_between(NOW, NOW + timedelta(days=1))


def test_outside_the_window_asks_the_calendar():
    src = Source([])
    cal = RememberedCalendar(src, clock=Clock())
    cal.events_between(NOW - timedelta(days=300), NOW)
    cal.events_between(NOW - timedelta(days=300), NOW)
    assert src.reads == 2


def test_all_day_events_use_the_local_day():
    src = Source([{"summary": "Bin day", "start": "2026-12-24", "end": "2026-12-25", "calendar": "Home"}])
    cal = RememberedCalendar(src, timezone="Australia/Melbourne")
    midnight = datetime.fromisoformat("2026-12-24T00:00:00+11:00")
    assert cal._overlaps(src.events[0], midnight, midnight + timedelta(hours=1))
    assert not cal._overlaps(src.events[0], midnight + timedelta(days=1), midnight + timedelta(days=2))


def test_adding_an_event_shows_straight_away_and_clashes_are_checked_live():
    src = Source([])
    both = CalendarSet(RememberedCalendar(src, clock=Clock()))
    assert both.events_between(NOW, NOW + timedelta(days=1)) == []
    tool = CalendarCreateEventTool(both)
    src.events.append(_event("Added on the phone", NOW + timedelta(hours=1)))
    args = {"summary": "Gym", "start": (NOW + timedelta(hours=1)).isoformat(), "end": (NOW + timedelta(hours=2)).isoformat()}
    assert [e["summary"] for e in tool.dry_run(**args)["conflicts"]] == ["Added on the phone"]
    tool.run(**args)
    assert tool.verify(args, None).verified
    assert {e["summary"] for e in both.events_between(NOW, NOW + timedelta(days=1))} == {"Added on the phone", "Gym"}


def test_many_askers_at_once_share_one_read():
    gate, src = threading.Event(), Source([])
    slow = src.events_between
    src.events_between = lambda a, b: (gate.wait(2), slow(a, b))[1]
    cal = RememberedCalendar(src, clock=Clock())
    askers = [threading.Thread(target=cal.events_between, args=(NOW, NOW + timedelta(days=1))) for _ in range(6)]
    [t.start() for t in askers]
    gate.set()
    [t.join() for t in askers]
    assert src.reads == 1


def test_the_list_of_calendars_is_asked_for_once_and_again_after_an_error():
    asked = []

    class Cal:
        name, fail = "Home", False

        def search(self, **kw):
            if Cal.fail:
                raise ConnectionError("gone")
            return []

    client = CalendarClient("https://example.invalid/", "u", "p")
    client._dav_client = type("Dav", (), {"principal": lambda self: type("P", (), {"calendars": lambda self: asked.append(1) or [Cal(), Cal()]})()})()
    client.events_between(NOW, NOW)
    client.events_between(NOW, NOW)
    assert len(asked) == 1
    Cal.fail = True
    with pytest.raises(ConnectionError):
        client.events_between(NOW, NOW)
    Cal.fail = False
    client.events_between(NOW, NOW)
    assert len(asked) == 2


def test_a_list_home_assistant_calls_unavailable_is_not_asked():
    asked = []

    class HA:
        def list_states(self, domain):
            return [{"entity_id": "todo.shopping", "state": "2"}, {"entity_id": "todo.old_google", "state": "unavailable"}]

        def get_todo_items(self, eid, status=None):
            asked.append(eid)
            return [{"summary": "milk"}]

    out = HomeAssistantGetTodoItemsTool(HA()).run()
    assert asked == ["todo.shopping"]
    assert {o["list"] for o in out} == {"todo.shopping", "todo.old_google"}


def test_the_same_forecast_is_asked_for_once():
    asked = []

    def answer(request):
        asked.append(str(request.url))
        return httpx.Response(200, json={"current": {"temperature_2m": 20, "weather_code": 0}})

    w = WeatherClient("https://weather.invalid", -37.8, 145.0, transport=httpx.MockTransport(answer))
    assert w.current()["temperature_c"] == w.current()["temperature_c"] == 20
    assert len(asked) == 1
    w.forecast(days=2)
    assert len(asked) == 2
