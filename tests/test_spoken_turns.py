"""Talking for several turns in a row, through the real speech client, with recordings that are real WAV files.

A distilled Whisper given the names to expect repeated itself from the second message on: the first had gone before the
names were read, so a test of one turn passed."""

from __future__ import annotations

import asyncio
import io
import math
import struct
import wave
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.voice import hearing
from app.voice.openai_compatible import OpenAICompatibleSTTClient
from tests.test_voice_converse import _converse, _ScriptedLLM, _siris

LOOP = "Doil, " + ", ".join(["May"] * 60)


def wav(loud: float = 0.2, seconds: float = 1.0, rate: int = 48000, hz: float = 220) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(32767 * loud * math.sin(2 * math.pi * hz * i / rate))) for i in range(int(rate * seconds))))
    return out.getvalue()


class Server:
    """A speech server that, given names, answers as the distilled model did."""

    def __init__(self, says: list[str]) -> None:
        self.says, self.asked, self.prompted = says, 0, 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = request.read()
        assert b"RIFF" in body and b"WAVEfmt" in body
        if b'name="prompt"' in body:
            self.prompted += 1
            return httpx.Response(200, json={"text": LOOP})
        self.asked += 1
        return httpx.Response(200, json={"text": self.says[self.asked - 1]})


def _stt(server: Any, model: str) -> OpenAICompatibleSTTClient:
    stt = OpenAICompatibleSTTClient("http://localhost:1", model)
    stt._client = httpx.AsyncClient(base_url="http://localhost:1", transport=httpx.MockTransport(server))  # noqa: SLF001
    return stt


SAID = ["How's everything looking?", "Tell me about black holes", "And how big are they?", "Are there any nearby?", "What about white ones?", "Thanks, that was interesting"]


@pytest.fixture
def named(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(hearing, "names", lambda s: ["Kitchen Light", "Lounge Lamp", "May"])
    yield


@pytest.mark.parametrize(("model", "given"), [("Systran/faster-distil-whisper-small.en", 0), ("Systran/faster-whisper-small.en", 1)])
def test_six_turns_in_a_row(client: TestClient, named: None, model: str, given: int) -> None:
    server = Server(SAID)
    siris = _siris(_ScriptedLLM(*[[f"Answer {i}."] for i in range(6)]))
    siris.settings.stt_base_url = "http://localhost:1"
    siris.settings.quick_commands = False
    siris.stt = _stt(server, model)
    hearing.expect_names(siris, siris.stt)
    if siris.stt.expect is not None:
        siris.stt.expect.refresh()   # as if they'd been read by now  # type: ignore[attr-defined]
    talk = None
    heard = []
    for i in range(6):
        events = _converse(client, siris, files={"file": ("talk.wav", wav(hz=200 + 20 * i), "audio/wav")}, **({"conversation_id": talk} if talk else {}))
        heard.append(next(e["text"] for e in events if e["type"] == "transcript"))
        assert events[-1]["type"] == "final" and events[-1]["response"] and any(e["type"] == "sentence" and e["audio"] for e in events)
        talk = talk or events[-1]["conversation_id"]
        assert events[-1]["conversation_id"] == talk
    assert heard == SAID and server.prompted == given   # tried once with a model that might take them, and never again
    kept = [m["content"] for m in siris.conversation.get_messages(talk) if m["role"] == "user"]
    assert kept == SAID


@pytest.mark.parametrize("junk", [LOOP, "No, etc. No, No, No, but, No, No", "it, it, it, it, it, it, it", "This,", "Don,"], ids=["may", "no", "it", "this", "don"])
def test_junk_is_not_answered_or_kept(client: TestClient, junk: str) -> None:
    siris = _siris(_ScriptedLLM())   # asking the model would fail
    siris.stt = _stt(lambda r: httpx.Response(200, json={"text": junk}), "distil")
    before = len(siris.conversation.recent_conversations(limit=500))
    events = _converse(client, siris, files={"file": ("talk.wav", wav(), "audio/wav")})
    assert [e["type"] for e in events] == ["transcript", "final"] and events[0]["text"] == "" and events[-1]["response"] is None
    assert len(siris.conversation.recent_conversations(limit=500)) == before


def test_a_silent_recording_is_not_sent() -> None:
    def never(_r: httpx.Request) -> httpx.Response:
        raise AssertionError("silence was sent")

    for quiet in (wav(0.0), wav(0.001), wav(seconds=0)):
        assert asyncio.run(_stt(never, "m").transcribe(quiet)) == ""


@pytest.mark.parametrize("sound", [wav(0.01), wav(0.0)[:-9600] + wav(0.05, 0.1)[44:], b"not a wav at all", b"RIFF"])
def test_anything_else_is(sound: bytes) -> None:
    assert asyncio.run(_stt(lambda r: httpx.Response(200, json={"text": "Hello"}), "m").transcribe(sound)) == "Hello"


@pytest.mark.parametrize("said", [
    "no no no no", "No, no, no, turn it off", "turn off the kitchen light turn off the kitchen light", "0 4 0 0 0 0 0 0 0 0", "very very very very good", "Yes,", "stop, stop, stop",
    "add milk, eggs, bread, butter, cheese and jam to the list", "it is what it is and it was what it was", "set a timer for 5 minutes and a timer for 10 minutes", "play May by Mayday"])
def test_real_speech_is_kept(said: str) -> None:
    assert hearing.heard(said) == said


def test_which_models_take_names() -> None:
    assert not hearing.takes_names("Systran/faster-distil-whisper-small.en") and not hearing.takes_names("distil-large-v3")
    assert hearing.takes_names("whisper-1") and hearing.takes_names("Systran/faster-whisper-small.en")


def test_junk_kept_before_is_not_learned_from() -> None:
    from app.learning import from_chat

    was = [{"role": r, "content": c} for r, c in (("user", "How's everything looking?"), ("assistant", "All well, sir."), ("user", LOOP), ("assistant", "A lot of Mays, sir."),
                                                  ("user", "No, etc. No, No, No, but, No, No"), ("assistant", "You seem to be saying no, sir."), ("user", "Don,"))]
    assert not from_chat.worth_reading(was) and not from_chat.pushed_back(was)
    assert "May, May" not in from_chat._transcript(was) and "How's everything" in from_chat._transcript(was)  # noqa: SLF001
    assert from_chat.pushed_back([*was, {"role": "user", "content": "No, I meant the lamp"}])
