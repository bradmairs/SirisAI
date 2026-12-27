kind: feature

- **Talk about what it just told you.** After "what's on tomorrow?", say "where's the first one?", "how long is it?", "who's in the design review?", "tell me about the second one", "move the last one to Friday at 10" or "cancel it". Moving and cancelling still wait for your OK. "It" is only used when it's plain which one you mean.
- **Your next meeting:** "where's my next meeting?", "how long is it?", "who's in it?", and the same for one by name ("where is the physio?").
- **Email, read out:** "read the first one", "read the next one", "read my latest email", "read the last email from Sam", "who are they from?". Long ones come in stretches: "read the rest". Quoted replies and signatures are left out.
- **Reply by voice:** "reply saying Thursday suits" saves a draft with exactly those words and says it back. Nothing is sent.
- **Reminders from anything:** "remind me about the second one tomorrow at 9", "remind me half an hour before it", "remind me before my next meeting". "Cancel the second one" works on your reminders, and "snooze that until 5" on one that's gone off.
- **Lists:** after the shopping list is read out, "tick off the milk", "mark the second one as done" or "I got the eggs".
- **Follow-ups on spending:** "what did I spend at Woolworths this month?", "what about last month?", "and at Bunnings?".
- **Around the house:** "how humid is it in the bathroom?", "which batteries are low?", "what's the battery on my phone?". And "how many days until Easter?".

## Milestone

**Done** -- The second one (NEXT_VERSION). `app/cortex/that.py` finds the last list this conversation was told about from the tool results already kept in it, in the order the answer named them, and picks "it", "the second one", "the one from Sam" or "the 3 o'clock". "It" is the one thing the latest answer named, never a guess between several, and is dropped once something else has been done; the list lasts ten minutes. The calendar, reminder, email and to-do commands take what it picks. What an email says is only read out: a test has one with orders in it, and nothing is done. Verified by `tests/test_round_sixteen.py`, 38 whole conversations, 524 everyday phrases compared before and after, the full suite, a run near midnight and the six fault modes; not yet tried with a real mailbox or calendar.
