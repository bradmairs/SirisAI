"""6.0: the nightly self-test, approvals from anywhere, and the two-machine split."""

import re
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core import daily_jobs
from app.core.config import Settings
from app.core.siris import SirisAI
from app.core.user_context import set_turn_role
from app.db.models import AttentionItem
from app.db.session import SessionLocal
from app.hub import attention
from app.notify import confirmation
from app.plugins.base import Tool, ToolPermission
from app.upkeep import self_test

NOW = datetime(2026, 11, 12, 17, 0, tzinfo=UTC)   # a Friday in Auckland, Thursday in UTC


@pytest.fixture(autouse=True)
def _clean(client: TestClient):
    with SessionLocal() as session:
        session.query(AttentionItem).filter(AttentionItem.key.like("self_test:%")).delete(synchronize_session=False)
        session.commit()
    yield
    set_turn_role("adult")


class _Weather:
    def __init__(self, temperature: float) -> None:
        self.temperature = temperature

    def current(self) -> dict:
        return {"temperature_c": self.temperature}


class _HomeAssistant:
    def __init__(self, state: str) -> None:
        self.state = state

    def list_states(self, domain: str | None = None) -> list[dict]:
        return [{"entity_id": "light.lounge", "state": self.state, "attributes": {"friendly_name": "Lounge light"}},
                {"entity_id": "light.dead", "state": "unavailable", "attributes": {"friendly_name": "Dead light"}}]

    def get_state_or_none(self, entity_id: str) -> dict | None:
        return {"entity_id": entity_id, "state": self.state}


def _siris(answers: dict[str, str], monkeypatch: pytest.MonkeyPatch, temperature: float = 14.2, light: str = "off") -> SirisAI:
    siris = SirisAI(settings=Settings(timezone="Pacific/Auckland"))
    siris._weather_client = _Weather(temperature)
    siris._home_assistant_client = _HomeAssistant(light)
    asked: list[str] = []

    async def ask(_siris: SirisAI, conversation_id: str, question: str) -> str:
        asked.append(question)
        assert re.fullmatch(r"self-test-2026-11-1\d(-again)?", conversation_id)
        return next(v for k, v in answers.items() if k in question.lower())

    monkeypatch.setattr(self_test, "_ask", ask)
    siris._asked = asked  # type: ignore[attr-defined]
    return siris


def _open(siris: SirisAI) -> list[dict[str, Any]]:
    return [i for i in siris.attention.list("open") if i["key"].startswith("self_test:")]


def test_right_answers_pass_and_raise_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    siris = _siris({"temperature": "It's 15 degrees and cloudy.", "lounge": "The Lounge light is off.", "day": "It's Friday."}, monkeypatch)
    result = self_test.run(siris, NOW)
    assert (result["passed"], result["failed"], result["skipped"]) == (3, 0, ["plex", "brain1", "brain2", "brain3"])  # no Tautulli or Siris here
    assert siris._asked[1] == "Is the Lounge light on or off right now?"   # never the unavailable one
    assert _open(siris) == []
    assert siris.state.get(self_test.RESULTS_KEY)["passed"] == 3


def test_a_wrong_answer_goes_to_sundays_report_and_three_nights_running_to_the_feed(monkeypatch: pytest.MonkeyPatch) -> None:
    """4.30.0: one wrong answer is a line in the week's report, not a card on Home; three nights running, it's a card."""
    from app.upkeep import week_review

    wrong = {"temperature": "It's 21°C outside.", "lounge": "It's on.", "day": "Today is Thursday."}
    siris = _siris(wrong, monkeypatch, light="off")
    result = self_test.run(siris, NOW)
    assert result["failed"] == 3
    assert _open(siris) == []
    logged = [i["text"] for i in siris.state.get(week_review.LOG_KEY) or [] if i["kind"] == "wrong"]
    assert len(logged) == 3 and any("14.2 °C" in t for t in logged)
    for _ in range(3):   # 4.57: more runs the same day (an update runs it too) aren't more nights
        self_test.run(siris, NOW)
    assert _open(siris) == []
    for nights in (1, 2):
        self_test.run(siris, NOW + timedelta(days=nights))
    items = {i["key"]: i for i in _open(siris)}
    assert set(items) == {"self_test:weather", "self_test:home", "self_test:date"}
    assert "3 nights running" in items["self_test:home"]["body"] and "light.lounge is off" in items["self_test:home"]["body"]

    siris = _siris({"temperature": "13.5 degrees", "lounge": "Off.", "day": "Friday"}, monkeypatch, light="off")
    assert self_test.run(siris, NOW)["passed"] == 3
    assert _open(siris) == []


