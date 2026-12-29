"""What a film or show is about, how long it is, how it's rated and who's in it (app/media/title_facts.py)."""

from __future__ import annotations

from typing import Any

from app.plugins.base import Tool, ToolPermission


class TitleFactsTool(Tool):
    name = "title_facts"
    description = "One film's or show's facts: how long it runs, what it's about, its rating, who's in it, seasons, and whether it's in the library. For 'how long is Dune', 'is Heat any good', 'what's Severance about'."
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {"title": {"type": "string", "description": "The title only."}, "kind": {"type": "string", "enum": ["film", "show"], "description": "Only when it's known to be one or the other."}}, "required": ["title"]}

    def __init__(self, siris: Any) -> None:
        self._siris = siris

    def run(self, title: str = "", kind: str | None = None, **kwargs: Any) -> Any:
        from app.media import title_facts

        if not title.strip():
            raise ValueError("Say which film or show.")
        return title_facts.look(self._siris, title, kind)


__all__ = ["TitleFactsTool"]
