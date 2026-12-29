kind: fix
- **Talking to SirisAI works again after the first message.** From the second message on, what you said came back as "May, May, May, May" or "No, No, No", and was answered. Since 4.99.0 the speech service has been given a list of your rooms, devices and people so it hears the names right. The small, fast speech model used here (a distilled Whisper) can't take one, and carried on from the list instead of listening. The first message was fine because the list is read in the background and wasn't ready yet. That kind of model now gets only the sound.
- With any other speech model, an answer that goes round in circles is asked for once more without the list, and the list isn't sent again.
- A transcript that's one word or phrase over and over, or a scrap like "This,", counts as nothing heard. It isn't answered, acted on or kept.
- A recording with no sound in it isn't sent to be written down, as the model makes words up for silence.

## Milestone
**Done** -- Talking for many turns in a row (NEXT_VERSION). `hearing.takes_names`, `hearing.looping` and `hearing.silent`, used by the speech client. Verified with `tests/test_spoken_turns.py`: six spoken turns in one conversation, with real WAV recordings, through the real endpoint and speech client to a stand-in server that repeats itself when given names, as the real one did. The same test fails on 4.137.0 with the same junk.
