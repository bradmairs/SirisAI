kind: feature

- **"Try again", "check again", "are you sure?"** SirisAI now looks the answer up again and says whether it's the same or different. Before, it went back over the conversation, repeated itself or changed a right answer because you doubted it.
- **"That's wrong", "that's not what I asked".** It goes back to your question and has to look somewhere else: the exact lookup that gave the wrong answer is blocked. After two more goes it stops guessing and says so.
- **"No, I asked about the bathroom"**, "no, I meant today" and, for a reminder or event it just made, "that's not right, I said 6pm".
- **When something went wrong**, "try again" does what you asked the first time, without you repeating it.
- **It learns your words.** If it couldn't do something and you say it another way that works, it asks "Next time you say that, shall I do that?" Say yes and it's remembered.
- **What it couldn't do:** ask "what couldn't you do this week?", or see the list on the Checks page, where you can write what each one should do. It's in the weekly report too. The list stays on your server for five weeks, and nothing is kept for guests or children.
- Your own phrases can now be up to 12 words long.

## Milestone

**Done** -- Another go (NEXT_VERSION). `app/cortex/second_go.py` finds the question before "try again" or "that's wrong" and works it out again: readings are read fresh and compared; the model gets the question itself back, with the wrong answer and what it came from, and `guards.refusal` turns down a lookup already made for it. Only home commands that do no harm twice are sent again. `app/learning/stumbles.py` keeps what it couldn't do or got wrong and offers to learn the words when another way of saying it worked (`teach_phrase`, app/cortex/taught.py); `GET/POST /siris/upkeep/stumbles` is the list on the Checks page. A second "that's wrong" is no longer learned as a request of its own. Verified by `tests/test_round_seventeen.py`, 18 whole conversations, 524 everyday phrases compared before and after, the page in a browser, the full suite, a run near midnight and the six fault modes; not yet tried with the real model.
