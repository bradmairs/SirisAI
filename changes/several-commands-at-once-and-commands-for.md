kind: feature

- **Several commands at once, and commands for later, without the model.** "Turn off the lounge lights and the TV", "turn the heater off in 30 minutes", "lights off at 11", "turn the fan on for 20 minutes". The answer says when it will happen. "What's planned?" lists them, "cancel the heater timer" or "undo that" stops one, and they survive a restart. If any part isn't understood the whole message goes to the model. Only things that need no OK can wait. TVs, speakers and heaters can now be turned on and off by quick command too.
- **Interrupt a spoken reply.** On the web page the speaker button becomes Stop, and Escape, typing or the microphone stops it too. Turn on "Talk over replies" and it goes quiet when you start speaking, then answers what you said; "stop" just stops. On the room speakers, "stop" after the wake word now ends the conversation instead of listening for more.
- **New models are compared by themselves,** once, overnight. With only one model installed, a card offers to download another to try. The checks page has "Copy the result". `SIRISAI_COMPARE_NEW_MODELS`.
- **Events from email.** Bookings and invitations become a card: "Dentist, Tue 3 Nov at 2:30 pm. Add it?" Nothing is added without a tap, the day and time must be written in the email, and email text only goes to your own model. `SIRISAI_EMAIL_EVENTS_MINUTES`.
- **When to leave.** "Leave by 8:45 am for Dentist: about 25 minutes' drive, 10 more than usual with the traffic." Off until you set `SIRISAI_LEAVE_BY=waze`, which uses Home Assistant's Waze Travel Time. Waze sees the zone you're in and the event's address.
- **Price watch.** "Tell me when this drops below $300", with a link. Checked daily from the price the shop publishes; one that blocks or doesn't publish it is said straight away.
- **Trial runs.** The approval for a new Home Assistant automation says how often it would have run in the past week, from Home Assistant's history. A new routine says how often it will run and which steps will stop for your OK. The web page shows approvals in plain words.
- Fixed: saying "undo that" taught SirisAI that undoing was the right answer to the request before it, which could skew which tool it picks. What it had learned that way is ignored.
- **One Today card.** Problems, clashes, events, bills, parcels, emails to answer, birthdays and reminders in one card, instead of a card each. "Show each one" brings the separate cards back. `SIRISAI_TODAY_CARD`.

## Milestone

**Done** -- Quicker commands, interrupting, and a tidier day (NEXT_VERSION).
Several quick commands in one sentence and commands for later (`app/cortex/later.py`), stopping or talking over a spoken reply, comparing new models overnight, events offered from email (`app/calendar/from_email.py`), when to leave through Home Assistant's Waze (`app/meetings/leave.py`, off until chosen), a daily price watch (`app/shopping/prices.py`), a trial run in the approval of a new automation or routine (`app/automations/trial.py`), and one Today card (`app/triage/today.py`).
Verified with new tests for each part, the full suite, the six fault modes, and the web page in a real browser with a recorded voice as its microphone. Not tried against a real Waze, a real shop or a real room speaker.
