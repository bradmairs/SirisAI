kind: feature

- **Notes, kept and forgotten.** "Note to self, buy a new tap", "where did I park?", "which filter does the fridge take?", "what do you remember about me?", "what was the last thing I told you?". "The spare key is in the shed now" replaces the old place, and "forget where I parked" removes it and says what it removed. Passwords and door codes still aren't kept.
- **Two things at once.** "Turn on the kitchen light and set a timer for 10 minutes", "turn off the lights in 10 minutes and set an alarm for 6 am". When it could be read two ways, it's still the model's.
- **"Until", and from one time to another.** "Leave the hall light on until 10", "turn on the heater at 6 am tomorrow for an hour", "only turn it on for 20 minutes".
- **Blinds part way.** "Open the blinds halfway", "set the lounge blind to 30%", "close it a bit", "close all the blinds". Blinds always ask first, so "close the blinds at 9" now says so and offers a reminder.
- **Bills and spending.** "How much was the last power bill?", "when is it due?", "how much do I owe?", "what's my biggest expense this month?", "am I spending more than last month?" (against the same days of last month).
- **The washing.** "When did the washing machine finish?", "how long has the dryer been going?", "has the dishwasher been run today?".
- **What went wrong.** "Did anything break last night?", "what was the last error?" and "what have you done for me this week?", in plain words.
- "Any emails from the bank?", "set an alarm for 7 am on weekdays", "mute the TV" and "what did the power cost yesterday?" are understood too.

## Milestone

**Done** -- Notes, two commands at once, and what went wrong (NEXT_VERSION). Memories can be written, changed and forgotten in plain words
(`app/cortex/kept.py`), commands of different kinds run from one sentence (`mixed.py`), "until" and "from ... for" are planned (`later.py`), and
bills and spending (`owing.py`), machine runs (`machine_runs.py`) and failures (`lately.py`) are answered without the model. Verified with
`tests/test_round_twentyfour.py`, several hundred phrases compared before and after, the full suite, near midnight, and the six fault modes.
Not tried with real blinds, a real washing machine, or SirisOS's bank transactions.