def test_missing_services_are_skipped_and_a_failed_turn_is_wrong(monkeypatch: pytest.MonkeyPatch) -> None:
    siris = SirisAI(settings=Settings(timezone="Pacific/Auckland"))
    siris._weather_client = None
    siris._home_assistant_client = None

    async def broken(*_args: Any) -> str:
        raise RuntimeError("model unreachable")

    monkeypatch.setattr(self_test, "_ask", broken)
    result = self_test.run(siris, NOW)
    assert result["skipped"] == ["weather", "home", "plex", "brain1", "brain2", "brain3"] and result["failed"] == 1
    assert "model unreachable" in result["results"][0]["answer"]


class _Switch(Tool):
    name = "flip_switch"
    description = "Flips a switch."
    permission = ToolPermission.SAFE_ACTION
    parameters = {"type": "object", "properties": {}, "required": []}

    def run(self, **kwargs: Any) -> Any:
        return "flipped"


class _Look(_Switch):
    name = "look_at_switch"
    permission = ToolPermission.READ

    def run(self, **kwargs: Any) -> Any:
        return "it's off"


def test_a_self_test_turn_can_only_read() -> None:
    siris = SirisAI(settings=Settings())
    siris.tools.register(_Switch())
    siris.tools.register(_Look())
    set_turn_role("self_test")
    assert siris.run_tool("look_at_switch", {}) == "it's off"
    with pytest.raises(PermissionError, match="doesn't change anything"):
        siris.run_tool("flip_switch", {})
    set_turn_role("adult")
    assert siris.run_tool("flip_switch", {}) == "flipped"


def test_the_self_test_is_a_nightly_job() -> None:
    job = next(j for j in daily_jobs.JOBS if j.name == "self_test")
    assert job.hour(SirisAI(settings=Settings(llm_provider="ollama"))) == 4
    assert job.hour(SirisAI(settings=Settings(llm_provider="none"))) is None


# -- approvals from anywhere -------------------------------------------------


def test_every_approval_push_opens_in_sirisos() -> None:
    siris = SirisAI(settings=Settings(public_base_url="http://192.168.0.100:8000", sirisos_public_url="https://os.example/"))
    item = attention.raise_confirmation(siris, "chat", "home_assistant_call_service", {"domain": "light", "service": "turn_on"})
    buttons = confirmation.item_actions(siris, item)
    assert buttons[0] == {"action": "view", "label": "Open in SirisOS", "url": f"https://os.example/?attention={item['id']}", "clear": True}
    assert [b["label"] for b in buttons[1:]] == ["Approve", "Decline"]
    assert all(b["url"].startswith("http://192.168.0.100:8000/") for b in buttons[1:])


def test_sirisos_alone_still_gives_a_button() -> None:
    siris = SirisAI(settings=Settings(sirisos_public_url="https://os.example"))
    item = attention.raise_confirmation(siris, "chat", "home_assistant_call_service", {"domain": "light", "service": "turn_on"})
    assert [b["label"] for b in confirmation.item_actions(siris, item)] == ["Open in SirisOS"]
    assert confirmation.item_actions(SirisAI(settings=Settings()), item) is None


# -- two AI machines ---------------------------------------------------------


def test_embeddings_can_run_on_another_machine() -> None:
    siris = SirisAI(settings=Settings(embedding_provider="ollama", ollama_base_url="http://mac:11434", embedding_base_url="http://gpu:11434"))
    assert str(siris._embedding_client._client.base_url).rstrip("/") == "http://gpu:11434"
    same = SirisAI(settings=Settings(embedding_provider="ollama", ollama_base_url="http://mac:11434"))
    assert str(same._embedding_client._client.base_url).rstrip("/") == "http://mac:11434"


def test_twenty_tools_a_turn_by_default() -> None:
    # (The tests run with SIRISAI_TOOL_SELECTION_MAX=0, see conftest.py.)
    assert Settings.model_fields["tool_selection_max"].default == 20
    assert SirisAI(settings=Settings(tool_selection_max=20)).tool_selector.max_tools == 20


def test_a_job_thread_runs_model_calls_on_the_app_loop() -> None:
    """The self-test's questions run on the app's loop, where the model
    clients' connections live, not a loop of the job thread's own."""
    import asyncio
    import threading

    from app.core import scheduler

    async def where() -> int:
        return id(asyncio.get_running_loop())

    async def main() -> tuple[int, int]:
        scheduler.MAIN_LOOP = asyncio.get_running_loop()
        seen: list[int] = []
        thread = threading.Thread(target=lambda: seen.append(scheduler.run_on_main_loop(where())))
        thread.start()
        while thread.is_alive():
            await asyncio.sleep(0.01)
        return id(asyncio.get_running_loop()), seen[0]

    try:
        app_loop, used = asyncio.run(main())
    finally:
        scheduler.MAIN_LOOP = None
    assert used == app_loop
    assert isinstance(scheduler.run_on_main_loop(where()), int)   # no app loop: a loop of its own


