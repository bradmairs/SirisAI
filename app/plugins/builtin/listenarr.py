"""Listenarr tools: audiobooks. Registered only when SIRISAI_LISTENARR_BASE_URL and SIRISAI_LISTENARR_API_KEY are both set."""

from typing import Any

from app.listenarr.client import ListenarrClient
from app.plugins.base import Tool, ToolPermission


class _Listenarr(Tool):
    permission = ToolPermission.READ
    parameters: dict[str, Any] = {"type": "object", "properties": {}, "required": []}

    def __init__(self, client: ListenarrClient) -> None:
        self._client = client


class ListenarrSystemStatusTool(_Listenarr):
    name = "listenarr_system_status"
    description = "Get Listenarr's version and how long it's been running -- confirms it's reachable and configured."

    def run(self, **kwargs: Any) -> Any:
        return self._client.system_status()


class ListenarrQueueTool(_Listenarr):
    name = "listenarr_queue"
    description = "List the audiobooks downloading now in Listenarr, how far along each is, and what's wrong with any that are stuck."

    def run(self, **kwargs: Any) -> Any:
        return self._client.queue()


class ListenarrLibraryTool(_Listenarr):
    name = "listenarr_library"
    description = "Find audiobooks in the Listenarr library by title, author or series, and whether each is here yet. For 'do we have the audiobook ...'."
    parameters = {"type": "object", "properties": {"search": {"type": "string", "description": "Words from the title, author or series. Leave out for the newest."}}, "required": []}

    def run(self, search: str = "", **kwargs: Any) -> Any:
        words = search.lower().split()
        books = [b for b in self._client.library() if all(w in " ".join([b["title"] or "", *b["authors"], b["series"] or ""]).lower() for w in words)]
        books.sort(key=lambda b: str(b["added"] or ""), reverse=True)
        return {"count": len(books), "books": books[:30]}
