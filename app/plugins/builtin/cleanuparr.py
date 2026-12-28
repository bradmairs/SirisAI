"""Cleanuparr tools. Registered only when SIRISAI_CLEANUPARR_BASE_URL and SIRISAI_CLEANUPARR_API_KEY are both set."""

from typing import Any

from app.cleanuparr.client import CleanuparrClient
from app.plugins.base import Tool, ToolPermission


class CleanuparrStatusTool(Tool):
    name = "cleanuparr_status"
    description = "Check whether Cleanuparr is reachable and healthy."
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def __init__(self, client: CleanuparrClient) -> None:
        self._client = client

    def run(self, **kwargs: Any) -> Any:
        return self._client.health()


class CleanuparrReportTool(Tool):
    name = "cleanuparr_report"
    description = "What Cleanuparr has done lately: stalled or bad downloads it removed and why, and the replacements it found."
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {"days": {"type": "integer", "description": "How many days back. Defaults to 7."}}, "required": []}

    def __init__(self, client: CleanuparrClient) -> None:
        self._client = client

    def run(self, days: int = 7, **kwargs: Any) -> Any:
        return self._client.done(int(days))
