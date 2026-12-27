kind: fix

- Put right after a test on the real house, with its own lights, lists and Home Assistant.
- **A room isn't another light.** One desk lamp on was "2 lights on: Office Desk Light and Office" in "good night", "I'm heading out", "turn everything off" and "what lights are on?". Rooms and groups are no longer counted with the lights in them.
- **Lights on a smart plug or relay count.** A switch called "Balcony Lights" or "Xmas Tree" is in those lists, and "turn off all the lights" turns it off too.
- **"Make it a bit warmer" about a light** changes its colour. The model had turned the brightness up and said it was warmer. "A bit brighter" and "is it on?" work on the last light too.
- **"Turn on the AC"** means the AC, not the switches for its timer. "TV Lights", "the Christmas tree" (called Xmas Tree) and "a ten minute pasta timer" are understood, and "the TV" isn't the lights behind it.
- **"Add milk and eggs to the list" asked for approval,** and added nothing, once any list or calendar had been read: that text was held against every later command.
- **A machine that doesn't answer at all is given up on sooner:** the model after 5 seconds instead of 60, so "my model isn't answering" takes about 40 seconds instead of 90 (the search of your notes still waits for it). A model that's only stopped is reported at once.
- **Snoozing twice** moves the reminder instead of leaving two. "Undo that" brings the first one back.
- **The Today card comes at 7am when morning triage is turned off.** It never came at all.
- The weekly report was two cards. No more "today.." or "on hold?." in what's read out.
- The weekly chartership drafts failed when another note had a name like theirs.
