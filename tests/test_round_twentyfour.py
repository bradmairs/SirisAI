"""NEXT_VERSION: notes kept, changed and forgotten, two commands at once, "until", blinds part way, bills, washer runs and what went wrong."""

import asyncio
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from app.cortex import instant, kept, lately, later, machine_runs, mixed, owing, quick
from app.cortex.clarify import Question
from app.cortex.orchestrator import Cortex
from tests.test_round_twelve import _Model
from tests.test_round_twenty import _data, _state
from tests.test_round_twenty import home as home  # noqa: F401 - the fixture
from tests.test_round_twentythree import ask as ask  # noqa: F401 - the fixture
from tests.test_round_twentythree import _Gives

TODAY = date(2026, 12, 9)


@pytest.fixture
def told(ask: Any, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    from app.plugins.builtin.memory import DeleteMemoryTool, RecallTool, RememberTool

    siris = ask.siris
    for module in (owing, lately, kept, machine_runs):
        if hasattr(module, "_now"):
            monkeypatch.setattr(module, "_now", instant._now)  # noqa: SLF001
    for r in siris.memory.list_all():
        siris.memory.delete(r["id"])
    for tool in (RememberTool(siris.memory), RecallTool(siris.memory), DeleteMemoryTool(siris.memory)):
        siris.tools._tools[tool.name] = tool  # noqa: SLF001
    for text in ("Robin is allergic to nuts", "The filter for the fridge is a DA29", "I parked on level 3", "The spare key is under the blue pot"):
        siris.memory.remember(text)
    yield ask
    for r in siris.memory.list_all():
        siris.memory.delete(r["id"])


def _say(siris: Any, said: str, c: str | None = None) -> str:
    siris.llm = _Model()
    result = asyncio.run(Cortex().process(siris, c or siris.conversation.create_conversation(), said, use_planner=True, use_context=False))
    assert not siris.llm.sent, said
    return str(result.response)


def _known(siris: Any) -> list[str]:
    return [r["content"] for r in siris.memory.list_all()]


# ---- notes ----

@pytest.mark.parametrize(("said", "kept_"), [("note to self, buy a new tap", "Buy a new tap"), ("make a note that the boiler was serviced", "The boiler was serviced"), ("write down that the paint is Antique White", "The paint is Antique White"),
                                             ("jot down the hotel is booked", "The hotel is booked"), ("take a note: the plumber comes on Tuesday", "The plumber comes on Tuesday")])
def test_a_note(told: Any, said: str, kept_: str) -> None:
    _say(told.siris, said)
    assert _known(told.siris)[0] == kept_


def test_secrets_arent_kept(told: Any) -> None:
    assert quick.plan(told.siris, "note to self the wifi password is hunter2") is None and quick.plan(told.siris, "take a note: the alarm code is 1234") is None


def test_what_it_was_told(told: Any) -> None:
    assert told("where did I park?") == "You parked on level 3."
    assert told("which filter does the fridge take?") == "The filter for the fridge is a DA29."
    assert told("what was the last thing I told you?") == "The spare key is under the blue pot."
    assert told("what do you remember about me?").startswith("The spare key is under the blue pot. You parked on level 3. ")
    assert told("how many things do you remember?") == "4 things. The latest: The spare key is under the blue pot."
    assert told("which filter does the car take?") is None and told("which lights are on in the kitchen?") != "The filter for the fridge is a DA29."


def test_forgetting(told: Any) -> None:
    assert _say(told.siris, "forget where I parked") == "Forgotten: \"I parked on level 3\"."
    assert _say(told.siris, "forget that Robin is allergic to nuts").startswith("Forgotten") and len(_known(told.siris)) == 2
    assert _say(told.siris, "forget the last thing I told you") == "Forgotten: \"The spare key is under the blue pot\"."
    for said in ("forget it", "forget the timer", "forget everything", "forget about the moon landing", "delete that email", "delete the fridge"):
        found = quick.plan(told.siris, said)
        assert getattr(found, "tool", "") != "delete_memory", said
    assert _known(told.siris) == ["The filter for the fridge is a DA29"]


def test_two_that_fit_are_asked_about(told: Any) -> None:
    told.siris.memory.remember("Robin likes tulips")
    found = quick.plan(told.siris, "forget about Robin")
    assert isinstance(found, Question) and {o.arguments["memory_id"] for o in found.options} and len(found.options) == 2


def test_somewhere_else_now(told: Any) -> None:
    assert _say(told.siris, "the spare key is in the shed now") == "Okay, the spare key is in the shed now. It was: the spare key is under the blue pot."
    assert _known(told.siris)[0] == "The spare key is in the shed" and len(_known(told.siris)) == 4
    _say(told.siris, "I moved the spare key to the garage")
    assert told("where's the spare key?") == "The spare key is in the garage."
    assert kept.command(told.siris, "the kettle is on the bench now") is None


# ---- two at once, and until ----

def test_two_commands_of_different_kinds(told: Any) -> None:
    from app.plugins.builtin.reminders import SetReminderTool

    siris = told.siris
    siris.tools._tools["set_reminder"] = SetReminderTool(siris.reminders, siris.settings.timezone)  # noqa: SLF001
    both = mixed.plan(siris, "turn on the hallway light and set a timer for 10 minutes")
    assert both is not None and [s.tool for s in both.steps] == ["home_assistant_call_service", "set_reminder"]
    both = mixed.plan(siris, "turn off the hallway light in 10 minutes and set an alarm for 6 am")
    assert both is not None and [s.tool for s in both.steps] == ["do_later", "set_reminder"]
    for said in ("remind me to call mum and turn off the hallway light", "at 7 turn on the hallway light and set a timer for 5 minutes", "when I get home turn on the hallway light and set a timer for 5 minutes"):
        assert mixed.plan(siris, said) is None, said


def _times(found: Any) -> list[tuple[str, str]]:
    assert isinstance(found, later.Several), found
    return [(s.arguments["arguments"]["service"], s.arguments["at"]) if s.tool == "do_later" else (s.arguments["service"], "now") for s in found.steps]


def test_until_and_from(told: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 12, 8, 23, 0, tzinfo=UTC)   # 10 am in Melbourne

    def single(text: str) -> Any:
        return quick._single(told.siris, text)  # noqa: SLF001

    at = lambda said: _times(later.plan(told.siris, said, single, now))  # noqa: E731
    assert at("leave the hallway light on until 10pm") == [("turn_on", "now"), ("turn_off", "2026-12-09T11:00:00+00:00")]
    assert at("turn on the hallway light at 6am tomorrow for an hour") == [("turn_on", "2026-12-09T19:00:00+00:00"), ("turn_off", "2026-12-09T20:00:00+00:00")]
    assert at("run the hallway light for 20 minutes") == at("only turn on the hallway light for 20 minutes") == [("turn_on", "now"), ("turn_off", "2026-12-08T23:20:00+00:00")]
    assert at("turn on the hallway light at 8pm until 9pm") == [("turn_on", "2026-12-09T09:00:00+00:00"), ("turn_off", "2026-12-09T10:00:00+00:00")]
    assert later.plan(told.siris, "leave the hallway light on until Sam gets home", single, now) is None


# ---- blinds ----

def test_blinds(told: Any) -> None:
    h = told.siris.house.rows
    for e in [e for e in h if e.startswith("cover.")]:
        del h[e]
    for room, at in (("lounge", 100), ("study", 0)):
        h[f"cover.{room}_blind"] = _state(f"cover.{room}_blind", "open" if at else "closed", f"{room.title()} Blind", device_class="blind", current_position=at, supported_features=15)
    assert _data(quick.plan(told.siris, "open the blinds halfway")) == ("set_cover_position", ["cover.lounge_blind", "cover.study_blind"], {"position": 50})
    assert _data(quick.plan(told.siris, "set the lounge blind to 30%")) == ("set_cover_position", "cover.lounge_blind", {"position": 30})
    assert _data(quick.plan(told.siris, "close the lounge blind a bit")) == ("set_cover_position", "cover.lounge_blind", {"position": 80})
    assert _data(quick.plan(told.siris, "close all the blinds"))[0] == "close_cover"
    told.give("set_reminder", {})
    assert told("open the blinds at 7 tomorrow").endswith("say \"remind me to open the blinds at 7 tomorrow\".")
    h["cover.study_blind"]["attributes"]["supported_features"] = 3
    assert getattr(quick.plan(told.siris, "set the study blind to 30%"), "arguments", {}).get("service") != "set_cover_position"


# ---- bills and spending ----

def _bill(i: int, service: str, amount: float | None, due: date, status: str = "open") -> dict[str, Any]:
    return {"id": i, "kind": "bill_due", "service": service, "subject": f"Your {service} bill", "amount": amount, "currency": "$", "due_date": due.isoformat(), "status": status, "label": service}


def test_bills(told: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [_bill(1, "City Power", 180.0, TODAY - timedelta(days=88), "done"), _bill(2, "City Power", 212.4, TODAY + timedelta(days=4)), _bill(3, "Rates", None, TODAY + timedelta(days=9)), _bill(4, "Phoneco", 40, TODAY + timedelta(days=40))]
    monkeypatch.setattr("app.bills.service.upcoming", lambda s, include_closed=False, now=None: [r for r in rows if include_closed or r["status"] == "open"])
    told.give("bills_upcoming", rows)
    assert told("how much was the last electricity bill?") == "City Power: $212.40, due on Sunday. The one before was $180.00."
    assert told("when is the power bill due?") == "City Power's due on Sunday, for $212.40."
    assert told("how much is the gas bill?") == "I haven't seen a gas bill in your email."
    assert told("how much do I owe?") == "$212.40 in the next 30 days: City Power $212.40 on Sunday and Rates on Friday 18 December. 1 more without an amount I can read."
    assert told("how much are my bills this week?") == "$212.40 this week: City Power $212.40 on Sunday."


def test_where_the_money_goes(told: Any) -> None:
    def facts(topic: str = "", period: str = "", start: str = "", end: str = "", **more: Any) -> dict[str, Any]:
        if start:
            assert (start, end) == ("2026-11-01", "2026-11-09")
            return {"spent": 500.0, "count": 9, "data_until": "2026-12-08"}
        return {"spent": 900.0, "count": 20, "data_until": "2026-12-08", "by_line": [{"name": "Not sorted", "spent": 500}, {"name": "Food", "spent": 300}, {"name": "Fuel", "spent": 100}], "by_shop": [{"name": "Grocer", "spent": 250}]}

    told.give("sirisos_facts", facts)
    assert told("what's my biggest expense this month?") == "Food $300 and Fuel $100. By shop: Grocer $250. That's of $900 this month."
    assert told("am I spending more than last month?") == "Yes: $400 more. $900 so far this month, against $500 by the 9th last month."
    assert told("am I spending less than last month?").startswith("No: $400 more.")


# ---- washers ----

def test_runs_join_over_a_pause() -> None:
    t = datetime(2026, 12, 9, tzinfo=UTC)
    at = lambda *rows: [(t + timedelta(minutes=m), v) for m, v in rows]  # noqa: E731
    found = machine_runs.runs(at((0, False), (10, True), (30, False), (34, True), (50, None), (60, False), (100, True), (101, False), (200, True)))
    assert [((a - t).seconds // 60, (b - t).seconds // 60 if b else None) for a, b in found] == [(10, 60), (200, None)]


def test_when_the_washing_finished(told: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    siris, now = told.siris, datetime.now(UTC)
    siris.house.rows["sensor.washing_machine_power"] = _state("sensor.washing_machine_power", "0", "Washing Machine Power", device_class="power", unit_of_measurement="W")
    points = [(now - timedelta(hours=30), "0"), (now - timedelta(hours=3), "400"), (now - timedelta(hours=1), "1")]
    told.give("home_history", {})
    monkeypatch.setattr(type(siris._home_assistant_client), "get_history_many", lambda self, ids, a, b=None: {ids[0]: points})  # noqa: SLF001
    monkeypatch.setattr("app.cortex.house_history._when", lambda s, iso: "at 9 am")
    assert told("when did the washing machine finish?") == "The washing machine finished at 9 am, after 2 hours."
    assert told("how long has the washing machine been going?") == "The washing machine isn't running. It finished at 9 am."
    points.append((now - timedelta(minutes=20), "300"))
    assert told("did the washing machine finish?").startswith("It hasn't finished: the washing machine is still going.")
    assert told("how long has the washing machine been going?") == "20 minutes, since 9 am."


# ---- what went wrong ----

def test_what_went_wrong(told: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    siris = told.siris
    told.give("sirisai_health", {})
    told.give("what_did_you_do", {})
    early = (instant._now(siris) - timedelta(hours=1)).astimezone(UTC).replace(tzinfo=None).isoformat()  # noqa: SLF001
    rows = [{"tool_name": "weather_current", "error": "ConnectError: connection refused", "created_at": early, "trigger": None}, {"tool_name": "ssh_power", "error": "PermissionError: pin_required", "created_at": early, "trigger": None},
            {"tool_name": "home_assistant_call_service", "error": None, "created_at": early, "trigger": "chat"}]
    monkeypatch.setattr(siris.audit, "since", lambda a, limit=500: rows)
    monkeypatch.setattr(siris.attention, "list", lambda *a, **k: [])
    said = told("what went wrong today?")
    assert "failed once" in said and said.endswith("The last was at 9 am.") and "pin" not in said.lower()
    assert "9 am" in told("what was the last error?")
    assert told("what have you done for me this week?").startswith("You asked me for 1 thing in the last week")
    rows.clear()
    assert told("did anything break last night?") == "No, nothing went wrong last night that I know of." and told("show me the last error") == "There hasn't been one in the last two weeks."


def test_an_alarm_on_weekdays(told: Any) -> None:
    told.give("set_reminder", {})
    found = quick.plan(told.siris, "set an alarm for 7 am on weekdays")
    assert getattr(found, "arguments", {}).get("repeat") == "every weekday" or "weekday" in str(getattr(found, "arguments", {}).get("repeat"))


def test_emails_from_the_bank(told: Any) -> None:
    tool: _Gives = told.give("email_search", [])
    assert told("any emails from the bank?") == "No, nothing from Bank in the last month." and tool.asked[0]["who"] == "bank"


def test_two_commands_said_together(told: Any) -> None:
    from app.plugins.builtin.reminders import SetReminderTool

    told.siris.tools._tools["set_reminder"] = SetReminderTool(told.siris.reminders, told.siris.settings.timezone)  # noqa: SLF001
    said = _say(told.siris, "Turn on the hallway light and set a timer for 10 minutes")
    assert "Hallway Light is on" in said and "10 minute" in said and told.siris.house.rows["light.hall"]["state"] == "on"


def test_a_new_place_isnt_lost_as_the_same_thing_said_again(told: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    keep = told.siris.memory.remember

    def remember(content: str, **more: Any) -> Any:
        return next((r for r in told.siris.memory.list_all() if "spare key" in r["content"].lower()), None) or keep(content, **more)

    monkeypatch.setattr(told.siris.memory, "remember", remember)
    _say(told.siris, "the spare key is in the shed now")
    assert [c for c in _known(told.siris) if "spare key" in c] == ["The spare key is in the shed"]
