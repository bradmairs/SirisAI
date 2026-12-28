"""NEXT_VERSION: reminders through the day, when to leave, and one thing against another."""

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.cortex import anchored, change, dated
from app.reminders import repeat
from tests.test_round_twenty import _state
from tests.test_round_twenty import home as home  # noqa: F401 - the fixture
from tests.test_round_twentyfive import house as house  # noqa: F401 - the fixture
from tests.test_round_twentythree import ask as ask  # noqa: F401 - the fixture

MEL = ZoneInfo("Australia/Melbourne")


def _local(*at: int) -> datetime:
    return datetime(*at, tzinfo=MEL)  # type: ignore[arg-type]


# ---- through the day ----

def test_every_two_hours_in_the_day() -> None:
    rule = repeat.rule("every 2 hours", _local(2026, 12, 9, 10, 15))
    assert rule == "mins:120@08:00-21:00" and repeat.words(rule) == "every 2 hours, 8 am to 9 pm"
    at = _local(2026, 12, 9, 10, 15).astimezone(UTC)
    seen = [at]
    for _ in range(7):
        at = repeat.following(rule, at, MEL, at)
        seen.append(at)
    assert [f"{t.astimezone(MEL):%d %H:%M}" for t in seen] == ["09 10:15", "09 12:15", "09 14:15", "09 16:15", "09 18:15", "09 20:15", "10 08:00", "10 10:00"]
    # Switched off for a while: the next one is ahead, still on the same beat.
    assert f"{repeat.following(rule, _local(2026, 12, 9, 15, 0).astimezone(UTC), MEL, seen[0]).astimezone(MEL):%H:%M}" == "16:15"


def test_the_beat_survives_the_clocks_changing() -> None:
    rule = "mins:180@08:00-21:00"
    was = _local(2026, 10, 3, 20, 0).astimezone(UTC)
    assert f"{repeat.following(rule, was, MEL, was).astimezone(MEL):%d %H:%M}" == "04 08:00"


def test_only_until_then() -> None:
    rule = repeat.rule("every 30 minutes from 16:10 to 18:00 only on 2026-12-09", _local(2026, 12, 9, 16, 40))
    assert rule == "mins:30@16:10-18:00!2026-12-09" and repeat.words(rule) == "every 30 minutes until 6 pm"
    last = _local(2026, 12, 9, 17, 40).astimezone(UTC)
    with pytest.raises(repeat.Finished):
        repeat.following(rule, last, MEL, last)


@pytest.mark.parametrize("bad", ["every 5 minutes", "every 13 hours", "every 2 hours from 17:00 to 09:00", "every 0 hours"])
def test_too_often_or_backwards(bad: str) -> None:
    with pytest.raises(ValueError):
        repeat.rule(bad, _local(2026, 12, 9, 10, 0))


def _plan(h: Any, said: str, now: datetime) -> Any:
    return dated.plan(h.siris, said, now.astimezone(UTC))


def test_saying_it(house: Any) -> None:
    now = _local(2026, 12, 9, 10, 15)
    found = _plan(house, "remind me every 2 hours to stretch", now)
    assert found.arguments == {"message": "Stretch", "at": "2026-12-09T12:15", "repeat": "every 120 minutes from 08:00 to 21:00"}
    assert found.reply == 'Okay, I\'ll remind you to stretch every 2 hours, 8 am to 9 pm, starting at 12:15 pm. To end it, say "cancel the stretch reminder".'
    assert _plan(house, "remind me to check the oven every 30 minutes until 6pm", now).arguments["repeat"] == "every 30 minutes from 10:15 to 18:00 only on 2026-12-09"
    assert _plan(house, "remind me every hour until 5 to stand up", now).reply == "Okay, I'll remind you to stand up every hour until 5 pm, starting at 11:15 am."
    late = _plan(house, "remind me hourly to stretch", _local(2026, 12, 9, 20, 30))
    assert late.arguments["at"] == "2026-12-10T08:00" and "starting tomorrow at 8:00 am" in late.reply
    for said in ("remind me every 5 minutes to breathe", "remind me every 2 hours to stretch when I'm home", "remind me every 2 hours until 11am to stretch"):
        assert _plan(house, said, now) is None, said


