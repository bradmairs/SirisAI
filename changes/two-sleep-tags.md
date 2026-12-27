kind: fix

- Two more sleep tags: **Sleepbuds** and **Woke with headache**. They show straight away on the sleep page in SirisOS, and SirisAI learns whether each goes with better or worse sleep, like the rest.
- You can say them too: "I wore my Sleepbuds last night", "I woke up with a headache".

## Milestone

**Done** -- Sleep tags for Sleepbuds and waking with a headache (NEXT_VERSION). In `app/health/sleep_tags.py`. Sleepbuds
counts as something done that evening, so the hours slept after it are weighed; the headache belongs to the night. Both
join lists people already have. Verified with `tests/test_sleep_tags.py`.
