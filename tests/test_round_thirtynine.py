"""Round 39: trouble that comes back gets its card back, how often it happens, and answers the model didn't finish."""

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, inspect, text

from app.cortex import instant, lately
from app.db.migrate import apply_column_patches
from app.db.models import AttentionItem
from app.health import overview
from app.household import watch as house
from app.hub import attention, troubles
from app.hub.attention import NEVER
from app.llm.ollama import OllamaClient
from app.llm.streaming import STOPPED, generate_with_events
from app.upkeep import reliability
from tests.test_round_nine import _house

NOW = datetime.now(UTC).replace(microsecond=0) - timedelta(days=20)
SRC = "servers"


def _alert(key: str = "servers:down:tower", title: str = "tower isn't answering", **more: Any) -> dict[str, Any]:
    return {"key": key, "kind": "alert", "title": title, "body": "No route.", "severity": "attention", **more}


@pytest.fixture
def siris(client: TestClient) -> Iterator[Any]:
    s, _ = _house()

    def clean() -> None:
        with s.attention._session_factory() as session:  # noqa: SLF001
            session.execute(delete(AttentionItem).where(AttentionItem.source.in_((*troubles.SOURCES, "house-batteries", "habits-x"))))
            session.commit()
        for key in (house.STATE_KEY, house.BATTERIES_KEY, troubles.SINCE_KEY):
            s.state.set(key, None)

    clean()
    yield s
    clean()


def _open(siris: Any, source: str = SRC) -> list[dict[str, Any]]:
    return [i for i in siris.attention.list("open", limit=500) if i["source"] == source]


def _sync(siris: Any, wanted: list[dict[str, Any]], hours: float, **more: Any) -> list[str]:
    return siris.attention.sync(SRC, wanted, outcome="Cleared up", now=NOW + timedelta(hours=hours), **more)


# ---- the card comes back ----

def test_a_server_that_goes_down_again_is_a_new_card(siris: Any) -> None:
    assert _sync(siris, [_alert()], 0) == ["servers:down:tower"]
    assert _sync(siris, [_alert()], 1) == []
    _sync(siris, [], 2)
    assert not _open(siris)
    assert _sync(siris, [_alert()], 48) == ["servers:down:tower"]
    card, = _open(siris)
    assert "It's happened twice in the last 30 days, the last on " in card["body"]
    _sync(siris, [_alert()], 49)
    assert _open(siris)[0]["body"].count("It's happened") == 1


def test_an_answer_holds_while_it_lasts_and_not_for_the_next_time(siris: Any) -> None:
    _sync(siris, [_alert()], 0)
    attention.act(siris, _open(siris)[0]["id"], "acknowledge")
    for hours in (1, 30, 200):
        assert _sync(siris, [_alert()], hours) == [] and not _open(siris)
    _sync(siris, [], 201)
    assert _sync(siris, [_alert()], 203) == [] and not _open(siris)   # gone for two hours: the same trouble
    _sync(siris, [], 204)
    _sync(siris, [], 208)
    assert _sync(siris, [_alert()], 211) == ["servers:down:tower"]


def test_one_that_comes_and_goes_is_one_card(siris: Any) -> None:
    for hours in range(6):
        new = _sync(siris, [_alert()] if hours % 2 == 0 else [], hours)
        assert new == ([] if hours else ["servers:down:tower"])
    assert len(troubles.every(siris)) == 1


def test_a_card_from_before_this_version_comes_back_too(siris: Any) -> None:
    with siris.attention._session_factory() as session:  # noqa: SLF001
        old = (NOW - timedelta(days=60)).replace(tzinfo=None)
        session.add(AttentionItem(key="servers:down:tower", kind="alert", title="tower isn't answering", source=SRC, status="done", outcome="Cleared up", created_at=old, updated_at=old, resolved_at=old))
        session.commit()
    assert _sync(siris, [_alert()], 0) == ["servers:down:tower"]


def test_a_declined_suggestion_stays_declined(siris: Any) -> None:
    idea = {"key": "habit:x1", "kind": "suggestion", "title": "Lights off at 11?"}
    siris.attention.sync("habits-x", [idea], now=NOW)
    attention.act(siris, _open(siris, "habits-x")[0]["id"], "dismiss")
    siris.attention.sync("habits-x", [], now=NOW + timedelta(days=1))
    assert siris.attention.sync("habits-x", [idea], now=NOW + timedelta(days=90)) == [] and not _open(siris, "habits-x")


