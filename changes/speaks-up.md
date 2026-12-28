kind: feature
- **It speaks up about downloads and the NAS by itself.** A download that has been stuck for three hours becomes one card, with a button to remove it and look for another copy. More than three at once is one card, because that's one cause. The NAS is looked at every three hours: a drive that's failing or wearing out, a volume over 90% full or not healthy, and running too hot. Cards go away when the trouble does, and "Got it" means that download isn't raised again. Both are in "is anything wrong?", "check everything" and the briefing.
- **No more repeated urgent alerts.** The security check runs every six hours and sent the same failed backup as urgent each time. Now it's once a day.
- **Your own Home Assistant scripts and automations, by name.** "Run the goodnight script", "trigger the porch automation", "turn off the hall motion automation", "what scripts do I have?".
- **Home Assistant's reasons.** When it refuses, its own reason is passed on ("Accepted range is 7 to 35"). A long script or automation is no longer called a failure because it took more than ten seconds.
- **Web search says when it couldn't search**, instead of "nothing found", and uses SearXNG's direct answers.
- **A model that stops partway** (out of memory, say) is no longer an empty answer: another machine is tried if nothing had been said, and otherwise it says so.
- **Parcels:** a number 17TRACK won't take is said at once, the carrier has its name, and more than 40 parcels work.
- **Weather** has words for freezing rain and snow showers, and a notification never has more buttons than ntfy accepts.

## Milestone

**Done** -- It speaks up by itself about downloads and the NAS (NEXT_VERSION). `app/homelab/trouble.py` looks every half hour at the Radarr and Sonarr queues and every three hours at the NAS, and keeps the cards in step; `app/cortex/scripts.py` runs, stops and switches Home Assistant's own scripts and automations by name. The Home Assistant, SearXNG and Ollama clients were read against those projects' own source, and ntfy against its docs and source; 17TRACK's documentation couldn't be reached, so that part is from memory and written to cope with being wrong. Verified with `tests/test_round_thirtyeight.py`, the full suite, the near-midnight run and the six fault modes. Not tried on the real services.
