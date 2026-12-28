kind: feature
- Cook along, hands free. "How do I make pancakes?", "let's cook a lamb roast", "find me a recipe for banana bread" or "let's cook dinner" (tonight's meal plan) finds a recipe on the web and says what you'll need. Then "next", "go back", "say that again", "step 3", "how much flour?", "make it for 6", "halve it", "start the timer" (the time in the step you're on), "add the ingredients to my list" (without what's there or in the pantry), "another one" and "stop cooking".
- The amounts are the page's own, never a model's. A page that leaves them out, or whose amounts are broken, is passed over for another. Fahrenheit, ounces and pounds are said in Celsius and grams too. The last 30 recipes are kept, so making one again needs no web.
- A recipe that's been left alone goes quiet: after 90 minutes "next" is the music's again.
- Better everyday answers: "what should I wear today?", "does anything clash this week?", "I'm at the shops", "I'm leaving for work", "split 86 dollars between 4", "add 12.50 and 7.30", "the spare batteries are in the laundry cupboard", "I called mum" with "how long since I called mum?", and "book a haircut on Thursday at 3pm" (in your calendar; it says that part is all it can do).
- Failures that only reached the log now count: an error inside a background job shows in "is anything wrong?", the breakage watch and the weekly report, instead of the job looking fine.
- Leaving home, the Today card and the morning summary say when your calendar, email or the forecast couldn't be read, instead of sounding like an empty day.
- "Not now" to "Plex seems to have moved" is asked again after three days if it still isn't answering. Before, it was never mentioned again.

## Milestone

**Done** -- Cook along, and failures that only reached the log (NEXT_VERSION).

`app/household/recipe.py` reads the recipe a page holds for search engines (schema.org), `app/household/cooking.py` finds one, keeps it and steps through it, and `app/cortex/cooking.py` is the chat side, with a `cook` tool for the model. Verified against 1,170 saved pages from several hundred recipe sites (936 of the 1,000 with recipe data read), by whole pretend cooking conversations, and by `tests/test_round_forty.py`. `app/core/scheduler.py` now takes errors logged inside a job as that job's own.
