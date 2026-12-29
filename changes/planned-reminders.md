kind: fix
- **"What's planned?" mentions your reminders** when they're all there is. It said nothing was planned with a reminder set for the morning.
- The junk messages from the microphone fault ("No, No, No, but, No, No") aren't learned from, if they were already in a conversation. They looked like being told an answer was wrong.

## Milestone
**Done** -- "What's planned?" with only reminders (NEXT_VERSION). `plans.said_now` adds SirisAI's own reminders when no house action is waiting, and `hearing.junk` keeps looping transcripts out of learning (`from_chat`, `observe.corrections`). Found by asking both apps together what each recent release added; verified with `tests/test_planned_reminders.py` and `tests/test_spoken_turns.py`.