def test_never_again_means_the_answered_ones_only(siris: Any) -> None:
    _sync(siris, [_alert()], 0, again=NEVER)
    _sync(siris, [], 1, again=NEVER)
    _sync(siris, [_alert()], 100, again=NEVER)
    attention.act(siris, _open(siris)[0]["id"], "acknowledge")
    _sync(siris, [], 101, again=NEVER)
    assert _sync(siris, [_alert()], 400, again=NEVER) == [] and not _open(siris)


def test_a_restart_that_did_not_help_is_said_and_later_means_later(siris: Any) -> None:
    now = datetime.now(UTC)
    siris.attention.sync(SRC, [_alert()], outcome="Cleared up", now=now)
    siris.attention.close(_open(siris)[0]["id"], "done", "Restarted")
    for hours, new in ((0.5, []), (1.5, ["servers:down:tower"])):
        assert siris.attention.sync(SRC, [_alert()], outcome="Cleared up", retry=timedelta(hours=1), now=now + timedelta(hours=hours)) == new
    later = {"key": "server-updates:reboot:tower", "kind": "suggestion", "title": "tower needs a reboot"}
    siris.attention.sync("habits-x", [later], now=now)
    attention.act(siris, _open(siris, "habits-x")[0]["id"], "dismiss")
    for days, count in ((13, 0), (15, 1)):
        siris.attention.sync("habits-x", [later], remind=timedelta(days=14), now=now + timedelta(days=days))
        assert len(_open(siris, "habits-x")) == count


def test_an_older_database_gets_the_new_column(tmp_path: Any) -> None:
    engine = create_engine(f"sqlite:///{tmp_path}/old.db")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE attention_items (id INTEGER PRIMARY KEY, key TEXT)"))
    apply_column_patches(engine)
    assert "gone_at" in {c["name"] for c in inspect(engine).get_columns("attention_items")}


# ---- the house ----

