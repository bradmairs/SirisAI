"""Speech-to-text that knows the names in your house (NEXT_VERSION).

Whisper writes the word it finds likeliest, so "Lounge Lamp" became "launch lamp" and a surname became a verb. OpenAI's
audio API takes a `prompt`, words to expect, and the local servers take it too. SirisAI gives it your rooms, devices,
people and the phrases you've taught it. Only a server on your own network is told: a hosted one gets the sound and
nothing else.

The names are read in the background and kept, so no spoken turn waits for them. Given silence, Whisper sometimes hands
the prompt back, or the end of a YouTube video; neither is something you said.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import threading
import time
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


def heard(text: str, given: str = "") -> str:
    """`text` as it came back, or "" when it's what Whisper writes for silence."""
    if _NOISE.match(text):
        return ""
    said = _plain(text)
    if given and len(said.split()) >= 4 and text.count(",") >= 2 and f" {said} " in f" {_plain(given)} ":
        return ""   # the names handed back
    return text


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

    if isinstance(stt, OpenAICompatibleSTTClient) and siris.settings.stt_expect_names and at_home(siris.settings.stt_base_url):
        stt.expect = Names(siris)


__all__ = ["Names", "at_home", "expect_names", "heard", "names", "prompt"]
