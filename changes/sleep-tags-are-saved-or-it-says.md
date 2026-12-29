kind: fix

- **More than one sleep tag goes on any night.** "Tag Sunday night with late meal and stressed" said it was done when neither was saved. It worked for last night only.
- **"Take alcohol off last night" takes it off last night.** It went to the model, which took it off the night before. "Untag last night as alcohol" works too.
- **When something fails, it isn't called done.** If the only change it tried didn't work, the reply has to say so, however you asked. Before, only wording like "turn on" or "delete" was checked.
- **An early workout is on the right day.** A morning session was said to be the day before ("yesterday" for today's, "Friday" for Saturday's), as the workout in full only gives its start time in UTC. "What was my last gym workout?" no longer needs the model, which picked the one before.
- **"How many seasons of Andor are there?" is about the show.** Radarr has a film of the same name, and films were looked up first. Now it's the show when you ask about seasons, and otherwise the one most people have rated.

## Milestone
**Done** -- Sleep tags, gym days and Andor (NEXT_VERSION). `sleep_tags.several` for the tool and the quick commands, `jot._TAG_OFF`, `talk.owns_up` in the check on what was claimed, the day carried over in `gym_sessions.detail`, and `kind` in `title_facts.look`. Verified with `tests/test_done_means_tagged.py`, and with the real model, Sonarr, Radarr and workouts in a separate copy where nothing outside could be changed.
