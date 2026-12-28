kind: feature
- **Compare any two times.** "Did I sleep better this week than last week?", "how did I sleep on Saturday compared to Sunday?", "compare November and December", "was last week better than the week before?", "how did I go this month?". It covers sleep, steps, resting heart rate, readiness, workouts, weight, power and, for this month, spending. "And my steps?" carries on from the last comparison.
- **Fair comparisons.** A day that isn't over is left out of daily averages, totals are held against the same point last month, and early in a week it takes the last 7 days against the 7 before. With only a few days to go on, it says so.
- **Patterns.** "Do I sleep better on weekends?", "what day do I walk the most?", "do I sleep worse on Sundays?", "which month did I sleep best?".
- **Looking back.** "What was my worst night this month?", "when did I last sleep more than 8 hours?", "what did I weigh in November?", "what time did I go to bed on Saturday?", "what time do I usually wake up on weekends?".
- **Sleep, tonight.** "Am I getting enough sleep?", "what's my sleep debt?", "what time should I go to bed?", "can I still have a coffee?".
- A night is now always named by the evening it began: "how did I sleep on Saturday?" means Saturday night, not the night that ended on Saturday morning.
- **In the kitchen:** "how many grams in 2 cups of flour?", "how many cups is 300 g of sugar?" and "start a 12 minute timer called pasta".
- **"Actually, no"** straight after something was done puts it back.
- **At the shops:** "what's left?" and "add chocolate" work during a trip and for a while after it, and "skip" after the last section no longer skips the song. "Bread and butter" goes on the list as two things.
- "How long until the dentist?", "who am I having lunch with?" and "how much is Netflix?" are answered. "What's next in my calendar?" leaves out what has already started.
- Yes, No and the other small buttons on SirisAI's page are bigger on a phone.

## Milestone
**Done** -- Comparing days, weeks and months (NEXT_VERSION). `app/cortex/compare.py` reads a question in parts, the times named and then what it's about, and leaves anything it doesn't fully understand to the model. It answers from the health, gym and power history already kept, so nothing health-related leaves the house, and guests are told nothing. Beside it: cups to grams (`app/cortex/sums.py`), named timers, "actually, no", a shopping trip that has just ended, and 44 px buttons on a phone. Verified with about 200 everyday phrases in a stand-in house, `tests/test_compare.py`, and the page at 320 px wide. Not tried on a real house yet.
