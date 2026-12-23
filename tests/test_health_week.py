"""NEXT_VERSION: SirisOS Health's "Your week, together", asked in chat. It's health data, so it stays private."""

from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.core import guest
from app.core.config import Settings
from app.core.siris import SirisAI
from app.cortex.orchestrator import PRIVATE_TOOLS
from app.sirisos.client import SirisOSClient, SirisOSError

pytestmark = pytest.mark.usefixtures("client")
TEXT = "Your waist is down 1.5 cm while your lifts are up about 3.2%. Recovery: 78."


def _siris(week: Any) -> SirisAI:
    siris = SirisAI(settings=Settings(timezone="UTC"))
    siris._sirisos_client = SimpleNamespace(health_week=week)  # type: ignore[assignment]
    return siris


def test_it_answers_with_sirisos_s_words() -> None:
    assert _siris(lambda: {"available": True, "text": TEXT, "recovery": {"value": 78}}).run_tool("health_week", {}) == {"text": TEXT}


def _raise(exc: Exception) -> Any:
    def go() -> Any:
        raise exc
    return go


@pytest.mark.parametrize("week", [_raise(SirisOSError("SirisOS: HTTP 404")), _raise(httpx.ConnectError("down"))])
def test_an_older_sirisos_or_one_thats_down_is_said_plainly(week: Any) -> None:
    assert "couldn't get the week from SirisOS" in _siris(week).run_tool("health_week", {})["text"]


def test_guest_mode_or_too_little_data() -> None:
    assert "guest mode" in _siris(lambda: {"available": False, "guest_mode": True}).run_tool("health_week", {})["text"]
    assert "isn't enough yet" in _siris(lambda: {"available": False}).run_tool("health_week", {})["text"]


def test_it_is_private_health_data() -> None:
    siris = _siris(dict)
    assert "health_week" in PRIVATE_TOOLS
    assert "health_week" in siris.capabilities()["health"]
    assert guest.is_personal_tool("health_week", "health")


def test_it_reads_the_one_route() -> None:
    seen = []
    client = SirisOSClient("http://sirisos", "k")
    client._client = httpx.Client(base_url="http://sirisos", transport=httpx.MockTransport(
        lambda r: seen.append((r.method, r.url.path)) or httpx.Response(200, json={"text": TEXT})))
    assert client.health_week()["text"] == TEXT and seen == [("GET", "/api/v1/health/week")]


@pytest.mark.parametrize("asked", ["How's my week looking across recovery, training, sleep and my measurements?", "Am I losing fat or muscle?",
                                   "What are my weekly trends?"])
def test_the_question_offers_the_tool(asked: str) -> None:
    from app.plugins.selector import ToolSelector

    siris = _siris(dict)
    offered = [s["function"]["name"] for s in ToolSelector(20).select(asked, siris.tools.schemas() if hasattr(siris.tools, "schemas") else siris.tools.specs())]
    assert "health_week" in offered
