kind: feature

- **Repeating reminders:** "remind me every second Tuesday at 7pm to put the bins out", "every weekday at 8:30", "on the 1st of every month". They keep their time when the clocks change, and "cancel the bins reminder" ends them. Marking one done in SirisOS only skips that one.
- **Reminders for another day** no longer need the model: "remind me on Friday at 3 to ring the bank". It says the day and time it settled on. When it could be two ("tomorrow at 7", "next Tuesday"), it asks which. With no time given it's 9 am.
- **Snooze:** say "snooze that", "snooze for 20 minutes" or "remind me again in an hour". If your phone can reach SirisAI (`SIRISAI_PUBLIC_BASE_URL`), the notification has a "Snooze 10 min" button too.
- **"Wake me up at 7"** and "set an alarm for 6:30" send a notification at that time, and it says so: use the phone's own alarm for anything you can't miss.
- **"Turn everything off"** lists the lights, speakers, TVs and heaters that are on, then asks.
- **Fixed:** the Today card never showed reminders due that day.

## Milestone

**Done** -- Reminders that come round again, and snoozing (NEXT_VERSION).
A reminder can carry a repeat rule (`app/reminders/repeat.py`, new `reminders.repeat` column, added to an existing database at start-up). When one is sent, fails for good or is marked done, the next is made in the same step. `app/cortex/dated.py` reads days, repeats, alarms and snoozes without the model; `set_reminder` takes `repeat` for the model, and `snooze_reminder` is new.
Verified across a clock change, short months, missed fortnights, a failing notifier and an older database in `tests/test_repeating_reminders.py`, and with the full suite. Not tried with a real phone.
