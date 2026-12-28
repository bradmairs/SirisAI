kind: feature

- **Look back at your sleep tags and change them.** Any evening in the last year can be opened and its tags changed (it was 60 days, and only through the day you were on). SirisOS shows them under Health, Sleep. By speaking: "tag Saturday night as alcohol", "take stressed off Tuesday night", "what tags did I have on Saturday?"
- **A later change counts everywhere.** That morning's readiness (here and in My SETSTRA), sleep factors, what a tag has taught you and "why did I sleep badly" read the tags afresh. The weekly sleep insights are kept, so they're worked out again straight after a change.
- The insights and "Drinks a week" in the health report went by logged drinks alone. They now go by your Alcohol tag too, as readiness already did: off means none, and on with no number counts as two.
- What you said about a tag can be taken back, so the evening goes by Apple Health again. Turning a tag off is a real "no".

## Milestone

**Done** -- Earlier sleep tags, and changing them (NEXT_VERSION). `GET /siris/hub/v1/health/tags/history` lists evenings with their tags and the night that followed; `PUT /health/tags` takes any evening in the last year, and null takes an answer back (`HealthService.forget`). `insights._nightly` and the report read the tags by the same rule as readiness (`logged.drinks`), and a change to a tag the insights use works them out again in the background. Verified by `tests/test_past_tags.py`: an edit 39 days back moves that morning's readiness and what My SETSTRA is sent, and back again; the list agrees with the evening itself over 20 nights; evenings kept under the old Sleepbuds tag keep their meaning.
