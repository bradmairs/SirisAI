"""Tools for the task list in SirisOS, which is Apple Reminders (4.115.0, app/cortex/tasks.py). Brad asked for these:
add, tick off, move and (NEXT_VERSION) delete one. There's none that changes a task's words, and SirisOS refuses that to SirisAI."""

from typing import Any

from app.plugins.base import ToolPermission
from app.plugins.builtin.around import _args, _Mine, _text

_TASK = _text("The task's words as they're on the list, or enough of them to be the only one.")
_ID = _text("Its id from sirisos_facts, when known.")


class TaskAddTool(_Mine):
    name = "task_add"
    description = ("Add a task to the user's own to-do list in SirisOS, which is Apple Reminders. For 'add a task to call the bank on Friday', 'put book the car "
                   "in on my to-do list'. For 'remind me' use set_reminder; for shopping use home_assistant_add_todo_item.")
    permission = ToolPermission.SAFE_ACTION
    parameters = _args(("title",), title=_text("What to do, short, starting with the verb: 'Call the bank'. Without the day."), due=_text("YYYY-MM-DD, or 'none' for no date. Leave out for today."),
                       time=_text("HH:MM in 24 hours, only if they gave a time."), repeat={"type": "string", "enum": ["daily", "weekdays", "weekly", "fortnightly", "monthly"]},
                       back={"type": "boolean", "description": "Only when undoing a delete: a day that has gone is all right."})

    def run(self, title: str = "", due: str = "", time: str = "", repeat: str = "", back: bool = False, **kwargs: Any) -> Any:
        from app.cortex import tasks

        return tasks.add(self._siris, title, due, time, repeat, back)


class TaskDoneTool(_Mine):
    name = "task_done"
    description = ("Tick off a task on the user's own to-do list in SirisOS (Apple Reminders), only when they say it's done. Not the shopping list, and not to get rid "
                   "of a task: that's task_delete.")
    permission = ToolPermission.SAFE_ACTION
    parameters = _args(("task",), task=_TASK, id=_ID)

    def run(self, task: str = "", id: str = "", **kwargs: Any) -> Any:  # noqa: A002
        from app.cortex import tasks

        return tasks.done(self._siris, task, id)


class TaskDeleteTool(_Mine):
    name = "task_delete"
    description = ("Delete one task or reminder from the user's own list in SirisOS (Apple Reminders), only when they ask for it to be deleted, cancelled or removed. "
                   "When it's done, use task_done instead. Never several, and never as your own idea.")
    permission = ToolPermission.SAFE_ACTION
    parameters = _args(("task",), task=_TASK, id=_ID)

    def run(self, task: str = "", id: str = "", **kwargs: Any) -> Any:  # noqa: A002
        from app.cortex import tasks

        return tasks.delete(self._siris, task, id)


class TaskMoveTool(_Mine):
    name = "task_move"
    description = "Move a task on the user's own to-do list in SirisOS (Apple Reminders) to another day, or another time. Not calendar events: calendar_move_event."
    permission = ToolPermission.SAFE_ACTION
    parameters = _args(("task", "due"), task=_TASK, due=_text("The new day, YYYY-MM-DD."), time=_text("HH:MM in 24 hours, only if the time changes too."), id=_ID,
                       back={"type": "boolean", "description": "Only when undoing a move: a day that has gone is all right."})

    def run(self, task: str = "", due: str = "", time: str = "", id: str = "", back: bool = False, **kwargs: Any) -> Any:  # noqa: A002
        from app.cortex import tasks

        return tasks.move(self._siris, task, due, time, id, back)


__all__ = ["TaskAddTool", "TaskDeleteTool", "TaskDoneTool", "TaskMoveTool"]
