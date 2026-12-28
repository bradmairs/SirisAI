kind: feature
- **Warnings come back when the trouble does.** Once a warning card had been closed, the same thing never got a card again: a second leak, a server going down a month later, a full disk. "Got it" on a leak could also stop its phone alert the next time. Now an answer holds for as long as that trouble lasts, and the next time is a new card (and a new alert for the house's own warnings). Something that comes and goes is still one card, and a suggestion you declined stays declined.
- **It counts how often things go wrong.** A card says "It's happened 3 times in the last 30 days", and the weekly summary names what needs a proper fix. Ask "what keeps going wrong?", "has that happened before?", "when did the server last go down?" or "how often is the freezer too warm?".
- **"What went wrong this week?" counts what has cleared up since.** It said "nothing" about a week when a server had been down twice.
- **"Later" means later.** A reboot or update you put off is suggested again after two weeks, and a failed service that's still down an hour after Restart is said again.
- **Low batteries:** a newly low one is a new card, even after "Got it" for the others.
- **Answers the model didn't finish:** if it stops partway, what it had said stays, with a line saying it isn't the whole answer.

## Milestone

**Done** -- Warnings that come back, and how often (NEXT_VERSION). `AttentionFeed.sync` notes when a card's trouble goes away (`gone_at`) and opens a new card for the next time; `app/hub/troubles.py` counts the times for the cards, the weekly summary and `app/cortex/lately.py`'s answers. Cards that closed before this version come back too, but counts start from the day it's installed. Verified with `tests/test_round_thirtynine.py`, the full suite, the near-midnight run and the six fault modes. Not tried at home.
