kind: feature

- **Your own phrases.** "When I say movie time, dim the lounge lights to 20% and turn off the kitchen." From then on "movie time" does it. You can also name things: "when I say the big light I mean the lounge lamp". "What phrases have I taught you?" lists them, and "forget movie time" removes one.
- **Music without the model.** "Play some jazz in the lounge", "who sings this?", "what's playing in the kitchen?", "move the music to the kitchen", "pause everything". It plays in the room you're in, or asks which speaker. Playing by name still needs Music Assistant.
- **Announcements.** "Tell everyone dinner's ready" or "tell the kitchen I'm on my way", on SirisAI's own satellites and Home Assistant's. A room that's off is named. "In 10 minutes tell everyone..." works too.
- **Quiet for a while.** "Don't disturb me for an hour" or "until 3pm" holds notifications and spoken alerts, then sends what was held as one message. Reminders and anything urgent still come through.
- **Who has what.** "I lent the drill to Sam", "who has my drill?", "what have I borrowed?", "Sam gave the drill back".
- **Films.** "Add Dune to my watchlist", "what should I watch tonight?".
- **Also without the model:** "when is bin night?" (from your calendar), "what's for dinner?" (from your meal plan), "did I leave anything on?", "how long since 3 May?", a stopwatch, "remember that..." and "forget that".
- **Fixed: a new fact could be thrown away.** "My passport is in the car" is so like "my passport is in the top drawer" that it was dropped as a duplicate, while SirisAI said "Okay, I'll remember". Only one that says the same thing is skipped now.
- Undo now covers something it was told to remember.

## Milestone

**Done** -- Your own words (NEXT_VERSION). `app/cortex/taught.py` keeps phrases as words, not steps, and puts their meaning in
place before anything else reads the message, so every shortcut and every confirmation works as if it had been said.
`app/cortex/around.py` handles music, films, announcements (`app/satellites/everywhere.py`), quiet time
(`app/notify/quiet.py`) and loans (`app/household/loans.py`) without the model, and later or when something happens.
`MemoryStore.remember` compares the words that matter before calling something a duplicate. Verified with a pretend house
through the whole turn, the full suite, a run just before midnight and six fault modes; not yet with real speakers.