def test_it_comes_round_and_ends(house: Any) -> None:
    from app.plugins.builtin.reminders import CancelReminderTool, SetReminderTool

    store = house.siris.reminders
    for r in store.list_pending():
        store.cancel(r["id"])
    made = SetReminderTool(store, "UTC").run(message="Stretch", in_minutes=60, repeat="every 60 minutes from 00:00 to 23:59")
    store.done(made["id"])
    rows = store.list_pending()
    assert len(rows) == 1 and rows[0]["repeats"].startswith("every hour")
    found = change._step(house.siris, rows[0], datetime.now(UTC) + timedelta(hours=3), datetime.now(UTC))  # noqa: SLF001
    assert found is not None and found.arguments["only_this_time"] is True
    CancelReminderTool(store).run(reminder_id=rows[0]["id"])
    assert store.list_pending() == []


# ---- before something, and when to leave ----

class _Calendar:
    def __init__(self, place: str | None) -> None:
        self.start = (datetime.now(MEL) + timedelta(days=1)).replace(hour=11, minute=0, second=0, microsecond=0)
        self.row = {"summary": "Dentist", "start": self.start.isoformat(), "end": (self.start + timedelta(hours=1)).isoformat(), "location": place}

    def events_between(self, a: datetime, b: datetime) -> list[dict[str, Any]]:
        return [self.row] if a < self.start + timedelta(hours=1) and b > self.start else []


def test_remind_me_before_it(house: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    house.give("set_reminder", {})
    monkeypatch.setattr(house.siris, "calendar", _Calendar(None))
    found = anchored.remind(house.siris, "remind me to leave 30 minutes before the dentist")
    assert found.arguments["message"] == "Leave (Dentist is at 11:00 am)" and found.arguments["at"].endswith("T10:30")
    assert found.reply == "Okay, I'll remind you to leave tomorrow at 10:30 am, 30 minutes before Dentist."
    assert anchored.remind(house.siris, "remind me an hour before the dentist").arguments["message"] == "Dentist is at 11:00 am"
    assert anchored.remind(house.siris, "remind me an hour before the plumber") is None


def test_when_to_leave(house: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.meetings import leave

    siris = house.siris
    monkeypatch.setattr(siris, "calendar", _Calendar("12 Example Street, Testville"))
    monkeypatch.setattr(siris.settings, "leave_by", "off")
    assert "When to leave" in house("when should I leave for the dentist?")
    monkeypatch.setattr(siris.settings, "leave_by", "waze")
    monkeypatch.setattr(siris.settings, "leave_by_extra_minutes", 5)
    monkeypatch.setattr(leave, "_start", lambda s: "1,2")
    asked: list[str] = []
    monkeypatch.setattr(leave, "drive", lambda s, a, b, realtime=True: asked.append(b) or 25.0)
    assert house("when should I leave for the dentist?") == "Leave tomorrow at 10:30 am: about 25 minutes' drive in the traffic now, with 5 to spare. Dentist is tomorrow at 11:00 am."
    assert house("how long will it take to get to the dentist?") == "About 25 minutes' drive in the traffic now. Leave tomorrow at 10:30 am. Dentist is tomorrow at 11:00 am."
    assert asked == ["12 Example Street, Testville"] * 2   # the place, and nothing else about it
    monkeypatch.setattr(leave, "_start", lambda s: None)
    assert "not at one" in house("when should I leave for the dentist?")
    monkeypatch.setattr(siris, "calendar", _Calendar(None))
    assert "no street address" in house("when should I leave for the dentist?")
    assert house("how long does it take to boil an egg?") is None


# ---- one against another ----

def test_two_rooms(house: Any) -> None:
    house.siris.house.rows["sensor.bedroom_temperature"] = _state("sensor.bedroom_temperature", "17.5", "Bedroom Temperature", device_class="temperature", unit_of_measurement="°C")
    both = "the Bedroom is 17.5 °C and the Study 20."
    assert house("is the bedroom warmer than the study?") == f"No, by 2.5 degrees: {both}"
    assert house("is the bedroom colder than the study?") == f"Yes, by 2.5 degrees: {both}"
    assert house("is it hotter in the bedroom or the study?") == f"The Study is 2.5 degrees hotter: {both}"
    assert house("what's the difference between the bedroom and study temperature?") == f"The Study is 2.5 degrees warmer: {both}"
    assert house("is the bedroom warmer than the shed?") is None


def test_this_week_against_last(ask: Any) -> None:  # noqa: F811
    today = date(2026, 12, 9)
    ask.health.fill("steps", {n: 9000 if n < 7 else 6000 for n in range(20)})
    assert today and ask("did I walk more this week than last week?").startswith("Yes: 9,000 ")
    assert ask("compare this week's steps to last week").startswith("It's up: 9,000 ")
    assert ask("did I walk less this week than last week?").startswith("No, the other way: ")