def test_a_second_leak_is_pushed_after_the_first_was_answered(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    wet = {"on": True}
    sent: list[str] = []

    class Ha:
        def list_states(self, domain: str | None = None) -> list[dict[str, Any]]:
            return [{"entity_id": "binary_sensor.laundry", "state": "on" if wet["on"] else "off", "attributes": {"friendly_name": "Laundry floor", "device_class": "moisture"}}]

    monkeypatch.setattr(house, "_client", lambda s: Ha())
    monkeypatch.setattr(siris.tools, "get", lambda name, get=siris.tools.get: get(name) or (object() if name == "notify" else None))
    monkeypatch.setattr(siris, "run_tool", lambda name, args, **k: sent.append(args["title"]))
    house.check(siris, NOW)
    house.check(siris, NOW + timedelta(minutes=2))
    assert sent == ["Water detected: Laundry floor"]
    attention.act(siris, _open(siris, "house")[0]["id"], "acknowledge")
    house.check(siris, NOW + timedelta(minutes=4))
    wet["on"] = False
    house.check(siris, NOW + timedelta(minutes=30))
    wet["on"] = True
    house.check(siris, NOW + timedelta(hours=3))
    assert len(sent) == 2 and len(_open(siris, "house")) == 1


def test_another_low_battery_is_a_new_card(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    low = ["Hall sensor (12%)"]
    monkeypatch.setattr(house, "low_batteries", lambda s: list(low))
    house.weekly_batteries(siris, NOW)
    attention.act(siris, _open(siris, "house-batteries")[0]["id"], "acknowledge")
    low[0] = "Hall sensor (9%)"
    house.weekly_batteries(siris, NOW + timedelta(days=7))
    assert not _open(siris, "house-batteries")
    low.append("Back door (18%)")
    house.weekly_batteries(siris, NOW + timedelta(days=14))
    assert _open(siris, "house-batteries")[0]["title"] == "2 batteries running low"


def test_late_health_data_is_not_a_new_card_every_morning(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(siris.settings, "health_stale_hours", 12)
    monkeypatch.setattr(siris.settings, "timezone", "UTC")
    monkeypatch.setattr(overview, "imports", lambda s: {"health_auto_export": {"at": (NOW - timedelta(days=3)).isoformat()}})
    noon = NOW.replace(hour=12, minute=0, second=0)
    overview.check_stale(siris, noon)
    attention.act(siris, _open(siris, "health-import")[0]["id"], "acknowledge")
    for hours in (12, 24, 48):
        overview.check_stale(siris, noon + timedelta(hours=hours))
        assert not _open(siris, "health-import")


# ---- how often ----

def _ask(siris: Any, said: str) -> str | None:
    found = instant.match(siris, said)
    return None if found is None else instant.answer(siris, found, lambda n, a: siris.run_tool(n, a))[0]


@pytest.fixture
def busy(siris: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(lately, "_asks", lambda s, tool: True)
    monkeypatch.setattr(siris, "ssh_client", object())
    monkeypatch.setattr(siris, "_home_assistant_client", object(), raising=False)
    siris.state.set(troubles.SINCE_KEY, (datetime.now(UTC) - timedelta(days=200)).isoformat())
    now = datetime.now(UTC)
    rows = [("servers:down:tower", "tower isn't answering", "servers", d, 0.05) for d in (25, 12, 3)]
    rows += [("house:warm:sensor.freezer", "Garage Freezer is -5°C", "house", d, 0.1) for d in (90, 5)]
    rows += [("house:open:cover.garage", "Garage Door has been open 17 minutes", "house", 2.5, 0.02)]
    with siris.attention._session_factory() as session:  # noqa: SLF001
        for key, title, source, days, lasted in rows:
            at = (now - timedelta(days=days)).replace(tzinfo=None)
            session.add(AttentionItem(key=key, kind="alert", title=title, source=source, status="done", outcome="x", created_at=at, updated_at=at, resolved_at=at, gone_at=at + timedelta(days=lasted)))
        session.commit()
    return siris


def test_what_keeps_going_wrong(busy: Any) -> None:
    assert (_ask(busy, "what keeps going wrong?") or "").startswith("In the last 30 days: tower stopped answering 3 times. The last was ")
    week = _ask(busy, "what went wrong this week?") or ""
    assert "nothing went wrong" not in week and "tower stopped answering" in week and "Garage Freezer was too warm" in week
    assert "tower stopped answering 3 times in the last 30 days, so it needs a proper fix." in reliability.build(busy)["problems"]


@pytest.mark.parametrize(("said", "has"), [
    ("when did the server last go down?", "Tower stopped answering 3 times in the last 30 days. The last was "),
    ("how often does tower go down?", "3 times"),
    ("has the freezer been warm before?", "Garage Freezer was too warm twice, one of them in the last 30 days."),
    ("how many times has the garage been left open?", "Once that I know of: Garage Door was left open, "),
    ("when was the last leak?", "I haven't seen a leak."),
    ("has the fridge been too warm lately?", "I haven't seen the fridge too warm.")])
def test_how_often_and_when_last(busy: Any, said: str, has: str) -> None:
    assert has in (_ask(busy, said) or "")


@pytest.mark.parametrize("said", ["when did the internet go down?", "how often does the bin go out?", "when did I last go down to the shops?", "has the dishwasher been on lately?", "how often does nova go down?"])
def test_other_questions_are_left_alone(busy: Any, said: str) -> None:
    assert "stopped answering" not in (_ask(busy, said) or "") and "I haven't seen" not in (_ask(busy, said) or "")


def test_has_that_happened_before(busy: Any) -> None:
    assert _ask(busy, "has that happened before?") is None or "server" not in (_ask(busy, "has that happened before?") or "")
    busy.attention.sync("servers", [_alert()], outcome="Cleared up")
    said = _ask(busy, "has that happened before?") or ""
    assert "Tower stopped answering 4 times" in said and "and it still is" in said


# ---- an answer that wasn't finished ----

def test_what_the_model_had_said_is_kept_and_said_to_be_part() -> None:
    long = "The three things to check are the fan, the filter and the drain hose. "

    async def run(*lines: dict[str, Any]) -> tuple[str | None, str]:
        shown: list[str] = []

        async def on_event(e: dict[str, Any]) -> None:
            shown.append(e["delta"])

        body = "\n".join(json.dumps(line) for line in lines)
        model = OllamaClient("http://o", "m", transport=httpx.MockTransport(lambda r: httpx.Response(200, text=body)))
        return (await generate_with_events(model, [{"role": "user", "content": "hi"}], on_event)).text, "".join(shown)

    for end in ({"error": "out of memory"}, {"message": {"content": "First"}, "done": False}):
        answer, shown = asyncio.run(run({"message": {"content": long}, "done": False}, end))
        assert answer == shown and answer is not None and answer.startswith(long) and answer.endswith(STOPPED)
    for cut in ("Well,", long + '{"name": "set_rem'):   # a word, or half a tool call, is no answer
        with pytest.raises(httpx.TransportError):
            asyncio.run(run({"message": {"content": cut}, "done": False}))
