"""Speech-to-text that knows the names in your house (4.99.0).

Whisper writes the word it finds likeliest, so "Lounge Lamp" became "launch lamp" and a surname became a verb. OpenAI's
audio API takes a `prompt`, words to expect, and the local servers take it too. SirisAI gives it your rooms, devices,
people and the phrases you've taught it. Only a server on your own network is told: a hosted one gets the sound and
nothing else.

The names are read in the background and kept, so no spoken turn waits for them. Given silence, Whisper sometimes hands
the prompt back, or the end of a YouTube video; neither is something you said.

4.137.1: a distilled Whisper (faster-distil-whisper-small.en, the one deploy/ suggests) was never taught to take a
prompt. Given the names it carried on in their style, "May, May, May, May" for a whole screen, from the second message
on (the first goes before the names have been read). Those models get the sound and nothing else. With any other, an
answer that goes round in circles is asked for again without the names, and they aren't sent again.
"""

from __future__ import annotations

import array
import io
import ipaddress
import logging
import re
import sys
import threading
import time
import wave
from collections import Counter
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from app.core.siris import SirisAI

LONGEST = 600   # characters: Whisper reads the last 224 tokens of a prompt and no more
KEEP = 600.0
_KINDS = ("light", "media_player", "climate", "fan", "cover", "lock", "scene")
_NOISE = re.compile(r"^\W*(?:thank(?:s| you) (?:so much )?for watching|(?:please )?(?:like and )?subscribe(?: to (?:my|the|our) channel)?|subtitles (?:by|provided by)\b.*|"
                    r"transcription by\b.*|\[?(?:blank[_ ]audio|silence|music|inaudible)\]?|you)\W*$", re.I)

logger = logging.getLogger(__name__)


def at_home(url: str) -> bool:
    """Whether `url` is on this machine or your own network."""
    host = (urlsplit(url).hostname or "").lower()
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback
    except ValueError:
        return bool(host) and ("." not in host or host.endswith((".local", ".lan", ".home", ".internal", ".home.arpa")))


def names(siris: "SirisAI") -> list[str]:
    """What's worth expecting, the likeliest to be said first."""
    from app.cortex import clarify, taught

    out: list[str] = []
    try:
        out += [str(p["phrase"]) for p in taught.every(siris)]
    except Exception:  # noqa: BLE001
        logger.debug("No taught phrases for the names to expect", exc_info=True)
    states = [s for s in clarify.states(siris) if s.get("state") != "unavailable"]
    out += [clarify.label(s).split()[0] for s in states if s["entity_id"].startswith("person.")]
    for kind in _KINDS:
        out += [clarify.label(s) for s in states if s["entity_id"].startswith(f"{kind}.")]
    out += [clarify.label(s) for s in states if s["entity_id"].startswith("switch.") and clarify._SWITCHED_LIGHT.search(clarify.label(s))]  # noqa: SLF001
    clean = (" ".join(re.sub(r"[^\w' ]+", " ", n).split()) for n in out)
    return list({n.lower(): n for n in clean if 2 < len(n) <= 40}.values())


def prompt(found: list[str]) -> str:
    text = ""
    for name in found:
        if len(text) + len(name) + 2 > LONGEST:
            break
        text += f"{', ' if text else ''}{name}"
    return f"{text}." if text else ""


def _plain(text: str) -> str:
    return " ".join(re.findall(r"[\w']+", text.lower()))


def takes_names(model: str) -> bool:
    """Whether a speech model can be given words to expect. A distilled Whisper can't: it loops."""
    return "distil" not in model.lower()


def looping(text: str) -> bool:
    """Whisper stuck on a word or a phrase: "May, May, May, May, May", "No, No, but, No, No". Nobody says that."""
    words = _plain(text).split()
    if len(words) < 6 or all(w.isdigit() for w in words):   # a phone number read out can be all noughts
        return False
    if Counter(words).most_common(1)[0][1] >= 0.6 * len(words):
        return True
    for size in range(1, 9):
        need, run = (5 if size == 1 else 4) * size, size
        for i in range(size, len(words)):
            run = run + 1 if words[i] == words[i - size] else size
            if run >= need and not all(w.isdigit() for w in words[i - size + 1:i + 1]):
                return True
    return False


SILENT = 0.003   # of full scale: the loudest 50 ms of a silent room is about a third of this, a quiet voice over three times it


def silent(audio: bytes) -> bool:
    """A WAV with nobody talking in it. Whisper makes words up for one, so it isn't asked. False for anything that can't be read."""
    try:
        with wave.open(io.BytesIO(audio), "rb") as w:
            if w.getsampwidth() != 2:
                return False
            rate, raw = w.getframerate() * w.getnchannels(), w.readframes(w.getnframes())
    except (wave.Error, EOFError, ValueError):
        return False
    samples = array.array("h", raw[:len(raw) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    size = max(1, rate // 20)
    for i in range(0, len(samples), size):
        part = samples[i:i + size:2]
        if sum(s * s for s in part) / len(part) >= (SILENT * 32768) ** 2:
            return False
    return True


_FRAGMENT = re.compile(r"^\W*(?!(?:yes|yeah|yep|no|nope|ok|okay|stop|thanks|hello|hi|hey|next|skip|done)\b)[\w']+,\s*$", re.I)   # "This," "Don,"


def heard(text: str, given: str = "") -> str:
    """`text` as it came back, or "" when it's what Whisper writes for silence."""
    if _NOISE.match(text) or _FRAGMENT.match(text) or looping(text):
        return ""
    said = _plain(text)
    if given and len(said.split()) >= 4 and text.count(",") >= 2 and f" {said} " in f" {_plain(given)} ":
        return ""   # the names handed back
    return text


def junk(text: str) -> bool:
    """A message kept before those were caught (NEXT_VERSION): "No, etc. No, No, No, but, No, No" isn't telling it that it was wrong."""
    return bool(text.strip()) and not heard(text)


class Names:
    """The names, kept, and read again in the background when they're old."""

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris
        self._text = ""
        self._at: float | None = None
        self._busy = threading.Lock()

    def refresh(self) -> None:
        try:
            self._text = prompt(names(self._siris))
        except Exception:  # noqa: BLE001 - Home Assistant is down: what was known before will do
            logger.info("The names to listen for couldn't be read", exc_info=True)
        finally:
            self._at = time.monotonic()

    def _in_background(self) -> None:
        try:
            self.refresh()
        finally:
            self._busy.release()

    def __call__(self) -> str:
        if (self._at is None or time.monotonic() - self._at > KEEP) and self._busy.acquire(blocking=False):
            threading.Thread(target=self._in_background, name="names-to-hear", daemon=True).start()
        return self._text


def expect_names(siris: "SirisAI", stt: Any) -> None:
    """Give `stt` the names, when it's one that takes them and it's at home."""
    from app.voice.openai_compatible import OpenAICompatibleSTTClient

    if isinstance(stt, OpenAICompatibleSTTClient) and siris.settings.stt_expect_names and takes_names(stt.model) and at_home(siris.settings.stt_base_url):
        stt.expect = Names(siris)


__all__ = ["Names", "at_home", "expect_names", "heard", "junk", "looping", "names", "prompt", "silent", "takes_names"]
