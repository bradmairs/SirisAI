kind: feature

- **It does what it says it did.** When the model answers "I've turned it off" but nothing ran, it's told so and does it. If it still can't, you get "I haven't done that" instead of a false "Done". The same goes for an action that came back with an error.
- **"Let me check that for you" is followed by checking.** That used to be the whole answer.
- **Fewer "I can't do that"s.** Before giving up, it's shown the tools it wasn't offered the first time.
- **Two things asked, two things looked up.** When the model asks for several lookups at once they all run. Only the first did before.
- **No more going round in circles.** The same lookup is never repeated up to five times: it answers from what it has, so those answers come sooner.
- **Times are right.** Home Assistant and the servers give times in UTC, which the model misread. It now sees them in your own time with the day in words ("Monday 7:00 am, tomorrow"), and a clock time in an answer is checked against the data like other numbers are.
- **The thing you asked about isn't cut off.** A long result keeps the rows that match your question, rather than whatever came first.
- A tool name the model gets slightly wrong is understood, and "the lamp was turned off at 10" no longer gets a note saying nothing was changed.
- Out loud, only the checked answer is spoken when it has to answer again.

## Milestone

**Done** -- It does what it says (NEXT_VERSION). The model's half of a turn made dependable. `app/cortex/reading.py` puts
times in the house's own time with the day in words, and keeps the rows of a long list that match the question.
`Cortex._do_it_now` (with `talk.claims`, `promises` and `gave_up`) catches a claim or promise with nothing behind it and
gives the model one more go with tools, its words held back until they're checked; a claim that's still empty becomes
"I haven't done that". The planner runs the lookups asked for together, stops on a repeated one, and takes a nearly
right tool name. `numbers.wrong_times` checks clock times. Verified with scripted models that misbehave in each of these
ways, on the page and by voice, the full suite, a run just before midnight and six fault modes; not yet with the real
model at home.
