kind: fix
- **The register gets decisions, and reviews and checks.** A review SirisAI hears about in a chat is drafted with what was reviewed, who by and what came of it, when you said so.
- **Work learnings and advice go to your Siris notes** instead of the register: on the project's note when it's about one, otherwise a note in Work. Each is saved once.
- Any learnings or advice 4.138.0 drafted for the register are dropped from its drafts.

## Milestone
**Done** -- The register takes decisions and reviews; learnings and advice go to the notes (NEXT_VERSION). `app/register/notice.py` drafts the two kinds, and `app/learning/from_chat.py` files what was learned or advised on a job under Work. Verified by `tests/test_work_register.py`.
