"""NEXT_VERSION: more of what follows on in a conversation, "hello", and a few answers that were about the wrong thing."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.cortex import carry_on, corrected, everyday, followed, instant, jot, machines
from tests.test_round_sixteen import _say as say, home as mailhouse  # noqa: F401
from tests.test_round_thirtytwo import _Model, calls, chat as chat, home as home  # noqa: F401


def test_hello(chat: Any) -> None:  # noqa: F811
    said = chat("hello", "good evening jarvis", "how are you?", "who are you?")
    assert said[0].startswith("Good ") and said[1] == said[0] and said[2].startswith("All in order") and said[3].startswith("I'm SirisAI") and _Model.asked == 0
    for other in ("hello kitty lamp", "how are you connected", "good morning routine", "who are you calling"):
        assert instant._small_talk(chat.siris, other) is None  # noqa: SLF001


def test_good_evening_is_yours_if_you_have_one(chat: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(chat.siris.scenes, "list_scenes", lambda: [{"name": "Good Evening"}])
    assert instant._small_talk(chat.siris, "good evening") is None and instant._small_talk(chat.siris, "hello")  # noqa: SLF001


def test_another_timer_isnt_a_snooze(chat: Any) -> None:  # noqa: F811
    row = chat.siris.reminders.create("Call the bank", datetime.now(UTC) - timedelta(minutes=1))
    chat.siris.reminders.mark_sent(row["id"])
    assert chat("set a 20 minute timer for the oven", "and another for 9 minutes")[1].startswith("Okay, 9 minutes")


def test_no_just_that_one(chat: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    ran = calls(chat, monkeypatch)
    said = chat("turn on the lounge lamp and the kitchen light", "no, just the kitchen")
    assert "MODEL" not in said, said
    assert ran[-1][1]["service"] == "turn_off" and ran[-1][1]["entity_id"] == ran[0][1]["entity_id"] and len(ran) == 3


def test_a_short_one_can_be_put_right_too(chat: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    calls(chat, monkeypatch)
    chat("turn on the lounge lamp", "a bit dimmer")
    assert carry_on.in_full(chat.siris, chat.conversation, "a bit dimmer") == "make the Lounge Lamp a bit dimmer"
    assert followed.command(chat.siris, chat.conversation, "the kitchen light too") == "make the kitchen light a bit dimmer"
    assert corrected._instead("make the Lounge Lamp a bit dimmer", "the kitchen light") == ["make the kitchen light a bit dimmer"]  # noqa: SLF001
    assert corrected._instead("make the Lounge Lamp warm white", "the kitchen light")[0] == "make the kitchen light warm white"  # noqa: SLF001


@pytest.mark.parametrize(("said", "level"), [("half", 50), ("full brightness", 100), ("as dim as possible", 10), ("all the way up", 100)])
def test_half_and_full(chat: Any, monkeypatch: pytest.MonkeyPatch, said: str, level: int) -> None:  # noqa: F811
    ran = calls(chat, monkeypatch)
    chat("turn on the lounge lamp", said)
    assert ran[-1][1]["service_data"] == {"brightness_pct": level}


def test_all_the_way_up_is_never_the_music() -> None:
    class Turn:
        was, said = "volume down in the lounge", ["volume down in the lounge"]

        def things(self) -> list[tuple[str, str]]:
            return [("media_player.lounge", "Lounge")]

    assert carry_on._thing(Turn(), "all the way up") == [] and carry_on._thing(Turn(), "half") == ["set the volume in the Lounge to 50%"]  # type: ignore[arg-type]  # noqa: SLF001


def test_timers_by_name(chat: Any) -> None:  # noqa: F811
    said = chat("set a 20 minute timer for the oven", "and another for 5 minutes for the eggs", "how long on the oven?", "and another for 9 minutes", "cancel both timers", "the eggs timer")
    assert said[0].startswith("Okay, 20 minutes for the oven") and said[1].startswith("Okay, 5 minutes for the eggs") and "oven timer" in said[2] and "eggs" not in said[2], said
    assert said[3].startswith("Okay, 9 minutes"), said
    assert said[4].startswith("There are 3 going") and len(chat.siris.reminders.list_pending()) == 2 and _Model.asked == 0


def test_a_timer_that_isnt_there() -> None:
    now = datetime.now(UTC)
    rows = [{"message": "Pasta timer finished", "due_at": (now + timedelta(minutes=5)).isoformat()}]
    assert jot.timers_left(rows, "oven", now) == "There's no oven timer. 5 minutes left on the pasta timer." and jot.timers_left(rows, "pasta", now) == "5 minutes left on the pasta timer."


def test_which_reminder(chat: Any) -> None:  # noqa: F811
    said = chat("remind me to call the bank tomorrow at 9", "remind me to water the plants tomorrow at 10", "what reminders do I have?", "delete it", "the bank one")
    assert said[3].startswith("Which one: Call the bank tomorrow at 9:00 am or Water the plants") and said[4] == "Okay, cancelled: Call the bank."
    assert [r["message"] for r in chat.siris.reminders.list_pending()] == ["Water the plants"] and _Model.asked == 0
    assert "10 am" in chat("remind me to water the plants tomorrow at 10", "what time?")[1]


def test_sums_and_units_go_on(chat: Any) -> None:  # noqa: F811
    assert chat("convert 5 miles to km", "and 10 miles", "what about 20")[1:] == ["10 miles is 16.09 km.", "20 miles is 32.19 km."]


@pytest.mark.parametrize(("said", "same"), [
    ("what did i do today", "how was today"), ("plan my day", "what do i need to do today"), ("what have i got scheduled", "what's coming up"), ("read my emails", "any new emails"),
    ("what did i spend my money on this week", "what's my biggest expense this week"), ("what did i spend it on", "what's my biggest expense"), ("what day is it tomorrow", "what day is tomorrow"),
    ("how many steps today", "how many steps have i done today"), ("who's it by", "who sings this"), ("what did i do last saturday", "what did i do last saturday"), ("plan my day off", "plan my day off"),
])
def test_other_ways_to_ask(said: str, same: str) -> None:
    assert everyday.same(said) == same


def test_the_other_emails(mailhouse: Any) -> None:  # noqa: F811
    siris, _, mail, _ = mailhouse
    said = say(siris, "any new emails?", "anything else?")
    assert "Shop News" in said[1] and "Sam Tester" not in said[1] and not siris.llm.sent
    for r in mail.rows:
        r["important"] = True
    assert say(siris, "any new emails?", "anything else?")[1] == "No, that was all of them."


def test_when_does_it_finish_is_the_meeting(mailhouse: Any) -> None:  # noqa: F811
    siris, *_ = mailhouse
    said = say(siris, "when is the design review?", "when does it finish?", "who's going?", "where is it?")
    assert "2:30 pm" in said[1] and "Sam Tester" in said[2] and "Design review" in said[3], said
    assert carry_on.asked_first(siris, None, "when does it finish") is None
    talk = siris.conversation.create_conversation()
    siris.conversation.add_message(talk, role="user", content="will it rain today?")
    assert carry_on.asked_first(siris, talk, "when does it finish") is None


def test_which_containers_are_running(chat: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(machines, "_asks", lambda s, t: True)
    m = machines._DOWN.match("which containers are running")  # noqa: SLF001
    assert m is not None
    found = machines._down(chat.siris, m)  # noqa: SLF001
    assert found is not None
    assert found.say([{"names": ["/plex"], "state": "running"}, {"names": ["/ghost"], "state": "exited", "status": "Exited (0)"}]) == "1 running: plex. 1 is stopped."


def test_a_door_with_no_lock(chat: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from app.cortex import clarify

    monkeypatch.setattr(clarify, "states", lambda s: [{"entity_id": "lock.front_door", "state": "locked", "attributes": {"friendly_name": "Front Door"}}])
    assert chat("is the shed door locked?") == ["There's no lock on the shed door that I know of, only on the Front Door."]


def test_the_sun_tomorrow(chat: Any) -> None:  # noqa: F811
    m = instant._SUN.match("when is sunset tomorrow")  # noqa: SLF001
    assert m is not None
    found = instant._sun(chat.siris, m)  # noqa: SLF001
    assert found is not None
    now = instant._now(chat.siris)  # noqa: SLF001
    later_today, tomorrow = now.replace(hour=23, minute=59), now + timedelta(days=1)
    say_ = lambda at: found.say({"attributes": {"next_setting": at.isoformat(), "next_rising": at.isoformat()}})  # noqa: E731
    assert say_(later_today) == "Sunset tomorrow is at about 11:59 pm." and say_(tomorrow).endswith("tomorrow.")
