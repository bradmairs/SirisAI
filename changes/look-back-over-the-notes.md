kind: feature

- **"Brief me on Melrose East"**: one page from Siris with where it stands, the latest, decisions, people, what's open and lessons, each linked to its note
- **"What did I know about the GVW Dashboard in October?"**: what a note said on a past date, and what has changed since
- Once a week the daily question is a fact that has probably gone out of date, such as the car's kilometres. "Still right" leaves it for six months, and a new figure goes on the note
- When you mention someone whose note says very little, a card offers to add your sentence to it. Nothing is added without a tap
- In early January, "2026 in review" is written to Siris: what you decided and how it turned out, lessons, and what you finished and learned. No tasks
- The monthly test of the notes' backup is watched, and you hear about it only if it fails

## Milestone

Looking back over the notes (NEXT_VERSION, vault engine 3.85). `brain_brief` gives one page on a topic and `brain_past` what a note said on a past date and what changed since, from the vault's git history. Once a week the daily question is a fact the engine's `stale` thinks is out of date (`app/second_brain/asking.py`): "Still right" on the card, or "yes" typed on it, calls `still-true`, and anything else is saved to the note as he said it. When a chat goes quiet, `app/second_brain/people_notes.py` offers what he said about someone whose note says little, with no model and nothing written without a tap. `year_review` (January 2 to 14) writes "<year> in review" to `03-Resources/Year Reviews/`. Weekly and monthly reviews ask the engine for lessons, now that apps have lessons pages of their own; older engines still work. `watch.py` covers the monthly backup test. Verified by `tests/test_brain_lookback.py`.
