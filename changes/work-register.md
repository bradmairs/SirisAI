kind: feature
- **Drafts for your work register.** When a work decision, a piece of advice or a lesson comes up, SirisAI drafts an entry for the register in SirisOS, which asks you for what's missing.
- It notices them in chats that have gone quiet, the Friday debrief, work decisions you write down yourself, and the decisions in meeting minutes. Home and personal ones are left out.
- A draft holds only what was said or written, with where it came from. A missing detail is left missing.
- What you've completed or turned down isn't suggested again. The Decision Log works as before.
- Needs the register in SirisOS. On by default; `SIRISAI_WORK_REGISTER=false` turns it off.

## Milestone
**Done** -- Drafts for the work register SirisOS keeps (NEXT_VERSION). `app/register/notice.py` notices work decisions, advice and learnings, and `app/register/drafts.py` keeps them until SirisOS says what became of each, over `/siris/hub/v1/register/drafts` (`docs/work-register.md`). Every draft has a quote from the person's own words or the meeting's transcript, and details nobody said are left missing. Verified by `tests/test_work_register.py` with made-up chats, debriefs and minutes.
