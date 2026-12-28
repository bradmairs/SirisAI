"""Habit-suggestion tools (app/anticipation/habits.py)."""

from typing import TYPE_CHECKING, Any

from app.anticipation import habits
from app.plugins.base import Tool, ToolPermission
from app.skills.base import Skill

if TYPE_CHECKING:
    from app.core.siris import SirisAI


class HabitSuggestionsSkill(Skill):
    name = "habit_suggestions"
    description = (
        "Look for things the user does by hand at about the same time most days (lights, switches, media, covers) "
        "and list them as automations SirisAI could set up. Returns new and still-open suggestions."
    )
    parameters = {"type": "object", "properties": {}, "required": []}

    def run(self, siris: "SirisAI", **kwargs: Any) -> Any:
        fresh = habits.refresh(siris, most=None)   # asked for, so all of them
        return {"new": [s["id"] for s in fresh], "open": habits.suggestions(siris), "looked": siris.state.get(habits.LOOKED_KEY)}


class AcceptHabitSuggestionSkill(Skill):
    name = "accept_habit_suggestion"
    description = "Create the Home Assistant automation for a habit suggestion (id from habit_suggestions)."
    parameters = {"type": "object", "properties": {"suggestion_id": {"type": "string"}, "what": {"type": "string", "description": "Its alias, for the question asked first."}},
                  "required": ["suggestion_id"]}

    def run(self, siris: "SirisAI", suggestion_id: str = "", **kwargs: Any) -> Any:
        suggestion = next((s for s in habits.suggestions(siris, status=None) if s["id"] == suggestion_id), None)
        if suggestion is None:
            raise ValueError(f"Unknown habit suggestion: {suggestion_id}")
        if suggestion["status"] == "accepted":
            return {"suggestion_id": suggestion_id, "already_accepted": True}
        created = siris.run_tool(
            "home_assistant_create_automation",
            suggestion["automation"],
            # Accepting this exact suggestion (itself CONFIRM_REQUIRED) is the approval.
            confirmed=True,
            trigger=f"accept_habit_suggestion: {suggestion['description']}",
        )
        habits.set_status(siris, suggestion_id, "accepted", automation_id=created.get("automation_id"))
        return {"suggestion_id": suggestion_id, "automation": created}

    def dry_run(self, siris: "SirisAI", suggestion_id: str = "", **kwargs: Any) -> Any:
        suggestion = next((s for s in habits.suggestions(siris, status=None) if s["id"] == suggestion_id), None)
        return {"suggestion_id": suggestion_id, "would_create": suggestion["automation"] if suggestion else None}


class LearningStatusTool(Tool):
    """NEXT_VERSION: what it has learned by itself, and how much it had to go by."""

    name = "learning_status"
    description = ("What SirisAI has learned by itself and how much it had to go by: habits around the house, power use kept, the bedroom at night, "
                   "what the user put back or corrected. For 'what have you learned about me', 'are you learning anything'.")
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, **kwargs: Any) -> Any:
        from app.learning import learners

        return learners.report(self._siris)


class DismissHabitSuggestionTool(Tool):
    name = "dismiss_habit_suggestion"
    description = "Dismiss a habit suggestion so it isn't suggested again."
    permission = ToolPermission.SAFE_ACTION
    parameters = {"type": "object", "properties": {"suggestion_id": {"type": "string"}}, "required": ["suggestion_id"]}

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, suggestion_id: str = "", **kwargs: Any) -> Any:
        return habits.set_status(self._siris, suggestion_id, "dismissed")
