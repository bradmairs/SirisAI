"""Not waiting twice for something that isn't answering (NEXT_VERSION).

A service that's down refuses at once. One that hangs is worse: every question put to it waits out its own timeout, one
after the other, while somebody stands in the kitchen waiting for an answer. Within one turn, once a service hasn't
answered, the rest of the turn fails at once for that service. Outside a turn (background jobs) nothing changes.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

import httpx

SILENT_SECONDS = 25.0
_silent: ContextVar[dict[int, tuple[float, str]] | None] = ContextVar("silent_this_turn", default=None)


@contextmanager
def turn() -> Iterator[None]:
    token = _silent.set({})
    try:
        yield
    finally:
        _silent.reset(token)


def waiting() -> bool:
    """Somebody is waiting for this."""
    return _silent.get() is not None


class PatientClient(httpx.Client):
    """`quick(request)`: one that's always answered quickly, so a timeout on it means the service isn't there. A command or
    a long report can be slow with everything well, and never counts."""

    def __init__(self, *, quick: Callable[[httpx.Request], bool], **kwargs: Any) -> None:
        self._quick = quick
        super().__init__(**kwargs)

    def silent(self) -> str | None:
        """Why it's left alone for now, or None."""
        since = (_silent.get() or {}).get(id(self))
        return since[1] if since is not None and time.monotonic() - since[0] < SILENT_SECONDS else None

    def send(self, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        if (why := self.silent()) is not None:
            raise httpx.ReadTimeout(why, request=request)
        try:
            return super().send(request, **kwargs)
        except httpx.TransportError as exc:
            kept = _silent.get()
            if kept is not None and (self._quick(request) or isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout))):
                kept[id(self)] = (time.monotonic(), str(exc) or type(exc).__name__)
            raise


__all__ = ["PatientClient", "turn", "waiting"]
