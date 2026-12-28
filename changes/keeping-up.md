kind: feature

- SirisAI keeps up with a conversation much better. Short messages that lean on what was just said are worked out without the AI model. Most of these used to go to the model, and a few did the wrong thing.
- **Lights, speakers and fans:** after "turn on the lounge lamp" you can say "too bright", "a bit more", "less", "40%", "warm white", "off", or "for 20 minutes". After "play some jazz in the kitchen", "turn it up" and "too loud" are about that speaker.
- **Lists and tasks:** "add milk to the shopping list", then "and eggs", then "take off the eggs". After "add a task to call the plumber", "and book the dentist" adds another.
- **Timers and plans:** after "set a timer for 5 minutes", "actually 10" and "stop it" change or cancel that timer. "Stop it" used to stop the music. "Turn it off in 20 minutes" can become "make that 30 minutes" or "actually don't".
- **Questions:** "and the weekend?", "and the day after?", "what about groceries?", "what's my average?", "what about inside?", "how long will it take to get there?" and "plus 20" carry on from the answer before.
- "Restart it", "do it" or "yes" does what SirisAI has just suggested, and "did it work?" checks. Anything that needs your OK still asks.
- "Remind me the day before Jo's birthday" and "remind me the day before the power bill's due" work.
- "Undo that" no longer skips past something it can't undo and quietly undoes an older change. It says so, and tells you what came before.
- "Undo that" also puts back the volume, a paused or muted speaker, and things ticked off or cleared from a list.
- "Set the volume in the living room to 30%" works.

## Milestone

**Done** -- Keeping up with a conversation (NEXT_VERSION). About 60 pretend conversations, over 230 messages, were run through the whole reply path to see what a second, third and fourth message came to. `app/cortex/carry_on.py` puts a short message as the whole request it stands for, using what was said, what ran and what was answered in the last ten minutes, and remembers it so the next one can lean on it in turn. It only acts when that whole request is one SirisAI already knows; otherwise the model gets the message, as before. `app/core/undo.py` now notes actions it can't reverse. Verified with conversation tests through the full reply path, and with checks that the same words mean nothing without something to lean on.
