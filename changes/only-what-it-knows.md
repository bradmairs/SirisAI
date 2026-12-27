kind: fix

- **"Good night", "I'm heading out" and "is the house locked up?" only say what was really checked.** If Home Assistant didn't answer, they said everything was off and locked. Now they say what couldn't be checked, and a lock that isn't answering is named instead of counted as locked.
- **They use the names you know:** "Laundry Window", not `binary_sensor.laundry_window`. A doorbell seeing someone no longer counts as an open door.
- **Email replies** work in longer threads. Before, saving or sending a reply failed there with an error about line breaks. A sender shown as "Smith, Jo" is no longer taken for two people.
- **One odd email doesn't hide the rest.** A message in an unknown character set, or one deleted at that moment, stopped the whole list of unread email.
- **The monthly house list stays** until you deal with it. It was closed a minute after it appeared.
- A leak, fridge or door sensor that drops offline keeps its alert, instead of being called back to normal.

## Milestone

**Done** -- It only says what it knows (NEXT_VERSION).
Found by looking for code that no test had ever run and for errors that were caught and ignored. The bedtime, leaving and house checks record what they couldn't ask (`couldnt_check`, `cant_tell`), and the email client reads each message by itself (`app/email/client.py`).
Verified in `tests/test_said_only_when_known.py`, which plays back awkward emails and a house that stops answering, and with the full suite. Not tried on the real house or mailbox.
