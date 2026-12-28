kind: feature

- **SirisAI can change your task list now.** It's the one in SirisOS and Apple Reminders. It can add a task, tick one off and move one. It can't delete a task or change its words. Needs SirisOS 12.98.0 or later.
- **Adding:** "add a task to call the bank on Friday at 2", "add book the car in to my to-do list for tomorrow", "add tasks to buy stamps, ring Sam and book the car in tomorrow", "add a task to do my timesheet every Friday". With no day, it's for today.
- **Ticking off:** "tick off call the bank", or just "I've called the bank". Said in passing like that, only the whole task by name counts.
- **Moving:** "move the bank task to Friday", "push it back a week", "move the report to 3 pm".
- **All at once:** "move everything overdue to tomorrow". It reads them out and waits for a yes.
- **The one you mean:** after "what's overdue?", say "move the second one to Friday" or "tick it off". If two tasks fit, it asks which.
- **From an email:** "make a task from that email for tomorrow".
- **Asking:** "when is the passport task due?", "what have I ticked off today?", "which tasks have no date?".
- "Undo that" puts back a move. Adding and ticking off are undone on SirisOS's Changes page.

## Milestone

**Done** -- Your tasks, added, ticked off and moved (NEXT_VERSION). `app/cortex/tasks.py` reads the day, time and repeat off what's said and finds the one task it fits; `task_add`, `task_done` and
`task_move` (`app/plugins/builtin/tasks.py`) call the three routes SirisOS's service key now opens, which Brad approved on 28 December 2026. Deleting isn't built and needs his own yes. The tools are hidden in
guest mode, and a task whose words came from an email or event rather than from what was said waits for an OK. An older SirisOS answers 403 and the reply says it needs its update. Verified in
`tests/test_round_twentyeight.py` against a stand-in for SirisOS's task routes, by talking to SirisOS 12.98.0 itself running beside it, phrases compared before and after, the full suite, near midnight and the six fault modes. Not tried with Apple Reminders.
