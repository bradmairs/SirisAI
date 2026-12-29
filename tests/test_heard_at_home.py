"""What asking SirisAI out loud on the real house turned up on 29 December."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.cortex import films, house_history, instant, jot, misheard, rooms
from app.cortex.quick import QuickPlan
from app.health import gym_effort, gym_sessions
from app.learning import from_chat
from app.llm.base import ToolCall
from app.llm.ollama import OllamaClient
from app.llm.streaming import GARBLED, generate_with_events
from tests.test_round_nine import _house
from tests.test_round_thirteen import _say

TAG = [{"type": "function", "function": {"name": "health_sleep_tag", "parameters": {}}}]


def _stream(pieces: list[str], tools: Any = None) -> tuple[str, Any]:
    """What reaches the screen and the voice, and the reply, from a real Ollama client."""
    lines = [json.dumps({"message": {"content": p}, "done": False}) for p in pieces] + [json.dumps({"message": {"content": ""}, "done": True})]
    llm = OllamaClient("http://localhost:1", "m", transport=httpx.MockTransport(lambda r: httpx.Response(200, text="\n".join(lines))))
    shown: list[str] = []

    async def go() -> Any:
        async def on(event: dict[str, Any]) -> None:
            if event["type"] == "content":
                shown.append(event["delta"])

        return await generate_with_events(llm, [], on, **({"tools": tools} if tools else {}))

    reply = asyncio.run(go())
    return "".join(shown), reply


@pytest.mark.parametrize(("pieces", "said"), [
    (["assistant", "\n\n", "It's 21 degrees, sir."], "It's 21 degrees, sir."), (["ass", "istant", "\n", "\nHello"], "Hello"), (["assistant\n\nHello ", "there"], "Hello there"),
    (["assistant", "The", " lamp is on."], "The lamp is on."), (["assistant", "\n\n", "assistant", "\n\n", "Yes, sir."], "Yes, sir."), (["Assistant", ":", " Done."], "Done."),
    (["Assistant", " managers", " are paid monthly."], "Assistant managers are paid monthly."), (["As", " you wish."], "As you wish."), (["A"], "A"), (["assistants", " help"], "assistants help"),
    (["The ", "assistant", "\nis here."], "The assistant\nis here."), (["<|start_header_id|>", "assistant", "<|end_header_id|>", "\n\n", "Hi."], "Hi.")])
def test_its_own_role_is_never_said(pieces: list[str], said: str) -> None:
    shown, reply = _stream(pieces)
    assert shown == said and reply.text == said


ONE = '{"name": "health_sleep_tag", "parameters": {"tag": "late meal"}}'
TWO = '{"name": "health_sleep_tag", "parameters": {"tag": "alcohol"}}'
LATE, DRINK = (ToolCall(name="health_sleep_tag", arguments={"tag": t}) for t in ("late meal", "alcohol"))


@pytest.mark.parametrize(("text", "calls"), [
    (ONE, [LATE]), (f"{ONE}; {TWO}", [LATE, DRINK]), (f"[{ONE}, {TWO}]", [LATE, DRINK]), (f"```json\n{ONE}\n{TWO}\n```", [LATE, DRINK]), (f"{ONE}\n\nI've tagged it, sir.", [LATE]),
    ("{'name': 'health_sleep_tag', 'parameters': {'tag': 'late meal'}}", [LATE]), ('<function=health_sleep_tag>{"tag": "late meal"}</function>', [LATE]),
    ('health_sleep_tag(tag="late meal")', [LATE]), ('{"type": "function", "function": {"name": "health_sleep_tag", "arguments": {"tag": "late meal"}}}', [LATE]), (f"<|python_tag|>{ONE}", [LATE])])
def test_calls_written_out_are_made(text: str, calls: list[ToolCall]) -> None:
    pieces = [text[i:i + 7] for i in range(0, len(text), 7)]
    shown, reply = _stream(pieces, TAG)
    assert reply.tool_calls == calls and "{" not in shown and "health_sleep_tag" not in shown


def test_one_that_cannot_be_read_is_not_shown() -> None:
    shown, reply = _stream(["Certainly, sir. ", '{"name": "health_sleep_tag", "parameters": {"tag": "late meal", "on": tr'], TAG)
    assert shown == reply.text == f"Certainly, sir. {GARBLED}" and not reply.tool_calls


@pytest.fixture
def house(client: TestClient) -> Any:
    siris, ha = _house()
    siris._home_assistant_client = ha  # noqa: SLF001
    yield siris, ha


def test_the_warmest_room_is_a_room(house: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    siris, ha = house

    def temp(name: str, n: float) -> dict[str, Any]:
        return {"entity_id": f"sensor.{name.lower().replace(' ', '_')}", "state": str(n), "attributes": {"friendly_name": name, "device_class": "temperature", "unit_of_measurement": "°C"}}

    ha.rows = [temp("Aqara T1 Temperature", 21), temp("Hue Motion Temperature", 23), temp("Tado Study", 24), temp("Heat Pump Flow", 45), temp("Study Plug Temperature", 38)]
    where = {"Lounge": ["sensor.aqara_t1_temperature"], "Bedroom": ["sensor.hue_motion_temperature"], "Study": ["sensor.tado_study", "sensor.study_plug_temperature"]}
    monkeypatch.setattr(house_history, "rooms", lambda s: where)
    assert sorted((n, v) for n, v, _ in rooms._temperatures(siris)) == [("Bedroom", 23.0), ("Lounge", 21.0), ("Study", 24.0)]  # noqa: SLF001
    monkeypatch.setattr(house_history, "rooms", lambda s: {})   # no rooms set: by name, as before
    assert len(rooms._temperatures(siris)) == 4  # noqa: SLF001


def test_coming_out(house: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    siris, _ = house
    today = instant._now(siris).date()  # noqa: SLF001
    monkeypatch.setattr(siris.tools, "get", lambda name: object())
    found = instant._coming(siris, instant._COMING.match("what's coming out this week?"))  # noqa: SLF001
    assert found is not None and [c[0] for c in found.calls] == ["sonarr_calendar", "radarr_calendar"]
    show = {"series_title": "Andor", "air_date": today.isoformat()}
    film = {"title": "Dune", "in_cinemas": "2020-01-01T00:00:00Z", "digital_release": today.isoformat()}
    assert found.say([show, show], [film]) == "Shows: Andor today. Films: Dune to watch at home today."
    assert found.say([], [{**film, "digital_release": None}]) == "Nothing you follow is out in the next week."


def test_seasons_of_a_show_not_in_the_library(house: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.media import title_facts

    siris, _ = house
    monkeypatch.setattr(siris.tools, "get", lambda name: object())
    monkeypatch.setattr(title_facts, "known", lambda s, t: False)
    for said in ("how many seasons does Andor have", "how many seasons of Andor are there", "how many seasons are there of Andor"):
        m = films._SEASONS.match(said)  # noqa: SLF001
        assert m and films._title(siris, m) == "Andor"  # noqa: SLF001
    for other in ("how many seasons does the year have",):
        m = films._SEASONS.match(other)  # noqa: SLF001
        assert not m or films._title(siris, m) is None  # noqa: SLF001
    assert films._title(siris, films._LONG.match("how long is the drive")) is None  # noqa: SLF001


def test_a_morning_workout_is_on_its_own_day(house: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import date

    siris, _ = house
    siris.settings.timezone = "Australia/Melbourne"
    kept = {"id": "a", "title": "Shoulders", "started_at": "2026-12-24T22:15:00Z", "ended_at": "2026-12-24T23:10:00Z", "sets": [{"name": "Press", "weight": 40, "reps": 8}]}
    was = siris.state.get(gym_effort._key("gym_sessions"))  # noqa: SLF001
    siris.state.set(gym_effort._key("gym_sessions"), {"a": kept})  # noqa: SLF001
    try:
        friday = date(2026, 12, 25)

        class SirisOS:
            rows: list[dict[str, Any]] = []

            def gym_sessions(self, month: str | None = None) -> list[dict[str, Any]]:
                return self.rows

        for client in (None, SirisOS()):
            monkeypatch.setattr(gym_sessions, "_client", lambda s, c=client: c)
            assert [s["title"] for s in gym_sessions.find(siris, friday, friday)[0]] == ["Shoulders"]
            assert gym_sessions.find(siris, date(2026, 12, 24), date(2026, 12, 24))[0] == []
        SirisOS.rows = [{"id": "a", "date": "2026-12-25", "title": "Shoulders", "started_at": kept["started_at"]}]   # there too: once
        assert len(gym_sessions.find(siris, friday, friday)[0]) == 1
    finally:
        siris.state.set(gym_effort._key("gym_sessions"), was)  # noqa: SLF001


def test_a_short_word_misheard(house: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    siris, ha = house
    ha.rows = [*ha.rows, {"entity_id": "light.bat_symbol", "state": "off", "attributes": {"friendly_name": "Bat Symbol"}},
               {"entity_id": "person.dom", "state": "home", "attributes": {"friendly_name": "Dom Example"}}]
    assert misheard.mend(siris, "turn on the bad symbol") == "turn on the bat symbol"
    assert misheard.mend(siris, "turn on the big symbol") is None and misheard.mend(siris, "turn on the bad idea") is None
    with monkeypatch.context() as there:   # this house has no tool for who's home
        there.setattr(instant, "match", lambda s, text, c=None: text if text.lower() == "is dom home" else None)
        assert (misheard.mend(siris, "is Tom home") or "").lower() == "is dom home"
    assert misheard.mend(siris, "text Tom that I'm late") is None
    ha.called.clear()
    _say(siris, "turn on the bad symbol")
    assert [(c[1], c[2]) for c in ha.called] == [("turn_on", "light.bat_symbol")]
    ha.rows = [*ha.rows, {"entity_id": "person.tom", "state": "home", "attributes": {"friendly_name": "Tom Example"}}]
    assert misheard._person(siris, "is Tom home") is None  # noqa: SLF001


@pytest.mark.parametrize(("said", "tags"), [("tag last night with no sleepbuds and woke with headache", ["no_sleepbuds", "woke_headache"]), ("add the sleep tag stressed", ["stressed"]),
                                            ("tag last night as alcohol, late meal and stressed", ["alcohol", "late_meal", "stressed"])])
def test_more_than_one_tag(client: TestClient, said: str, tags: list[str]) -> None:
    from app.health import sleep_tags
    from tests.test_voice_converse import _ScriptedLLM, _siris

    siris = _siris(_ScriptedLLM())
    found = jot.plan(siris, said)
    steps = [found] if isinstance(found, QuickPlan) else found.steps   # type: ignore[union-attr]
    assert [sleep_tags.meant(s.arguments["tag"])[0] for s in steps] == [sleep_tags.meant(t.replace("_", " "))[0] if sleep_tags.meant(t.replace("_", " ")) else s.arguments["tag"] for t, s in zip(tags, steps, strict=True)]   # type: ignore[index]
    assert jot.plan(siris, "tag last night with a flat tyre and stressed") is None


def test_a_doubt_is_not_a_fact() -> None:
    assert from_chat.hollow("", 'Don" is not explicitly confirmed as a nickname for Dom in the available notes; it does not definitively establish it without further context.')
    assert not from_chat.hollow("", "The shed camera is called garden_cam_2 in Frigate.")
