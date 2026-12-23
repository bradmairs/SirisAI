"""Delegates homelab tasks to Hermes Agent (app/hermes/client.py) -- a
separate agent already running on this host with its own memories,
skills, and terminal access. SirisAI hands it a natural-language
instruction (Docker container control, other system-level operations)
rather than reimplementing what Hermes already knows how to do as its own
tools -- one delegate tool for actually *doing* something, not a growing
set of Hermes-specific task tools, since the actual capability lives on
Hermes's side.

SAFE_ACTION rather than CONFIRM_REQUIRED or RESTRICTED: mirrors how other
routine homelab operations (e.g. DockerRestartContainerTool) are already
gated here -- it runs immediately without a confirmation round-trip, but
every call is still fully logged to the audit trail like any other tool.

HermesStatusTool (a hardening pass, strengthening the connection itself
rather than what it can be asked to do) isn't a second exception to "one
delegate tool" -- it doesn't duplicate anything Hermes can already do,
it answers "is Hermes actually reachable right now" without spending a
real delegated task finding that out the hard way.

RebuildAndRestartTool (a Jarvis-concept follow-up, alongside
resolve_capability_gap in app/plugins/builtin/capability_gap.py) is a
third, deliberately narrow exception to "one delegate tool": SirisAI
cannot rebuild or restart its own container from inside it, so this has
to be delegated to Hermes (which runs on the host) no matter what --
same structural reason Docker/system control is delegated at all. Unlike
every other tool here, it's CONFIRM_REQUIRED: whatever is currently on
the main branch (possibly just-merged, unreviewed-by-a-human code from
resolve_capability_gap) is what goes live, and the running assistant
goes down for the length of the rebuild -- that always needs an explicit
human go-ahead, never a side effect of something else finishing.
"""

import logging
from typing import TYPE_CHECKING, Any

from app.hermes.client import HermesClient
from app.plugins.base import Tool, ToolPermission

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)


class HermesRunTaskTool(Tool):
    name = "hermes_run_task"
    description = (
        "Delegate a homelab task to Hermes Agent -- a separate agent running on "
        "this host with its own memories, skills, and terminal access. Use this "
        "for Docker container control and other system-level operations Hermes "
        "already knows how to do (restarting a container, checking a service's "
        "status, running a command) instead of attempting it directly. Give a "
        "clear, specific natural-language instruction; Hermes reports back what "
        "it did."
    )
    permission = ToolPermission.CONFIRM_REQUIRED
    parameters = {
        "type": "object",
        "properties": {
            "instruction": {
                "type": "string",
                "description": "The task for Hermes Agent to carry out, in plain language.",
            }
        },
        "required": ["instruction"],
    }

    def __init__(self, client: HermesClient) -> None:
        self._client = client

    def run(self, instruction: str = "", **kwargs: Any) -> Any:
        return {"result": self._client.run_task(instruction)}


class HermesStatusTool(Tool):
    name = "hermes_status"
    description = (
        "Check whether Hermes Agent is currently reachable, and which models it reports -- use this "
        "to answer 'is Hermes up' without spending a real delegated task on finding out."
    )
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def __init__(self, client: HermesClient) -> None:
        self._client = client

    def run(self, **kwargs: Any) -> Any:
        return self._client.check_status()


class RebuildAndRestartTool(Tool):
    name = "rebuild_and_restart"
    description = (
        "Pull the latest main branch of the SirisAI repository and rebuild and restart its "
        "container, via Hermes Agent (SirisAI cannot restart the container it's running in "
        "itself). Use this to deploy a change resolve_capability_gap already merged, or any "
        "other pending update on main. The assistant will be briefly unavailable during the "
        "rebuild. It only updates SirisAI: never use it to fix a server, a device or another service."
    )
    permission = ToolPermission.CONFIRM_REQUIRED
    parameters = {"type": "object", "properties": {}, "required": []}

    def __init__(self, client: HermesClient, siris: "SirisAI | None" = None) -> None:
        self._client = client
        self._siris = siris

    def _updater(self) -> dict[str, Any] | None:
        """NEXT_VERSION: SirisAI's own updater (deploy/updater.sh) when it's running: a script that checks the new version
        and rolls back, so it doesn't depend on Hermes or its AI model. None: it isn't there, so Hermes does it."""
        if self._siris is None:
            return None
        from app import __version__
        from app.upkeep import updates

        try:
            running = updates.status(self._siris)["updater_running"]
            latest = updates.latest_release(self._siris)["version"] if running else ""
        except Exception:  # noqa: BLE001 - the updater or GitHub can't be read: Hermes can still try
            logger.warning("The updater couldn't be asked; using Hermes", exc_info=True)
            return None
        if not latest:
            return None
        if not updates.is_newer(latest) and not updates.newer_sirisos(self._siris):
            return {"result": f"SirisAI is already on the newest version ({__version__}), so there was nothing to rebuild."}
        asked = updates.request(self._siris, latest if updates.is_newer(latest) else __version__, "asked to rebuild and restart")
        return {"result": "The updater has it: SirisAI restarts in a few minutes, and goes back to this version if the new one "
                          "isn't healthy." if asked["requested"] else "An update is already on its way.", **asked}

    def run(self, **kwargs: Any) -> Any:
        updating = self._updater()
        if updating is not None:
            return updating
        instruction = (
            "Pull the latest main branch of the SirisAI git repository, then rebuild and "
            "restart its container so the new code is running."
        )
        return {"result": self._client.run_task(instruction)}
