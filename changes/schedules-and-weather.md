kind: feature

- **Schedules by voice.** More ways to set one up: "turn the heater on at 6am on weekdays", "on Mondays and Thursdays at 7pm", "half an hour before sunset every day", "always turn off the TV at midnight". SirisAI still asks before making one.
- **Look after a schedule.** "Pause the porch light schedule", "resume the porch light schedule", "skip the heater tomorrow", "don't turn the porch light on tonight", "change the heater schedule to 6:30". Only the ones SirisAI made are touched, and "undo" puts any of it back.
- A skipped day always ends: the schedule is switched back on afterwards, and SirisAI keeps trying until Home Assistant has done it, even if either was off at the time.
- **Told something at a set time.** "Tell me the weather every weekday at 7am", "every night at 9 tell me what's on tomorrow", "let me know every day at 5pm if the garage door is open" (it only tells you if it is). "Stop telling me the weather" ends it. Weather, calendar and home only, because it arrives as a notification.
- **Weather that answers the question**, from the hour-by-hour forecast and without the model: "what time will it rain?", "when will it stop?", "will it rain this afternoon?", "should I hang the washing out?", "should I bring the washing in?", "is it a good day to mow the lawn?", "will it be cold tonight?", "what's the hottest day this week?", "is it colder than yesterday?", "do I need sunscreen?", "what will the temperature be at 3pm?".
- **The weather somewhere else.** "What's the weather in Sydney?" gave the weather at home. It now looks the town up (Open-Meteo, the same free service; it's sent the town's name).
- "When am I free tomorrow?" reads out the gaps. "Did I lock the front door?" and "did I close the garage?" are answered straight away. "Set a timer for the pasta for 9 minutes" works in that order too.
- In guest mode, what's planned at home is no longer read out or changed by voice, as the list in SirisOS already did.

## Milestone

**Done** -- Schedules you can pause, skip and move, and weather that answers the question (NEXT_VERSION).

`app/cortex/schedules.py` reads the other ways of saying a standing time (lists of days, before and after sunset) into the same Home Assistant automations as before, and adds two tools: `schedule_change` (pause, resume, skip, unskip; reversible, and only for automations SirisAI made) and `schedule_move`, which needs an OK like making one. A skip is kept as state with its start and end, checked every 30 seconds, and is only dropped once Home Assistant has taken the change; one near midnight is switched six hours either side, and pausing or starting it by hand wins. A repeating reminder can hold a question, which is answered when it's due. `app/cortex/outside.py` answers eleven kinds of weather question from two new read-only tools, `weather_hours` and `weather_elsewhere`.

Verified with tests for each kind of question on made-up hours, schedules through a pretend Home Assistant (including it being away when a skipped day ends), the 524-phrase comparison with the version before, and the fault runs. Not yet tried against a real Home Assistant: skipping a day and moving a schedule.
