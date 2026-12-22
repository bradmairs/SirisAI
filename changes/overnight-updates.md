kind: feature

- SirisAI and SirisOS update themselves overnight, at 4 am after both apps' backups. If a new version doesn't start properly, both go back to the version before, and you're told why. Turn it on once with `make auto-update` in `deploy/`
- SirisOS updates on its own too: before, nothing noticed a new SirisOS unless SirisAI had one as well
- A version that was rolled back isn't tried again until there's a newer one, and an update missed overnight waits for the next night rather than restarting things in the day
- There's always a backup from the last 12 hours before an automatic update; one is made if not
- The updater and `make update` now work when SirisAI and SirisOS each run from their own folder. Before, both only worked for the two together from `deploy/`
- "Update by themselves" is in Settings: auto, notify or off
- An update cut off by the server restarting no longer stops every later one
- Two changes waiting for a version number each get their own, and the number is never written into a workflow file, which GitHub refuses

## Milestone
**Overnight updates** (NEXT_VERSION) -- the updater follows whichever compose folders the apps really run from, takes each app to its own release tag, checks the version and the page each serves, and rolls both back on any failure. Verified with stand-in git, docker and curl for both layouts; not yet run on the server.
