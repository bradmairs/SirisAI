kind: feature
- **Your own lists.** "Make a packing list for Bali", "make a camping checklist", "add sunscreen to it", "tick off the torch", "what's left to pack?", "I've packed the keys", "delete the camping list" and "bring it back". SirisAI keeps them itself, so they work with Home Assistant or the model off. Shopping and to-do lists stay where they are
- "Go through my packing list" asks about one thing at a time: say yes, skip, go back or stop. "Start it again" unticks everything for next time
- A packing list starts from your trip in the calendar and the weather there, or from the last one you made
- **Alerts your phone never got now arrive late instead of never.** They were tried once, and with the internet or ntfy down, what they said was lost. They wait, are tried again, and arrive together with their times. "Time to go" isn't sent late. The Inbox card lists everything that's waiting
- A reminder that couldn't be sent three times in a row (over in a couple of minutes) still arrives once your phone can be reached
- What's held in quiet hours is sent when they end if you have the morning briefing turned off. It waited for a briefing that never came
- Recipes on a speaker: the ingredients are read a few at a time ("go on" for more), and "1 1/2 tsp" is said as "1 and a half teaspoons"
- "Next" in another room is that room's music, not the recipe being cooked in the kitchen
- Questions about the recipe that's open ("can I use margarine?") are answered with the recipe in view
- A pantry list, calendar, forecast, film library or Home Assistant that couldn't be read is said to be unread, not empty

## Milestone

**Done** -- Your own lists, and alerts that wait for the phone (NEXT_VERSION). `app/household/own_lists.py` keeps lists by name with the `my_lists` tool, and `app/cortex/own_lists.py` understands them without the model. `app/notify/outbox.py` keeps pushes that failed, tries again after 1 to 15 minutes and sends them together. A spoken turn is marked as one (`app/cortex/here.py`), so long ingredient lists come in parts, and `app/voice/pronunciation.py` says amounts as words. Checked with tests of each part, pretend conversations, the full suite, a run near midnight and the fault modes; not tried on a real phone or speaker.
