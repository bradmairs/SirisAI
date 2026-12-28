kind: feature

- **Keep count of anything.** Say "I did 30 push ups", "I read 20 pages" or "I practised guitar for half an hour", and ask "how many push ups this week?" any time. "Make that 20" corrects the last one, "I want to do 100 push ups a week" sets a target and says how many are left, and "undo that" works on all of it. Steps, water, coffee, weight, the gym and money stay where they were.
- **Ask about a film or show you have.** "How long is Dune?", "who's in it", "is it any good?", "what's it about?" and "how many seasons of Andor are there?" are answered from Radarr and Sonarr, with no model.
- "My birthday is 5 March 1990" is remembered, and "how old am I?" and "how long until my birthday?" use it.
- Answered straight away now: the time in another city when it's 3 pm here, time differences, daylight saving, feet and inches, parts of a number, days in a month, the season, "who should do the dishes, me or Sam?", public holidays by weekday, the hot weekend, and more.
- "Cancel my alarm" with two alarms set asks which one. It went to the model before.
- "Mark call the bank as done" ticks the task even when a reminder has the same name.
- "When was the last backup?" no longer starts with "Yes", and ideas for two people with the same first name say whose each one is.

## Milestone

**Done** -- Keeping count, and a film's facts (NEXT_VERSION). `app/household/tally.py` keeps rows and targets for each person (`keep_count`, `counted`; hidden from guests), and `app/cortex/counting.py` reads the everyday wordings and leaves alone what's kept elsewhere. `app/media/title_facts.py` reads running time, plot, rating and cast from Radarr and Sonarr; the library's names are kept for ten minutes, so "how long is the drive?" doesn't wait on Radarr. `app/cortex/odds.py` and `sums.known` answer small questions of fact. Verified by running about 300 new everyday phrases against pretend services, `tests/test_round_fortyseven.py`, the whole suite, a run near midnight and the six fault modes. Not tried with a real Radarr or Sonarr.
