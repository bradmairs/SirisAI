"""An integration's failure in words worth saying (4.65.0).

A tool that failed gave the model, and sometimes Brad, whatever Python raised: "Expecting value: line 1 column 1
(char 0)" when a service answered with its login page, or a "Client error '401 Unauthorized' for url ..." with an
address in it. The audit log keeps the original (app/upkeep/breakage.py reads it); this is what's said.
"""

from __future__ import annotations

import json
import subprocess

import httpx

_CODE_FAULTS = (AttributeError, TypeError, KeyError, IndexError)


def say(exc: BaseException, tool: str = "") -> str:
    """`exc` for a person. A tool's own message (ValueError, LookupError...) is already one, and is kept."""
    from app.upkeep.breakage import _service

    service = _service(tool) if tool else "The service"
    service = service[:1].upper() + service[1:]
    from app.home_assistant.client import HomeAssistantRefused

    if isinstance(exc, HomeAssistantRefused):
        return str(exc)   # its own reason
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code in (401, 403):
            return f"{service} refused SirisAI's key or login (error {code}); it may have expired."
        if code == 404:
            return f"{service} says that doesn't exist (error 404)."
        if code >= 500:
            return f"{service} is having a problem of its own (error {code})."
        return f"{service} didn't accept that request (error {code})."
    if isinstance(exc, (httpx.TimeoutException, subprocess.TimeoutExpired)):
        return f"{service} took too long to answer."
    if isinstance(exc, httpx.TransportError):
        return f"{service} isn't answering: it may be off or restarting."
    if isinstance(exc, json.JSONDecodeError):
        return f"{service} answered with something that isn't data, such as a login or error page."
    if isinstance(exc, _CODE_FAULTS) and not isinstance(exc, LookupError) or type(exc) in (KeyError, IndexError):
        return f"{service} sent an answer SirisAI couldn't read."
    return str(exc)
