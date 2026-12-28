kind: feature

- Habit suggestions work. They had never had more than one day to look at: asked for "the last two weeks" without an end, Home Assistant answers with one day. The weekly look also never came round on a server that restarts for its nightly update. Both are fixed, for every job that's hours or days apart, including the weekly container image scan.
- Habits are found properly: four weeks of what's been switched are kept, things switched together are one suggestion, chance is ruled out, and a bulb reconnecting, an automation or SirisAI's own doing isn't taken for you. Two new ones a week at most.
- "What habits have you noticed?" and "what could you automate for me?", then "automate the first one" or "forget the second one". Setting one up still asks first.
- "What have you learned?" says what it has learned by itself and how much it had to go by. If something that should be learning has nothing to go by, the weekly report says so.
- Each day's power use is kept. The weekly energy report compared a week with about three days, so it could say "130% more"; it now compares only with a week it has. "What does each device cost" called ten days thirty, so a month came to about a third of the real cost.
- A warm bedroom and a late TV are weighed against your sleep over months, not the days Home Assistant remembers, and a night with no readings no longer counts as a cool room with the TV off. The bedroom sensor and TVs are found by themselves.
- A light SirisAI turned on by itself that you turn off at the switch now counts as you not wanting it.
- "Your sleep is up on the month before", a new sleep target, and "readiness is the better guide" are only said when they're more than chance.

## Milestone

**Done** -- What it learns by itself, put right (NEXT_VERSION). Home
Assistant gives one day when it's asked for "since" with no end, and forgets
after ten; long timers were counted from startup. So habits
(`app/anticipation/habits.py`) never fired, and the house's part of sleep
insights and the energy comparisons went by too little. `end_time` is always
sent, timers an hour or more apart are kept through restarts
(`scheduler:last_ran`), and SirisAI keeps its own days: what was switched
(`habits:seen`), power (`app/household/energy_days.py`) and the bedroom at
night. `app/learning/learners.py` says what each learner had to go by, for
"what have you learned?" and the weekly report. *Verified by* tests against
a pretend Home Assistant that answers like the real one (`tests/real_ha.py`),
300 pretend lamps switched at random (at most 2% taken for habits), and the
fault modes; not yet on a real house's history.
