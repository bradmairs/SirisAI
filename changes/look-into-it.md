kind: feature

- "Look into heat pump dryers and get back to me": SirisAI searches the web, reads several pages in the background, and answers with a notification, a card and a message in the conversation. The answer comes only from what it read and says which sites. It tries three times when the search or the model is down, then says so. Ask "what did you find out about ..." later.
- Email can be searched: "find the email from Sam about the quote", "has Sam replied?", "have I heard from Jo?". It covers sent and received mail, and on Gmail archived mail too.
- "Who hasn't replied to me?" and "who do I need to reply to?" answer from the last three weeks of email, by code and not a model. Each morning there's a quiet card for each, with a button that saves a short follow-up in Drafts (SIRISAI_EMAIL_WAITING_DAYS, 3 working days; 0 turns it off).
- New emails, not only replies: written to Drafts, or sent after your OK, which shows the address it goes to. A name is looked up in your email and never guessed.
- "What does my week look like?" puts the next seven days together: calendar, overlaps, bills due, parcels, birthdays, reminders, and rain or heat. A card has next week's every Sunday at 5 pm (SIRISAI_WEEK_AHEAD_HOUR_LOCAL).
- "Find an hour this week for the gym" offers up to three gaps and puts the one you choose in the calendar.
- About 30 background checks used to hide their own failures. They now show on the health page and in the breakage watch, and are tried again after 15 minutes. A daily job that fails is tried again up to three times that day.
- "Tell me when it stops raining" no longer goes off because the weather couldn't be read, and says when it hasn't been able to check for three hours.

## Milestone

**Done** -- Look into it, email and the week ahead (NEXT_VERSION). `app/cortex/errands.py` does web research in the background in fixed steps (search, read, note, answer from the notes), so a small local model can do it and a page can't steer it into anything else. `app/email/client.py` searches sent and received mail and writes new messages; `app/email/waiting.py` finds unanswered email without a model. `app/planning/week.py` has the week ahead and finds free time. Jobs that catch their own errors now report them to the scheduler, which retries them. Verified with `tests/test_bigger_round.py`, the full suite, six failure modes across every tool, and the email reading against a real Dovecot server. Not tried on Gmail, a real calendar account or with a real model.
