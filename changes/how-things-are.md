kind: feature

- "Is anything wrong?", "any problems?", "is everything ok?" and "status report" now give one full answer. SirisAI looks at the internet, the server and its containers, your other servers, the services it uses, things in the house that aren't responding, the backups and the warnings in your inbox. Before, "any problems?" could say nothing needed you while a container was stopped.
- It names what's wrong first and what's fine after. Anything it couldn't check is said to be unchecked, not fine. If one container has stopped, it tells you what to say to restart it.
- "How was my day?", "how was yesterday?", "how did last week go?" and "weekly review" are answered straight away: your calendar, tasks ticked off, workouts, walks, steps, sleep and spending. A week is compared with the one before, and a week so far with the same days of last week.
- Asked on a Monday, "how was my week?" is the week that just ended. Spending is left out when your bank's list hasn't reached that day yet.
- "Pause the lounge TV" works when the TV has another name, such as Bravia, and so does "volume up in the kitchen".
- Also understood now: "how's the wifi?", "how's Sonarr?", "forecast", "did I go to the gym this week?", "is a parcel coming?", "what's the IP address of the NAS?", "turn off all the lights upstairs" and "set a timer for the pasta 9 minutes".
- "Did the backups run?" says so when no backups are set up to be checked.

## Milestone

**Done** -- One answer to "is anything wrong?", and how your day and week went (NEXT_VERSION). About 170 everyday phrases were run against a stand-in house to find what still went to the model or got a poor answer. `check_everything` (`app/upkeep/checkup.py`) runs its checks side by side with 12 seconds at most, and names any part that didn't answer. `look_back` (`app/planning/looking_back.py`) reads SirisOS, SirisAI's own health figures and the calendar; it's hidden from guests and never sent to a hosted model. Verified with tests for the wordings, a check that hangs, a stale bank list, Mondays and after midnight, and by running `look_back` against the real SirisOS backend.
