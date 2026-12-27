kind: feature

- **Phones.** "Find my phone" rings it, even on silent. "Tell Sam I'm running late" shows a message on Sam's phone: it's read back and waits for your OK first. "What's the battery on my phone?" and "is my phone charging?" work too. It needs the Home Assistant app on the phone, and only reaches people set up in Home Assistant.
- **Getting there.** "How long to get to work?", "how's the traffic?", "how far am I from home?", "when will Sam be home?". With "When to leave" set to waze it's today's traffic against the usual. Without it, it's a rough guess from the distance, and says so. Waze is only ever given saved places, never where someone is.
- **The rest of the house.** The vacuum ("start the vacuum", "is it done?"), fans ("fan on low"), the alarm ("arm the alarm" asks: away or home?), a TV's input ("switch the tv to HDMI 2"), "heat the lounge to 21 for an hour", "turn the heating off at 10 pm", "are any windows open?".
- **Lights.** "Make the lounge cosy", "fade the bedroom off over 10 minutes", "flash the lamp", "what colour is the lamp?", "put the lights back how they were". When a light can't change colour or fade, it says so.
- Fixed: "undo that" now puts a light's colour back as well as its brightness. "Set a time for 10 minutes" (as "timer" is often heard) sets a timer, where it could switch on a scene. "Undo the lights" finds the last light even when its name doesn't say "light".
- "Take a note: ...", "read my notes about ...", "I took the bins out" and "what did you do to the lights?" are answered straight away.

## Milestone

**Done** -- Phones, the trip home and the rest of the house (NEXT_VERSION). `app/household/phones.py` finds each
person's phone from Home Assistant (`device_trackers` and `notify.mobile_app_*`) for the new tools `phone_ring`,
`phone_message` (always asks first) and `phone_battery`; `app/household/getting_there.py` works out `trip_time` from saved
zones, with Waze through `app/meetings/leave.py` when it's on and only between saved places. All four are hidden in guest
mode. `app/cortex/phones.py` and `app/cortex/devices.py` read the everyday ways of asking without the model. The journal
in `app/core/undo.py` keeps a light's colour. Slow light changes aren't checked as failures. Verified with
`tests/test_round_twenty.py` against a pretend Home Assistant over HTTP, phrase comparisons in the full stand-in house, and
the fault tests. Not yet tried on a real phone, vacuum, alarm or with real Waze answers.
