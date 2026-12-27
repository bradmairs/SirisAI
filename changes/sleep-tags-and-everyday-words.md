kind: feature

- Ten more sleep tags. Apple Health ticks little REM sleep, running warm, disturbed breathing, barely moved and a noisy evening; you tap busy mind, sore or in pain, blocked nose, disturbed by someone and sleep aid. They're all on the list from the start, and in front for their first 21 days.
- Tag a night by saying so: "tag last night as busy mind", "I had a blocked nose last night", "I took melatonin last night".
- Wrist temperature and breathing readings from before midnight now count towards the night they belong to. They were mixed into the night before.
- More done without the model: "clear the shopping list" (it asks first), "turn it up" for whatever's playing, "where's Sam" and "what time is sunset".
- A weekly or monthly job whose day went by while the server was off runs in the next few days instead of being skipped.
- Alerts name background jobs in plain words: "Finding trips in email keeps failing", not "The travel job keeps failing".

## Milestone

**Done** -- Ten sleep tags, tagging by voice and no more missed weekly jobs (NEXT_VERSION). `app/health/sleep_tags.py` has Brad's ten
tags (`ASKED`). They join every list at once. "Than usual" is against the middle of the 30 days before, with at least five known. `noise_evening_db` is the
loudest hour from 9pm to midnight, averaged by energy; it needs an app that sends the Watch's sound levels. Readings for a whole night (`BY_NIGHT`)
taken from 6pm on are the next morning's. `health_sleep_tag` tags by name. `home_assistant_clear_todo_list` always asks first.
`daily_jobs.due` catches up a weekly job for two days and a monthly one for seven, never one that hasn't run before; the week ahead done late
is still about the week it's in. Verified by `tests/test_round_eight.py` and `tests/test_sleep_tags.py`, the full suite and the six
fault modes. Not tried against real Apple Health readings or a real Home Assistant.
