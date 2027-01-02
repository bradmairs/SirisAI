kind: fix
- **Meditation counts for your sleep tags from one minute.** Any meditation or mindful minutes in Apple Health now tick Mindful session, the same as SirisOS's meditation habit. It took five minutes before, and a shorter session counted as a no.
- The tag goes on your list as soon as Apple Health has a session, unless you turned it down. What you set by hand still wins.
- What helps or costs your sleep now compares evenings after meditating with days that had none.
- Two tests that worked out dates from the real clock no longer fail in the new year.

## Milestone
**Done** -- Meditation from Apple Health ticks the sleep tag from one minute (NEXT_VERSION). In `app/health/sleep_tags.py`: the limit matches SirisOS's habit, the tag joins a list already kept, and a day the Watch was worn with no session counts as one without for sleep factors. Verified in `tests/test_sleep_tags.py` with made-up days.
