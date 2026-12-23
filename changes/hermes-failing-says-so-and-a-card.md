kind: fix

- When Hermes can't do a task, SirisAI says so and why. A failed run used to come back looking like an answer, so a rebuild that never happened could be reported as done
- "Rebuild and restart" uses SirisAI's own updater when it's running (checked, and rolled back if it isn't healthy), and says when SirisAI is already on the newest version. Without the updater, Hermes still does it
- "Fix it" on a card about something else no longer offers to rebuild SirisAI
- A server that's on but turns SirisAI's login down says that, with what to do, in one quiet card. It used to say the server "isn't answering"
- "Test my services" gives Hermes a word to answer, instead of only checking it's there
- A failed approval is explained in plain words, without the web address
