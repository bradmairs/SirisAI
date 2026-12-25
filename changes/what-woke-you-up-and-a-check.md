kind: feature

- **What woke you up:** the times you were awake for 5 minutes or more, against the bedroom's temperature, noise and movement in Home Assistant (`GET /siris/hub/v1/health/woke`). It compares with your unbroken nights and the rest of the night, so a room that's always warm or noisy isn't blamed
- The bedroom's sensors are found by name, or you choose them. Each night is read once, the morning after, because Home Assistant only keeps about 10 days
- **A check-up for a plant** (`POST /siris/plants/check-up`): from a photo and how it's watered, how it looks, what's likely wrong, what to do, and whether to water it more or less
- **Safe shutdown in a power cut** (`POST /siris/servers/{name}/power-cut`): sets a Debian or Ubuntu server up to turn itself off before the UPS runs out, with a practice run that goes all the way to the shutdown command without turning anything off
- What's costing your sleep looks back a year for anything too rare to weigh over 6 weeks, and says so

## Milestone

**What woke you up, a check-up for your plants, and safe shutdown.** Wake-ups from the iPhone app are kept with their times and checked against the bedroom's sensors in Home Assistant (`app/health/woke.py`), and the vision model looks over a plant that seems unwell (`app/plants/identify.py`). Servers are set up to shut down with the UPS (`app/servers/power_cut.py`). Verified with made-up nights, a stand-in Home Assistant and a stand-in vision model; not yet with real sensors or a real plant. The shutdown scripts ran against a real `upsd` and `upsmon` with a stand-in UPS; not yet on Brad's servers.
