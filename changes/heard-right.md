kind: feature

- **"No, I meant the lounge lamp."** Straight after a command, SirisAI now puts back what it did and does the right thing. So do "sorry, I meant on", "no, 50" after dimming, "no, oat milk" after the shopping list, "not the kitchen, the lounge" and "no, the kitchen" after music. "Wrong one" puts it back and asks which. "No, don't" just puts it back. You can change your mind halfway too: "turn off the kitchen light, no wait, the lounge lamp".
- **Misheard words are put right.** "Turn of the launch lamp", "set a time for ten minuets", "at milk to the shopping list" and "what's the whether tomorrow" now do what was meant. When a name only sounds a little like yours it asks: "Did you mean the Lounge Strip?" It never unlocks, opens or disarms anything on a guess.
- **It hears your names better.** SirisAI now tells your speech-to-text server the names of your rooms, devices, people and taught phrases, so it expects them. Only a server on your own network is told. `SIRISAI_STT_EXPECT_NAMES=false` turns it off.
- **Silence isn't words.** "Thanks for watching" and the like, which speech-to-text makes up when nobody spoke, are ignored.
- **More ways to say it:** "I need the kitchen light on", "make sure the kitchen light is off", "the living room lamp" when it's called the Lounge Lamp. "What did you hear?" reads back what it heard.
- **Fixed:** "no, 15" after a 10-minute timer made it run until 3 o'clock. It's 15 minutes now.
- "Undo that" now covers adding to a list. An undo that can't reach the device says so and can be tried again; from SirisOS it was an error.

## Milestone

**Done** -- Heard right (NEXT_VERSION). `app/cortex/corrected.py` reads a correction against the command just before it, undoes that through the
undo journal and runs the right one. `app/cortex/misheard.py` is looked at only when nothing else knew the message, just
before the model: it puts sound-alike words and names right, and what comes out has to be a command or question SirisAI
knows. `app/voice/hearing.py` gives Whisper the house's names as its prompt, read in the background, and drops what it
writes for silence. Verified with a pretend house and a pretend speech server through the whole turn, the full suite, a
run just before midnight and six fault modes; not yet with a real microphone.
