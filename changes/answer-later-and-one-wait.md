kind: feature
- **"Shall I answer it when it's back?"** When the model isn't answering and you've asked a question, SirisAI offers to answer it later. Say yes and it keeps the question for up to three hours, then sends the answer to your phone and adds it to the conversation. It can only look things up while doing that, never change anything. "What's planned?" lists it, and it can be cancelled
- **A stuck model costs less.** When the model takes a question and never answers, the next ones in the following five minutes wait 20 seconds, not the full time
- **One short wait for anything that hangs.** Plex, Tautulli, Radarr, Sonarr, Bazarr, Listenarr, Cleanuparr, Docker, Frigate, UniFi, the NAS, Obsidian, email and the weather now each get about seven seconds (email ten), once in a message. "When's the next episode?" could wait a minute with Radarr and Sonarr stuck. Then it says which one isn't answering, instead of handing the question to the model
- **Due dates that change.** "Actually my rego is due in May" replaces the old date, and offers to delete the old reminder. "I've renewed my rego" offers the same day next year, with a reminder. "What expires soon?" and "what's due this year?" list everything you've told it, with your renewals
- Someone else's due date is no longer given as yours, and "forget my rego date" works
- "Is anything playing on Plex?" is answered straight away, and there's a joke even when the model is down

## Milestone

**Done** -- Answers when the model is back, one short wait for anything that hangs, and due dates that change (NEXT_VERSION). `app/cortex/ask_again.py` keeps a question and asks it again, with reading only, once the model answers. `app/core/patience.py` is now used by every service's client and knows them by name. `app/llm/ollama.py` gives a stuck model less time. `app/cortex/due.py` replaces, renews and lists due dates. Checked with tests of each part, every service made to hang in turn, pretend conversations, the full suite, a run near midnight and the fault modes. Not tried with a real model that's stuck, or on a real speaker.
