kind: fix
- **A readiness score worked out without last night's sleep says so.** If you didn't wear the Watch, or the night isn't in yet, the score is labelled "Without last night's sleep", with a line saying which it is and whether HRV or resting heart rate are the day before's. How the score is worked out hasn't changed.
- Asking for your readiness, the spoken morning brief and a lighter workout say it too. Past mornings are marked in the readiness history and in Earlier sleep tags.
- My SETSTRA's own scores get the label when what it sent has no sleep in it.

## Milestone
**Done** -- Readiness without sleep is labelled (NEXT_VERSION). `without_sleep` (`{label, text, waiting}`) on `readiness` in `GET /siris/hub/v1/health/overview`, and true on such mornings in `readiness_recent`, `readiness_history` and the sleep tags history. It's worked out when read, so mornings already kept get it. Verified with `tests/test_readiness_without_sleep.py`: no night, a late night, today's own figures, and My SETSTRA's mornings with and without sleep.
