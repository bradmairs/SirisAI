"""Confirming an action by voice: when a spoken turn stops for confirmation,
SirisAI asks out loud and the next thing said in that conversation ("yes",
"go ahead", "no", "cancel") answers it -- no phone needed.

In-memory and short-lived on purpose: a pending question only makes sense
for the next minute or so of the same conversation, and nothing about it
needs to survive a restart (the web UI's Confirm button still works either
way). Some domains are never confirmable by voice -- unlocking a door or
opening the garage stays a deliberate tap in the app, whoever happens to be
standing near a satellite (SIRISAI_VOICE_CONFIRMATION_BLOCKED_DOMAINS).
"""

import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

_PENDING_TTL_SECONDS = 120.0

# Lock, close, arm: fine to confirm by voice even in a blocked domain.
SECURING_SERVICES = {"lock", "close_cover", "alarm_arm_away", "alarm_arm_home", "alarm_arm_night"}

_YES_RE = re.compile(
    r"^\s*(yes|yeah|yep|yup|sure|ok|okay|confirm(ed)?|do it|go ahead|please do|affirmative|"
    r"that's right|correct|proceed)\b",
    re.IGNORECASE,
)
_NO_RE = re.compile(
    r"^\s*(no|nope|nah|cancel|stop|don't|do not|never mind|nevermind|abort|negative|forget it)\b",
    re.IGNORECASE,
)


def classify_reply(text: str) -> str | None:
    """"yes", "no", or None when the reply is neither (a new request). Only
    short replies count -- "stop the music in the kitchen" is a new request,
    not a "no"."""
    if len(text.split()) > 6:
        return None
    if _NO_RE.search(text):
        return "no"
    if _YES_RE.search(text):
        return "yes"
    return None


# Too big to approve with a spoken "yes" (a TV or a guest can say yes): these
# wait for a tap on Allow or Approve instead (with the PIN, when one is set).
NEVER_BY_VOICE = frozenset({"ssh_power", "ssh_install_updates", "ssh_restart_service", "ssh_run", "ssh_reboot_needed", "cron_edit_job", "cron_watch_job"})


