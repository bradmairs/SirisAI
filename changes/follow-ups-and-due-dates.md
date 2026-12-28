kind: feature
- **Follow-up questions.** After "have I seen Dune?", ask "has Sam seen it?" or "when did I last watch it?". After a place: "how long would it take to get there?", "what's the weather there?". After a public holiday: "and the one after that?", "is that a long weekend?". Also "and the night before?" after your sleep, "is it warmer than the office?" after a room, "when will they be home?" after a person, and "what about the office one?" after a light
- **When things are due.** Say "my rego is due on 3 March" or "my passport expires on 12 June 2031" once. It remembers the date and offers a reminder. Ask "when's my rego due?" later and it looks in what you've told it, your tasks, reminders, bills and calendar
- **What you've said before.** "What did I say about the fence?", "did I mention the holiday house?": what you asked it to remember, then your own words, with the day
- **When Home Assistant hangs.** "Good night" could wait over a minute, because every question to it waited in turn. Now it waits about six seconds once, says Home Assistant isn't answering, and offers to do it when it's back. The same goes for SirisOS
- **The calendar can't get stuck.** The connection to the calendar account had no time limit, so a reply that never came held up every calendar question until a restart
- The weather in another town for a day by name ("what's the weather in Geelong on Saturday?"), "when's the next long weekend?", and "any plans for the weekend?"
- "When should I leave for the dentist?" says if something else is still on when it's time to go
- "What's on the camping list?" says so when there's no such list
- "Next time you say …, shall I do that?" is no longer asked about two different things, like the heater and then the TV

## Milestone

**Done** -- Follow-up questions, due dates, and no long waits when something hangs (NEXT_VERSION). `app/cortex/leaning.py` puts a question that leans on the last one as a whole question, and `app/cortex/carry_on.py` uses it only if SirisAI can answer it by itself. `app/cortex/due.py` keeps and finds due dates, and `app/cortex/told_before.py` finds what you've said about something. `app/core/patience.py` stops a turn waiting twice for a service that isn't answering; Home Assistant and SirisOS use it. Checked with tests of each part, pretend conversations, Home Assistant and SirisOS made to hang, the full suite, a run near midnight and the fault modes. Not tried on a real speaker, or with the real Home Assistant hanging.
