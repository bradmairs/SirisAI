kind: feature

- **"When this happens, do that":** "when Sam gets home, turn on the kitchen light", "turn off the heater when the hallway gets to 21", "tell me when the washing machine finishes", "if the garage door is open for 10 minutes, tell me". It happens once, waits up to a week, and is listed and cancelled with the things planned for later.
- "Every time" and "every night at 11" become a Home Assistant automation, after your OK. "At sunset" and "when it gets dark" work for one-off commands.
- "When I get home" is about the person picked in SirisOS.
- **What the house has been doing:** "when did the front door last open?", "what time did Sam get home?", "how long has the heater been on?", "how long was the TV on today?", "how cold did the bedroom get last night?".
- "Did I leave the heater on?" answers yes or no, and offers to turn it off.
- **Rooms:** "what's on in the lounge?" and "turn everything off in the bedroom" go by Home Assistant's own rooms. Plugs that aren't lights are left alone.
- "Lock up" locks whatever isn't locked, after your OK, and says what's still open.
- Two or three questions in one: "what's the weather and is the kitchen light on?".
- "What can you do?" lists what's set up, with things to say.

## Milestone

**Done** -- When this happens, do that (NEXT_VERSION). `app/cortex/whenever.py` waits for one thing in Home Assistant (a state, a number, "for N minutes") and does it once: the `when_happens` tool, looked at every 15 s by the `when` job, from the change in state, so already being home or Home Assistant restarting isn't it; history catches a door that opened and shut between two looks. An action more than 10 minutes late is left and said; anything needing an OK can't be set up; it stops after a week. "Every time" goes to `home_assistant_create_automation`, which asks. `app/cortex/house_history.py` adds up Home Assistant's history (the `home_history` tool, and everyday questions answered without the model), and does rooms from `areas()`. `instant.py` answers two or three known questions in one and "what can you do?". Verified by `tests/test_round_nine.py` with a pretend house, the full suite, and the fault sweep in all six modes; not yet against a real Home Assistant.
