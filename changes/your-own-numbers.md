kind: feature

- **Your own numbers, straight from the source.** "What did I spend on fuel last month?", "what's left in groceries?", "what subscriptions do I have?", "how are my goals going?", "what's my plan today?", "what did I do last Saturday?" and "how far have I walked this month?" are answered from SirisOS without the model, so the figure said is the figure kept. If your bank file is out of date it says so.
- **Log your health by voice.** "I had a coffee", "log 500 ml of water", "I weigh 82.5", "mood 4", "I took my vitamins", "log a headache". The day's total is read back, and "how much water have I had?" answers. "Undo that" takes water, caffeine or drinks back.
- **When did I last…?** Say "I changed the water filter" (or "…on Saturday", "…3 weeks ago") and SirisAI keeps the day. "When did I last change the water filter?" answers, with how often you usually do it after three times. "What jobs are overdue?" lists what has gone longer than usual. It never nags. Shops, walks and dinners are found in SirisOS, and people in your calendar.
- **Also without the model now:** the headlines, "is Dune on Plex?", "is the dishwasher under warranty?", "when did we buy the TV?", "my running shoes arrived", "track parcel …", "what's my weight?", "how's my resting heart rate?", "what did you do today?".
- **Fixed:** guests and children could ask about your spending and goals. Those are now hidden from them, as your health and calendar already were.
- Money answers and what you log about your health stay out of any conversation a hosted model could read later.

## Milestone

**Done** -- Your own numbers without the model (NEXT_VERSION). `app/cortex/mine.py` answers spending, budget, subscriptions, goals, plan, day and walks from SirisOS's facts, and health totals, warranties, headlines and Plex titles from their own tools; it also turns "I had a coffee" and "I changed the water filter" into one tool call. `app/household/done_log.py` keeps when jobs were done, with the usual gap from three times on. A word is only counted as found in SirisOS when it's a whole word. `sirisos_facts` joined the personal tools hidden from guests. Verified by `tests/test_round_fifteen.py`, about 480 everyday phrases compared before and after, the full suite, a run near midnight and the six fault modes; not yet tried against the real SirisOS and Apple Health data.
