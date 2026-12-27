kind: feature

- **"Good night"** answers straight away: what's still on, what's unlocked or open, the first thing tomorrow, the weather and reminders, then "Shall I turn them off?" Say yes and it does exactly that. If you have your own Good Night scene or protocol, that's used as before.
- **"I'm heading out"** does the same for leaving, heaters included. It doesn't offer to turn things off while someone else is home.
- **"Anything I need to know?"**, "what did I miss?" and "is everything okay?" read out what needs you, and "dismiss the second one" works straight after.
- **When the model isn't answering, it says so,** and says what still works, instead of "LLM backend call failed." or "Sorry, I couldn't do that." For a question it quotes the closest of your notes.
- A yes only counts when it's plainly a yes. "Yes, but leave the kitchen on" goes to the model. An offer lasts five minutes, and only things that need no OK are offered.

## Milestone

**Done** -- Good night, heading out, and SirisAI without its model (NEXT_VERSION).
The bedtime, leaving and attention checks are answered without the model (`app/cortex/instant.py`), with an offer worked out by code and kept for a yes (`app/cortex/offer.py`). When the model is down it says so and what still works (`app/cortex/without_model.py`).
Verified with a made-up house in `tests/test_spoken_routines.py` and the full suite. Not tried on the real house.
