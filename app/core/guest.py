"""Guest mode: someone other than the household may be listening, so SirisAI
stops volunteering personal information.

While it's on, tools that read or write personal data (memories, past
conversations, calendars, reminders, goals, email, health, location) aren't
offered to the model at all, the context engine leaves out memories and
recent personal events, and the model is told why. Turned on by the Guest
protocol or set_guest_mode, optionally for a fixed number of hours, after
which it switches itself off.
"""

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

STATE_KEY = "guest_mode"

GUEST_NOTE = (
    "Guest mode is on: a visitor may be listening. Don't volunteer personal information about the "
    "household (calendar, reminders, messages, email, health, whereabouts, memories). Home control "
    "and general questions are fine."
)

_PERSONAL_CATEGORIES = {"memory", "calendar", "reminders", "goals", "email", "health", "voice", "parcels", "car", "documents", "bills", "travel", "things", "people",
                        "phones"}   # 4.105.0: where everyone is, and their messages
_PERSONAL_TOOLS = {
    "check_everything",  # what's in the inbox
    "look_back",
    "home_assistant_get_calendar_events",
    "home_assistant_get_todo_items",
    "create_geofence_reminder",
    "list_geofence_reminders",
    "search_conversations",
    "recent_conversations",
    "meeting_prep",
    "daily_briefing",
    "brief_me",
    "bedtime_check",
    "departure_check",
    "engineering_projects",  # client project names
    "career_cpd_status",  # Brad's professional record
    "career_chartership_status",
    "home_recap",
    "home_history",  # when everyone came and went
    "home_why", "home_then", "home_warmth", "notifications_lately",  # 4.113.0
    "errands",  # what you asked it to look into
    "planned_actions", "cancel_planned_action", "schedule_change", "schedule_move",  # 4.103.0: when the house does what, as in SirisOS's list
    "task_add", "task_delete", "task_done", "task_move",  # 4.115.0
    "reminder_to_apple",
    "habit_suggestions", "learning_status",  # 4.123.0: what you do and when, and how you sleep
    "tautulli_watched", "tautulli_recent_history", "tautulli_home_stats", "tautulli_get_users",  # 4.129.0: who watched what, and when
    # NEXT_VERSION, gone through one by one: whatever shows somebody's own days, plans, work or purchases
    "tautulli_current_activity", "home_assistant_get_history", "home_assistant_get_logbook", "home_assistant_render_template",
    "weekly_review", "list_pending_notifications", "attention_summary", "what_did_you_do", "what_have_you_learned", "audit_digest", "explain_recent_action", "undo_history",
    "career_log_cpd", "career_drafts", "price_watch", "price_watches", "expiry_check", "look_into", "cancel_errand", "watches", "briefing_preferences",
    "geofence_reminder_check", "goal_check_in", "goal_decomposition_check", "event_timing_check", "event_reaction_check",
    "sirisos_facts",  # 4.100.0: spending, goals, where you've been
}


def status(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any]:
    state = siris.state.get(STATE_KEY) or {"on": False}
    until = state.get("until")
    if state.get("on") and until and datetime.fromisoformat(until) <= (now or datetime.now(UTC)):
        state = {"on": False, "expired_at": until}
        siris.state.set(STATE_KEY, state)
    return state


def is_on(siris: "SirisAI") -> bool:
    return bool(status(siris).get("on"))


def set_mode(siris: "SirisAI", on: bool, hours: float | None = None, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    state: dict[str, Any] = {"on": on, "since": now.isoformat()}
    if on and hours:
        state["until"] = (now + timedelta(hours=hours)).isoformat()
    siris.state.set(STATE_KEY, state)
    return state


def is_personal_tool(name: str, category: str) -> bool:
    return category in _PERSONAL_CATEGORIES or name in _PERSONAL_TOOLS


_WHERE_PEOPLE_ARE = ("person.", "device_tracker.")


def withhold(result: Any) -> Any:
    """What Home Assistant says, without where anyone is (NEXT_VERSION): the tools a guest does have can look anything up."""
    if isinstance(result, dict):
        if str(result.get("entity_id") or "").startswith(_WHERE_PEOPLE_ARE):
            return {"entity_id": result["entity_id"], "note": "Where people are isn't shared with a guest."}
        return {k: withhold(v) if isinstance(v, (list, dict)) else v for k, v in result.items()}
    if isinstance(result, list):
        return [withhold(r) if isinstance(r, dict) else r for r in result if not (isinstance(r, dict) and str(r.get("entity_id") or "").startswith(_WHERE_PEOPLE_ARE))]
    return result
