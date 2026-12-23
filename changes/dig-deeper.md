kind: feature

- Say "dig deeper" and SirisAI takes a hard question apart, looks each part up in your notes and gives a fuller answer.
- It works on your last question ("dig deeper"), or on one of its own ("dig deeper: why did the design change, and what did it cost?").
- It ends with the notes it used, and says which parts your notes had nothing on. Those lines are written by code, not the model.
- A fact is only used if it points at a note that was really read, and any figure in it is in that note.
- It takes longer than a normal answer, as it asks the model several short things in turn. After two minutes it stops starting new parts and says what it didn't get to.
- The same model as now, loaded the same way. No new settings.

## Milestone

**Done** -- Dig deeper (NEXT_VERSION). `app/second_brain/dig.py`: split into up to 4 parts, search (`lookup.search`) and read the best two notes of each in full, write down facts by note number, answer from those only, then the notes used and what wasn't found, written by code. Facts citing a note that wasn't shown, or with a figure that note doesn't have, are dropped. Hooked in as `Cortex._dig`, before quick commands; not for guests or children. Verified by `tests/test_dig_deeper.py`, with a stand-in model; not yet tried on the server's own model.
