kind: feature

- **Your health over time, answered straight away.** "How did I sleep this week?", "is my resting heart rate going up?", "am I sleeping better than last month?", "what's the most steps I've done in a day?", "how many days did I walk 10,000 steps this month?", "how much weight have I lost since July?". No model involved, so it's fast and the numbers are your own.
- **The gym.** "What did I do at the gym on Friday?", "what's my bench press max?", "how many workouts this month?", "what's my next workout?", "should I train today?".
- **Tasks and your week.** "What's overdue?", "what should I do first?", "what's due this week?" (tasks and bills together), "what meetings do I have this week?", "who am I meeting today?", "how much free time do I have today?", "when do I get paid?". It reads your tasks but can't change them, and now says so.
- **The servers.** "Is everything ok with the server?", "which containers are down?", "why is the server slow?", "how long has the server been up?", "how much memory is free?".
- **SirisAI itself.** "What version are you?", "what's new in you?", "which model are you using?", "are you working?", "how fast are you?".
- **The house.** "Which room is the warmest?", "is it warmer inside or outside?", "should I open the windows?", "how much power is the dryer using?", "which automations ran today?", "are any automations off?".
- **People.** "What do you know about Jo?" and "what is Jo allergic to?" answer from what you've told it.
- **"Pause for 5 minutes"** plays again by itself, and **"sleep timer 30 minutes"** pauses what's playing.
- "Which day is best for a walk this week?" compares the days, and "am I losing weight?" starts with yes or no.
- **Fixed:** a name made only of spaces crashed the "who has my drill" lookup, and "how windy is it?" was answered "Not really".

## Milestone

**Done** -- Your own figures, answered straight (NEXT_VERSION). Health trends, the gym, tasks, meetings, the servers, SirisAI itself, the
rooms and people are answered without the model (`app/cortex/trends.py`, `agenda.py`, `machines.py`, `rooms.py`), each from the same data the
tools give. SirisAI still only reads SirisOS's tasks. `system_info` now has `booted_at`, and the image carries the changelog. Verified with
`tests/test_round_twentythree.py`, a comparison of the answers to several hundred phrases before and after, the full suite, near midnight,
and the six fault modes. Not tried against the real servers, SirisOS, or a real speaker.
