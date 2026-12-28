"""Several reads at once, with the answers in the order they were asked for (NEXT_VERSION).

Thirty containers were asked about one after another, each through its own registry. Each read keeps who's asking and how
long they'll wait (the turn's context), which a bare thread would lose.
"""

from __future__ import annotations

import contextvars
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from typing import Any


def each(items: Iterable[Any], read: Callable[[Any], Any], workers: int = 8) -> list[Any]:
    """`read` of every item. One that fails gives its exception, so the others still count."""
    def safe(item: Any) -> Any:
        try:
            return read(item)
        except Exception as exc:  # noqa: BLE001 - the caller says what it means
            return exc

    rows = list(items)
    if len(rows) < 2:
        return [safe(r) for r in rows]
    with ThreadPoolExecutor(max_workers=min(workers, len(rows)), thread_name_prefix="together") as pool:
        jobs = [pool.submit(contextvars.copy_context().run, safe, r) for r in rows]
        return [j.result() for j in jobs]


__all__ = ["each"]
