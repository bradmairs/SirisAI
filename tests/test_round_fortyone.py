"""Round forty-one: your own lists, alerts that wait for the phone, recipes out loud, and unread isn't empty."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.cortex import here
from app.cortex import own_lists as chat
from app.household import cooking, own_lists
from app.notify import outbox, quiet
from app.voice.pronunciation import for_speech


@pytest.fixture
def siris(client: Any) -> Any:
    from app.core.siris import get_siris

    s = get_siris()
    keys = (own_lists.KEY, own_lists.OPEN_KEY, own_lists.GONE_KEY, outbox.KEY, cooking.NOW_KEY, cooking.BOOK_KEY)
    for k in keys:
        s.state.set(k, None)
    yield s
    here.set_aloud(False)
    here.set_room(None)
    for k in keys:
        s.state.set(k, None)


def _say(siris: Any, text: str) -> str | None:
    plan = chat.command(siris, text) or chat.told(siris, text)
    return siris.tools.get("my_lists").run(**plan.arguments)["message"] if plan else None


# ---- your own lists ----

def test_a_list_from_making_it_to_using_it_again(siris: Any) -> None:
    assert _say(siris, "make a camping checklist") == "Started the camping checklist. What goes on it?"
    assert _say(siris, "tent, sleeping bags and a torch") == "Added tent, sleeping bags and torch to the camping checklist."
    assert _say(siris, "add the gas stove to it") == "Added gas stove to the camping checklist."
    assert _say(siris, "and matches") == "Added matches to the camping checklist."
    assert "on the camping checklist already" in str(_say(siris, "add a torch to the camping list"))
    assert _say(siris, "tick off the torch") == "Ticked torch. 4 left: tent, sleeping bags, gas stove and matches."
    assert _say(siris, "go through it") == "4 to go. Say yes, skip or stop. Tent?"
    assert _say(siris, "yes") == "Sleeping bags?" and _say(siris, "skip") == "Gas stove?" and _say(siris, "go back") == "Sleeping bags?"
    assert _say(siris, "got them") == "Gas stove?" and _say(siris, "yep") == "Matches?"
    assert _say(siris, "yes") == "That's everything on the camping checklist, all 5."
    assert _say(siris, "yes") is None   # nothing's being asked now
    assert "all 5 unticked" in str(_say(siris, "start it again"))
    assert _say(siris, "take the matches off the camping list") == "Took matches off the camping checklist."
    assert "Deleted" in str(_say(siris, "delete the camping list")) and _say(siris, "what's on the camping list?") is None
    assert "is back, with 4" in str(_say(siris, "bring back the camping list"))


def test_a_packing_list_starts_from_the_trip(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.travel import service as travel

    monkeypatch.setattr(travel, "upcoming", lambda _s, now=None: [{"title": "Flight to Cairns", "destination": "Cairns", "packing": ["Boarding pass", "Hat"]}])
    said = str(_say(siris, "make a packing list for Cairns"))
    assert "trip to Cairns" in said and "boarding pass and hat" in said
    assert _say(siris, "I've packed the hat") == "Ticked hat. 1 left: boarding pass."
    assert "1 on" not in str(_say(siris, "what's left to pack?")) and "boarding pass" in str(_say(siris, "what haven't I packed?"))


@pytest.mark.parametrize("text", [
    "add milk to the shopping list", "what's on my to-do list?", "make a list of movies to watch", "make a packing list with everything I need for the snow", "yes", "next", "stop",
    "what's on my camping list?", "tick off call the bank", "clear the shopping list", "delete the watch list", "show me the parcels list", "turn off the lights", "and the lounge lamp", "add tea to the list to the jobs list",
])
def test_what_is_not_about_these_lists(siris: Any, text: str) -> None:
    assert chat.command(siris, text) is None and chat.told(siris, text) is None


def test_being_told_what_goes_on_it_does_not_swallow_other_things(siris: Any) -> None:
    _say(siris, "make a camping checklist")
    for text in ("what's the time?", "turn on the light", "never mind", "no", "remind me at 5"):
        assert chat.told(siris, text) is None, text


def test_lists_are_hidden_from_guests(siris: Any) -> None:
    from app.core import guest
    from app.core.siris import _categorize_tool

    assert guest.is_personal_tool("my_lists", _categorize_tool(siris.tools.get("my_lists")))


# ---- alerts that wait ----

class _Phone:
    def __init__(self) -> None:
        self.up, self.got, self.refuse = False, [], ""

    def send(self, message: str, title: str | None = None, actions: Any = None, priority: Any = None, now: Any = None) -> str:
        if not self.up:
            raise RuntimeError("no route to host")
        if self.refuse and self.refuse in message:
            raise httpx.HTTPStatusError("400", request=httpx.Request("POST", "http://ntfy"), response=httpx.Response(400))
        self.got.append((title, message, priority))
        return "pushed"


@pytest.fixture
def phone(siris: Any, monkeypatch: pytest.MonkeyPatch) -> _Phone:
    from app.plugins.builtin.notify import NotifyTool

    p = _Phone()
    monkeypatch.setattr(siris, "_notify_client", p)
    p.tool = NotifyTool(p, siris=siris)  # type: ignore[attr-defined, arg-type]
    return p


def test_alerts_that_failed_arrive_together_when_the_phone_is_back(siris: Any, phone: Any) -> None:
    for title, text, level in (("Leak", "Water under the sink", "urgent"), ("Parcel", "Out for delivery", None), ("Time to go", "Leave now", "high"), ("Leak", "Water under the sink", "urgent")):
        with pytest.raises(RuntimeError):
            phone.tool.run(text, title=title, priority=level)
    assert [r["title"] for r in outbox.waiting(siris)] == ["Leak", "Parcel", "Time to go"]   # the same one once
    card = next(i for i in siris.attention.list() if i["key"] == "notify:failed")
    assert card["title"] == "3 alerts couldn't reach your phone" and "Water under the sink" in card["body"] and "Out for delivery" in card["body"]
    later = datetime.now(UTC) + timedelta(minutes=30)
    assert outbox.flush(siris, later) == 0 and len(outbox.waiting(siris)) == 2   # still down, and "time to go" is no use by now
    phone.up = True
    assert outbox.flush(siris, later) == 0   # not until the next try is due
    assert outbox.flush(siris, later + timedelta(minutes=5)) == 2
    assert [(t, p) for t, _m, p in phone.got] == [("Leak", "high"), ("Parcel", None)] and "I couldn't reach your phone then" in phone.got[0][1]
    assert outbox.waiting(siris) == [] and siris.state.get(outbox.KEY) is None
    assert not [i for i in siris.attention.list() if i["key"] == "notify:failed"]


def test_the_next_alert_that_arrives_brings_the_others(siris: Any, phone: Any) -> None:
    for n in range(10):
        with pytest.raises(RuntimeError):
            phone.tool.run(f"Thing {n} happened")
    phone.up = True
    phone.tool.run("All fine now")
    assert [m for _t, m, _p in phone.got][0] == "All fine now"
    assert phone.got[1][0] == "While I couldn't reach your phone" and "Thing 0 happened" in phone.got[1][1] and "Thing 9 happened" in phone.got[2][1]


def test_one_the_server_refuses_does_not_hold_up_the_rest(siris: Any, phone: Any) -> None:
    outbox.keep(siris, "Bad", "poison", "high")
    outbox.keep(siris, "Good", "fine")
    phone.up, phone.refuse = True, "poison"
    assert outbox.flush(siris, datetime.now(UTC) + timedelta(minutes=5)) == 1
    assert [r["title"] for r in outbox.waiting(siris)] == ["Bad"]
    assert outbox.waiting(siris, datetime.now(UTC) + timedelta(days=4)) == []


def test_a_reminder_that_gave_up_still_arrives(siris: Any, phone: Any) -> None:
    from app.core import scheduler

    siris.reminders.create("Take the bins out", datetime.now(UTC) - timedelta(minutes=1))
    for _ in range(3):
        scheduler.deliver_due_reminders(siris)
    assert "Take the bins out" in [r["message"] for r in outbox.waiting(siris)]


def test_held_overnight_with_no_briefing_is_sent_in_the_morning(siris: Any, phone: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict[str, Any]] = []
    fake = SimpleNamespace(settings=SimpleNamespace(briefing_hour_local=None, quiet_hours="", timezone="UTC"), state=siris.state, tools=SimpleNamespace(get=lambda _n: object()),
                           pending_notifications=siris.pending_notifications, run_tool=lambda _n, a, **_k: sent.append(a))
    siris.pending_notifications.queue("The dryer finished", "notify", "quiet hours")
    fake.settings.briefing_hour_local = 7
    assert quiet.overnight(fake) is None   # type: ignore[arg-type]
    fake.settings.briefing_hour_local = None
    assert "The dryer finished" in str(quiet.overnight(fake)) and sent[0]["title"] == "Overnight"   # type: ignore[arg-type]
    assert quiet.overnight(fake) is None   # type: ignore[arg-type]


# ---- a recipe, out loud ----

@pytest.mark.parametrize(("written", "said"), [
    ("1 1/2 tsp baking powder", "1 and a half teaspoons baking powder"), ("1½ cups milk", "1 and a half cups milk"), ("Heat to 350°F (175°C).", "Heat to 175 degrees."),
    ("200 g butter", "200 grams butter"), ("2-3 tbsp oil", "2 to 3 tablespoons oil"), ("It's 21°C", "It's 21 degrees"), ("a 5G signal", "a 5G signal"), ("due 3/4", "due 3/4"),
    ("I weigh 82.5 kg.", "I weigh 82.5 kilos."), ("30 km/h", "30 kilometres an hour"), ("on 1/2/2027", "on 1/2/2027"),
])
def test_amounts_are_said_as_words(written: str, said: str) -> None:
    assert for_speech(written) == said


def _cook(siris: Any, text: str) -> str | None:
    from app.cortex import cooking as talk

    plan = talk.command(siris, text)
    return siris.tools.get("cook").run(**plan.arguments)["message"] if plan else None   # type: ignore[union-attr]


def test_ingredients_are_read_a_few_at_a_time_on_a_speaker(siris: Any) -> None:
    items = [f"{n} cups of thing {n}" for n in range(1, 13)]
    here.set_aloud(True)
    said = cooking.use(siris, "Stew", items, ["Chop.", "Stir."])["message"]
    assert "12 ingredients" in said and "thing 1" not in said
    first = str(_cook(siris, "ingredients"))
    assert "thing 5" in first and "thing 6" not in first and "5 of 12" in first
    rest = str(_cook(siris, "go on"))
    assert "thing 6" in rest and "thing 5" not in rest and rest.endswith("That's all of them.")
    assert str(_cook(siris, "next")).startswith("Step 1 of 2")
    here.set_aloud(False)
    assert "thing 12" in str(_cook(siris, "ingredients"))


def test_next_in_another_room_is_not_the_recipe(siris: Any) -> None:
    here.set_room("kitchen")
    cooking.use(siris, "Stew", ["1 onion"], ["Chop.", "Stir."])
    here.set_room("lounge")
    assert _cook(siris, "next") is None and str(_cook(siris, "next step")).startswith("Step 1")   # and now it's being cooked from here
    here.set_room(None)
    assert str(_cook(siris, "next")).startswith("Step 2")


def test_the_model_is_told_what_is_being_cooked(siris: Any) -> None:
    from app.context.engine import _in_hand

    assert _in_hand(siris) == []
    cooking.use(siris, "Stew", ["1 onion", "50 g butter"], ["Chop.", "Stir."])
    _say(siris, "make a camping checklist with tent and torch")
    told = " ".join(_in_hand(siris))
    assert "50 g butter" in told and "camping checklist" in told.lower() and "Torch" in told


# ---- unread isn't empty ----

def test_a_pantry_that_cannot_be_read_is_not_an_empty_one(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.household import meals

    def down(_entity: str) -> Any:
        raise RuntimeError("down")

    monkeypatch.setattr(siris, "_home_assistant_client", SimpleNamespace(list_states=lambda domain=None: [{"entity_id": "todo.pantry"}], get_todo_items=down), raising=False)
    got = meals.context(siris)
    assert got["could_not_read"] == ["todo.pantry"] and "don't take it as empty" in got["note"]


def test_a_film_library_nobody_could_read_is_not_said_to_lack_it(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.cortex import screens

    def down() -> Any:
        raise RuntimeError("down")

    broken = SimpleNamespace(list_movies=down)
    monkeypatch.setattr(screens, "_client", lambda _s, _k: broken)
    monkeypatch.setattr(screens, "_offered", lambda *_a: [{"title": "Dune", "year": 2021, "kind": "film"}])
    assert screens._library(siris, "film") == [] and screens._not_here(siris, "Dune", "film") is None  # noqa: SLF001
    broken.list_movies = lambda: []
    assert screens._library(siris, "film") == [] and screens._not_here(siris, "Dune", "film") is not None  # noqa: SLF001


def test_planned_says_when_home_assistant_was_not_asked(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.cortex import plans

    def down() -> Any:
        raise RuntimeError("down")

    monkeypatch.setattr(plans, "_made", lambda _s: [{"id": "1", "what": "Lights off", "at": ""}])
    monkeypatch.setattr(plans, "everything", lambda _s: [])
    monkeypatch.setattr(siris.tools, "get", lambda _n: SimpleNamespace(_client=SimpleNamespace(list_states=down)))
    assert "isn't answering" in plans.said_now(siris)
