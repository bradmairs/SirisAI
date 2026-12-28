kind: feature

- **Your sleep tags now teach something.** Tags only you can tap (busy mind, stressed, sleep aid, blocked nose, headache and more) were kept but never compared with anything, because leaving one alone wasn't counted as "no". Now it is, on any morning you tapped a tag or rated your sleep, from the day the tag joined your list. One Apple Health fills in is never guessed at.
- **It only claims what stands clear of chance.** Before, a tag that made no difference could be listed as costing you sleep. In a simulation that happened with 37 to 52% of harmless tags over 6 weeks; now it's under 4%. The Health insights follow the same rule, so expect fewer of them, and better ones.
- **Ask about it:** "what affects my sleep?", "does alcohol affect my sleep?", "do I sleep better with my Sleepbuds?", "how often do I have a busy mind?", "when did I last wake with a headache?", "why did I sleep badly?". They're answered on your own machine, without the AI model.
- **It tells you when it learns something.** Once a week at most, the strongest new finding goes in your notices, each one once.
- **When it can't say yet, it says how many more nights it needs.**

## Milestone

**Done** -- What your sleep tags teach (NEXT_VERSION).
`sleep_tags.left_alone` counts a tag you could have tapped and didn't as "no",
so `app/health/sleep_factors.py` has evenings to compare with, and
`clear_of_chance` keeps out differences no bigger than nights vary anyway.
What's left is `unclear` or `waiting`. `app/health/tag_lessons.py` answers for
one tag, for last night, and tells each new finding once;
`app/cortex/tagged.py` takes the questions. Verified by
`tests/test_tag_lessons.py`, including random sleepers with and without a real
effect. Not tried on real tags.
