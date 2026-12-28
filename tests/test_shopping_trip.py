"""Doing the shopping with you: the list by section, one section at a time, and what was bought."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.cortex import dated, guards, instant, jot, numbers, quick, sums, talk
from app.cortex import shopping as said
from app.household import aisles, own_lists, shop, usuals
from app.llm.base import LLMResponse
from app.plugins.base import ToolPermission
from tests.test_round_twelve import _call, _tool, _turn
from tests.test_six_467 import _siris

MELB = ZoneInfo("Australia/Melbourne")
KEYS = (shop.TRIP_KEY, shop.OVER_KEY, aisles.OWN_KEY, usuals.SEEN_KEY, usuals.BOUGHT_KEY, own_lists.KEY, own_lists.OPEN_KEY, own_lists.GONE_KEY)


class House:
    """Home Assistant with a shopping list, a to-do list, and ids as it gives them."""

    def __init__(self) -> None:
        self.lists: dict[str, list[dict[str, str]]] = {"todo.shopping_list": [], "todo.hardware": []}
        self.n, self.away = 0, False

    def put(self, *names: str) -> None:
        self.lists["todo.shopping_list"] = []
        for name in names:
            self.add_todo_item("todo.shopping_list", name)

    def list_states(self, domain: str | None = None) -> list[dict[str, Any]]:
        return [{"entity_id": e, "state": "unavailable" if self.away else str(sum(i["status"] == "needs_action" for i in rows)), "attributes": {"friendly_name": e[5:].replace("_", " ").title()}} for e, rows in self.lists.items()]

    def get_state(self, entity_id: str) -> dict[str, Any]:
        return next(s for s in self.list_states() if s["entity_id"] == entity_id)

    def get_todo_items(self, entity_id: str, status: str | None = "needs_action") -> list[dict[str, str]]:
        if self.away:
            return []
        return [dict(i) for i in self.lists[entity_id] if status is None or i["status"] == status]

    def _it(self, entity_id: str, item: str) -> dict[str, str]:
        return next(i for i in self.lists[entity_id] if item in (i["uid"], i["summary"]))

    def add_todo_item(self, entity_id: str, item: str) -> None:
        self.n += 1
        self.lists[entity_id].append({"uid": f"u{self.n}", "summary": item, "status": "needs_action"})

    def complete_todo_item(self, entity_id: str, item: str) -> None:
        self._it(entity_id, item)["status"] = "completed"

    def rename_todo_item(self, entity_id: str, item: str, name: str) -> None:
        self._it(entity_id, item)["summary"] = name

    def remove_todo_item(self, entity_id: str, item: str) -> None:
        self.lists[entity_id].remove(self._it(entity_id, item))

    def open(self, entity_id: str = "todo.shopping_list") -> list[str]:
        return [i["summary"] for i in self.lists[entity_id] if i["status"] == "needs_action"]


@pytest.fixture
def siris(client: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    from app.core import guest
    from app.core.siris import get_siris

    s = get_siris()
    monkeypatch.setattr(s.settings, "timezone", "Australia/Melbourne")
    guest.set_mode(s, False)
    for key in KEYS:
        s.state.set(key, None)
    yield s
    for key in KEYS:
        s.state.set(key, None)


@pytest.fixture
def house(siris: Any, monkeypatch: pytest.MonkeyPatch) -> House:
    from app.cortex import clarify
    from app.plugins.builtin.home_assistant import HomeAssistantAddTodoItemTool, HomeAssistantCompleteTodoItemTool

    h = House()
    monkeypatch.setattr(siris, "_home_assistant_client", h, raising=False)
    monkeypatch.setattr(clarify, "states", lambda _s: h.list_states())
    for name, tool in (("home_assistant_add_todo_item", HomeAssistantAddTodoItemTool), ("home_assistant_complete_todo_item", HomeAssistantCompleteTodoItemTool)):
        monkeypatch.setitem(siris.tools._tools, name, tool(h))  # type: ignore[arg-type]  # noqa: SLF001
    return h


def _say(siris: Any, words: str, conversation_id: str | None = None) -> str:
    planned = quick.plan(siris, words, conversation_id)
    if planned is not None:
        steps = planned.steps if hasattr(planned, "steps") else [planned]
        out = [siris.run_tool(s.tool, s.arguments) for s in steps]
        return getattr(planned, "reply", None) or steps[0].reply or out[0]["message"]
    found = instant.match(siris, words, conversation_id)
    assert found is not None, words
    answer, _ = instant.answer(siris, found, siris.run_tool)
    assert answer is not None, words
    return answer


# ---- where things are ----

@pytest.mark.parametrize(("name", "where"), [
    ("2 litres of milk", "Fridge"), ("Chicken stock", "Pantry"), ("chicken breasts", "Meat and deli"), ("tin of tomatoes", "Pantry"), ("cherry tomatoes", "Fruit and veg"), ("frozen chips", "Freezer"),
    ("chips", "Snacks"), ("apple juice", "Drinks"), ("peanut butter", "Pantry"), ("butter", "Fridge"), ("berries", "Fruit and veg"), ("nappies", "Baby"), ("AA batteries", "Household"), ("cat food", "Pets"),
    ("ice cream", "Freezer"), ("bread x 2", "Bakery"), ("milk (full cream)", "Fridge"), ("screws", aisles.ELSE), ("", aisles.ELSE)])
def test_sections(name: str, where: str) -> None:
    assert aisles.section(name) == where


def test_your_own_say(siris: Any, house: House) -> None:
    house.put("Hommus", "Screws")
    assert _say(siris, "what's on the shopping list by aisle") == "Meat and deli: hommus. Everything else: screws."
    assert _say(siris, "hommus goes in the dairy section") == "Okay, hommus goes under Fridge."
    assert _say(siris, "what do I need from the fridge") == "Fridge: hommus."
    assert _say(siris, "what do I need from the bakery") == "Nothing on the shopping list from the bakery."
    assert quick.plan(siris, "what's in the freezer section") is None   # a question, and not a place for "what's"


# ---- at the shops ----

def test_a_whole_shop(siris: Any, house: House) -> None:
    house.put("Frozen peas", "Bananas", "Milk", "Eggs", "Apples", "Bread")
    assert _say(siris, "I'm at the shops") == "6 things, in 4 sections. Say got them, skip, or what they didn't have. Fruit and veg: bananas and apples?"
    assert _say(siris, "they didn't have any bananas") == "Ticked off apples. Bakery: bread?"
    house.add_todo_item("todo.shopping_list", "Yoghurt")   # added at home, meanwhile
    assert _say(siris, "yes") == "Fridge: milk, eggs and yoghurt?"
    assert _say(siris, "got the milk") == "Ticked off milk. Still in the fridge: eggs and yoghurt?"
    assert _say(siris, "say that again") == "Fridge: eggs and yoghurt?"
    assert _say(siris, "got them") == "Freezer: frozen peas?"
    assert _say(siris, "next") == "That's the lot, except frozen peas and bananas, still on the list."
    assert house.open() == ["Frozen peas", "Bananas"] and shop.trip(siris) is None


def test_something_from_further_on(siris: Any, house: House) -> None:
    house.put("Bananas", "Bread", "Ice cream")
    _say(siris, "i'm at woolies")
    assert _say(siris, "they're out of ice cream") == "Okay, I'll leave ice cream on the list. Fruit and veg: bananas?"
    assert _say(siris, "got the bananas and the bread") == "That's the lot, except ice cream, still on the list."
    assert house.open() == ["Ice cream"]


def test_yes_to_something_else(siris: Any, house: House) -> None:
    """A trip is on, but the last thing said was another question."""
    house.put("Bananas", "Bread")
    talk_id = siris.conversation.create_conversation()
    line = _say(siris, "go through the shopping list", talk_id)
    siris.conversation.add_message(talk_id, role="assistant", content=line)
    assert said.command(siris, "yes", talk_id).arguments["action"] == "got"   # type: ignore[union-attr]
    siris.conversation.add_message(talk_id, role="assistant", content="Shall I turn the lights off?")
    assert said.command(siris, "yes", talk_id) is None and said.command(siris, "next", talk_id) is None
    assert said.command(siris, "got the bread", talk_id).arguments == {"action": "only", "items": ["bread"]}   # type: ignore[union-attr]
    siris.state.set(shop.TRIP_KEY, {**siris.state.get(shop.TRIP_KEY), "at": (datetime.now(UTC) - timedelta(hours=1)).isoformat()})
    assert said.command(siris, "got them") is None


def test_a_list_that_cant_be_read_isnt_empty(siris: Any, house: House) -> None:
    house.put("Bananas")
    house.away = True
    with pytest.raises(ValueError, match="can't read the shopping list"):
        shop.start(siris)


def test_undo_puts_them_back(siris: Any, house: House) -> None:
    from app.core import undo

    assert undo.reverse("shopping_trip", {}, {"ticked": ["Milk", "Eggs"], "list": "todo.shopping_list"}, None)[1] == [   # type: ignore[index]
        {"tool": "home_assistant_add_todo_item", "arguments": {"item": i, "list_name": "todo.shopping_list"}} for i in ("Milk", "Eggs")]
    assert undo.reverse("home_assistant_add_todo_item", {"item": "Milk"}, {"already_on_it": "Milk", "list": "todo.shopping_list"}, None) is None
    assert "it was Milk" in undo.reverse("home_assistant_add_todo_item", {"item": "2 milk"}, {"changed": "2 milk", "was": "Milk", "list": "todo.shopping_list"}, None)[1][0]["unsafe"]   # type: ignore[index]


# ---- the list itself ----

def test_not_twice(siris: Any, house: House) -> None:
    house.put("Milk", "Strawberries")
    assert _say(siris, "add milk to the shopping list") == "Milk is on the Shopping List already."
    assert _say(siris, "add 2 litres of milk and bread to the shopping list") == "Added bread to the Shopping List. Milk is now 2 litres of milk."
    assert _say(siris, "add a strawberry to the shopping list") == "Strawberries are on the Shopping List already."
    assert house.open() == ["2 litres of milk", "Strawberries", "Bread"]


def test_all_but(siris: Any, house: House) -> None:
    house.put("Milk", "Eggs", "Bread")
    assert _say(siris, "I got everything except the milk") == "Ticked off eggs and bread. Milk is still on the list."
    assert said.command(siris, "i got everything except the caviar") is None   # it isn't on it


def test_moving_and_taking_off_isnt_buying(siris: Any, house: House) -> None:
    house.put("Milk", "Screws", "Kale")
    start = datetime.now(UTC)
    usuals.watch(siris, start)
    assert _say(siris, "move the screws to the hardware list") == "Moved screws from the shopping list to the Hardware list."
    assert house.open("todo.hardware") == ["Screws"]
    assert _say(siris, "i don't need kale any more") == "Kale is off the shopping list."
    own_lists.make(siris, "camping", ["Tent"])
    assert _say(siris, "move milk to the camping list") == "Moved milk from the shopping list to the camping list."
    assert house.open() == [] and usuals.watch(siris, start + timedelta(hours=1)) == []
    assert _say(siris, "move the milk to the shopping list") == "Moved milk from the camping list to the shopping list."
    assert house.open() == ["Milk"] and [i["text"] for r in own_lists.every(siris).values() for i in r["items"]] == ["Tent"]
    with pytest.raises(ValueError, match="no garden list"):
        shop.move(siris, ["milk"], "garden")


def test_the_list_is_the_one_its_on(siris: Any, house: House) -> None:
    house.put("Eggs", "Pegs")
    own_lists.make(siris, "camping", ["Pegs"])   # just talked about
    assert said.command(siris, "take the eggs off the list").arguments == {"action": "take_off", "items": ["eggs"]}   # type: ignore[union-attr]
    assert quick.plan(siris, "take the pegs off the list").tool == "my_lists"   # type: ignore[union-attr]


def test_two_shopping_lists(siris: Any, house: House, monkeypatch: pytest.MonkeyPatch) -> None:
    house.lists["todo.aldi_shopping"] = []
    assert jot.the_list(siris, "shopping") == ("todo.shopping_list", "Shopping List")
    monkeypatch.setattr(siris.settings, "shopping_list", "todo.aldi_shopping")
    assert jot.the_list(siris, "shopping") == ("todo.aldi_shopping", "Aldi Shopping") and jot.the_list(siris, "hardware") == ("todo.hardware", "Hardware")


# ---- what was bought ----

def test_what_was_bought(siris: Any, house: House) -> None:
    today = datetime.now(MELB).date()
    kept = {"milk": {"name": "Milk", "days": [(today - timedelta(days=d)).isoformat() for d in (15, 8, 1)]}, "rice": {"name": "Rice", "days": [(today - timedelta(days=8)).isoformat()]}}
    siris.state.set(usuals.BOUGHT_KEY, kept)
    assert _say(siris, "what did I buy yesterday") == "Yesterday: milk. That's what was ticked off the list."
    assert _say(siris, "what did I buy last time") == "Yesterday: milk. That's what was ticked off the list."
    assert _say(siris, "when did we last go shopping") == "Yesterday: milk."
    assert _say(siris, "what did I buy today") == "Nothing was ticked off the shopping list today."
    assert [r["items"] for r in usuals.on_days(siris, today - timedelta(days=9), today)] == [["Milk"], ["Milk", "Rice"]]
    siris.state.set(usuals.BOUGHT_KEY, None)
    assert _say(siris, "what did I buy last week").startswith("I don't know yet")


@pytest.mark.parametrize(("words", "first", "last"), [("last week", date(2026, 12, 21), date(2026, 12, 27)), ("this week", date(2026, 12, 28), date(2026, 12, 30)), ("last month", date(2026, 11, 1), date(2026, 11, 30)),
                                                      ("on Saturday", date(2026, 12, 26), date(2026, 12, 26)), ("wednesday", date(2026, 12, 23), date(2026, 12, 23)), ("over the weekend", date(2026, 12, 26), date(2026, 12, 27))])
def test_which_days(words: str, first: date, last: date) -> None:
    assert said._between(words, date(2026, 12, 30)) == (first, last)   # noqa: SLF001 - a Wednesday


def test_bought_in_bulk_lasts_longer(siris: Any) -> None:
    now = datetime(2027, 3, 1, 1, tzinfo=UTC)
    days = [(date(2027, 3, 1) - timedelta(days=d)).isoformat() for d in (31, 21, 11)]
    row = {"name": "Coffee", "days": days}
    siris.state.set(usuals.BOUGHT_KEY, {"coffee": row})   # kept before amounts were
    assert [r["name"] for r in usuals.report(siris, now=now)["due"]] == ["Coffee"]
    siris.state.set(usuals.BOUGHT_KEY, {"coffee": {**row, "amounts": [[1, ""], [1, ""], [6, ""]]}})
    found = usuals.report(siris, now=now)
    assert found["due"] == [] and found["usual"][0]["lasts_days"] == 60 and found["usual"][0]["every_days"] == 10
    assert usuals.many("3 x coffee") == (3, "") and usuals.many("2 kg rice") == (2000, "g") and usuals.many("rice 500g") == (500, "g") and usuals.many("Milk") == (1, "")


def test_names_kept_the_old_way(siris: Any, house: House) -> None:
    """"Berries" was kept as "berrie": it's still on the list, and wasn't bought."""
    house.put("Berries")
    now = datetime.now(UTC)
    siris.state.set(usuals.SEEN_KEY, {"list": "todo.shopping_list", "waiting": {"berrie": ["Berries", (now - timedelta(days=1)).isoformat()]}, "ticked": ["cherrie"]})
    house.lists["todo.shopping_list"].append({"uid": "x", "summary": "Cherries", "status": "completed"})
    assert usuals.watch(siris, now) == []
    siris.state.set(usuals.BOUGHT_KEY, {"berrie": {"name": "Berries", "days": ["2026-12-20"]}, "berry": {"name": "Berries", "days": ["2026-12-24"]}})
    assert usuals.report(siris, "berries")["times"] == 2


def test_guests_dont_see_it(siris: Any, house: House) -> None:
    from app.core import guest

    house.put("Milk")
    guest.set_mode(siris, True)
    try:
        assert quick.plan(siris, "i'm at the shops") is None and "shopping_trip" in siris._guest_hidden_tools()  # noqa: SLF001
    finally:
        guest.set_mode(siris, False)


# ---- the model's half ----

def test_half_done_and_both_claimed() -> None:
    lamp, lunch = _tool("home_assistant_call_service", None, ToolPermission.SAFE_ACTION), _tool("calendar_create", None, ToolPermission.SAFE_ACTION)
    both = LLMResponse(text="I've turned off the lamp. I've added lunch to your calendar.")
    result, model, _ = _turn(_siris(None, lamp, lunch), "turn off the zebra lamp and add zebra lunch to my calendar", LLMResponse(tool_calls=[_call("home_assistant_call_service")]), both,
                             LLMResponse(tool_calls=[_call("calendar_create")]), LLMResponse(text="The lamp is off and lunch is in your calendar."))
    assert len(lunch.ran) == 1 and "nothing was called for the calendar" in model.sent[2][-1]["content"] and result.response == "The lamp is off and lunch is in your calendar."


def test_half_done_and_it_wont_do_the_rest() -> None:
    lamp, milk = _tool("home_assistant_call_service", None, ToolPermission.SAFE_ACTION), _tool("home_assistant_add_todo_item", None, ToolPermission.SAFE_ACTION)
    both = LLMResponse(text="I've turned off the lamp. I've set a reminder for 7.")
    siris = _siris(None, lamp, milk)
    result, _, talk_id = _turn(siris, "turn off the zebra lamp and set a zebra reminder", LLMResponse(tool_calls=[_call("home_assistant_call_service")]), both, both)
    want = "I've turned off the lamp. I haven't done anything about the reminder: ask me for that by itself."
    assert result.response == want and [m["content"] for m in siris.conversation.get_messages(talk_id) if m["role"] == "assistant" and m["content"]][-1] == want


@pytest.mark.parametrize(("text", "did", "want"), [
    ("I've turned off the lamp and added milk to your list.", ["home_assistant_call_service"], []),   # that service can do lists too
    ("I've turned off the lamp and added it to your calendar.", ["home_assistant_call_service"], ["the calendar"]),
    ("I've added milk to your list and turned on the lamp.", ["my_lists"], ["the house"]),
    ("I've turned on the lamp.", ["run_routine"], []), ("I've turned on the lamp.", ["zebra_switch"], []), ("I've turned on the lamp.", [], []),
    ("Your reminder is set.", ["set_reminder"], []), ("Shall I set a reminder too?", ["home_assistant_call_service"], [])])
def test_unbacked(text: str, did: list[str], want: list[str]) -> None:
    assert talk.unbacked(text, did) == want


def test_the_weekday_is_put_right() -> None:
    now = datetime(2026, 12, 29, 12, tzinfo=MELB)
    rows = [{"start": "2027-01-01", "due": "2026-12-31T20:00:00Z"}]
    assert numbers.right_days("It's on Wednesday 1 January at 9.", rows, MELB, now) == "It's on Friday 1 January at 9."
    assert numbers.right_days("It's on Wed, January 1st.", rows, MELB, now) == "It's on Fri, January 1st."
    for right in ("It's on Friday 1 January.", "Monday 4 January isn't in the data.", "Wednesday 1 January 2025 was before that.", "On Wednesday 1 person came."):
        assert numbers.right_days(right, rows, MELB, now) == right


def test_no_answer_in_plain_words() -> None:
    assert guards.fallback_answer("email_reply", "[Errno 111] Connection refused") == "I couldn't do that: your email isn't answering just now. Try again in a few minutes."
    assert guards.fallback_answer("zebra", "timed out").startswith("I couldn't do that: what I need for it isn't answering")
    assert guards.fallback_answer("zebra", "There's no zebra.") == "I couldn't get that: There's no zebra."


# ---- the smaller ones ----

def test_reminding_about_that(siris: Any) -> None:
    now = datetime.now(UTC)
    assert dated.plan(siris, "remind me about that tomorrow", now) is None and jot._remind(siris, "remind me about it in 20 minutes", now) is None   # noqa: SLF001 - a reminder that says "That"
    talk_id = siris.conversation.create_conversation()
    made = siris.reminders.create("Check the oven", now + timedelta(minutes=30))
    try:
        import json

        siris.conversation.add_message(talk_id, role="user", content="remind me in half an hour to check the oven")
        siris.conversation.add_message(talk_id, role="tool", content=json.dumps(made, default=str), tool_name="set_reminder")
        siris.conversation.add_message(talk_id, role="assistant", content="Okay, I'll remind you to check the oven.")
        siris.conversation.add_message(talk_id, role="user", content="remind me about that tomorrow")
        plan = quick.plan(siris, "remind me about that tomorrow", talk_id)
        assert plan.arguments["message"] == "Check the oven" and plan.reply == "Okay, I'll remind you again tomorrow at 9:00 am: Check the oven."   # type: ignore[union-attr]
    finally:
        siris.reminders.cancel(made["id"])


def test_one_alarm_skipped(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    zone = MELB
    monkeypatch.setattr(siris.reminders, "timezone", "Australia/Melbourne")
    now = datetime(2027, 1, 5, 10, tzinfo=zone).astimezone(UTC)   # a Tuesday
    ids = [r["id"] for r in siris.reminders.list_pending() if r["message"] in dated.ALARMS]
    for i in ids:
        siris.reminders.cancel(i)
    made = siris.reminders.create(dated.ALARMS[1], datetime(2027, 1, 6, 6, tzinfo=zone).astimezone(UTC), "weekly:0,1,2,3,4@06:00")
    try:
        plan = dated._that_alarm(siris, "skip tomorrow's alarm", now)   # noqa: SLF001
        assert plan.arguments == {"reminder_id": made["id"], "only_this_time": True} and plan.reply == "Okay, I'll skip the alarm tomorrow at 6:00 am. The rest carry on as usual."   # type: ignore[union-attr]
        found = siris.run_tool("cancel_reminder", plan.arguments)   # type: ignore[union-attr]
        left = [r for r in siris.reminders.list_pending() if r["message"] in dated.ALARMS]
        assert [r["id"] for r in left] == [found["next_id"]] and left[0]["repeats"] and left[0]["due_at"] > made["due_at"]
        from app.core import undo

        steps = undo.reverse("cancel_reminder", {}, found, None)[1]   # type: ignore[index]
        assert steps[0]["tool"] == "set_reminder" and steps[1]["arguments"] == {"reminder_id": found["next_id"]}   # not two of them
        whole = dated._that_alarm(siris, "turn off my 6 am alarm", now)   # noqa: SLF001
        assert "only_this_time" not in whole.arguments and "none of them will go off" in whole.reply   # type: ignore[union-attr, operator]
        assert dated._that_alarm(siris, "turn off my 7 am alarm", now) is None and dated._that_alarm(siris, "turn off the alarm", now) is None   # noqa: SLF001 - that may be the house's
    finally:
        for r in siris.reminders.list_pending():
            if r["message"] in dated.ALARMS:
                siris.reminders.cancel(r["id"])


def test_days_between() -> None:
    today = date(2026, 12, 29)
    assert sums.known("how many days between 3 march and 9 june", today) == "98 days (14 weeks), from Wednesday 3 March 2027 to Wednesday 9 June 2027."
    assert sums.known("how many days between monday and friday", today) == "4 days, from Monday 4 January 2027 to Friday 8 January 2027."
    assert sums.known("how many weeks between christmas and easter", today) == "16 weeks and 1 day, from Saturday 25 December 2027 to Sunday 16 April 2028."
    assert sums.known("how long from sydney to perth", today) is None


def test_the_time_there(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(instant, "_now", lambda _s: datetime(2026, 12, 29, 8, 30, tzinfo=MELB))
    assert _say(siris, "what time will it be in London when it's 9 am here") == "It's 10 pm the day before in London."
    assert _say(siris, "what time is it here when it's 5 pm in new york") == "It's 9 am the next day here."
    assert instant.match(siris, "what time is it in perth when it's 9") is None   # morning or night?
    assert asyncio.iscoroutinefunction(numbers.check)
