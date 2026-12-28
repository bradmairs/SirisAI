kind: feature

- **Jarvis is back in every reply.** Most everyday requests are answered with fixed wording, which is quick but had lost the personality: only the model had it. Those replies now have his manner too: "Done, sir. The Lounge Lamp is off.", "I'm afraid I couldn't find that, sir.", "Certainly, sir. 10 minutes, until 5:26 pm.", with a dry remark now and then. It's plain text work, so it's as quick as before.
- The facts are left word for word: names, numbers, times and quoted text aren't touched, an email read aloud is read as it was written, and there's never a remark over bad news.
- **Change it by asking:** "bring Jarvis back", "talk plainly", "call me Alex", "stop calling me sir". "Undo that" puts it back, and the Settings page shows the same two settings.
- Only the owner is "sir": a child, a guest, or a voice it knows as someone else gets the same manner without it.
- A notification read out at home starts with "Pardon the interruption, sir."
- The plain personality is unchanged.

## Milestone

**Done** -- Jarvis in the replies that don't come from the model
(NEXT_VERSION). `app/cortex/voiced.py` gives a fixed reply its manner just
before it's kept and sent: one "sir" where a person would put it, a turn of
openings so the same one doesn't come twice running, "I'm afraid" for bad
news, and a remark at most every fourth reply after good news only. No model
is called. `voiced.plain` gives back the plain words to the parts that read an
answer again (short follow-ups, "try again"), and `Instant.as_is` leaves
someone else's words alone. `app/cortex/manner.py` and the `set_manner` tool
change the personality by asking, through the Settings page's own store.
Verified by `tests/test_voiced.py`, by running the round tests a second time
with every kept answer in his manner (which found "sir" being added to an
email read aloud, now fixed), and by pretend chats. Not tried in a real house
or through a real speaker.
