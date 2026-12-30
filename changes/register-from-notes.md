kind: feature
- **Decisions and advice in your Siris notes go to the work register.** SirisAI reads your Work and People notes and the Decision Log, and drafts what it finds, with the project, person, company and date when the note says so. SirisOS asks you for the rest on Home.
- New and changed notes are picked up once you've left them alone for half an hour. The first read brings in what's there already.
- **Advice is drafted for the register again**, from chats too. New learnings still go to your notes.
- The same thing in two notes, or already drafted, completed or turned down, comes up once. Pages Siris writes from other notes and general guidance are left out.

## Milestone
**Done** -- The work register reads the Siris notes (NEXT_VERSION). `app/register/from_notes.py` finds plainly worded decisions and advice in the notes, with no model involved, so each draft is the note's own words and names its note. Verified by `tests/test_register_from_notes.py` with made-up notes.
