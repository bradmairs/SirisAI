kind: fix

- **The Sleepbuds tag is now "No sleepbuds"**, for the nights you go without, since you wear them most nights.
- **Earlier nights keep their meaning.** One tagged Sleepbuds reads as a night with them in, and one where you'd switched the tag off reads as a night without. A night you never tagged before this change still counts as neither.
- **From now on, a night you leave untagged counts as one with them in**, as long as you tagged something else or rated your sleep that morning. That's what the nights without are compared against.
- **By saying it:** "I didn't wear my Sleepbuds last night" and "I forgot my Sleepbuds" set the tag. "I wore my Sleepbuds last night" records that you had them in.

## Milestone

**Done** -- "No sleepbuds" instead of Sleepbuds (NEXT_VERSION).
`app/health/sleep_tags.py` reads what was kept under the old name the other
way round (`yours`) and rewrites nothing; `left_alone` counts an untagged
night as one with them in only from the day the tag joined the list.
Verified by `tests/test_sleep_tags.py`. Not tried in a real house.
