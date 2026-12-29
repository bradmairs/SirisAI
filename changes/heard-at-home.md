kind: fix
- **Replies never start with "assistant".** The local model sometimes begins with its own role name. It was taken off whole replies, but not off ones that arrive word by word, so it was shown and read aloud.
- **A sleep tag is saved, not shown as code.** The model sometimes writes out what it means to do instead of doing it. More of the ways it writes that are now understood, including two at once, and one that can't be read is never shown or read aloud. "Tag last night with alcohol and late meal" and "add the sleep tag stressed" no longer need the model.
- **"What did I do at the gym on Friday?" finds a morning workout.** Those kept here were filed under the day before, as the phone sends UTC. One SirisOS doesn't have is now looked for here too.
- **"Which room is the warmest?" only counts rooms**, from the room each sensor is set to in Home Assistant, with one figure for each. Plugs, bulbs, TVs and the like are left out.
- **"What's coming out this week?" is answered from Sonarr and Radarr**, shows and films together, instead of by the model.
- **"How many seasons does Andor have?" is looked up** when the show isn't in your library. The model used to guess.
- **"Turn on the bad symbol" is the Bat Symbol**, and "is Tom home?" is Dom when nobody in the house is called Tom. A misheard name only answers a question; nothing is sent or done on it.
- What SirisAI isn't sure of ("not confirmed as a nickname for...") is no longer saved as something it learned.

## Milestone
**Done** -- Faults heard on the real house (NEXT_VERSION). `ollama._without_role` for streamed replies, `streaming.written_calls`, `gym_sessions._date`, `rooms._temperatures` by area, `instant._coming`, `films._title`, `misheard._person` and `jot._tags`. Verified with `tests/test_heard_at_home.py`, streaming through the real Ollama client in small pieces, against a pretend house.
