kind: feature

- **Change a reminder by saying so.** "Make that 8 instead", "move the bins reminder to Wednesday", "push it back an hour" and "bring the dentist reminder forward by 2 hours" work straight away, without the model. It says the new day and time back.
- **Timers too:** "add 5 minutes" and "make it 20 minutes".
- **It asks when it can't tell:** 9 in the morning or at night, which of two reminders, and for one that repeats, just this time or every time.
- **"Cancel that"** cancels the reminder you just set, and "undo that" now brings back a reminder you cancelled or moved.
- **More ways to repeat:** "every 3 days", "every other day", "every 3 months" and "every year on 5 March".

## Milestone

**Done** -- Changing reminders, and longer repeats (NEXT_VERSION).
The `change_reminder` tool moves, rewords or changes the repeat of one that's waiting, and `app/cortex/change.py` understands the everyday ways of saying it. "It" is only ever the reminder the conversation has just dealt with. Moving only one of a repeating set makes the next one at the same moment, so none is missed or doubled. `app/reminders/repeat.py` gained rules for every few days, months and years.
Verified in `tests/test_changing_reminders.py`, with whole conversations and clock changes, and with the full suite. Not tried on the real phone or speakers.
