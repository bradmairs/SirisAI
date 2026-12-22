"""Every tool and every API route against services that are failing (4.66).

    python -m tests.faults.sweep <mode> [seed]

Starts the stand-in services (mock_services.py), puts them in `mode`, then runs each tool with made-up arguments and
calls each route. A tool may fail with words of its own; it may not crash (a TypeError, KeyError...), return something
that isn't JSON or take over 20 seconds, and a route may not answer 500. Exits 1 with the list when any does.

Runs weekly in .github/workflows/faults.yml, not with the suite: it takes a few minutes. No real service is touched.
"""

from __future__ import annotations

import json
import logging
import os
import random
import re
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path
from typing import Any
from urllib.parse import quote

MODES = ("good", "empty", "e500", "e401", "html", "nulls")
CRASHES = (TypeError, AttributeError, KeyError, IndexError, NameError, ZeroDivisionError, AssertionError, OverflowError, RecursionError)
SLOW = 20.0
KEY = "testkey"
SAMPLES: dict[str, Any] = {
    "entity_id": "light.kitchen", "container": "plex", "name": "plex", "query": "plex", "user": "Sam", "message": "test", "when": "in 10 minutes",
    "date": "2026-12-21", "title": "Test", "content": "note body", "text": "hello", "domain": "light", "service": "turn_on", "term": "Dune",
    "url": "http://127.0.0.1:9/", "camera": "front", "days": 3, "hours": 4, "limit": 3, "id": 1, "time": "07:30", "city": "Melbourne",
    "question": "what?", "start": "2026-12-22T09:00", "end": "2026-12-22T10:00", "month": "2026-12", "at": "2026-12-22T09:00:00+11:00",
}
ODD = ["", "  ", "2026-02-30", "25:99", "ünï 🎬 '\"", "x" * 3000, "tomorrow", "-1", "light.nope", "../../etc/passwd"]
SKIP_ROUTES = re.compile("speed-?test|stream|events/live|/ws|live-check|models/compare|top20/test|restore|update/apply|evals?/|self-test")


def _environment(port: int) -> None:
    folder = Path(tempfile.mkdtemp(prefix="faults-"))
    base = f"http://127.0.0.1:{port}"
    values = {
        "LLM_PROVIDER": "ollama", "OLLAMA_BASE_URL": f"{base}/ollama", "OLLAMA_MODEL": "llama3.1:8b", "EMBEDDING_PROVIDER": "ollama",
        "VISION_MODEL": "qwen2.5vl:7b", "API_KEY": KEY, "STT_PROVIDER": "openai_compatible", "STT_BASE_URL": f"{base}/stt",
        "TTS_PROVIDER": "openai_compatible", "TTS_BASE_URL": f"{base}/tts", "NTFY_TOPIC": "t", "NTFY_BASE_URL": f"{base}/ntfy",
        "HOME_ASSISTANT_TOKEN": "t", "HOME_ASSISTANT_NO_CONFIRM_DOMAINS": "light,switch,scene,media_player", "PLEX_TOKEN": "t",
        "SYNOLOGY_USERNAME": "u", "SYNOLOGY_PASSWORD": "p", "WEATHER_LATITUDE": "-37.81", "WEATHER_LONGITUDE": "144.96",
        "SIRISOS_URL": f"{base}/sirisos", "SIRISOS_SERVICE_KEY": "t", "WEB_SEARCH_URL": f"{base}/searx", "GITHUB_API_URL": f"{base}/github",
        "TIMEZONE": "Australia/Melbourne", "INTERNET_PROBE_SECONDS": "0", "INTERNET_SPEEDTEST_HOURS": "0", "SCHEDULER_ENABLED": "false",
        "LOG_LEVEL": "CRITICAL", "DATABASE_URL": f"sqlite:///{folder}/faults.db", "OVERRIDES_FILE": f"{folder}/overrides.json",
        "ENV_FILE": f"{folder}/none.env",
    }
    for service in ("home_assistant", "docker", "plex", "unifi", "weather", "tautulli", "radarr", "sonarr", "bazarr", "listenarr", "cleanuparr",
                    "frigate", "synology", "hermes"):
        values[f"{service.upper()}_BASE_URL"] = f"{base}/{'ha' if service == 'home_assistant' else service}"
        values.setdefault(f"{service.upper()}_API_KEY", "t")
    os.environ.update({f"SIRISAI_{k}": v for k, v in values.items()})
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
    os.chdir(folder)   # anything written goes here


def _value(name: str, schema: dict[str, Any], r: random.Random, odd: bool, whole: dict[str, Any] | None = None) -> Any:
    whole = whole or {}
    if "$ref" in schema:
        schema = whole.get(schema["$ref"].split("/")[-1], {})
    if "anyOf" in schema:
        schema = next((s for s in schema["anyOf"] if s.get("type") != "null"), {})
        if "$ref" in schema:
            schema = whole.get(schema["$ref"].split("/")[-1], {})
    if "enum" in schema:
        return r.choice([v for v in schema["enum"] if v is not None] or [None])
    kind = schema.get("type")
    kind = kind[0] if isinstance(kind, list) else kind
    if kind == "integer":
        return r.choice([0, -1, 10**5]) if odd else SAMPLES[name] if isinstance(SAMPLES.get(name), int) else r.choice([1, 3, 7])
    if kind == "number":
        return r.choice([0, -5, 1e18]) if odd else r.choice([1.5, 20])
    if kind == "boolean":
        return r.choice([True, False])
    if kind == "array":
        return [] if odd else [_value(name, schema.get("items") or {"type": "string"}, r, odd, whole)]
    if kind == "object" or "properties" in schema:
        required = schema.get("required") or []
        return {k: _value(k, v, r, odd, whole) for k, v in (schema.get("properties") or {}).items() if k in required or r.random() < 0.6}
    if odd:
        return r.choice(ODD)
    return SAMPLES[name] if isinstance(SAMPLES.get(name), str) else "kitchen"


