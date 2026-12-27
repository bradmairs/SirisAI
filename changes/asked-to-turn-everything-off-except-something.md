kind: fix

- Asked to turn everything off except something it doesn't know, SirisAI leaves everything as it is and says so
- The model can no longer switch every light, plug or heater at once without asking you first
- What the house doesn't have (a door sensor, camera, alarm, vacuum or fan) gets a plain "I can't tell", not a made-up answer
- "How much space is on the NAS?" gives the NAS's own space from Home Assistant, not the server's
- "What's on tomorrow?" includes visitors and trips that started earlier
- "Cancel that" cancels the plan or reminder just made, and a bare "no" is only "Okay"
- "Who do I need to reply to?" takes seconds instead of minutes, and leaves out shops and bookings
- "Read my latest email" reads the newest one, read or not, without its links
- "How long was the TV on?", "the desk lamp", shows that aren't followed, bin night and overdue jobs get proper answers
- A smart plug with several energy meters is counted once
