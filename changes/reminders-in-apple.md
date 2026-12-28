kind: feature

- "Remind me to call the bank tomorrow at 5" now goes into Apple Reminders, through SirisOS, instead of a separate list in SirisAI.
- "Remind me to buy milk" or "remind me next week to paint the fence", with no time, is a task for that day.
- "Make that 6 instead", "push it back an hour", "move the bank reminder to Friday" and "tick it off" work on those too.
- One that repeats every day, weekday, week, fortnight or month goes there as well, and the answer says to tick it off each time: Apple Reminders only brings the next one round then.
- These stay with SirisAI: timers, alarms, anything due within 15 minutes, other repeats such as "every 2 hours", and reminders for when you get somewhere. If SirisOS isn't answering, SirisAI keeps the reminder and says so.
- "Move my reminders to Apple Reminders" brings over the ones you set before. It reads them out and waits for a yes; until then they stay and still go off.
- "What reminders do I have" and the morning and bedtime summaries cover both places.
- SirisAI can't take one off Apple Reminders. "Cancel that" says so and offers to tick it off.
- "Put reminders in Apple Reminders" on the settings page turns this off (`SIRISAI_REMINDERS_IN_APPLE`).

## Milestone

**Done** -- "Remind me to..." goes into Apple Reminders (NEXT_VERSION). `set_reminder` puts a reminder on SirisOS's task list (`app/reminders/apple.py`), which is Apple Reminders, using the same three routes as 4.115.0: add, tick off, move. It stays SirisAI's own when it's a timer or an alarm, is due within 15 minutes, repeats in a way a task can't hold, was asked for by a guest or a child, or when SirisOS doesn't take it, so no reminder is lost. A reminder for a task already on that day's list gives that task the time instead of adding a second one. `list_reminders` has both, `change_reminder` moves either, and `reminder_to_apple` moves an old one over and ends it here only once it's there. Verified with tests for each route, repeat, refusal and fallback, and by running SirisAI against the real SirisOS backend with a test key: reminders added, moved, undone, ticked off and brought over, while deleting, editing, changing many and reading the raw list were all still refused.
