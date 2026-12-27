kind: feature

- **It understands the way you talk.** "Can you turn the kitchen light off for me", "kitchen light off", "turn the lights off in the lounge", "lounge lights to fifty percent" and the like now work straight away, without the model. Of 120 everyday requests tried, 85 used to need it.
- **"It" and "them"** mean the last thing you did or asked about in that conversation: "is the bedroom fan on?", then "turn it on".
- **Brighter, warmer, louder.** "Dim the lounge lights", "make it a bit warmer", "turn the tv down", "turn the lamp blue", "close the blinds". The level now is read and the new one worked out.
- **Timers, reminders and lists.** "Set a ten minute pasta timer", "how long left?", "remind me to call mum at 5", "add milk and eggs to the shopping list", "take the milk off the list". A time that could mean two things still goes to the model.
- **Sums, units and days to go** are worked out, not guessed: "15% of 80", "5 miles in km", "how many days until Christmas".
- More questions answered straight away: the next appointment, a jacket, the temperature in a room, what the heater is set to, steps today, what's on a list.
- Something that needs your OK, like a lock, asks for it at once with the right thing named, instead of the model choosing it. It still waits for your OK.
- Fixed: "turn it off" could switch off the kitchen light, because "it" is in "kitchen". Short words now have to be whole words or the start of one.
- Fixed: "undo that" after switching a group of lights undid something older. Groups and "all the lights" can now be undone, and each light goes back to how it was.

## Milestone

**Done** -- It understands the way people talk (NEXT_VERSION).
Everyday wording is put in plain order before the quick commands see it (`app/cortex/spoken.py`), with "it" and "them" taken from the conversation; relative changes, colours, blinds and locks (`app/cortex/adjust.py`), timers, reminders and lists (`app/cortex/jot.py`) and sums (`app/cortex/sums.py`) need no model.
Verified with a made-up house: about 140 cases in `tests/test_spoken.py`, including 40 sentences it must not act on, and the full suite. Not tried on the real house.
