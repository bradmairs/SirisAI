kind: feature
- **What's stuck?** Ask "what's stuck?" or "why isn't X downloaded yet?" and SirisAI says why in plain words: nobody is sharing it, there's nothing usable in it, it needs importing by hand. "Clear the stuck download" removes it and looks for another copy, after a yes.
- Downloads are called by their film or show, not the file name, and a whole season is one download. A long queue is read to the end.
- **Blocking a device from the Wi-Fi works.** It asked UniFi for something UniFi doesn't have, so it never did. Unblocking works too, and "what's blocked from the Wi-Fi?" lists them. The UniFi key has to belong to an admin who can make changes.
- **The NAS check works.** Drives, temperature and Hyper Backup were asked for under names the NAS doesn't have, and the daily backup check never signed in. "Did the NAS backup run?" is new, and "is the NAS OK?" also warns about bad sectors and worn-out drives. The password no longer goes in the address. The NAS account has to be an administrator.
- **Looking for missing subtitles works.** Bazarr said yes to a task it doesn't have. "What's missing subtitles?" is new.
- **Listenarr works**, and answers "what audiobooks are downloading?" and "do we have the audiobook of X?".
- "What has Cleanuparr removed this week?" is new.
- Episodes are on the day they come out here, not in America, and films show the date still to come.
- Someone on camera who was noticed a little late is no longer missed by the intruder check or the door, and nobody is announced long after they've gone.
- Cancelled calendar events are left out, and events with a length but no end have one.
- UniFi intrusion alerts are read on Network 11 as well.

## Milestone

**Done** -- What the services really answer (NEXT_VERSION). The clients for Bazarr, Listenarr, UniFi, Synology, Sonarr, Radarr, Frigate, Cleanuparr and CalDAV were checked against the services' own source or the libraries Home Assistant uses. Several had been written from guesses and tested against pretend services that said yes to anything, so they had never worked. New chat answers in `app/cortex/shelf.py`: stuck downloads and why, missing subtitles, audiobooks, what Cleanuparr did, blocked devices, NAS backups. Verified with `tests/real_services.py`, pretend services that have only the real ones' addresses, page sizes and errors, and with `tests/test_round_thirtyseven.py`; the weekly fault tests' stand-ins now answer the same way. Not tried against the real services at home.
