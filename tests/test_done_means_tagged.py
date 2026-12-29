"""A second look at the real house on 29 December: tags that weren't saved, workouts on the wrong day, and a show with a film's name."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.siris import get_siris
from app.core.user_context import set_current_user_id
from app.cortex import films, quick, talk
from app.cortex.later import Several
from app.health import gym_sessions, overview, sleep_tags
from app.llm.base import LLMResponse
from app.media import title_facts
from app.plugins.base import ToolPermission
from tests.test_round_twelve import _call, _tool, _turn
from tests.test_six_467 import _siris as _plain


@pytest.fixture
def siris(client: TestClient, request: pytest.FixtureRequest) -> Any:
    s = get_siris()
    set_current_user_id(f"done-{abs(hash(request.node.name))}")
    s.state.delete(sleep_tags._key())  # noqa: SLF001
    yield s
    set_current_user_id("default")


def _say(siris: Any, said: str) -> str:
    """What the quick command does and says, run for real."""
    found = quick.plan(siris, said)
    steps = found.steps if isinstance(found, Several) else [found]
    for s in steps:
        assert s is not None and s.tool == "health_sleep_tag", (said, found)
        siris.tools.get(s.tool).run(**s.arguments)
    return str(found.reply)


def _on(siris: Any, day: date) -> set[str]:
    return {t["key"] for t in sleep_tags.for_day(siris, day) if t["on"]}


def test_two_tags_on_an_earlier_night_are_both_kept(siris: Any) -> None:
    today = overview.today(siris)
    on = today - timedelta(days=3)
    said = _say(siris, f"tag {on:%A} night with late meal and stressed")
    assert _on(siris, on) == {"late_meal", "stressed"} and _on(siris, today - timedelta(days=1)) == set()
    assert said == f"Okay, the night of {on:%A} {on.day} {on:%B} is tagged: late meal, stressed."
    assert "counts as one without: late meal, stressed" in _say(siris, f"take late meal and stressed off {on:%A} night") and _on(siris, on) == set()


@pytest.mark.parametrize("said", ["take alcohol off last night", "remove the alcohol tag from last night", "take alcohol off last night's tags", "untag last night as alcohol"])
def test_a_tag_comes_off_last_night_and_no_other(siris: Any, said: str) -> None:
    last = overview.today(siris) - timedelta(days=1)
    for d in (last, last - timedelta(days=1)):
        sleep_tags.save(siris, d, {"alcohol": True, "stressed": True})
    assert _say(siris, said) == "Okay, last night counts as one without: alcohol."
    assert _on(siris, last) == {"stressed"} and _on(siris, last - timedelta(days=1)) == {"alcohol", "stressed"}


@pytest.mark.parametrize("said", ["take the bins off tonight", "remove milk from today", "clear everything from last night", "tag Saturday night with alcohol and a flat tyre"])
def test_what_is_not_a_tag_is_left_to_the_rest(siris: Any, said: str) -> None:
    found = quick.plan(siris, said)
    assert getattr(found, "tool", None) != "health_sleep_tag" and not isinstance(found, Several)


def test_the_tool_takes_several_and_names_the_night(siris: Any) -> None:
    run, on = siris.tools.get("health_sleep_tag").run, overview.today(siris) - timedelta(days=2)
    found = run(tag="late meal,stressed", date=on.isoformat(), today=False, on=True)
    assert found["night"] == f"{on:%A} {on.day} {on:%B}" and [t["tag"] for t in found["tags"]] == ["Late meal", "Stressed"] and _on(siris, on) == {"late_meal", "stressed"}
    assert run(tag=["alcohol", "nap"], date=on.isoformat())["evening"] == on.isoformat() and {"alcohol", "nap"} <= _on(siris, on)
    with pytest.raises(ValueError, match="nothing was tagged"):
        run(tag="busy mind, test tag", date=on.isoformat())
    assert "busy_mind" not in _on(siris, on)


# ---- it doesn't say "done" after a tool that failed ----

@pytest.mark.parametrize("claim", ["Done, sir. The tags for Sunday night are zebra and lion.", "Sunday night's tags are zebra and lion, sir."])
def test_a_failed_change_is_never_passed_off_as_done(client: TestClient, claim: str) -> None:
    siris = _plain()
    siris.tools.register(_tool("zebra_tag", {"error": "There's no tag called zebra."}, ToolPermission.SAFE_ACTION))
    ask = "tag Sunday night with zebra and lion"
    result, model, _ = _turn(siris, ask, LLMResponse(tool_calls=[_call("zebra_tag", tag="zebra")]), LLMResponse(text=claim), LLMResponse(text=claim))
    assert claim not in result.response and "There's no tag called zebra" in result.response
    assert any(talk.FAILED in str(m[-1]["content"]) for m in model.sent)
    said = "There's no tag called zebra, sir. Did you mean another?"   # it owned up by itself: left as it is
    result, model, _ = _turn(siris, ask, LLMResponse(tool_calls=[_call("zebra_tag", tag="zebra")]), LLMResponse(text=said))
    assert result.response == said and not any(talk.FAILED in str(m[-1]["content"]) for m in model.sent)


@pytest.mark.parametrize(("text", "owns"), [("There's no tag called that.", True), ("I couldn't do it, sir.", True), ("Which night do you mean?", True), ("It failed.", True), ("No problem, sir. It's tagged.", False),
                                           ("The tags are late meal and stressed.", False), ("Noted, sir.", False), ("", False)])
def test_owning_up(text: str, owns: bool) -> None:
    assert talk.owns_up(text) is owns


# ---- the gym ----

def test_a_workout_in_full_keeps_the_day_it_was_here(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """SirisOS lists the right day; the workout in full only says when it started, in UTC."""
    monkeypatch.setattr(siris.settings, "timezone", "Australia/Melbourne")
    row = {"id": "s1", "title": "Morning session", "started_at": "2026-12-25T21:15:00Z"}

    class SirisOS:
        def gym_sessions(self, month: str | None = None) -> list[dict[str, Any]]:
            return [{**row, "date": "2026-12-26", "minutes": 45}] if month == "2026-12" else []

        def gym_session(self, session_id: str) -> dict[str, Any]:
            return {**row, "ended_at": "2026-12-25T22:00:00Z", "entries": [{"name": "Press", "sets": [{"weight": 40, "reps": 8, "done": True}]}]}

    monkeypatch.setattr(gym_sessions, "_client", lambda s: SirisOS())
    for found in (gym_sessions.ask(siris, day="2026-12-26"), gym_sessions.ask(siris, session_id="s1")):
        assert found["sessions"][0]["date"] == "2026-12-26" and found["text"].startswith("Sat 26 Dec, Morning session"), found
    assert gym_sessions.ask(siris, day="2026-12-25")["sessions"] == []


@pytest.mark.parametrize("said", ["what was my last gym workout", "what was my last workout", "when was my last gym workout", "what's my latest gym session", "how long since my last gym workout"])
def test_the_last_workout_needs_no_model(said: str) -> None:
    from app.cortex import day

    assert day._WORKOUT.match(said)  # noqa: SLF001


# ---- Andor ----

class _Arr:
    def __init__(self, found: Any) -> None:
        self._client, self.found, self.asked = self, found, []

    def get(self, path: str, **kwargs: Any) -> httpx.Response:
        self.asked.append(path)
        if isinstance(self.found, Exception) and path.endswith("lookup"):
            raise self.found
        return httpx.Response(200, json=self.found if path.endswith("lookup") else [], request=httpx.Request("GET", "http://x" + path))


SHOW = {"title": "Andor", "year": 2022, "status": "ended", "ratings": {"votes": 90000, "value": 8.6}, "seasons": [{"seasonNumber": n} for n in (0, 1, 2)]}
FILM = {"title": "Andor", "year": 2022, "runtime": 20, "ratings": {"tmdb": {"votes": 3, "value": 6}}}


def test_a_show_that_shares_its_name_with_a_film(siris: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    radarr, sonarr = _Arr([FILM]), _Arr([SHOW])
    monkeypatch.setattr(siris, "_radarr_client", radarr, raising=False)
    monkeypatch.setattr(siris, "_sonarr_client", sonarr, raising=False)
    monkeypatch.setattr(siris.tools, "get", lambda name: object())
    for said in ("how many seasons of Andor are there", "how many seasons does Andor have"):
        found = films._build(films._seasons)(siris, films._SEASONS.match(said))  # noqa: SLF001
        assert found.calls == [("title_facts", {"title": "Andor", "kind": "show"})]
        assert found.say(title_facts.look(siris, **found.calls[0][1])) == "Andor (2022) has finished, after 2 seasons."
    assert title_facts.look(siris, "Andor")["kind"] == "show"   # the one people know, when nothing says which
    assert title_facts.look(siris, "Andor", "film")["kind"] == "film"
    radarr.found = httpx.ConnectError("away")   # Sonarr still knows it
    assert title_facts.look(siris, "Andor")["seasons"] == 2
    with pytest.raises(httpx.ConnectError):   # not "there's no such film" when Radarr couldn't be asked
        title_facts.look(siris, "Andor", "film")
    assert "a show called Nothing" in title_facts.look(siris, "Nothing", "show")["error"]
