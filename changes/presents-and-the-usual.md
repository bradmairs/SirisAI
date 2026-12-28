kind: feature
- Presents: say "gift idea for Jo: a cookbook" and it's kept, comes up when you ask "what can I get Jo?" and on the card before their birthday. "I gave Jo a scarf for Christmas" is kept too, so "what did I give Jo last year?" has an answer. Nobody else in the house is told
- The usual shopping: SirisAI learns how often you buy things from what's ticked off your shopping list. After three times it can answer "what am I running low on?", "what do I usually buy?" and "when did I last buy milk?", and "add the usual to the shopping list" adds what's due. Nothing is added by itself
- The web page has Yes and No buttons under a "Shall I…?" question
- "Any container updates?" asks about every container at once, so it's three times quicker or more, and "How's everything?" no longer waits for each hanging service in turn: nine seconds at most
- Fixed: "add the usual to the shopping list" put an item called "usual" on it
- Fixed: a question kept for when the model is back lost what came before it ("is it any good?"), and two people asking the same thing lost one of them

## Milestone

**Done** -- Presents, the usual shopping, and several things asked at once (NEXT_VERSION). `app/people/gifts.py` keeps ideas and what was given with the `people_gifts` tool, each person's own only. `app/household/usuals.py` looks at the shopping list every quarter of an hour and works out from what's gone or ticked off how often each thing is bought (`shopping_usuals`); a list that's away, reworded or put straight back isn't a purchase. `app/cortex/presents.py` reads both without the model and offers to add what's due. `app/core/together.py` runs several reads at once in the turn's context, in order; the container update check and the services check use it. `ask_again` keeps the two messages before a question that leans on them, asks with them, and then keeps the answer out of the push. The page's Yes and No buttons were checked in a real browser with no model connected, and "yes" out loud through the voice turn.
