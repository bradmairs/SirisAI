kind: feature

- **Change your calendar by saying so.** "Add dentist to my calendar on Friday at 3pm", "move my dentist appointment to 4" and "cancel my haircut on Saturday" are understood without the model. It says the day and time back, and tells you if something else is on then.
- **Moving or removing an event asks for your OK first,** and "undo that" puts it back. An event keeps its length, place and alerts. Events that repeat or have other people invited are left to your calendar app.
- **Ask about it:** "when's my dentist appointment?" and "am I free on Thursday afternoon?".
- **A calendar that can't be read is mentioned.** "Nothing on tomorrow" used to be said even when one of your calendars wasn't answering. "Good night" and the daily briefing say so too.
- **New events go in a real calendar.** iCloud lists its reminder lists as calendars as well, and the first in the list was used.
- **Small answers without the model:** "what day is Christmas?", "how many weeks until March?", "how long until 5pm?", "split $86.40 between 3", "flip a coin", "what alarms do I have?" and "say that again".
- **Changing your mind isn't taken as a mistake.** "Actually, make that 8" was filed as SirisAI having picked the wrong tool, and it learned from that.

## Milestone

**Done** -- The calendar by saying so (NEXT_VERSION).
`app/cortex/diary.py` works out adding, moving and removing events, with three new tools: `calendar_find_event`, `calendar_move_event` and `calendar_remove_event`. The last two always wait for an OK. `CalendarSet.unread` records which calendars didn't answer the last look, and the spoken answers mention them.
Verified in `tests/test_diary.py` against a made-up calendar, and with the full suite. Not tried on a real iCloud account.