def test_a_tool_call_written_as_text_is_taken_as_the_call() -> None:
    from app.llm.ollama import text_tool_call

    tools = [{"type": "function", "function": {"name": "weather_current"}},
             {"type": "function", "function": {"name": "home_assistant_get_state"}}]
    call = text_tool_call('{"name": "home_assistant_get_state", "parameters": {"entity_id": "sensor.outside"}}', tools)
    assert (call.name, call.arguments) == ("home_assistant_get_state", {"entity_id": "sensor.outside"})
    assert text_tool_call('```json\n{"name": "weather_current", "arguments": {}}\n```', tools).name == "weather_current"
    for text in ('{"name": "rm_everything", "parameters": {}}',            # not offered
                 'It is {"name": "weather_current"} I think',              # not the whole reply
                 '{"name": "weather_current", "parameters": {}, "x": 1}',  # something else too
                 "It's 14 degrees.", None):
        assert text_tool_call(text, tools) is None
    assert text_tool_call('{"name": "weather_current", "parameters": {}}', None) is None


def test_questions_about_brad_are_checked_against_his_notes(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    import json

    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "eval_questions.json").write_text(json.dumps([
        {"q": "what's my brother's name?", "expect": ["Ryan Mairs"], "answer": ["Ryan"]},
        {"q": "when are we getting a puppy?", "expect": ["Getting a Puppy"], "answer": ["March"]},
        {"q": "where did I grow up?", "expect": ["Brad Mairs"], "answer": ["Moutere"]},
        {"q": "no answer recorded", "expect": ["X"]},
    ]))

    class Brain:
        path = str(tmp_path)

    siris = _siris({"temperature": "15 degrees", "lounge": "Off.", "day": "Friday", "brother": "Your brother is Ryan.",
                    "puppy": "Around March 2027.", "grow up": "Auckland, I think."}, monkeypatch)
    siris.second_brain = Brain()
    result = self_test.run(siris, NOW)
    brain = {r["question"]: r["right"] for r in result["results"] if r["name"].startswith("notes:")}
    assert brain == {"What's my brother's name?": True, "When are we getting a puppy?": True, "Where did I grow up?": False}
    from app.upkeep import week_review

    logged = [i["text"] for i in siris.state.get(week_review.LOG_KEY) or [] if i["kind"] == "wrong"]  # 4.30.0: the report
    assert any("your notes say Moutere" in t for t in logged)
    # 4.57: the one it got wrong is asked again the next night, whichever three the rotation would have picked
    assert siris.state.get(self_test.RETRY_KEY) == ["where did I grow up?"]
    again = self_test._brain_check_for(0)(siris, NOW + timedelta(days=1))
    assert again["question"] == "Where did I grow up?" and again["name"] == "notes:where-did-i-grow-up"


def test_wrong_once_then_right_is_a_line_on_sunday_not_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.upkeep import week_review

    siris = _siris({"temperature": "It's 14 degrees.", "lounge": "It's off.", "day": "Friday"}, monkeypatch, light="off")
    asked: list[str] = []

    async def ask(_siris: Any, conversation: str, question: str) -> str:
        asked.append(conversation)
        if "ounge" in question:
            return "It's off." if conversation.endswith("-again") else "I couldn't find it."
        return "It's 14 degrees." if "temperature" in question else "Friday"

    monkeypatch.setattr(self_test, "_ask", ask)
    result = self_test.run(siris, NOW)
    assert result["failed"] == 0 and asked[-1].endswith("-again")
    assert [r["name"] for r in result["results"] if r.get("second_try")] == ["home"]
    logged = [i["text"] for i in siris.state.get(week_review.LOG_KEY) or [] if i["kind"] == "wrong"]
    assert any("right when asked again" in t for t in logged)


def test_the_card_lists_the_tools_a_wrong_answer_used(monkeypatch: pytest.MonkeyPatch) -> None:
    """4.42: "Check the tool it used" meant digging the conversation out; the card now says which tools and what they gave."""
    siris = _siris({"temperature": "It's 14 degrees.", "lounge": "I couldn't find it.", "day": "Friday"}, monkeypatch, light="off")
    looked = ["home_assistant_get_state(entity_id='lounge') -> There's no entity 'lounge'"]
    monkeypatch.setattr(self_test, "CHECKS", [c for c in self_test.CHECKS if c.__name__ == "_home_check"])

    def fake_calls(_siris, _conversation, _before):
        return looked

    monkeypatch.setattr(self_test, "_calls_since", fake_calls)
    for night in range(3):
        result = self_test.run(siris, NOW + timedelta(days=night))
    assert result["results"][0]["tools"] == ["home_assistant_get_state(entity_id='lounge') -> There's no entity 'lounge'"]
    body = {i["key"]: i for i in _open(siris)}["self_test:home"]["body"]
    assert "Tools it used:\n- home_assistant_get_state(entity_id='lounge') -> There's no entity 'lounge'" in body
