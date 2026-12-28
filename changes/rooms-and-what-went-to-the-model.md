kind: feature

- **What still goes to the model.** The checks page now lists the things you said that SirisAI couldn't answer straight away, the ones you waited for longest first, with a button to copy the list. Paste it into a chat with Claude and those can be made instant. It stays on this machine, for five weeks. Or ask "what was slow this week?".
- **Empty rooms.** "Turn off the lights in empty rooms", "is anyone upstairs?", "which rooms are empty?", by your motion and presence sensors. A room is empty after 15 minutes with no movement and nothing playing. Rooms without a sensor are left alone, and named.
- **Before and after things.** "Turn on the heater 30 minutes before I wake up", "turn on the kitchen light when my alarm goes off", "turn off the hall light an hour after sunset", "wake me an hour before my first meeting", "wake me up 30 minutes earlier tomorrow".
- **More to wait for.** "Turn the heater on if it gets below 15 tonight", "tell me if it starts raining", "remind me to call mum when I leave work", "remind me to take the washing out when it finishes".
- **Bills you've paid.** "I paid the power bill" takes it off the list and closes its card. "Did I pay the power bill?", "which bills are unpaid?". It can't pay anything itself.
- **The shopping.** "I got the milk and eggs" ticks them off, when they're on the list.
- "Turn off everything upstairs" and "what's on upstairs?" now use the floors set in Home Assistant, rather than names. "It's too dark in here" asks which room when some lights are already on.
- "What can you control in the study?", "how busy is tomorrow?", "turn off notifications for an hour" and "turn the lamp on at 30% at 8 pm" are understood too.

## Milestone

**Done** -- Rooms in use, before the alarm, and what went to the model (NEXT_VERSION). SirisAI keeps a list, on the machine only, of the short questions the
model had to answer (`app/learning/to_model.py`, on `/checks`), so real use decides what's made instant next. Rooms are read from motion and presence
sensors (`app/cortex/spaces.py`), times are worked out from the alarm, the sun or the calendar (`anchored.py`), `when_happens` can stop waiting at a set
time, and the new `bill_paid` tool marks a bill found in email as paid. Verified with `tests/test_round_twentyfive.py`, the checks page in a browser at
two sizes, several hundred phrases compared before and after, the full suite, near midnight, and the six fault modes. Not tried with real sensors.
