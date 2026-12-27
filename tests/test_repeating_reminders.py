"""NEXT_VERSION: reminders for another day, ones that repeat, alarms, snoozing, and "turn everything off"."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.core import scheduler
from app.cortex import instant, jot, spoken
from app.cortex.clarify import Question, choose
from app.cortex.quick import QuickPlan
from app.reminders import repeat
from tests.test_six_467 import _say
from tests.test_spoken import NOW, ZONE, _home


def _at(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=ZONE).astimezone(UTC)  # type: ignore[misc]


@pytest.mark.parametrize(("said", "at", "again"), [
    ("remind me on Friday at 3 to ring the bank", "2026-10-02T15:00", None), ("remind me to ring the bank on friday", "2026-10-02T09:00", None),
    ("remind me to put the bins out every tuesday at 7pm", "2026-09-29T19:00", "every Tuesday"), ("remind me every second Tuesday at 7pm to put the bins out", "2026-09-29T19:00", "every second Tuesday"),
    ("remind me every fortnight on tuesday to put the bins out", "2026-09-29T09:00", "every second Tuesday"), ("remind me every weekday at 8:30am to stretch", "2026-09-28T08:30", "every weekday"),
    ("remind me on the 1st of every month to pay rent", "2026-10-01T09:00", "on the 1st of every month"), ("remind me every monday and thursday at 6pm to go to the gym", "2026-09-28T18:00", "every Monday and Thursday"),
    ("remind me about the party on 14 february", "2027-02-14T09:00", None), ("remind me sunday at 5pm to eat", "2026-09-27T17:00", None), ("remind me sunday at 1pm to eat", "2026-10-04T13:00", None),
    ("wake me up at 7", "2026-09-28T07:00", None), ("set an alarm for 6am every weekday", "2026-09-28T06:00", "every weekday"),
])
def test_when_is_worked_out(client: TestClient, said: str, at: str, again: str | None) -> None:
    siris, _ = _home()
    found = jot.plan(siris, spoken.tidy(said), NOW)
    assert isinstance(found, QuickPlan) and (found.arguments["at"], found.arguments.get("repeat")) == (at, again)


@pytest.mark.parametrize("said", ["remind me to pay rent by Friday", "remind me to call mum about sunday", "remind me on monday or tuesday to call", "remind me to buy a present for the 5th", "set the alarm",
                                  "remind me every 3 days to water the plants", "wake me up", "wake me up when the washing's done", "set the alarm to away", "cancel the alarm", "snooze", "give me a list"])
def test_the_rest_is_the_models(client: TestClient, said: str) -> None:
    siris, _ = _home()
    with siris.reminders._session_factory() as session:  # noqa: SLF001
        session.execute(text("DELETE FROM reminders"))
        session.commit()
    assert jot.plan(siris, spoken.tidy(said), NOW) is None


def test_morning_or_evening_is_asked(client: TestClient) -> None:
    siris, _ = _home()
    found = jot.plan(siris, "remind me tomorrow at 7 to water the plants", NOW)
    assert isinstance(found, Question) and found.text == "7 in the morning or 7 in the evening?"
    for said, hour in {"morning": 7, "in the evening": 19, "7pm": 19, "am": 7, "the second one": 19}.items():
        chosen = choose(found.options, said)
        assert chosen is not None and chosen.arguments["at"] == f"2026-09-28T{hour:02d}:00", said
    found = jot.plan(siris, "remind me next tuesday at 10am to call mum", NOW)
    assert isinstance(found, Question) and found.text == "Do you mean Tuesday 29 September or Tuesday 6 October?"
    assert choose(found.options, "the 6th").arguments["at"] == "2026-10-06T10:00"  # type: ignore[union-attr]
    said = _say(siris, "dated-1", "remind me tomorrow at 7 to water the plants", "evening please")
    assert said[0].startswith("7 in the morning") and "at 7:00 pm" in said[1] and siris.llm.asked == 0


def test_the_next_one() -> None:
    weekly = repeat.rule("every tuesday", _at(2026, 9, 29, 19).astimezone(ZONE))
    assert repeat.following(weekly, _at(2026, 9, 29, 19), ZONE) == _at(2026, 10, 6, 19)   # across the clock change on 4 October
    second = repeat.rule("every 2 weeks", _at(2026, 9, 29, 19).astimezone(ZONE))
    assert repeat.words(second) == "every second Tuesday"
    first = _at(2026, 9, 29, 19)
    assert repeat.following(second, first, ZONE, first) == _at(2026, 10, 13, 19)
    assert repeat.following(second, _at(2026, 10, 20, 8), ZONE, first) == _at(2026, 10, 27, 19)   # off for a while: still the right weeks
    monthly = repeat.rule("monthly", _at(2027, 1, 31, 9).astimezone(ZONE))
    assert repeat.following(monthly, _at(2027, 1, 31, 9), ZONE) == _at(2027, 2, 28, 9)
    assert repeat.following(monthly, _at(2027, 2, 28, 9), ZONE) == _at(2027, 3, 31, 9)
    for odd in ("every 3 days", "sometimes", "every blue moon", ""):
        with pytest.raises(ValueError):
            repeat.rule(odd, first)
    for kept in (weekly, second, monthly, "daily@07:00", "weekly:0,1,2,3,4@07:00", "weekly:5,6@07:00", "weekly:0,3@07:00"):
        assert repeat.rule(repeat.words(kept), datetime(2026, 9, 27, int(kept[-5:-3]), 0)) == kept   # what's said back means the same


class _Push:
    def __init__(self, broken: bool = False) -> None:
        self.sent: list[dict[str, Any]] = []
        self.broken = broken

    def send(self, message: str, title: str | None = None, actions: Any = None, priority: str | None = None) -> None:
        if self.broken:
            raise RuntimeError("no network")
        self.sent.append({"message": message, "actions": actions})


def _due_now(siris: Any, again: str | None = "daily@07:00") -> dict[str, Any]:
    return siris.reminders.create("Take the bins out", datetime.now(UTC) - timedelta(minutes=1), again)


def test_it_comes_round_again_until_cancelled(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    siris, _ = _home()
    monkeypatch.setattr(siris, "_notify_client", _Push())
    _due_now(siris)
    assert scheduler.deliver_due_reminders(siris) == 1 and scheduler.deliver_due_reminders(siris) == 0
    (coming,) = siris.reminders.list_pending()
    assert coming["repeats"] == "every day" and datetime.fromisoformat(coming["due_at"]).replace(tzinfo=UTC) > datetime.now(UTC)
    assert client.post(f"/siris/hub/v1/reminders/{coming['id']}/done").status_code == 200   # ticked off early in SirisOS
    (after,) = siris.reminders.list_pending()
    assert after["due_at"] > coming["due_at"]
    said = _say(siris, "again-1", "what reminders do i have", "cancel the bins reminder")
    assert "every day" in said[0] and siris.reminders.list_pending() == []


def test_one_that_cannot_be_sent_does_not_end_the_rest(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    siris, _ = _home()
    monkeypatch.setattr(siris, "_notify_client", _Push(broken=True))
    _due_now(siris)
    for _ in range(3):
        scheduler.deliver_due_reminders(siris)
    assert [r["attempts"] for r in siris.reminders.list_pending()] == [0]


def test_snooze(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    siris, _ = _home()
    push = _Push()
    monkeypatch.setattr(siris, "_notify_client", push)
    monkeypatch.setattr(siris.settings, "public_base_url", "https://siris.example")
    row = _due_now(siris, None)
    scheduler.deliver_due_reminders(siris)
    (button,) = push.sent[0]["actions"]
    assert button["url"].endswith("/siris/tools/snooze_reminder/run") and f'"reminder_id": {row["id"]}' in button["body"]
    assert client.post("/siris/tools/snooze_reminder/run", content=button["body"], headers=button["headers"]).status_code == 200
    assert [r["message"] for r in siris.reminders.list_pending()] == ["Take the bins out"]
    said = _say(siris, "snooze-1", "snooze that for 20 minutes", "undo that")
    assert said[0].startswith("Okay, again at") and siris.llm.asked == 0 and len(siris.reminders.list_pending()) == 1
    for words in ("remind me again in an hour", "10 more minutes", "another 5 minutes", "snooze"):
        found = jot.plan(siris, words)
        assert (found is not None and found.tool == "snooze_reminder") == (words != "10 more minutes"), words


def test_the_model_can_set_one_too(client: TestClient) -> None:
    siris, _ = _home()
    made = siris.run_tool("set_reminder", {"message": "Bins", "at": "2027-03-01T19:00", "repeat": "every second tuesday"}, trigger="test")
    assert made["repeats"] == "every second Tuesday" and made["due_local"].startswith("Tue 2 Mar")   # 1 March is a Monday
    with pytest.raises(ValueError, match="I can't repeat"):
        siris.run_tool("set_reminder", {"message": "Bins", "at": "2027-03-01T19:00", "repeat": "every 3 days"}, trigger="test")


def test_an_older_database_gets_the_column() -> None:
    from app.db.migrate import apply_column_patches

    engine = create_engine("sqlite://", poolclass=__import__("sqlalchemy.pool", fromlist=["StaticPool"]).StaticPool)
    with engine.begin() as c:
        c.execute(text("CREATE TABLE reminders (id INTEGER PRIMARY KEY, message TEXT)"))
        c.execute(text("INSERT INTO reminders (message) VALUES ('old')"))
    apply_column_patches(engine)
    apply_column_patches(engine)
    with engine.begin() as c:
        assert c.execute(text("SELECT message, repeat FROM reminders")).all() == [("old", None)]


def test_turn_everything_off(client: TestClient) -> None:
    siris, ha = _home()
    said = _say(siris, "off-1", "turn everything off", "yes")
    assert said[0].startswith("Still on: Lounge Lamp") and said[0].endswith("Shall I turn all 5 off?") and siris.llm.asked == 0
    assert {(d, s) for d, s, _, _ in ha.sent} == {("light", "turn_off"), ("media_player", "turn_off"), ("climate", "turn_off")}
    assert instant.match(siris, "turn everything off in the lounge") is None


def test_todays_reminders_are_on_the_today_card(client: TestClient) -> None:
    """It read a field reminders don't have, so none was ever shown."""
    from app.triage import today

    siris, _ = _home()
    siris.reminders.create("Ring the bank", _at(2026, 9, 27, 17))
    siris.reminders.create("Not today", _at(2026, 9, 29, 17))
    lines = [line for key, line in today.gather(siris, NOW) if key.startswith("reminder:")]
    assert len(lines) == 1 and "Ring the bank (reminder)" in lines[0]
