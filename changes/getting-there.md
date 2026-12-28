kind: feature
- **Getting anywhere.** "When should I leave to get to the airport by 5?", "what time will I get to Geelong if I leave at 3?", "how far is Ballarat?". It used to know only the places saved in Home Assistant. Any town works now, and so does a place you've told it: "the gym is in Geelong", "the airport is at 12 Airport Drive, Tullamarine". Ask about one it doesn't know and it asks where it is, then remembers. With "When to leave" set to waze, the time includes the traffic; otherwise it says it's a rough guess
- **What you've watched.** "Have I seen Dune?", "when did I last watch The Office?", "what episode am I up to in The Office?", "has Sam seen it?" by name, "what was I watching last night?" and "what haven't I finished?", from Tautulli's record. It says when something isn't in that record, not that you never saw it
- **Public holidays.** "When's the next public holiday?", "is Monday a public holiday?", "any public holidays in March?", "when's Labour Day?", for your own state, told from your time zone. Worked out on your server from a maintained calendar, so a model doesn't guess
- "Note to self: the ladder is at the back" and "note: …" are kept without the model
- With guest mode on, a guest can no longer ask what anyone has watched on Plex
- Going through a list: "yes" only ticks the thing you were just asked about, not the answer to something else in between or in another room. "Continue the list" picks it up again
- "The list" is Home Assistant's when it has one, unless you've used one of your own in the last five minutes
- Alerts waiting for your phone: over a long outage the ordinary ones make way for the pressing ones, and one that had buttons says where to answer it

## Milestone

**Done** -- Getting anywhere, what you've watched and public holidays (NEXT_VERSION). `app/household/places.py` keeps places with the `my_places` tool and finds towns with Open-Meteo, which gets the town's name only; `app/cortex/places.py` works out when to leave. `tautulli_watched` reads every play of one title (`plays_of` in `app/tautulli/client.py`). `app/planning/holidays.py` uses the `holidays` package, with the state from the time zone. Checked with tests of each part, pretend conversations, the full suite, a run near midnight and the fault modes. Not tried with a real Waze, Tautulli or town lookup.
