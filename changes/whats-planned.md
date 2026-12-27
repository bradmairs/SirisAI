kind: feature

- **"What's planned?"** lists everything SirisAI has been asked to do: once at a time, once when something happens, and every time (the Home Assistant automations it made, including older ones).
- **Stop one by asking:** "stop turning off the lounge lights every night" (it asks first), "cancel the heater timer", "don't turn the heater off". If two fit, it asks which.
- SirisOS can list, pause and cancel them (`hub/v1/planned`), and you're told if one stops working because something in it was renamed or removed.
- **"What happened while I was out?"** (or last night, or today): who came and went, doors opened, the doorbell, what SirisAI did, what's new in the inbox and what's still open.
- **A command and a question together:** "turn off the kitchen light and what's the weather?".
- **Follow-ups:** "is the kitchen light on?" then "and the lounge lamp?"; "how many times did the front door open today?" then "and yesterday?"; "turn off the kitchen light" then "and the lounge lamp".
- Fixed: a container with "dead" or "exited" in its name (such as `deadline-tracker`) was treated as critical whenever it had any trouble. Only its state counts now.
- Tests no longer fail when they run in the half hour before midnight.

## Milestone

**Done** -- Everything planned in one list, and what happened while you were out (NEXT_VERSION). `app/cortex/plans.py` joins `later.py`, `whenever.py` and the automations SirisAI made (found in its audit log, then kept; matched to Home Assistant by id), for "what's planned?", "stop ... every night" and `GET/PUT/DELETE /siris/hub/v1/planned`; the hourly `standing` job raises a card when one is unavailable twice in a row. `app/cortex/recap.py` (the `home_recap` tool) sums up a stretch of Home Assistant's history and SirisAI's own log; "while I was out" is the last spell of ten minutes or more away for the person picked in SirisOS. `app/cortex/followed.py` says the sentence before again with the new part in it, and `app/cortex/mixed.py` parts a command from a question; both only act when every part is known in full. Verified by `tests/test_round_ten.py` with a pretend house, the full suite, and the fault sweep in all six modes; not yet against a real Home Assistant.
