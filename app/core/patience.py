"""Not waiting twice for something that isn't answering (4.131.0).

A service that's down refuses at once. One that hangs is worse: every question put to it waits out its own timeout, one
after the other, while somebody stands in the kitchen waiting for an answer. Within one turn, once a service hasn't
answered, the rest of the turn fails at once for that service. Outside a turn (background jobs) nothing changes.

NEXT_VERSION: every service, not only Home Assistant and SirisOS, and each is known by name, so the answer can say which.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

import httpx

SILENT_SECONDS = 25.0
SAME_MACHINE = 2.5   # another service on a machine that has just not answered
IN_A_TURN = 7.0   # what answers quickly when it's well gets this long while somebody waits
_ANYWHERE = frozenset({"docker", "localhost", "127.0.0.1", "::1"})   # says nothing about which machine it is
_silent: ContextVar[dict[int, tuple[float, str, str | None, str | None]] | None] = ContextVar("silent_this_turn", default=None)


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


def silent(who: object) -> str | None:
    """Why `who` is left alone for now, or None."""
    since = (_silent.get() or {}).get(id(who))
    return since[1] if since is not None and time.monotonic() - since[0] < SILENT_SECONDS else None


def did_not_answer(who: object, why: str, called: str | None = None, machine: str | None = None) -> None:
    if (kept := _silent.get()) is not None:
        kept[id(who)] = (time.monotonic(), why, called, machine)


def names() -> list[str]:
    """What hasn't answered in this turn, by name."""
    return list(dict.fromkeys(called for _, _, called, _ in (_silent.get() or {}).values() if called))


def _same_machine(host: str) -> bool:
    return host not in _ANYWHERE and any(host == m for *_, m in (_silent.get() or {}).values())


def reading(request: httpx.Request) -> bool:
    return request.method == "GET"


class PatientClient(httpx.Client):
    """`quick(request)`: one that's always answered quickly, so a timeout on it means the service isn't there. A command or
    a long report can be slow with everything well, and never counts. `called`: its name, for "Sonarr isn't answering".
    `most`: how long a quick one may take in a turn; None leaves that to whoever asks."""

    def __init__(self, *, quick: Callable[[httpx.Request], bool] = reading, called: str | None = None, most: float | None = IN_A_TURN, **kwargs: Any) -> None:
        self._quick, self._called, self._most = quick, called, most
        super().__init__(**kwargs)

    def silent(self) -> str | None:
        """Why it's left alone for now, or None."""
        return silent(self)

    def send(self, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        if (why := self.silent()) is not None:
            raise httpx.ReadTimeout(why, request=request)
        quick = waiting() and self._quick(request)
        most = SAME_MACHINE if quick and _same_machine(request.url.host) else self._most
        if quick and most is not None:
            limits = request.extensions.get("timeout") or {}
            request.extensions = {**request.extensions, "timeout": {k: most if v is None else min(v, most) for k, v in limits.items()}}
        try:
            return super().send(request, **kwargs)
        except httpx.TransportError as exc:
            if quick or isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
                did_not_answer(self, str(exc) or type(exc).__name__, self._called, request.url.host)
            raise


__all__ = ["PatientClient", "did_not_answer", "names", "reading", "silent", "turn", "waiting"]