def describe_call(tool_name: str, arguments: dict[str, Any]) -> str:
    """A short spoken description of a pending tool call."""
    if tool_name == "home_assistant_clear_todo_list":
        name = str(arguments.get("list_name") or "the list").removeprefix("todo.").replace("_", " ")
        return f"tick off everything on the {name}{'' if name.endswith('list') else ' list'}"
    if tool_name == "ssh_power":
        action = str(arguments.get("action") or "reboot")
        delay = int(arguments.get("delay_minutes") or 0)
        when = f" in {delay} minutes" if delay > 0 and action != "cancel" else ""
        if arguments.get("at") and action != "cancel":
            when = f" at {arguments['at']}"
        what = "cancel the pending shutdown on" if action == "cancel" else action
        return f"{what} {arguments.get('servers') or 'the server'}{when}"
    if tool_name == "home_assistant_call_service":
        service = str(arguments.get("service", "")).replace("_", " ")
        target = arguments.get("entity_id") or arguments.get("domain") or ""
        target = str(target).split(".", 1)[-1].replace("_", " ")
        return f"{service} {target}".strip()
    if tool_name == "home_assistant_create_automation":
        from app.automations import guard

        return f"add the automation \"{arguments.get('alias') or 'new automation'}\": {guard.summarize(arguments)}"
    if tool_name == "accept_habit_suggestion" and arguments.get("what"):   # 4.123.0
        return f"add the automation \"{arguments['what']}\""
    if tool_name == "schedule_move" and arguments.get("name"):   # 4.103.0
        from app.cortex.schedules import moving

        return moving(str(arguments["name"]), str(arguments.get("at")))
    if tool_name in ("radarr_add_movie", "sonarr_add_series"):   # 4.104.0
        named = f"{arguments.get('title')}{f' ({year})' if (year := arguments.get('year')) else ''}"
        if tool_name == "radarr_add_movie":
            return f"add the film {named}" + (" and download it" if arguments.get("search_now", True) else "")
        return f"add the show {named}" + (" and download every season" if arguments.get("search_now", True) else "")
    if tool_name in ("unifi_block_client", "unifi_unblock_client") and arguments.get("name"):
        return f"block {arguments['name']} from the Wi-Fi" if tool_name == "unifi_block_client" else f"let {arguments['name']} back on the Wi-Fi"
    if tool_name in ("radarr_remove_queue_item", "sonarr_remove_queue_item") and arguments.get("name"):   # NEXT_VERSION
        return f"remove the download of {arguments['name']}" + (" and look for another copy" if arguments.get("blocklist") else "")
    if tool_name == "phone_message":   # 4.105.0
        return f"send {arguments.get('who')} this: \"{arguments.get('message')}\""
    if tool_name == "docker_update_containers":
        which = str(arguments.get("containers") or "")
        return "update every container that has an update" if which.lower() == "all" else f"update {which.replace(',', ', ')}"
    if tool_name == "home_assistant_delete_automation" and arguments.get("name"):
        return f"stop this for good: {arguments['name']}"
    if tool_name in ("calendar_move_event", "calendar_remove_event"):   # 4.91.0
        def when(key: str) -> str:
            from app.plugins.builtin.calendar import said

            text = str(arguments.get(key) or "")
            try:
                return " " + said(date.fromisoformat(text) if len(text) == 10 else datetime.fromisoformat(text))
            except ValueError:
                return ""
        title = arguments.get("summary") or "that event"
        return f"move {title} from{when('start').removeprefix(' on')} to{when('new_start').removeprefix(' on')}" if tool_name == "calendar_move_event" else f"take {title}{when('start')} off your calendar"
    if tool_name in ("email_send", "email_send_reply"):   # 4.92.0: what it says and who gets it, before you say yes
        body = " ".join(str(arguments.get("body") or "").split())
        body = body if len(body) <= 300 else body[:300].rsplit(" ", 1)[0] + "..."
        return (f"email {arguments.get('to')} about {arguments.get('subject') or 'nothing in particular'}, saying: {body}" if tool_name == "email_send"
                else f"send this reply: {body}")
    words = tool_name.replace("_", " ")
    if tool_name == "run_protocol" and arguments.get("name"):
        return f"run the {str(arguments['name']).replace('_', ' ')} protocol"
    for key in ("name", "container", "title", "entity_id", "protocol"):
        if arguments.get(key):
            return f"{words}: {str(arguments[key]).replace('_', ' ')}"
    return words


def voice_confirmable(tool_name: str, arguments: dict[str, Any], blocked_domains: set[str]) -> bool:
    if tool_name in NEVER_BY_VOICE:
        return False
    if tool_name == "attention_act":  # 6.38: only acknowledging or dismissing by voice; the rest is for the app
        return str(arguments.get("action") or "").lower() in ("acknowledge", "dismiss", "decline")
    if tool_name == "home_assistant_call_service":
        domain = str(arguments.get("domain", "")).lower()
        entity = str(arguments.get("entity_id") or "").lower()
        entity_domain = entity.split(".", 1)[0] if "." in entity else ""
        if str(arguments.get("service", "")) in SECURING_SERVICES:
            return True  # locking or closing only makes things safer
        return domain not in blocked_domains and entity_domain not in blocked_domains
    return tool_name not in blocked_domains


@dataclass
class PendingVoiceConfirmation:
    tool_name: str
    arguments: dict[str, Any]
    used_planner: bool
    expires_at: float = field(default_factory=lambda: time.monotonic() + _PENDING_TTL_SECONDS)


class PendingVoiceConfirmations:
    def __init__(self) -> None:
        self._pending: dict[str, PendingVoiceConfirmation] = {}

    def put(self, conversation_id: str, pending: PendingVoiceConfirmation) -> None:
        self._pending[conversation_id] = pending

    def pop(self, conversation_id: str) -> PendingVoiceConfirmation | None:
        pending = self._pending.pop(conversation_id, None)
        if pending is None or pending.expires_at < time.monotonic():
            return None
        return pending


pending_voice_confirmations = PendingVoiceConfirmations()
