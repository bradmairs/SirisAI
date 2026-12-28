kind: feature

- **More of a conversation stays quick.** After a light: "no, just the kitchen", "the kitchen too", "half", "full brightness", and "no, I meant the office" after a short one like "too bright". After a timer: "and another for 5 minutes for the eggs", "how long on the oven?". After spending: "on what?", "and groceries?". After emails: "anything else?", "the important ones". After a meeting: "when does it finish?", "who's going?", "how long will it take to get there?". After steps or sleep: "is that normal?".
- **"Delete it" after your reminders are read out asks which one**, instead of leaving it to the model.
- **New things to ask:** "hello", "how are you?", "what did I do today?", "plan my day", "what have I got scheduled?", "read my emails", "what did I spend my money on this week?", "when is sunset tomorrow?", "which containers are running?", "book lunch with Sam on Saturday at 12" (it goes in your calendar).
- **Fixed:** "how long on the oven?" with only a pasta timer going gave the pasta's time as if it were the oven's; "when does it finish?" after a meeting talked about the rain; "cancel both timers" with three going cancelled all three; a meeting earlier today couldn't be found by name; a door with no lock went to the model, which could guess; "and another for 9 minutes" could snooze the last reminder instead of starting a timer.

## Milestone

**Done** -- More that follows on, and answers about the right thing
(NEXT_VERSION). `app/cortex/carry_on.py` knows more short follow-ups, and
what "a bit dimmer" came to is kept however it was understood, so the next
message can lean on it. `carry_on.asked_first` settles "when does it
finish?" before the weather sees it. `change._which_of_them` asks which
reminder, by name and time. Greetings are answered without the model.
Verified by `tests/test_round_thirtyfour.py` and by about 60 pretend chats
through the whole reply path. Not tried in a real house.
