kind: feature
- **Your own lists in SirisOS.** A packing list or camping checklist shows under Tasks, Your lists (with SirisOS 12.100.0). Tick, add, take off, untick all, make and delete there; it's the same list SirisAI goes through out loud, and ticking on a phone doesn't lose the place on a speaker
- **When to leave, for what's in your calendar.** "When do I need to leave?", "when do we need to leave for the dentist?", "how long until I need to leave?". It works out the drive to the event's street address, to a place you've told it ("the dentist is in Geelong") or to the town its location ends with, from wherever you are. It used to need Waze and a street address; without Waze it now gives a guess from the distance, and says so
- The "Leave by" alert also covers events whose location is a place you've told it
- **Faster.** One sentence could read the state of the whole house from Home Assistant up to 18 times. It's read once for a turn now, and again as soon as something is changed
- **Guest mode, gone through tool by tool.** A guest can no longer ask for the weekly review, waiting notifications, what SirisAI did for you, price watches, career notes, errands or what's playing on Plex, or look up where anyone is through Home Assistant
- Places: with two towns of one name, it says which it used, and "Newcastle in England" picks. Someone else's "the office" no longer replaces yours. Towns are looked up once a day, without needing the weather set up, and it says so when the lookup is down
- "How do you spell necessary?" is spelled out letter by letter on a speaker

## Milestone

**Done** -- Your own lists in SirisOS, when to leave for calendar events, and quicker answers (NEXT_VERSION). The hub's `GET /siris/hub/v1/lists` adds `own` and `can_restore`, with `/lists/own` routes to change them. `for_event` in `app/household/places.py` finds where an event is and `getting_there.trip` takes it from there. `one_reading` in `app/home_assistant/client.py` keeps Home Assistant's states for up to three seconds within one turn. `withhold` in `app/core/guest.py` leaves people out of what Home Assistant tells a guest. Checked with tests of each part, the real SirisOS against the real SirisAI for the lists, pretend conversations, the full suite, a run near midnight and the fault modes. Not tried on a real speaker, or with a real Waze or town lookup.
