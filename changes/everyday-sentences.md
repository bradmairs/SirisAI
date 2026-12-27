kind: feature

- **The room you're in.** Speak to a satellite and "lights off", "it's too dark in here", "brighter" or "turn everything off in here" is about that room. Anywhere else, SirisAI asks which room, or does the only one it can be.
- **A room's lights are all of its lights.** "Turn off the kitchen lights" now uses Home Assistant's own rooms, so Downlight 1 to 4 go off too, not only the lights with "kitchen" in the name. Floors work as well: "turn off the lights upstairs", and so do two rooms at once.
- **All but one.** "Turn off all the lights except the lounge lamp" does it. "Turn everything off except the heater" says what that would be and asks first. If it doesn't know one of the things to leave on, it doesn't guess.
- **7 in the morning or 7 in the evening?** "At 7 tomorrow turn on the kitchen light" and "every weekday at 7..." are asked about, not guessed.
- **Lists and timers.** "We're out of milk" puts it on the shopping list, "is milk on the shopping list?", "take 5 minutes off the pasta timer", "what time is my alarm?".
- **Again.** "Again" or "one more time" repeats what was just done: the next song, a bit brighter still.
- **Where things are.** "Remember my passport is in the top drawer", then "where's my passport?".
- **The servers.** "Is Plex running?", "how much disk space is left?", "is the internet working?", "how fast is the internet?", "did the backups run?". "Restart Plex" finds the right container and still waits for your OK.
- **The house.** "Is the dryer done?", "how long until the dishwasher finishes?", "how much power are we using?", "is it cold outside?". "I'm cold" says what the heating is set to and offers to turn it up. "I'm home" says what happened while you were out and what's waiting.
- **Smaller ones.** "Good morning" reads the brief, "turn on guest mode", "whose birthday is next?", "what day is the 31st?", and typing "whats on" or "its too dark" without the apostrophe is understood.

## Milestone

**Done** -- Everyday sentences that just work (NEXT_VERSION). 160 things people say around the house were put to SirisAI
to find the ones that needlessly went to the model, which is slower and guesses. `app/cortex/here.py` knows the room a
satellite is in for that turn (never learned as a phrase, since it means something else in the next room), and takes a
room's lights from Home Assistant's areas and floors as well as from names; `app/cortex/everyday.py` has the questions
and commands. As before, a sentence that isn't wholly understood goes to the model, restarts still need an OK, and
nothing personal is answered in guest mode. Verified with tests for each kind of sentence, the phrases it must not act
on, the full suite, a run just before midnight and six fault modes; not yet against a real Home Assistant's floors, a
real satellite or a real dryer.
