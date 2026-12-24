kind: feature

- Last night's tags beside How rested, filled in from Apple Health: awake over an hour, how many times you woke, slow to fall asleep, late to bed, awake early and little deep sleep
- The number of wake-ups that counts as a lot is learned from the mornings you felt less rested; it's 3 until there's enough to go on
- What's costing your sleep weighs them too, by how rested you felt and your readiness

## Milestone
Last night's tags (NEXT_VERSION). Brad: more Health tags for sleep and how rested he feels, such as awake for more than an hour, or a number of wake-ups that hurts his sleep. `auto_export.broken_sleep` keeps, for each night sent as stages, the times awake for 5 minutes or more (`sleep_wakeups`), the longest (`sleep_awake_longest_h`) and the minutes to fall asleep when time in bed was recorded (`sleep_latency_min`). Up for 2 to 4 hours counts as awake, though the night's hours stay as My SETSTRA has them. `sleep_tags.NIGHT` holds the six tags, against your usual times where that matters; they join a list that already exists, and go like any other when never used. `sleep_tags.often` learns how many wake-ups are a lot. The hub's tags have `night` on each and a line saying how broken the night was. Sleep factors weigh them by rested and readiness, not hours, with at most one among the clearest. Older nights have the time awake but not the wake-ups until the app sends its history again. Verified by tests with made-up nights: stages, a split night, a nap, an iPhone-only night, a kept list, the learned number and the factors.
