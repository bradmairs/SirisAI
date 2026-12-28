"""Synology NAS status tool -- disk health, storage usage, backup task status.

Backed by Synology DSM REST API (Web API) via SynologyClient, authenticated
via SYNO.API.Auth. Requires SIRISAI_SYNOLOGY_BASE_URL, SIRISAI_SYNOLOGY_USERNAME,
SIRISAI_SYNOLOGY_PASSWORD in .env to be registered.
"""

from typing import Any

from app.plugins.base import Tool, ToolPermission
from app.synology.client import SynologyClient, SynologyError


class SynologyGetStatusTool(Tool):
    name = "synology_get_status"
    description = (
        "Get Synology NAS health and status: system info, storage/volume usage, "
        "drive health, and Hyper Backup task status."
    )
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def __init__(self, client: SynologyClient) -> None:
        self._client = client

    def run(self, **kwargs: Any) -> Any:
        with self._client:
            found: dict[str, Any] = {"system": self._client.get_system_status(), "storage": self._client.get_storage_info()}
            try:
                found["backup_tasks"] = self._client.get_backup_tasks()
            except SynologyError as exc:   # the rest is still worth having
                found["backup_tasks"], found["backups_unread"] = [], str(exc)
        return found
