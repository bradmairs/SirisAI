kind: feature

- **Say it your own way.** Ask an everyday question in words SirisAI doesn't know ("how toasty is the study?", "am I going to get wet tomorrow?") and the model on your machine picks which of its known questions you meant, from a short list that only uses the rooms, people and days you said. It then answers as it always would. Before, that went the long way round with the model choosing between twenty tools.
- **It remembers.** Next time those words need no model at all, for any room, person or day. "That's wrong" makes it forget, and the checks page lists what it has learnt with a Forget button.
- **It asks before doing.** Anything that switches something is asked about the first time ("Do you mean "turn off the study lights"?").
- **It has to pass a test first.** The model answers about 60 wordings with known answers, overnight or from "Test the model" on the checks page. It's only switched on if it's nearly never wrong, and it's tested again when the model changes. Settings, "Understand other wordings" turns it off.
- **Reminders through the day.** "Remind me every 2 hours to stretch" (8 am to 9 pm), "remind me every 30 minutes to check the oven until 6" (today only).
- **Before something in your calendar.** "Remind me to leave 30 minutes before the dentist". "When should I leave for the dentist?" uses the event's address and Waze, when that's what "When to leave" is set to.
- **One against another.** "Is the bedroom warmer than the lounge?", "did I walk more this week than last week?".
- "Turn it on if it gets below 12 outside" works with only Home Assistant's weather, and the "Went to the model" list has a Teach box on each line.

## Milestone

**Done** -- Said another way (NEXT_VERSION). `app/cortex/reworded.py` fills the known questions in `wordings.py` with the names and days that were said, shortlists them by
their words and by embedding, and has the local model pick a number from the list, so it can choose a neighbour but never make something up. Picks are kept with their names
left open, and a pick that does anything is asked about first. It stays off until the model passes `evals/rewordings.jsonl` on this machine (`exam`, a nightly job when the model
or the list changes). Reminders can repeat through the day (`mins:` in `app/reminders/repeat.py`). Verified with `tests/test_reworded.py` and `tests/test_round_twentysix.py`
(scripted models: one that knows, one that guesses, one that hangs), the checks page in a browser at two sizes, phrases compared before and after, the full suite, near midnight
and the six fault modes. Not tried with a real model here, which is why it tests itself first.
