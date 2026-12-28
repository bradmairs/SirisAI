kind: feature

- **Who did that, and why.** "Why did the kitchen light come on?", "who turned off the heater?", "who opened the front door?". It checks its own log, then Home Assistant's: an automation and what set it off, a person, or (for a door) who got home at the time. A light worked at its own switch leaves no name, and it says so.
- **How it was then.** "What was on at 11 last night?", "how warm was the office at 6 am?", "was the front door open at 3?", "who was home at 9 last night?", "what lights were on last night?", "what changed in the last hour?", "was anyone in the kitchen overnight?". Up to ten days back.
- **The heating.** "Why is the office so cold?" compares it with the other rooms and outside, and looks at the windows and the heater. "How long will it take to heat the office to 21?" goes by how fast that heater really warmed the room lately. "Is the heater doing anything?" says what it's gained since it went on.
- **On until it's warm.** "Leave the heater on until the office is 21": it goes off at 21, or after 3 hours if it never gets there.
- **What was that notification?** The last thing it sent, word for word, and everything it sent today. If it sent nothing, it says the alert came from another app.
- **Power and Plex.** "Why is the power use so high today?" sets each device against its usual by this time of day. "Why is Plex buffering?" says whether the server is struggling to convert the film, or it's the Wi-Fi.
- "Did the bedtime automation run?" and "why didn't it?".
- "An hour ago" is right on the nights the clocks change too.
- "The heater" is no longer mistaken for the hot water.

## Milestone

**Done** -- What the house did, and why (NEXT_VERSION). `app/cortex/cause.py` finds what caused a change from the audit log (never one asked for the opposite, or that failed), Home Assistant's
logbook and who came or went; `back_then.py` reads times gone by and what was on, open, warm or moving then; `warming.py` learns each heater's rate from ten days of history and explains a cold or hot
room; `noticed.py` covers sent notifications (`app/notify/sent.py`), power against the usual (`energy.against_usual`) and Plex. The model gets the same through `home_why`, `home_then`, `home_warmth` and
`notifications_lately`, all hidden in guest mode. Heating answers need the heater and a temperature sensor in the same Home Assistant room. Verified in `tests/test_round_twentyseven.py` with a house whose
history and logbook are scripted, phrases compared before and after, the full suite, near midnight and the six fault modes. Not tried on a real Home Assistant.
