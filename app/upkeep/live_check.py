"""Test my real services (4.66): one small, safe read from everything that's set up, all at once.

The health check only knocks on the door: any answer, a 401 included, counts as up. This uses each service the way an
answer would (list the lights, read the queue, say a word and hear it back), so an expired key, a renamed library or a
model that isn't there shows up here and not in the middle of a question.

It only reads. Every tool it runs is checked to be a READ tool first, nothing is written to the audit log (so a failure
here doesn't pause a tool), and nothing is pushed. From the checks page (/checks), "test my services" in chat, or
POST /siris/upkeep/live-check.
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

KEY = "live_check:last"
TIMEOUT = 45.0
SLOW_MS = 5000
_lock = threading.Lock()

# (what Brad calls it, a tool that only reads, its arguments, what it found in a word)
READS: list[tuple[str, str, dict[str, Any], str]] = [
    ("Home Assistant", "home_assistant_list_entities", {"domain": "light"}, "light"),
    ("Plex", "plex_library_sections", {}, "library"),
    ("Tautulli", "tautulli_get_users", {}, "user"),
    ("Radarr", "radarr_list_movies", {}, "film"),
    ("Sonarr", "sonarr_list_series", {}, "show"),
    ("Bazarr", "bazarr_wanted_movies", {}, "film missing subtitles"),
    ("Listenarr", "listenarr_system_status", {}, ""),
    ("Cleanuparr", "cleanuparr_status", {}, ""),
    ("UniFi", "unifi_list_devices", {}, "device"),
    ("Docker", "docker_list_containers", {}, "container"),
    ("Cameras (Frigate)", "frigate_list_cameras", {}, "camera"),
    ("Synology", "synology_get_status", {}, ""),
    ("Servers over SSH", "ssh_server_health", {}, ""),
    ("Calendar", "calendar_upcoming_events", {}, "event coming up"),
    ("Email", "email_list_unread", {}, "unread email"),
    ("Weather", "weather_current", {}, ""),
    ("SirisOS", "sirisos_apps_status", {}, ""),
    ("Web search", "web_search", {"query": "weather"}, "result"),
    ("Obsidian", "obsidian_list_notes", {}, "note"),
    ("Siris (your notes)", "brain_search", {"query": "home"}, "note"),
]


def _count(output: Any, noun: str) -> str:
    rows = output
    if isinstance(output, dict):
        rows = next((v for v in output.values() if isinstance(v, list)), None)
    if not noun or not isinstance(rows, list):
        return "answered"
    many = {"library": "libraries", "film missing subtitles": "films missing subtitles", "event coming up": "events coming up"}.get(noun, noun + "s")
    return f"{len(rows)} {noun if len(rows) == 1 else many}"


def _inner_error(output: Any) -> str | None:
    """A tool that caught its own failure and answered with it."""
    if isinstance(output, dict) and output.get("error"):
        return str(output["error"])
    if isinstance(output, list) and output and all(isinstance(r, dict) and r.get("error") for r in output):
        return str(output[0]["error"])
    return None


def _on_loop(call: Callable[[], Any]) -> Any:
    from app.core.scheduler import run_on_main_loop

    return run_on_main_loop(call(), timeout=TIMEOUT)


def _model(siris: "SirisAI") -> str:
    from app.upkeep.models import current_model

    async def ask() -> Any:
        return await siris.llm.generate([{"role": "user", "content": "Reply with the single word OK."}])

    said = (_on_loop(ask).text or "").strip()
    if not said:
        raise ValueError(f"{current_model(siris)} answered with nothing.")
    return f"{current_model(siris)} answered"


def _meaning(siris: "SirisAI") -> str:
    vectors = siris._embedding_client.embed_many(["a test"])  # type: ignore[union-attr]
    if not vectors or not vectors[0]:
        raise ValueError("The embedding model answered with nothing.")
    return f"{siris.settings.embedding_model} answered"


def _voice(siris: "SirisAI") -> str:
    async def speak() -> bytes:
        return await siris.tts.synthesize("Testing, one two three.")  # type: ignore[union-attr]

    audio = _on_loop(speak)
    if not audio:
        raise ValueError("The voice server sent no sound.")
    return f"spoke ({len(audio) // 1024} KB)"


def _hearing(siris: "SirisAI") -> str:
    """Hears the voice's own words when there is a voice; half a second of silence when there isn't."""
    import io
    import wave

    async def listen() -> str:
        if siris.settings.tts_provider not in ("", "none"):
            sound, name, kind = await siris.tts.synthesize("Turn on the kitchen lights."), "test.mp3", "audio/mpeg"  # type: ignore[union-attr]
        else:
            buffer = io.BytesIO()
            with wave.open(buffer, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(b"\0\0" * 8000)
            sound, name, kind = buffer.getvalue(), "test.wav", "audio/wav"
        return await siris.stt.transcribe(sound, filename=name, content_type=kind)  # type: ignore[union-attr]

    heard = " ".join((_on_loop(listen) or "").split())
    if siris.settings.tts_provider in ("", "none"):
        return "answered"
    if "kitchen" not in heard.lower():
        return f"answered, but misheard \"Turn on the kitchen lights.\" as \"{heard[:80]}\""
    return "heard the voice's words correctly"


def _vision(siris: "SirisAI") -> str:
    from app.upkeep.model_server import missing_models

    wanted = siris.settings.vision_model
    if wanted in missing_models(siris):
        raise ValueError(f"{wanted} isn't on the Ollama machine. Pull it there: ollama pull {wanted}")
    return f"{wanted} is installed"


def _hermes(siris: "SirisAI") -> str:
    """NEXT_VERSION: a word from Hermes itself. Listing its models worked for weeks while every task it was given failed."""
    said = siris._hermes_client.run_task("This is a connection test. Don't use any tools. Reply with the single word OK.")  # type: ignore[union-attr]
    if not said.strip():
        raise ValueError("Hermes answered with nothing.")
    return "answered"


def _checks(siris: "SirisAI") -> list[tuple[str, str, Callable[[], str]]]:
    from app.plugins.base import ToolPermission

    s = siris.settings
    out: list[tuple[str, str, Callable[[], str]]] = []
    if s.llm_provider != "none":
        out.append(("Chat model", "llm", lambda: _model(siris)))
    if siris._embedding_client is not None:
        out.append(("Meaning-based search", "embeddings", lambda: _meaning(siris)))
    if s.tts_provider not in ("", "none"):
        out.append(("Voice", "tts", lambda: _voice(siris)))
    if s.stt_provider not in ("", "none"):
        out.append(("Hearing", "stt", lambda: _hearing(siris)))
    if s.vision_model and s.llm_provider == "ollama":
        out.append(("Seeing (vision model)", "vision", lambda: _vision(siris)))

    if siris._hermes_client is not None:
        out.append(("Hermes", "hermes_status", lambda: _hermes(siris)))

    def reading(tool: Any, arguments: dict[str, Any], noun: str) -> Callable[[], str]:
        def go() -> str:
            output = tool.run(**arguments)
            wrong = _inner_error(output)
            if wrong:
                raise ValueError(wrong)
            return _count(output, noun)
        return go

    for name, tool_name, arguments, noun in READS:
        tool = siris.tools.get(tool_name)
        if tool is not None and tool.permission == ToolPermission.READ:
            out.append((name, tool_name, reading(tool, arguments, noun)))
    return out


def run(siris: "SirisAI", now: datetime | None = None, timeout: float = TIMEOUT) -> dict[str, Any]:
    from app.core import plain_errors, secrets_guard
    from app.upkeep import breakage, setup_check

    if not _lock.acquire(blocking=False):
        raise ValueError("The services are already being tested.")
    try:
        checks = _checks(siris)
        results: dict[str, dict[str, Any]] = {}

        def one(name: str, tool: str, call: Callable[[], str]) -> None:
            began = time.perf_counter()
            try:
                found = {"ok": True, "found": call()}
            except Exception as exc:  # noqa: BLE001 - the failure is the finding
                raw = f"{type(exc).__name__}: {exc}"
                known = breakage._kind(raw)
                said = plain_errors.say(exc, tool)
                found = {"ok": False, "found": secrets_guard.redact(said.replace(breakage._service(tool)[:1].upper() + breakage._service(tool)[1:], name)[:240]),
                         "fix": breakage.advice(tool, raw).replace(breakage._service(tool), name) if known else None}
            ms = round((time.perf_counter() - began) * 1000)
            results.setdefault(name, {"name": name, **found, "ms": ms, "slow": found["ok"] and ms >= SLOW_MS})

        # The voice, hearing and chat model share a graphics card, so they go one after another on one thread.
        ours = [c for c in checks if c[1] in ("llm", "embeddings", "tts", "stt", "vision")]

        def models() -> None:
            for c in ours:
                one(*c)

        pool = ThreadPoolExecutor(max_workers=12, thread_name_prefix="live-check")
        waiting = [pool.submit(models), *[pool.submit(one, *c) for c in checks if c not in ours]]
        wait(waiting, timeout=timeout)
        pool.shutdown(wait=False, cancel_futures=True)
        for name, *_ in checks:   # whatever never came back
            results.setdefault(name, {"name": name, "ok": False, "found": f"No answer in {timeout:.0f} seconds.", "ms": None, "slow": False,
                                      "fix": f"{name} is too slow or stuck: check it isn't overloaded or half-down."})
        rows = sorted((results[c[0]] for c in checks), key=lambda r: r["ok"])
        bad = [r for r in rows if not r["ok"]]
        slow = [r["name"] for r in rows if r["slow"]]
        summary = (f"All {len(rows)} services answered." if not bad else
                   f"{len(rows) - len(bad)} of {len(rows)} services answered. Not working: {', '.join(r['name'] for r in bad)}.")
        if slow:
            summary += f" Slow: {', '.join(slow)}."
        report = {"at": (now or datetime.now(UTC)).isoformat(), "summary": summary, "services": rows,
                  "not_set_up": [f["feature"] for f in setup_check.report(siris)["not_set_up"]]}
        siris.state.set(KEY, report)
        return report
    finally:
        _lock.release()


def last(siris: "SirisAI") -> dict[str, Any] | None:
    return siris.state.get(KEY)

