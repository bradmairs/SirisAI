kind: feature

- "Delete the bank task", "cancel the call Mum reminder", "take it off my list" or "cancel that" now deletes a task or reminder from Apple Reminders, through SirisOS. Needs SirisOS 12.99.0.
- One that repeats is asked about first: just this time, or for good?
- "Undo that" puts back what it deleted. If the task had notes or was in another list, it says to use Undo on SirisOS's Changes page, which brings the notes back.
- "Undo that" after "remind me to..." or "add a task" now takes it off again. A task that was already on your list is never deleted that way.
- It deletes one at a time, and only when you ask. If the model or a routine thinks of it, it waits for your OK. "Delete all my tasks" is refused.

## Milestone

**Done** -- Deleting a task or reminder when you ask (NEXT_VERSION). `task_delete` uses the one route SirisOS 12.99.0 opens for it (`DELETE /api/v1/tasks/sirisos:<id>`). `run_tool` runs it straight away only when your own words named the task, were the answer to "which one?" or were an undo; from the model, a routine or anything planned it's held for an OK. A repeating one asks "just this time, or for good?". Hidden from guests. Verified with tests for the wordings, the questions, every held route, undo both ways and an older SirisOS, and by running it against the real SirisOS backend, where editing, changing several and reading the raw list were still refused.
