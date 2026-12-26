kind: feature

- **Alcohol counts in readiness.** The drinks you log, in SirisOS or Apple Health, take points off the next morning: 3 for each of the first two and 4 for each after, up to 20. What HRV and resting heart rate already lost comes out of that first, but at least half always counts. The Alcohol tag with no number counts as two drinks.
- **How rested you feel counts**: up to 10 points off when tired, up to 5 on when rested. Tired after drinks counts as one bad night, not two.
- **A logged symptom holds the score down.** Fever, vomiting, flu and the like: 40 at most that day and the next, then 60. A cold, cough or migraine: 60 at most for two days. A sore knee does nothing.
- **Three more parts:** your HRV over the week, how restful the night was (time awake, wake-ups, deep sleep), and how hard the last three days' training was instead of only yesterday's minutes.
- New weights: HRV 28% (was 35), HRV week 6%, resting heart rate 19% (20), sleep 25% (30), restful sleep 8%, vitals 7% (10), recent training 7% (5). A usual morning scores about as it did. Sleep debt works as before.
- **Every kept morning is scored again** by the new rule, this morning's included. Nothing you logged is changed.
- Fixed: a drink logged in SirisOS was ignored when Apple Health already had one that day. One after midnight counts for the evening before.
- A drink or a health note logged by mistake can be taken back.

## Milestone

**What you log counts in readiness** (NEXT_VERSION): `app/health/logged.py` puts drinks, how rested you feel and symptoms on top of the night's score whenever it's read, so a late log or one taken back changes it at once and the kept night doesn't move. My SETSTRA sends its night (`base`, `drop`) and reads the same logs (`GET /siris/hub/v1/health/readiness/logged`), so both show one number; mornings from an app older than the rule are worked out here until it's updated. Verified with 19 cases shared with My SETSTRA (`tests/data/readiness_cases.json`) and by scoring 2,900 made-up mornings by both rules: 0.5 points higher on average, 7 at most either way.