def _where(exc: BaseException) -> str:
    ours = [f for f in traceback.extract_tb(exc.__traceback__) if f"{os.sep}app{os.sep}" in f.filename]
    return f"{ours[-1].filename.split(f'{os.sep}app{os.sep}')[-1]}:{ours[-1].lineno}" if ours else ""


def tools(siris: Any, r: random.Random, odd: bool) -> list[str]:
    from app.plugins.base import ConfirmationRequired

    wrong: list[str] = []
    for tool in sorted(siris.tools.list(), key=lambda t: t.name):
        if "speed" in tool.name or tool.name in ("test_my_services", "compare_models"):
            continue
        schema = tool.parameters or {}
        properties, required = schema.get("properties") or {}, set(schema.get("required") or [])
        for everything in (False, True):
            for strange in ((False, True) if odd else (False,)):
                arguments = {k: _value(k, v, r, strange) for k, v in properties.items() if everything or k in required}
                began = time.monotonic()
                try:
                    json.dumps(siris.run_tool(tool.name, arguments, confirmed=True, trigger="fault test"))
                except ConfirmationRequired:
                    pass
                except CRASHES as exc:
                    wrong.append(f"{tool.name} crashed: {type(exc).__name__}: {str(exc)[:120]} at {_where(exc)} with {str(arguments)[:160]}")
                except Exception as exc:  # noqa: BLE001 - its own words for a service that's failing, unless it's our own doing
                    if "client has been closed" in str(exc) or "Event loop is closed" in str(exc):
                        wrong.append(f"{tool.name} used something already closed: {str(exc)[:120]}")
                if time.monotonic() - began > SLOW:
                    wrong.append(f"{tool.name} took {time.monotonic() - began:.0f} s with {str(arguments)[:160]}")
    return list(dict.fromkeys(wrong))


def routes(client: Any, r: random.Random, odd: bool) -> list[str]:
    spec = client.app.openapi()
    models = spec.get("components", {}).get("schemas", {})
    raised: list[BaseException] = []

    class Keep(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            if record.exc_info and record.exc_info[1]:
                raised.append(record.exc_info[1])

    logging.disable(logging.NOTSET)
    logging.getLogger().addHandler(Keep())
    wrong: list[str] = []
    for path, methods in spec["paths"].items():
        for method, detail in methods.items():
            if SKIP_ROUTES.search(path):
                continue
            for strange in ((False, True) if odd else (False,)):
                url, query = path, {}
                for p in detail.get("parameters", []):
                    value = _value(p["name"], p.get("schema") or {}, r, strange, models)
                    if p["in"] == "path":
                        url = url.replace("{%s}" % p["name"], quote(str(value) or "x", safe="") or "x")
                    elif p["in"] == "query" and (p.get("required") or r.random() < 0.5):
                        query[p["name"]] = value
                body = (detail.get("requestBody") or {}).get("content") or {}
                extra: dict[str, Any] = {}
                if "application/json" in body:
                    extra["json"] = _value("body", body["application/json"].get("schema") or {}, r, strange, models)
                elif body:
                    extra["files"] = {n: ("a.wav", b"RIFFxx", "audio/wav") for n in ("file", "audio")}
                raised.clear()
                began = time.monotonic()
                try:
                    code = client.request(method.upper(), url, params=query, headers={"Authorization": f"Bearer {KEY}"}, **extra).status_code
                except Exception as exc:  # noqa: BLE001
                    raised.append(exc)
                    code = 500
                if time.monotonic() - began > SLOW:
                    wrong.append(f"{method.upper()} {path} took {time.monotonic() - began:.0f} s with {str(query)[:80]} {str(extra.get('json'))[:120]}")
                if code == 500:
                    why = f"{type(raised[-1]).__name__}: {str(raised[-1])[:120]} at {_where(raised[-1])}" if raised else "no reason logged"
                    wrong.append(f"{method.upper()} {path} answered 500: {why} with {str(query)[:80]} {str(extra.get('json'))[:120]}")
    return list(dict.fromkeys(wrong))


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "good"
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    if mode not in MODES:
        print(f"Modes: {', '.join(MODES)}")
        return 2
    from tests.faults import mock_services

    server = mock_services.S(("127.0.0.1", 0), mock_services.H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _environment(server.server_address[1])
    mock_services.RND.seed(seed)

    from fastapi.testclient import TestClient

    from app.core.siris import get_siris
    from app.main import app

    began = time.monotonic()
    # Entered but never left: main() ends the process, and closing would only wait on stuck stand-in calls.
    client = TestClient(app, raise_server_exceptions=False)
    client.__enter__()
    siris = get_siris()
    logging.disable(logging.CRITICAL)
    mock_services.MODE["*"] = mode   # after startup, as a service would fail
    found = tools(siris, random.Random(seed), odd=mode == "good")
    count = len(siris.tools.list())
    found += routes(client, random.Random(seed), odd=mode == "good")
    print(f"{mode}, seed {seed}: {count} tools and {len(app.openapi()['paths'])} paths in {time.monotonic() - began:.0f} s; {len(found)} problems")
    for line in found:
        print(f"- {line}")
    return 1 if found else 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    os._exit(code)   # a stuck stand-in call mustn't hold the run open
