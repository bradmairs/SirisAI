kind: feature

- Siris AI knows your body measurements: ask "what's my waist", "are my arms growing" or "how close am I to my waist goal" and it answers from the Body tab in My SETSTRA, left and right included
- They count in your health in general: the health overview mentions a recent measurement, and Insights says when your waist is changing and what your weight did over the same time
- The monthly report shows each measurement in its own unit; body fat used to say "cm"

They don't change your readiness score, and they stay off cloud models like the rest of your health data.

## Milestone
**Body measurements** (NEXT_VERSION) -- `app/health/body.py` reads what SirisOS sends with SirisGym's summary (`body`: each measurement's history and the goals; an older SirisOS's last three `measurements` still work). `health_measurements` answers in chat and by voice and is in `PRIVATE_TOOLS`; `overview.build` carries `body` (hub contract), `overview.text` a line while it's under 60 days old, `insights.compute` the waist against weight, and the monthly report each part in its unit. Verified with tests/test_health_body.py; not yet asked on the server's model.
