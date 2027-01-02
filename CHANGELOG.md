# Changelog

Every change merged to `main` gets the next version there (`scripts/bump_version.py`),
written Section.Feature.Fix: the fix for a fix or minor change, the feature for
a new feature or bigger upgrade, the section only for a significant new area.
The history before 2026-11-22 was renumbered this way; each section notes its
old number, and [docs/renumbering.md](docs/renumbering.md) lists them all. Each new version on
`main` is tagged `v<version>` and released automatically. The README's
numbered milestones hold the detailed history.

## 4.140.1 — 2027-01-02

- **Meditation counts for your sleep tags from one minute.** Any meditation or mindful minutes in Apple Health now tick Mindful session, the same as SirisOS's meditation habit. It took five minutes before, and a shorter session counted as a no.
- The tag goes on your list as soon as Apple Health has a session, unless you turned it down. What you set by hand still wins.
- What helps or costs your sleep now compares evenings after meditating with days that had none.
- Two tests that worked out dates from the real clock no longer fail in the new year.

## 4.140.0 — 2026-12-30

- Siris hands SirisOS the pictures in your notes, so a note opened in SirisOS shows them instead of a paperclip and a file name.
- Only pictures in your notes folder can be asked for: nothing hidden or deleted, and nothing outside it.
- Lighter checks on GitHub: Linux only, and checks that already passed on a change aren't run again after it's merged.

## 4.139.0 — 2026-12-30

- **Decisions and advice in your Siris notes go to the work register.** SirisAI reads your Work and People notes and the Decision Log, and drafts what it finds, with the project, person, company and date when the note says so. SirisOS asks you for the rest on Home.
- New and changed notes are picked up once you've left them alone for half an hour. The first read brings in what's there already.
- **Advice is drafted for the register again**, from chats too. New learnings still go to your notes.
- The same thing in two notes, or already drafted, completed or turned down, comes up once. Pages Siris writes from other notes and general guidance are left out.

## 4.138.1 — 2026-12-30

- **The register gets decisions, and reviews and checks.** A review SirisAI hears about in a chat is drafted with what was reviewed, who by and what came of it, when you said so.
- **Work learnings and advice go to your Siris notes** instead of the register: on the project's note when it's about one, otherwise a note in Work. Each is saved once.
- Any learnings or advice 4.138.0 drafted for the register are dropped from its drafts.

## 4.138.0 — 2026-12-30

- **Drafts for your work register.** When a work decision, a piece of advice or a lesson comes up, SirisAI drafts an entry for the register in SirisOS, which asks you for what's missing.
- It notices them in chats that have gone quiet, the Friday debrief, work decisions you write down yourself, and the decisions in meeting minutes. Home and personal ones are left out.
- A draft holds only what was said or written, with where it came from. A missing detail is left missing.
- What you've completed or turned down isn't suggested again. The Decision Log works as before.
- Needs the register in SirisOS. On by default; `SIRISAI_WORK_REGISTER=false` turns it off.

## 4.137.8 — 2026-12-30

- Tests use made-up sample details throughout. Nothing in the app changes.

## 4.137.7 — 2026-12-29

- **Fuel stays out of Things.** A fuel receipt from an email, a photo or a file is kept with your receipts and adds nothing to Things. A petrol mower or a diesel generator still goes in.
- **The fuel entry from 28 December comes out of Things** the next time Things is opened. Only the entry goes: its receipt stays. Any other fuel entry is left, and marked `fuel` so SirisOS can point it out.

## 4.137.6 — 2026-12-29

- **Receipts whose summary has no price now say what they came to**, read from the receipt itself. Only a dollar figure the receipt labels as its total counts. When its figures disagree (say a deposit, or part paid by gift card), it's in another currency, or the email is about a return or refund, there's no figure and it says why. Nothing is guessed.

## 4.137.5 — 2026-12-29

- **A readiness score worked out without last night's sleep says so.** If you didn't wear the Watch, or the night isn't in yet, the score is labelled "Without last night's sleep", with a line saying which it is and whether HRV or resting heart rate are the day before's. How the score is worked out hasn't changed.
- Asking for your readiness, the spoken morning brief and a lighter workout say it too. Past mornings are marked in the readiness history and in Earlier sleep tags.
- My SETSTRA's own scores get the label when what it sent has no sleep in it.

## 4.137.4 — 2026-12-29

- **More than one sleep tag goes on any night.** "Tag Sunday night with late meal and stressed" said it was done when neither was saved. It worked for last night only.
- **"Take alcohol off last night" takes it off last night.** It went to the model, which took it off the night before. "Untag last night as alcohol" works too.
- **When something fails, it isn't called done.** If the only change it tried didn't work, the reply has to say so, however you asked. Before, only wording like "turn on" or "delete" was checked.
- **An early workout is on the right day.** A morning session was said to be the day before ("yesterday" for today's, "Friday" for Saturday's), as the workout in full only gives its start time in UTC. "What was my last gym workout?" no longer needs the model, which picked the one before.
- **"How many seasons of Andor are there?" is about the show.** Radarr has a film of the same name, and films were looked up first. Now it's the show when you ask about seasons, and otherwise the one most people have rated.

## 4.137.3 — 2026-12-29

- **Replies never start with "assistant".** The local model sometimes begins with its own role name. It was taken off whole replies, but not off ones that arrive word by word, so it was shown and read aloud.
- **A sleep tag is saved, not shown as code.** The model sometimes writes out what it means to do instead of doing it. More of the ways it writes that are now understood, including two at once, and one that can't be read is never shown or read aloud. "Tag last night with alcohol and late meal" and "add the sleep tag stressed" no longer need the model.
- **"What did I do at the gym on Friday?" finds a morning workout.** Those kept here were filed under the day before, as the phone sends UTC. One SirisOS doesn't have is now looked for here too.
- **"Which room is the warmest?" only counts rooms**, from the room each sensor is set to in Home Assistant, with one figure for each. Plugs, bulbs, TVs and the like are left out.
- **"What's coming out this week?" is answered from Sonarr and Radarr**, shows and films together, instead of by the model.
- **"How many seasons does Andor have?" is looked up** when the show isn't in your library. The model used to guess.
- **"Turn on the bad symbol" is the Bat Symbol**, and "is Tom home?" is Dom when nobody in the house is called Tom. A misheard name only answers a question; nothing is sent or done on it.
- What SirisAI isn't sure of ("not confirmed as a nickname for...") is no longer saved as something it learned.

## 4.137.2 — 2026-12-29

- **"What's planned?" mentions your reminders** when they're all there is. It said nothing was planned with a reminder set for the morning.
- The junk messages from the microphone fault ("No, No, No, but, No, No") aren't learned from, if they were already in a conversation. They looked like being told an answer was wrong.

## 4.137.1 — 2026-12-29

- **Talking to SirisAI works again after the first message.** From the second message on, what you said came back as "May, May, May, May" or "No, No, No", and was answered. Since 4.99.0 the speech service has been given a list of your rooms, devices and people so it hears the names right. The small, fast speech model used here (a distilled Whisper) can't take one, and carried on from the list instead of listening. The first message was fine because the list is read in the background and wasn't ready yet. That kind of model now gets only the sound.
- With any other speech model, an answer that goes round in circles is asked for once more without the list, and the list isn't sent again.
- A transcript that's one word or phrase over and over, or a scrap like "This,", counts as nothing heard. It isn't answered, acted on or kept.
- A recording with no sound in it isn't sent to be written down, as the model makes words up for silence.

## 4.137.0 — 2026-12-28

- **Compare any two times.** "Did I sleep better this week than last week?", "how did I sleep on Saturday compared to Sunday?", "compare November and December", "was last week better than the week before?", "how did I go this month?". It covers sleep, steps, resting heart rate, readiness, workouts, weight, power and, for this month, spending. "And my steps?" carries on from the last comparison.
- **Fair comparisons.** A day that isn't over is left out of daily averages, totals are held against the same point last month, and early in a week it takes the last 7 days against the 7 before. With only a few days to go on, it says so.
- **Patterns.** "Do I sleep better on weekends?", "what day do I walk the most?", "do I sleep worse on Sundays?", "which month did I sleep best?".
- **Looking back.** "What was my worst night this month?", "when did I last sleep more than 8 hours?", "what did I weigh in November?", "what time did I go to bed on Saturday?", "what time do I usually wake up on weekends?".
- **Sleep, tonight.** "Am I getting enough sleep?", "what's my sleep debt?", "what time should I go to bed?", "can I still have a coffee?".
- A night is now always named by the evening it began: "how did I sleep on Saturday?" means Saturday night, not the night that ended on Saturday morning.
- **In the kitchen:** "how many grams in 2 cups of flour?", "how many cups is 300 g of sugar?" and "start a 12 minute timer called pasta".
- **"Actually, no"** straight after something was done puts it back.
- **At the shops:** "what's left?" and "add chocolate" work during a trip and for a while after it, and "skip" after the last section no longer skips the song. "Bread and butter" goes on the list as two things.
- "How long until the dentist?", "who am I having lunch with?" and "how much is Netflix?" are answered. "What's next in my calendar?" leaves out what has already started.
- Yes, No and the other small buttons on SirisAI's page are bigger on a phone.

## 4.136.0 — 2026-12-28

- **It does the shopping with you.** Say "I'm at the shops" and the list is read one section at a time, in the order of the shop. Answer "got them", "got the milk", "they didn't have any bananas", "skip" or "stop", and it ticks things off as you go. What you didn't get stays on the list, and something added at home meanwhile is included.
- **The list by section:** "what's on the shopping list by aisle", "what do I need from the freezer". Something in the wrong place: "hummus goes in the dairy section", and it's remembered. SirisOS gets the sections too.
- **Sorting the list out:** "I got everything except the milk", "move the screws to the hardware list", "I don't need kale any more". Moved and removed things don't count as bought.
- **What you bought:** "what did I buy last week", "when did we last go shopping". Buying in bulk now counts as lasting longer when it works out what's running low.
- **No more doubles:** adding milk when it's on the list says so, and "2 litres of milk" updates it. Ticking off milk no longer ticks last week's by mistake.
- **Saying what was really done.** If the model does one of two things you asked and says it did both, it's sent back to do the other, or tells you it didn't. A wrong weekday beside a date it looked up is put right, and a service that's down is named plainly instead of an error code.
- "Skip tomorrow's alarm" leaves the other days alone, "remind me about that tomorrow" repeats the last reminder, and it works out "what time is it here when it's 5 pm in New York" and "how many days between 3 March and 9 June".

## 4.135.0 — 2026-12-28

- **Look back at your sleep tags and change them.** Any evening in the last year can be opened and its tags changed (it was 60 days, and only through the day you were on). SirisOS shows them under Health, Sleep. By speaking: "tag Saturday night as alcohol", "take stressed off Tuesday night", "what tags did I have on Saturday?"
- **A later change counts everywhere.** That morning's readiness (here and in My SETSTRA), sleep factors, what a tag has taught you and "why did I sleep badly" read the tags afresh. The weekly sleep insights are kept, so they're worked out again straight after a change.
- The insights and "Drinks a week" in the health report went by logged drinks alone. They now go by your Alcohol tag too, as readiness already did: off means none, and on with no number counts as two.
- What you said about a tag can be taken back, so the evening goes by Apple Health again. Turning a tag off is a real "no".

## 4.134.0 — 2026-12-28

- **Keep count of anything.** Say "I did 30 push ups", "I read 20 pages" or "I practised guitar for half an hour", and ask "how many push ups this week?" any time. "Make that 20" corrects the last one, "I want to do 100 push ups a week" sets a target and says how many are left, and "undo that" works on all of it. Steps, water, coffee, weight, the gym and money stay where they were.
- **Ask about a film or show you have.** "How long is Dune?", "who's in it", "is it any good?", "what's it about?" and "how many seasons of Andor are there?" are answered from Radarr and Sonarr, with no model.
- "My birthday is 5 March 1990" is remembered, and "how old am I?" and "how long until my birthday?" use it.
- Answered straight away now: the time in another city when it's 3 pm here, time differences, daylight saving, feet and inches, parts of a number, days in a month, the season, "who should do the dishes, me or Sam?", public holidays by weekday, the hot weekend, and more.
- "Cancel my alarm" with two alarms set asks which one. It went to the model before.
- "Mark call the bank as done" ticks the task even when a reminder has the same name.
- "When was the last backup?" no longer starts with "Yes", and ideas for two people with the same first name say whose each one is.

## 4.133.0 — 2026-12-28

- Presents: say "gift idea for Jo: a cookbook" and it's kept, comes up when you ask "what can I get Jo?" and on the card before their birthday. "I gave Jo a scarf for Christmas" is kept too, so "what did I give Jo last year?" has an answer. Nobody else in the house is told
- The usual shopping: SirisAI learns how often you buy things from what's ticked off your shopping list. After three times it can answer "what am I running low on?", "what do I usually buy?" and "when did I last buy milk?", and "add the usual to the shopping list" adds what's due. Nothing is added by itself
- The web page has Yes and No buttons under a "Shall I…?" question
- "Any container updates?" asks about every container at once, so it's three times quicker or more, and "How's everything?" no longer waits for each hanging service in turn: nine seconds at most
- Fixed: "add the usual to the shopping list" put an item called "usual" on it
- Fixed: a question kept for when the model is back lost what came before it ("is it any good?"), and two people asking the same thing lost one of them

## 4.132.0 — 2026-12-28

- **"Shall I answer it when it's back?"** When the model isn't answering and you've asked a question, SirisAI offers to answer it later. Say yes and it keeps the question for up to three hours, then sends the answer to your phone and adds it to the conversation. An answer about your health, money or anything else personal isn't put in the notification, which only says it's ready. It can only look things up while doing that, never change anything. "What's planned?" lists it, and it can be cancelled
- **A stuck model costs less.** When the model takes a question and never answers, the next ones in the following five minutes wait 20 seconds, not the full time
- **One short wait for anything that hangs.** Plex, Tautulli, Radarr, Sonarr, Bazarr, Listenarr, Cleanuparr, Docker, Frigate, UniFi, the NAS, Obsidian, email and the weather now each get about seven seconds (email ten), once in a message. "When's the next episode?" could wait a minute with Radarr and Sonarr stuck. Then it says which one isn't answering, instead of handing the question to the model
- **Due dates that change.** "Actually my rego is due in May" replaces the old date, and offers to delete the old reminder. "I've renewed my rego" offers the same day next year, with a reminder. "What expires soon?" and "what's due this year?" list everything you've told it, with your renewals
- Someone else's due date is no longer given as yours, and "forget my rego date" works
- "Is anything playing on Plex?" is answered straight away, and there's a joke even when the model is down

## 4.131.0 — 2026-12-28

- **Follow-up questions.** After "have I seen Dune?", ask "has Sam seen it?" or "when did I last watch it?". After a place: "how long would it take to get there?", "what's the weather there?". After a public holiday: "and the one after that?", "is that a long weekend?". Also "and the night before?" after your sleep, "is it warmer than the office?" after a room, "when will they be home?" after a person, and "what about the office one?" after a light
- **When things are due.** Say "my rego is due on 3 March" or "my passport expires on 12 June 2031" once. It remembers the date and offers a reminder. Ask "when's my rego due?" later and it looks in what you've told it, your tasks, reminders, bills and calendar
- **What you've said before.** "What did I say about the fence?", "did I mention the holiday house?": what you asked it to remember, then your own words, with the day
- **When Home Assistant hangs.** "Good night" could wait over a minute, because every question to it waited in turn. Now it waits about six seconds once, says Home Assistant isn't answering, and offers to do it when it's back. The same goes for SirisOS
- **The calendar can't get stuck.** The connection to the calendar account had no time limit, so a reply that never came held up every calendar question until a restart
- The weather in another town for a day by name ("what's the weather in Geelong on Saturday?"), "when's the next long weekend?", and "any plans for the weekend?"
- "When should I leave for the dentist?" says if something else is still on when it's time to go
- "What's on the camping list?" says so when there's no such list
- "Next time you say …, shall I do that?" is no longer asked about two different things, like the heater and then the TV

## 4.130.0 — 2026-12-28

- **Your own lists in SirisOS.** A packing list or camping checklist shows under Tasks, Your lists (with SirisOS 12.100.0). Tick, add, take off, untick all, make and delete there; it's the same list SirisAI goes through out loud, and ticking on a phone doesn't lose the place on a speaker
- **When to leave, for what's in your calendar.** "When do I need to leave?", "when do we need to leave for the dentist?", "how long until I need to leave?". It works out the drive to the event's street address, to a place you've told it ("the dentist is in Geelong") or to the town its location ends with, from wherever you are. It used to need Waze and a street address; without Waze it now gives a guess from the distance, and says so
- The "Leave by" alert also covers events whose location is a place you've told it
- **Faster.** One sentence could read the state of the whole house from Home Assistant up to 18 times. It's read once for a turn now, and again as soon as something is changed
- **Guest mode, gone through tool by tool.** A guest can no longer ask for the weekly review, waiting notifications, what SirisAI did for you, price watches, career notes, errands or what's playing on Plex, or look up where anyone is through Home Assistant
- Places: with two towns of one name, it says which it used, and "Newcastle in England" picks. Someone else's "the office" no longer replaces yours. Towns are looked up once a day, without needing the weather set up, and it says so when the lookup is down
- "How do you spell necessary?" is spelled out letter by letter on a speaker

## 4.129.0 — 2026-12-28

- **Getting anywhere.** "When should I leave to get to the airport by 5?", "what time will I get to Geelong if I leave at 3?", "how far is Ballarat?". It used to know only the places saved in Home Assistant. Any town works now, and so does a place you've told it: "the gym is in Geelong", "the airport is at 12 Airport Drive, Tullamarine". Ask about one it doesn't know and it asks where it is, then remembers. With "When to leave" set to waze, the time includes the traffic; otherwise it says it's a rough guess
- **What you've watched.** "Have I seen Dune?", "when did I last watch The Office?", "what episode am I up to in The Office?", "has Sam seen it?" by name, "what was I watching last night?" and "what haven't I finished?", from Tautulli's record. It says when something isn't in that record, not that you never saw it
- **Public holidays.** "When's the next public holiday?", "is Monday a public holiday?", "any public holidays in March?", "when's Labour Day?", for your own state, told from your time zone. Worked out on your server from a maintained calendar, so a model doesn't guess
- "Note to self: the ladder is at the back" and "note: …" are kept without the model
- With guest mode on, a guest can no longer ask what anyone has watched on Plex
- Going through a list: "yes" only ticks the thing you were just asked about, not the answer to something else in between or in another room. "Continue the list" picks it up again
- "The list" is Home Assistant's when it has one, unless you've used one of your own in the last five minutes
- Alerts waiting for your phone: over a long outage the ordinary ones make way for the pressing ones, and one that had buttons says where to answer it

## 4.128.0 — 2026-12-28

- **Your own lists.** "Make a packing list for Bali", "make a camping checklist", "add sunscreen to it", "tick off the torch", "what's left to pack?", "I've packed the keys", "delete the camping list" and "bring it back". SirisAI keeps them itself, so they work with Home Assistant or the model off. Shopping and to-do lists stay where they are
- "Go through my packing list" asks about one thing at a time: say yes, skip, go back or stop. "Start it again" unticks everything for next time
- A packing list starts from your trip in the calendar and the weather there, or from the last one you made
- **Alerts your phone never got now arrive late instead of never.** They were tried once, and with the internet or ntfy down, what they said was lost. They wait, are tried again, and arrive together with their times. "Time to go" isn't sent late. The Inbox card lists everything that's waiting
- A reminder that couldn't be sent three times in a row (over in a couple of minutes) still arrives once your phone can be reached
- What's held in quiet hours is sent when they end if you have the morning briefing turned off. It waited for a briefing that never came
- Recipes on a speaker: the ingredients are read a few at a time ("go on" for more), and "1 1/2 tsp" is said as "1 and a half teaspoons"
- "Next" in another room is that room's music, not the recipe being cooked in the kitchen
- Questions about the recipe that's open ("can I use margarine?") are answered with the recipe in view
- A pantry list, calendar, forecast, film library or Home Assistant that couldn't be read is said to be unread, not empty

## 4.127.0 — 2026-12-28

- Cook along, hands free. "How do I make pancakes?", "let's cook a lamb roast", "find me a recipe for banana bread" or "let's cook dinner" (tonight's meal plan) finds a recipe on the web and says what you'll need. Then "next", "go back", "say that again", "step 3", "how much flour?", "make it for 6", "halve it", "start the timer" (the time in the step you're on), "add the ingredients to my list" (without what's there or in the pantry), "another one" and "stop cooking".
- The amounts are the page's own, never a model's. A page that leaves them out, or whose amounts are broken, is passed over for another. Fahrenheit, ounces and pounds are said in Celsius and grams too. The last 30 recipes are kept, so making one again needs no web.
- A recipe that's been left alone goes quiet: after 90 minutes "next" is the music's again.
- Better everyday answers: "what should I wear today?", "does anything clash this week?", "I'm at the shops", "I'm leaving for work", "split 86 dollars between 4", "add 12.50 and 7.30", "the spare batteries are in the laundry cupboard", "I called mum" with "how long since I called mum?", and "book a haircut on Thursday at 3pm" (in your calendar; it says that part is all it can do).
- Failures that only reached the log now count: an error inside a background job shows in "is anything wrong?", the breakage watch and the weekly report, instead of the job looking fine.
- Leaving home, the Today card and the morning summary say when your calendar, email or the forecast couldn't be read, instead of sounding like an empty day.
- "Not now" to "Plex seems to have moved" is asked again after three days if it still isn't answering. Before, it was never mentioned again.

## 4.126.0 — 2026-12-28

- **Warnings come back when the trouble does.** Once a warning card had been closed, the same thing never got a card again: a second leak, a server going down a month later, a full disk. "Got it" on a leak could also stop its phone alert the next time. Now an answer holds for as long as that trouble lasts, and the next time is a new card (and a new alert for the house's own warnings). Something that comes and goes is still one card, and a suggestion you declined stays declined.
- **It counts how often things go wrong.** A card says "It's happened 3 times in the last 30 days", and the weekly summary names what needs a proper fix. Ask "what keeps going wrong?", "has that happened before?", "when did the server last go down?" or "how often is the freezer too warm?".
- **"What went wrong this week?" counts what has cleared up since.** It said "nothing" about a week when a server had been down twice.
- **"Later" means later.** A reboot or update you put off is suggested again after two weeks, and a failed service that's still down an hour after Restart is said again.
- **Low batteries:** a newly low one is a new card, even after "Got it" for the others.
- **Answers the model didn't finish:** if it stops partway, what it had said stays, with a line saying it isn't the whole answer.

## 4.125.0 — 2026-12-28

- **It speaks up about downloads and the NAS by itself.** A download that has been stuck for three hours becomes one card, with a button to remove it and look for another copy. More than three at once is one card, because that's one cause. The NAS is looked at every three hours: a drive that's failing or wearing out, a volume over 90% full or not healthy, and running too hot. Cards go away when the trouble does, and "Got it" means that download isn't raised again. Both are in "is anything wrong?", "check everything" and the briefing.
- **No more repeated urgent alerts.** The security check runs every six hours and sent the same failed backup as urgent each time. Now it's once a day.
- **Your own Home Assistant scripts and automations, by name.** "Run the goodnight script", "trigger the porch automation", "turn off the hall motion automation", "what scripts do I have?".
- **Home Assistant's reasons.** When it refuses, its own reason is passed on ("Accepted range is 7 to 35"). A long script or automation is no longer called a failure because it took more than ten seconds.
- **Web search says when it couldn't search**, instead of "nothing found", and uses SearXNG's direct answers.
- **A model that stops partway** (out of memory, say) is no longer an empty answer: another machine is tried if nothing had been said, and otherwise it says so.
- **Parcels:** a number 17TRACK won't take is said at once, the carrier has its name, and more than 40 parcels work.
- **Weather** has words for freezing rain and snow showers, and a notification never has more buttons than ntfy accepts.

## 4.124.0 — 2026-12-28

- **What's stuck?** Ask "what's stuck?" or "why isn't X downloaded yet?" and SirisAI says why in plain words: nobody is sharing it, there's nothing usable in it, it needs importing by hand. "Clear the stuck download" removes it and looks for another copy, after a yes.
- Downloads are called by their film or show, not the file name, and a whole season is one download. A long queue is read to the end.
- **Blocking a device from the Wi-Fi works.** It asked UniFi for something UniFi doesn't have, so it never did. Unblocking works too, and "what's blocked from the Wi-Fi?" lists them. The UniFi key has to belong to an admin who can make changes.
- **The NAS check works.** Drives, temperature and Hyper Backup were asked for under names the NAS doesn't have, and the daily backup check never signed in. "Did the NAS backup run?" is new, and "is the NAS OK?" also warns about bad sectors and worn-out drives. The password no longer goes in the address. The NAS account has to be an administrator.
- **Looking for missing subtitles works.** Bazarr said yes to a task it doesn't have. "What's missing subtitles?" is new.
- **Listenarr works**, and answers "what audiobooks are downloading?" and "do we have the audiobook of X?".
- "What has Cleanuparr removed this week?" is new.
- Episodes are on the day they come out here, not in America, and films show the date still to come.
- Someone on camera who was noticed a little late is no longer missed by the intruder check or the door, and nobody is announced long after they've gone.
- Cancelled calendar events are left out, and events with a length but no end have one.
- UniFi intrusion alerts are read on Network 11 as well.

## 4.123.0 — 2026-12-28

- Habit suggestions work. They had never had more than one day to look at: asked for "the last two weeks" without an end, Home Assistant answers with one day. The weekly look also never came round on a server that restarts for its nightly update. Both are fixed, for every job that's hours or days apart, including the weekly container image scan.
- Habits are found properly: four weeks of what's been switched are kept, things switched together are one suggestion, chance is ruled out, and a bulb reconnecting, an automation or SirisAI's own doing isn't taken for you. Two new ones a week at most.
- "What habits have you noticed?" and "what could you automate for me?", then "automate the first one" or "forget the second one". Setting one up still asks first.
- "What have you learned?" says what it has learned by itself and how much it had to go by. If something that should be learning has nothing to go by, the weekly report says so.
- Each day's power use is kept. The weekly energy report compared a week with about three days, so it could say "130% more"; it now compares only with a week it has. "What does each device cost" called ten days thirty, so a month came to about a third of the real cost.
- A warm bedroom and a late TV are weighed against your sleep over months, not the days Home Assistant remembers, and a night with no readings no longer counts as a cool room with the TV off. The bedroom sensor and TVs are found by themselves.
- A light SirisAI turned on by itself that you turn off at the switch now counts as you not wanting it.
- "Your sleep is up on the month before", a new sleep target, and "readiness is the better guide" are only said when they're more than chance.

## 4.122.0 — 2026-12-28

- **Your sleep tags now teach something.** Tags only you can tap (busy mind, stressed, sleep aid, blocked nose, headache and more) were kept but never compared with anything, because leaving one alone wasn't counted as "no". Now it is, on any morning you tapped a tag or rated your sleep, from the day the tag joined your list. One Apple Health fills in is never guessed at.
- **It only claims what stands clear of chance.** Before, a tag that made no difference could be listed as costing you sleep. In a simulation that happened with 37 to 52% of harmless tags over 6 weeks; now it's under 4%. The Health insights follow the same rule, so expect fewer of them, and better ones.
- **Ask about it:** "what affects my sleep?", "does alcohol affect my sleep?", "do I sleep better with my Sleepbuds?", "how often do I have a busy mind?", "when did I last wake with a headache?", "why did I sleep badly?". They're answered on your own machine, without the AI model.
- **It tells you when it learns something.** Once a week at most, the strongest new finding goes in your notices, each one once.
- **When it can't say yet, it says how many more nights it needs.**

## 4.121.1 — 2026-12-28

- **The Sleepbuds tag is now "No sleepbuds"**, for the nights you go without, since you wear them most nights.
- **Earlier nights keep their meaning.** One tagged Sleepbuds reads as a night with them in, and one where you'd switched the tag off reads as a night without. A night you never tagged before this change still counts as neither.
- **From now on, a night you leave untagged counts as one with them in**, as long as you tagged something else or rated your sleep that morning. That's what the nights without are compared against.
- **By saying it:** "I didn't wear my Sleepbuds last night" and "I forgot my Sleepbuds" set the tag. "I wore my Sleepbuds last night" records that you had them in.

## 4.121.0 — 2026-12-28

- **More of a conversation stays quick.** After a light: "no, just the kitchen", "the kitchen too", "half", "full brightness", and "no, I meant the office" after a short one like "too bright". After a timer: "and another for 5 minutes for the eggs", "how long on the oven?". After spending: "on what?", "and groceries?". After emails: "anything else?", "the important ones". After a meeting: "when does it finish?", "who's going?", "how long will it take to get there?". After steps or sleep: "is that normal?".
- **"Delete it" after your reminders are read out asks which one**, instead of leaving it to the model.
- **New things to ask:** "hello", "how are you?", "what did I do today?", "plan my day", "what have I got scheduled?", "read my emails", "what did I spend my money on this week?", "when is sunset tomorrow?", "which containers are running?", "book lunch with Sam on Saturday at 12" (it goes in your calendar).
- **Fixed:** "how long on the oven?" with only a pasta timer going gave the pasta's time as if it were the oven's; "when does it finish?" after a meeting talked about the rain; "cancel both timers" with three going cancelled all three; a meeting earlier today couldn't be found by name; a door with no lock went to the model, which could guess; "and another for 9 minutes" could snooze the last reminder instead of starting a timer.

## 4.120.0 — 2026-12-28

- **Jarvis is back in every reply.** Most everyday requests are answered with fixed wording, which is quick but had lost the personality: only the model had it. Those replies now have his manner too: "Done, sir. The Lounge Lamp is off.", "I'm afraid I couldn't find that, sir.", "Certainly, sir. 10 minutes, until 5:26 pm.", with a dry remark now and then. It's plain text work, so it's as quick as before.
- The facts are left word for word: names, numbers, times and quoted text aren't touched, an email read aloud is read as it was written, and there's never a remark over bad news.
- **Change it by asking:** "bring Jarvis back", "talk plainly", "call me Alex", "stop calling me sir". "Undo that" puts it back, and the Settings page shows the same two settings.
- Only the owner is "sir": a child, a guest, or a voice it knows as someone else gets the same manner without it.
- A notification read out at home starts with "Pardon the interruption, sir."
- The plain personality is unchanged.

## 4.119.0 — 2026-12-28

- SirisAI keeps up with a conversation much better. Short messages that lean on what was just said are worked out without the AI model. Most of these used to go to the model, and a few did the wrong thing.
- **Lights, speakers and fans:** after "turn on the lounge lamp" you can say "too bright", "a bit more", "less", "40%", "warm white", "off", or "for 20 minutes". After "play some jazz in the kitchen", "turn it up" and "too loud" are about that speaker.
- **Lists and tasks:** "add milk to the shopping list", then "and eggs", then "take off the eggs". After "add a task to call the plumber", "and book the dentist" adds another.
- **Timers and plans:** after "set a timer for 5 minutes", "actually 10" and "stop it" change or cancel that timer. "Stop it" used to stop the music. "Turn it off in 20 minutes" can become "make that 30 minutes" or "actually don't".
- **Questions:** "and the weekend?", "and the day after?", "what about groceries?", "what's my average?", "what about inside?", "how long will it take to get there?" and "plus 20" carry on from the answer before.
- "Restart it", "do it" or "yes" does what SirisAI has just suggested, and "did it work?" checks. Anything that needs your OK still asks.
- "Remind me the day before Jo's birthday" and "remind me the day before the power bill's due" work.
- "Undo that" no longer skips past something it can't undo and quietly undoes an older change. It says so, and tells you what came before.
- "Undo that" also puts back the volume, a paused or muted speaker, and things ticked off or cleared from a list.
- "Set the volume in the living room to 30%" works.

## 4.118.0 — 2026-12-28

- "Is anything wrong?", "any problems?", "is everything ok?" and "status report" now give one full answer. SirisAI looks at the internet, the server and its containers, your other servers, the services it uses, things in the house that aren't responding, the backups and the warnings in your inbox. Before, "any problems?" could say nothing needed you while a container was stopped.
- It names what's wrong first and what's fine after. Anything it couldn't check is said to be unchecked, not fine. If one container has stopped, it tells you what to say to restart it.
- "How was my day?", "how was yesterday?", "how did last week go?" and "weekly review" are answered straight away: your calendar, tasks ticked off, workouts, walks, steps, sleep and spending. A week is compared with the one before, and a week so far with the same days of last week.
- Asked on a Monday, "how was my week?" is the week that just ended. Spending is left out when your bank's list hasn't reached that day yet.
- "Pause the lounge TV" works when the TV has another name, such as Bravia, and so does "volume up in the kitchen".
- Also understood now: "how's the wifi?", "how's Sonarr?", "forecast", "did I go to the gym this week?", "is a parcel coming?", "what's the IP address of the NAS?", "turn off all the lights upstairs" and "set a timer for the pasta 9 minutes".
- "Did the backups run?" says so when no backups are set up to be checked.

## 4.117.0 — 2026-12-28

- "Delete the bank task", "cancel the call Mum reminder", "take it off my list" or "cancel that" now deletes a task or reminder from Apple Reminders, through SirisOS. Needs SirisOS 12.99.0.
- One that repeats is asked about first: just this time, or for good?
- "Undo that" puts back what it deleted. If the task had notes or was in another list, it says to use Undo on SirisOS's Changes page, which brings the notes back.
- "Undo that" after "remind me to..." or "add a task" now takes it off again. A task that was already on your list is never deleted that way.
- It deletes one at a time, and only when you ask. If the model or a routine thinks of it, it waits for your OK. "Delete all my tasks" is refused.

## 4.116.0 — 2026-12-28

- "Remind me to call the bank tomorrow at 5" now goes into Apple Reminders, through SirisOS, instead of a separate list in SirisAI.
- "Remind me to buy milk" or "remind me next week to paint the fence", with no time, is a task for that day.
- "Make that 6 instead", "push it back an hour", "move the bank reminder to Friday" and "tick it off" work on those too.
- One that repeats every day, weekday, week, fortnight or month goes there as well, and the answer says to tick it off each time: Apple Reminders only brings the next one round then.
- These stay with SirisAI: timers, alarms, anything due within 15 minutes, other repeats such as "every 2 hours", and reminders for when you get somewhere. If SirisOS isn't answering, SirisAI keeps the reminder and says so.
- "Move my reminders to Apple Reminders" brings over the ones you set before. It reads them out and waits for a yes; until then they stay and still go off.
- "What reminders do I have" and the morning and bedtime summaries cover both places.
- SirisAI can't take one off Apple Reminders. "Cancel that" says so and offers to tick it off.
- "Put reminders in Apple Reminders" on the settings page turns this off (`SIRISAI_REMINDERS_IN_APPLE`).

## 4.115.1 — 2026-12-28

- Monday's energy card stays away when next to nothing was measured, and a percentage is only given when there's enough power to compare ("0 kWh, 367% more" said nothing)
- The card says when it covers only your plugs and devices, not the whole house
- Settings, Home has the whole-house kWh meter and power sensor, which could only be set on the server before
- SmartThings' "energy saved" and "energy difference" no longer count as power used
- SirisOS is told which sensor is the whole house, and your electricity price

## 4.115.0 — 2026-12-28

- **SirisAI can change your task list now.** It's the one in SirisOS and Apple Reminders. It can add a task, tick one off and move one. It can't delete a task or change its words. Needs SirisOS 12.98.0 or later.
- **Adding:** "add a task to call the bank on Friday at 2", "add book the car in to my to-do list for tomorrow", "add tasks to buy stamps, ring Sam and book the car in tomorrow", "add a task to do my timesheet every Friday". With no day, it's for today.
- **Ticking off:** "tick off call the bank", or just "I've called the bank". Said in passing like that, only the whole task by name counts.
- **Moving:** "move the bank task to Friday", "push it back a week", "move the report to 3 pm".
- **All at once:** "move everything overdue to tomorrow". It reads them out and waits for a yes.
- **The one you mean:** after "what's overdue?", say "move the second one to Friday" or "tick it off". If two tasks fit, it asks which.
- **From an email:** "make a task from that email for tomorrow".
- **Asking:** "when is the passport task due?", "what have I ticked off today?", "which tasks have no date?".
- "Undo that" puts back a move. Adding and ticking off are undone on SirisOS's Changes page.

## 4.114.0 — 2026-12-28

- **Name it on a new device's card names it in UniFi.** It used to take the device's hostname or maker, tell only SirisAI, and close.
- The card closes only once UniFi has the name, read back to be sure. If UniFi refuses, the card stays and says why. With no name it asks for one.
- New: `POST /siris/hub/v1/network/{mac}/name`, so SirisOS's Network watch can name any device, including ones that were given a stand-in name before.
- Naming a device from chat reaches UniFi too.
- UniFi's API key needs an admin who can edit the network, the same as for blocking a device.

## 4.113.0 — 2026-12-28

- **Who did that, and why.** "Why did the kitchen light come on?", "who turned off the heater?", "who opened the front door?". It checks its own log, then Home Assistant's: an automation and what set it off, a person, or (for a door) who got home at the time. A light worked at its own switch leaves no name, and it says so.
- **How it was then.** "What was on at 11 last night?", "how warm was the office at 6 am?", "was the front door open at 3?", "who was home at 9 last night?", "what lights were on last night?", "what changed in the last hour?", "was anyone in the kitchen overnight?". Up to ten days back.
- **The heating.** "Why is the office so cold?" compares it with the other rooms and outside, and looks at the windows and the heater. "How long will it take to heat the office to 21?" goes by how fast that heater really warmed the room lately. "Is the heater doing anything?" says what it's gained since it went on.
- **On until it's warm.** "Leave the heater on until the office is 21": it goes off at 21, or after 3 hours if it never gets there.
- **What was that notification?** The last thing it sent, word for word, and everything it sent today. If it sent nothing, it says the alert came from another app.
- **Power and Plex.** "Why is the power use so high today?" sets each device against its usual by this time of day. "Why is Plex buffering?" says whether the server is struggling to convert the film, or it's the Wi-Fi.
- "Did the bedtime automation run?" and "why didn't it?".
- "The heater" is no longer mistaken for the hot water.

## 4.112.0 — 2026-12-28

- **Say it your own way.** Ask an everyday question in words SirisAI doesn't know ("how toasty is the study?", "am I going to get wet tomorrow?") and the model on your machine picks which of its known questions you meant, from a short list that only uses the rooms, people and days you said. It then answers as it always would. Before, that went the long way round with the model choosing between twenty tools.
- **It remembers.** Next time those words need no model at all, for any room, person or day. "That's wrong" makes it forget, and the checks page lists what it has learnt with a Forget button.
- **It asks before doing.** Anything that switches something is asked about the first time ("Do you mean "turn off the study lights"?").
- **It has to pass a test first.** The model answers about 60 wordings with known answers, overnight or from "Test the model" on the checks page. It's only switched on if it's nearly never wrong, and it's tested again when the model changes. Settings, "Understand other wordings" turns it off.
- **Reminders through the day.** "Remind me every 2 hours to stretch" (8 am to 9 pm), "remind me every 30 minutes to check the oven until 6" (today only).
- **Before something in your calendar.** "Remind me to leave 30 minutes before the dentist". "When should I leave for the dentist?" uses the event's address and Waze, when that's what "When to leave" is set to.
- **One against another.** "Is the bedroom warmer than the lounge?", "did I walk more this week than last week?".
- "Turn it on if it gets below 12 outside" works with only Home Assistant's weather, and the "Went to the model" list has a Teach box on each line.

## 4.111.0 — 2026-12-28

- **What still goes to the model.** The checks page now lists the things you said that SirisAI couldn't answer straight away, the ones you waited for longest first, with a button to copy the list. Paste it into a chat with Claude and those can be made instant. It stays on this machine, for five weeks. Or ask "what was slow this week?".
- **Empty rooms.** "Turn off the lights in empty rooms", "is anyone upstairs?", "which rooms are empty?", by your motion and presence sensors. A room is empty after 15 minutes with no movement and nothing playing. Rooms without a sensor are left alone, and named.
- **Before and after things.** "Turn on the heater 30 minutes before I wake up", "turn on the kitchen light when my alarm goes off", "turn off the hall light an hour after sunset", "wake me an hour before my first meeting", "wake me up 30 minutes earlier tomorrow".
- **More to wait for.** "Turn the heater on if it gets below 15 tonight", "tell me if it starts raining", "remind me to call mum when I leave work", "remind me to take the washing out when it finishes".
- **Bills you've paid.** "I paid the power bill" takes it off the list and closes its card. "Did I pay the power bill?", "which bills are unpaid?". It can't pay anything itself.
- **The shopping.** "I got the milk and eggs" ticks them off, when they're on the list.
- "Turn off everything upstairs" and "what's on upstairs?" now use the floors set in Home Assistant, rather than names. "It's too dark in here" asks which room when some lights are already on.
- "What can you control in the study?", "how busy is tomorrow?", "turn off notifications for an hour" and "turn the lamp on at 30% at 8 pm" are understood too.

## 4.110.0 — 2026-12-27

- Receipts among the photos on the iPhone. SirisOS sends the photos that read like a receipt each night, and SirisAI keeps one only when it's plainly a receipt for something already paid for, with the shop, the date and the total all read from it.
- The total has to be a figure that's really printed on it, and the date has to make sense for when the photo was taken. Anything else isn't kept, and SirisAI says why.
- The same photo sent twice is kept once. A photo of a purchase that already has a receipt, say from email, is kept as that one's duplicate.

## 4.109.0 — 2026-12-27

- **Notes, kept and forgotten.** "Note to self, buy a new tap", "where did I park?", "which filter does the fridge take?", "what do you remember about me?", "what was the last thing I told you?". "The spare key is in the shed now" replaces the old place, and "forget where I parked" removes it and says what it removed. Passwords and door codes still aren't kept.
- **Two things at once.** "Turn on the kitchen light and set a timer for 10 minutes", "turn off the lights in 10 minutes and set an alarm for 6 am". When it could be read two ways, it's still the model's.
- **"Until", and from one time to another.** "Leave the hall light on until 10", "turn on the heater at 6 am tomorrow for an hour", "only turn it on for 20 minutes".
- **Blinds part way.** "Open the blinds halfway", "set the lounge blind to 30%", "close it a bit", "close all the blinds". Blinds always ask first, so "close the blinds at 9" now says so and offers a reminder.
- **Bills and spending.** "How much was the last power bill?", "when is it due?", "how much do I owe?", "what's my biggest expense this month?", "am I spending more than last month?" (against the same days of last month).
- **The washing.** "When did the washing machine finish?", "how long has the dryer been going?", "has the dishwasher been run today?".
- **What went wrong.** "Did anything break last night?", "what was the last error?" and "what have you done for me this week?", in plain words.
- "Any emails from the bank?", "set an alarm for 7 am on weekdays", "mute the TV" and "what did the power cost yesterday?" are understood too.

## 4.108.0 — 2026-12-27

- **Your health over time, answered straight away.** "How did I sleep this week?", "is my resting heart rate going up?", "am I sleeping better than last month?", "what's the most steps I've done in a day?", "how many days did I walk 10,000 steps this month?", "how much weight have I lost since July?". No model involved, so it's fast and the numbers are your own.
- **The gym.** "What did I do at the gym on Friday?", "what's my bench press max?", "how many workouts this month?", "what's my next workout?", "should I train today?".
- **Tasks and your week.** "What's overdue?", "what should I do first?", "what's due this week?" (tasks and bills together), "what meetings do I have this week?", "who am I meeting today?", "how much free time do I have today?", "when do I get paid?". It reads your tasks but can't change them, and now says so.
- **The servers.** "Is everything ok with the server?", "which containers are down?", "why is the server slow?", "how long has the server been up?", "how much memory is free?".
- **SirisAI itself.** "What version are you?", "what's new in you?", "which model are you using?", "are you working?", "how fast are you?".
- **The house.** "Which room is the warmest?", "is it warmer inside or outside?", "should I open the windows?", "how much power is the dryer using?", "which automations ran today?", "are any automations off?".
- **People.** "What do you know about Jo?" and "what is Jo allergic to?" answer from what you've told it.
- **"Pause for 5 minutes"** plays again by itself, and **"sleep timer 30 minutes"** pauses what's playing.
- "Which day is best for a walk this week?" compares the days, and "am I losing weight?" starts with yes or no.
- **Fixed:** a name made only of spaces crashed the "who has my drill" lookup, and "how windy is it?" was answered "Not really".

## 4.107.0 — 2026-12-27

- **"Done" means done.** SirisAI checks the device itself after every home command. If it didn't work, that's the answer: "The Hall Lamp isn't responding", not "Done" with a note under it. It now checks brightness, temperature, fan speed and volume too, not only on and off.
- **It tries again.** A light, plug, fan, heater or TV that missed a command is sent it once more half a minute later. If that doesn't work either, you're told on your phone. Locks, garage doors and the alarm are never sent twice by themselves.
- **Planned things keep trying.** "Turn the heater off at 11" had one go, so if Home Assistant was restarting at 11 the heater stayed on. It now keeps trying: up to 2 hours for turning something off, 10 minutes for anything else. The same goes for "when I get home, turn on the lights" and jobs waiting for cheap power.
- **When Home Assistant is down,** it says so straight away and asks "Shall I do it when it's back?" Say yes and it does it, then tells you.
- **"Did that work?"** looks at the device again and says.
- **Unreliable devices.** "Which lights keep failing?" and "how reliable is the hall lamp?" are answered from a count of every command. One that keeps missing them gets a card on Saturday morning. Also "what isn't responding?" and "is the hall lamp responding?".
- **Fixed:** turning on a heater, air conditioner or TV could be reported as a failure, because it says "heat" or "playing" rather than "on". A failure from earlier in a conversation was brought up again after the next command. "Did I leave the oven on?" is answered even when Home Assistant keeps no history for it. Checking ten lights that didn't respond took ten times as long as one.

## 4.106.2 — 2026-12-27

- "Which container uses the most memory?" with no Docker connected, and "vacuum the kitchen" with no robot vacuum, say so. The model made up an answer

## 4.106.1 — 2026-12-27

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

## 4.106.0 — 2026-12-27

- **Your day in one answer.** "What do I need to do today?", "what's my plan for tomorrow?" and "summarise my day" give the calendar, your tasks due and overdue (with SirisOS 12.95.0), reminders, bills due and the weather together. Anything that couldn't be checked is said. Also "what time do I start tomorrow?", "what's coming up?", "when is the next bill due?", "when did I last work out?" and "what's for dinner tomorrow?" (from either meal plan).
- **Timers you can pause.** "Pause the pasta timer", "resume the timer", "cancel all my timers". "How long is left?" includes the ones on hold.
- **Skip along what's playing.** "Skip forward 30 seconds", "go back 10 seconds", "skip this episode", and "how long until the movie finishes?", on a TV or speaker that tells Home Assistant where it's up to.
- **Comfort in plain words.** "It's too loud", "it's too bright", "make it a bit brighter in here", "make the bedroom warmer", "switch the lights to blue", "leave the hall light on for 10 minutes". "Turn off the heater" with several asks which.
- **Vacuum one room.** "Vacuum the kitchen", when Home Assistant and the vacuum can clean by room; if they can't, it says so and offers the whole place.
- **What it was asked and told.** "What did I ask you yesterday?" and "what did you remind me about today?".
- **Also:** "run the dishwasher when power is cheap", "which container uses the most memory?", "tell me when the dryer finishes" with only a running sensor, "should I water the garden?", "tell everyone to come downstairs", and "add lunch with Jo on Friday at 12" without saying calendar.
- **Straight answers instead of guesses** when there's nothing to snooze, nothing playing in that room, nowhere it knows your keys are, no dinner planned, or it can't do it (phone calls, subtitles).
- **Fixed:** a birthday's date was said twice, "good night" read timers out as reminders, "milk eggs and bread" went on the list as "milk eggs" and "bread", and "when is the next bill due?" gave up.

## 4.105.1 — 2026-12-27

- Two more sleep tags: **Sleepbuds** and **Woke with headache**. They show straight away on the sleep page in SirisOS, and SirisAI learns whether each goes with better or worse sleep, like the rest.
- You can say them too: "I wore my Sleepbuds last night", "I woke up with a headache".

## 4.105.0 — 2026-12-27

- **Phones.** "Find my phone" rings it, even on silent. "Tell Sam I'm running late" shows a message on Sam's phone: it's read back and waits for your OK first. "What's the battery on my phone?" and "is my phone charging?" work too. It needs the Home Assistant app on the phone, and only reaches people set up in Home Assistant.
- **Getting there.** "How long to get to work?", "how's the traffic?", "how far am I from home?", "when will Sam be home?". With "When to leave" set to waze it's today's traffic against the usual. Without it, it's a rough guess from the distance, and says so. Waze is only ever given saved places, never where someone is.
- **The rest of the house.** The vacuum ("start the vacuum", "is it done?"), fans ("fan on low"), the alarm ("arm the alarm" asks: away or home?), a TV's input ("switch the tv to HDMI 2"), "heat the lounge to 21 for an hour", "turn the heating off at 10 pm", "are any windows open?".
- **Lights.** "Make the lounge cosy", "fade the bedroom off over 10 minutes", "flash the lamp", "what colour is the lamp?", "put the lights back how they were". When a light can't change colour or fade, it says so.
- Fixed: "undo that" now puts a light's colour back as well as its brightness. "Set a time for 10 minutes" (as "timer" is often heard) sets a timer, where it could switch on a scene. "Undo the lights" finds the last light even when its name doesn't say "light".
- "Take a note: ...", "read my notes about ...", "I took the bins out" and "what did you do to the lights?" are answered straight away.

## 4.104.0 — 2026-12-27

- **Films and shows by name.** "Download Dune", "add Severance to Sonarr" and "get season 2 of Andor" find the right one and ask first, by its name and year. When a name is both a film and a show, it asks which. One you already follow is looked for again; one you have, it says so.
- **How they're going.** "Is Dune downloaded yet?", "how's the download going?", "when's the next episode of Andor?", "do we have Andor?", "what's new on Plex?", "what did Sam watch last night?".
- **The cameras.** "Did anyone come to the door today?" is now answered from the door camera, with times (it used to say who got home). Also "did a car come into the driveway?", "did a parcel come?", "is there a car in the driveway?" and "who's at the door?".
- **The Wi-Fi and the internet.** "Who's on the Wi-Fi?", "any strange devices on the Wi-Fi?", "block the TV from the Wi-Fi" (asks first), "was the internet down last night?", "why is the internet slow?" (offers a speed test) and "run a speed test".
- **Power.** "How much power did we use yesterday?", this week, or last month, by the calendar; "what's costing the most to run?"; "is electricity cheap right now?". The times it's cheap are now in Settings.
- **Updates and the NAS.** "Are there any updates?", "is Plex up to date?", "update Plex" (asks first). "How much space is left on the NAS?" gave the server's own disk; it now gives the NAS's.
- **Small facts.** The week number, the moon, money in other currencies (the European Central Bank's daily rates; only the currency codes are sent), and who people are: "Sam is my brother", "how old is Sam?".

## 4.103.0 — 2026-12-27

- **Schedules by voice.** More ways to set one up: "turn the heater on at 6am on weekdays", "on Mondays and Thursdays at 7pm", "half an hour before sunset every day", "always turn off the TV at midnight". SirisAI still asks before making one.
- **Look after a schedule.** "Pause the porch light schedule", "resume the porch light schedule", "skip the heater tomorrow", "don't turn the porch light on tonight", "change the heater schedule to 6:30". Only the ones SirisAI made are touched, and "undo" puts any of it back.
- A skipped day always ends: the schedule is switched back on afterwards, and SirisAI keeps trying until Home Assistant has done it, even if either was off at the time.
- **Told something at a set time.** "Tell me the weather every weekday at 7am", "every night at 9 tell me what's on tomorrow", "let me know every day at 5pm if the garage door is open" (it only tells you if it is). "Stop telling me the weather" ends it. Weather, calendar and home only, because it arrives as a notification.
- **Weather that answers the question**, from the hour-by-hour forecast and without the model: "what time will it rain?", "when will it stop?", "will it rain this afternoon?", "should I hang the washing out?", "should I bring the washing in?", "is it a good day to mow the lawn?", "will it be cold tonight?", "what's the hottest day this week?", "is it colder than yesterday?", "do I need sunscreen?", "what will the temperature be at 3pm?".
- **The weather somewhere else.** "What's the weather in Sydney?" gave the weather at home. It now looks the town up (Open-Meteo, the same free service; it's sent the town's name).
- "When am I free tomorrow?" reads out the gaps. "Did I lock the front door?" and "did I close the garage?" are answered straight away. "Set a timer for the pasta for 9 minutes" works in that order too.
- In guest mode, what's planned at home is no longer read out or changed by voice, as the list in SirisOS already did.

## 4.102.0 — 2026-12-27

- **"Try again", "check again", "are you sure?"** SirisAI now looks the answer up again and says whether it's the same or different. Before, it went back over the conversation, repeated itself or changed a right answer because you doubted it.
- **"That's wrong", "that's not what I asked".** It goes back to your question and has to look somewhere else: the exact lookup that gave the wrong answer is blocked. After two more goes it stops guessing and says so.
- **"No, I asked about the bathroom"**, "no, I meant today" and, for a reminder or event it just made, "that's not right, I said 6pm".
- **When something went wrong**, "try again" does what you asked the first time, without you repeating it.
- **It learns your words.** If it couldn't do something and you say it another way that works, it asks "Next time you say that, shall I do that?" Say yes and it's remembered.
- **What it couldn't do:** ask "what couldn't you do this week?", or see the list on the Checks page, where you can write what each one should do. It's in the weekly report too. The list stays on your server for five weeks, and nothing is kept for guests or children.
- Your own phrases can now be up to 12 words long.

## 4.101.0 — 2026-12-27

- **Talk about what it just told you.** After "what's on tomorrow?", say "where's the first one?", "how long is it?", "who's in the design review?", "tell me about the second one", "move the last one to Friday at 10" or "cancel it". Moving and cancelling still wait for your OK. "It" is only used when it's plain which one you mean.
- **Your next meeting:** "where's my next meeting?", "how long is it?", "who's in it?", and the same for one by name ("where is the physio?").
- **Email, read out:** "read the first one", "read the next one", "read my latest email", "read the last email from Sam", "who are they from?". Long ones come in stretches: "read the rest". Quoted replies and signatures are left out.
- **Reply by voice:** "reply saying Thursday suits" saves a draft with exactly those words and says it back. Nothing is sent.
- **Reminders from anything:** "remind me about the second one tomorrow at 9", "remind me half an hour before it", "remind me before my next meeting". "Cancel the second one" works on your reminders, and "snooze that until 5" on one that's gone off.
- **Lists:** after the shopping list is read out, "tick off the milk", "mark the second one as done" or "I got the eggs".
- **Follow-ups on spending:** "what did I spend at Woolworths this month?", "what about last month?", "and at Bunnings?".
- **Around the house:** "how humid is it in the bathroom?", "which batteries are low?", "what's the battery on my phone?". And "how many days until Easter?".

## 4.100.0 — 2026-12-27

- **Your own numbers, straight from the source.** "What did I spend on fuel last month?", "what's left in groceries?", "what subscriptions do I have?", "how are my goals going?", "what's my plan today?", "what did I do last Saturday?" and "how far have I walked this month?" are answered from SirisOS without the model, so the figure said is the figure kept. If your bank file is out of date it says so.
- **Log your health by voice.** "I had a coffee", "log 500 ml of water", "I weigh 82.5", "mood 4", "I took my vitamins", "log a headache". The day's total is read back, and "how much water have I had?" answers. "Undo that" takes water, caffeine or drinks back.
- **When did I last…?** Say "I changed the water filter" (or "…on Saturday", "…3 weeks ago") and SirisAI keeps the day. "When did I last change the water filter?" answers, with how often you usually do it after three times. "What jobs are overdue?" lists what has gone longer than usual. It never nags. Shops, walks and dinners are found in SirisOS, and people in your calendar.
- **Also without the model now:** the headlines, "is Dune on Plex?", "is the dishwasher under warranty?", "when did we buy the TV?", "my running shoes arrived", "track parcel …", "what's my weight?", "how's my resting heart rate?", "what did you do today?".
- **Fixed:** guests and children could ask about your spending and goals. Those are now hidden from them, as your health and calendar already were.
- Money answers and what you log about your health stay out of any conversation a hosted model could read later.

## 4.99.0 — 2026-12-27

- **"No, I meant the lounge lamp."** Straight after a command, SirisAI now puts back what it did and does the right thing. So do "sorry, I meant on", "no, 50" after dimming, "no, oat milk" after the shopping list, "not the kitchen, the lounge" and "no, the kitchen" after music. "Wrong one" puts it back and asks which. "No, don't" just puts it back. You can change your mind halfway too: "turn off the kitchen light, no wait, the lounge lamp".
- **Misheard words are put right.** "Turn of the launch lamp", "set a time for ten minuets", "at milk to the shopping list" and "what's the whether tomorrow" now do what was meant. When a name only sounds a little like yours it asks: "Did you mean the Lounge Strip?" It never unlocks, opens or disarms anything on a guess.
- **It hears your names better.** SirisAI now tells your speech-to-text server the names of your rooms, devices, people and taught phrases, so it expects them. Only a server on your own network is told. `SIRISAI_STT_EXPECT_NAMES=false` turns it off.
- **Silence isn't words.** "Thanks for watching" and the like, which speech-to-text makes up when nobody spoke, are ignored.
- **More ways to say it:** "I need the kitchen light on", "make sure the kitchen light is off", "the living room lamp" when it's called the Lounge Lamp. "What did you hear?" reads back what it heard.
- **Fixed:** "no, 15" after a 10-minute timer made it run until 3 o'clock. It's 15 minutes now.
- "Undo that" now covers adding to a list. An undo that can't reach the device says so and can be tried again; from SirisOS it was an error.

## 4.98.0 — 2026-12-27

- **Your own phrases.** "When I say movie time, dim the lounge lights to 20% and turn off the kitchen." From then on "movie time" does it. You can also name things: "when I say the big light I mean the lounge lamp". "What phrases have I taught you?" lists them, and "forget movie time" removes one.
- **Music without the model.** "Play some jazz in the lounge", "who sings this?", "what's playing in the kitchen?", "move the music to the kitchen", "pause everything". It plays in the room you're in, or asks which speaker. Playing by name still needs Music Assistant.
- **Announcements.** "Tell everyone dinner's ready" or "tell the kitchen I'm on my way", on SirisAI's own satellites and Home Assistant's. A room that's off is named. "In 10 minutes tell everyone..." works too.
- **Quiet for a while.** "Don't disturb me for an hour" or "until 3pm" holds notifications and spoken alerts, then sends what was held as one message. Reminders and anything urgent still come through.
- **Who has what.** "I lent the drill to Sam", "who has my drill?", "what have I borrowed?", "Sam gave the drill back".
- **Films.** "Add Dune to my watchlist", "what should I watch tonight?".
- **Also without the model:** "when is bin night?" (from your calendar), "what's for dinner?" (from your meal plan), "did I leave anything on?", "how long since 3 May?", a stopwatch, "remember that..." and "forget that".
- **Fixed: a new fact could be thrown away.** "My passport is in the car" is so like "my passport is in the top drawer" that it was dropped as a duplicate, while SirisAI said "Okay, I'll remember". Only one that says the same thing is skipped now.
- Undo now covers something it was told to remember.

## 4.97.0 — 2026-12-27

- **It does what it says it did.** When the model answers "I've turned it off" but nothing ran, it's told so and does it. If it still can't, you get "I haven't done that" instead of a false "Done". The same goes for an action that came back with an error.
- **"Let me check that for you" is followed by checking.** That used to be the whole answer.
- **Fewer "I can't do that"s.** Before giving up, it's shown the tools it wasn't offered the first time.
- **Two things asked, two things looked up.** When the model asks for several lookups at once they all run. Only the first did before.
- **No more going round in circles.** The same lookup is never repeated up to five times: it answers from what it has, so those answers come sooner.
- **Times are right.** Home Assistant and the servers give times in UTC, which the model misread. It now sees them in your own time with the day in words ("Monday 7:00 am, tomorrow"), and a clock time in an answer is checked against the data like other numbers are.
- **The thing you asked about isn't cut off.** A long result keeps the rows that match your question, rather than whatever came first.
- A tool name the model gets slightly wrong is understood, and "the lamp was turned off at 10" no longer gets a note saying nothing was changed.
- Out loud, only the checked answer is spoken when it has to answer again.

## 4.96.0 — 2026-12-27

- **The room you're in.** Speak to a satellite and "lights off", "it's too dark in here", "brighter" or "turn everything off in here" is about that room. Anywhere else, SirisAI asks which room, or does the only one it can be.
- **A room's lights are all of its lights.** "Turn off the kitchen lights" now uses Home Assistant's own rooms, so Downlight 1 to 4 go off too, not only the lights with "kitchen" in the name. Floors work as well: "turn off the lights upstairs", and so do two rooms at once.
- **All but one.** "Turn off all the lights except the lounge lamp" does it. "Turn everything off except the heater" says what that would be and asks first. If it doesn't know one of the things to leave on, it doesn't guess.
- **7 in the morning or 7 in the evening?** "At 7 tomorrow turn on the kitchen light" and "every weekday at 7..." are asked about, not guessed.
- **Lists and timers.** "We're out of milk" puts it on the shopping list, "is milk on the shopping list?", "take 5 minutes off the pasta timer", "what time is my alarm?".
- **Again.** "Again" or "one more time" repeats what was just done: the next song, a bit brighter still.
- **Where things are.** "Remember my passport is in the top drawer", then "where's my passport?".
- **The servers.** "Is Plex running?", "how much disk space is left?", "is the internet working?", "how fast is the internet?", "did the backups run?". "Restart Plex" finds the right container and still waits for your OK.
- **The house.** "Is the dryer done?", "how long until the dishwasher finishes?", "how much power are we using?", "is it cold outside?". "I'm cold" says what the heating is set to and offers to turn it up. "I'm home" says what happened while you were out and what's waiting.
- **Smaller ones.** "Good morning" reads the brief, "turn on guest mode", "whose birthday is next?", "what day is the 31st?", and typing "whats on" or "its too dark" without the apostrophe is understood.

## 4.95.0 — 2026-12-27

- **"What's planned?"** lists everything SirisAI has been asked to do: once at a time, once when something happens, and every time (the Home Assistant automations it made, including older ones).
- **Stop one by asking:** "stop turning off the lounge lights every night" (it asks first), "cancel the heater timer", "don't turn the heater off". If two fit, it asks which.
- SirisOS can list, pause and cancel them (`hub/v1/planned`), and you're told if one stops working because something in it was renamed or removed.
- **"What happened while I was out?"** (or last night, or today): who came and went, doors opened, the doorbell, what SirisAI did, what's new in the inbox and what's still open.
- **A command and a question together:** "turn off the kitchen light and what's the weather?".
- **Follow-ups:** "is the kitchen light on?" then "and the lounge lamp?"; "how many times did the front door open today?" then "and yesterday?"; "turn off the kitchen light" then "and the lounge lamp".
- Fixed: a container with "dead" or "exited" in its name (such as `deadline-tracker`) was treated as critical whenever it had any trouble. Only its state counts now.
- Tests no longer fail when they run in the half hour before midnight.

## 4.94.0 — 2026-12-27

- **"When this happens, do that":** "when Sam gets home, turn on the kitchen light", "turn off the heater when the hallway gets to 21", "tell me when the washing machine finishes", "if the garage door is open for 10 minutes, tell me". It happens once, waits up to a week, and is listed and cancelled with the things planned for later.
- "Every time" and "every night at 11" become a Home Assistant automation, after your OK. "At sunset" and "when it gets dark" work for one-off commands.
- "When I get home" is about the person picked in SirisOS.
- **What the house has been doing:** "when did the front door last open?", "what time did Sam get home?", "how long has the heater been on?", "how long was the TV on today?", "how cold did the bedroom get last night?".
- "Did I leave the heater on?" answers yes or no, and offers to turn it off.
- **Rooms:** "what's on in the lounge?" and "turn everything off in the bedroom" go by Home Assistant's own rooms. Plugs that aren't lights are left alone.
- "Lock up" locks whatever isn't locked, after your OK, and says what's still open.
- Two or three questions in one: "what's the weather and is the kitchen light on?".
- "What can you do?" lists what's set up, with things to say.

## 4.93.0 — 2026-12-27

- Ten more sleep tags. Apple Health ticks little REM sleep, running warm, disturbed breathing, barely moved and a noisy evening; you tap busy mind, sore or in pain, blocked nose, disturbed by someone and sleep aid. They're all on the list from the start, and in front for their first 21 days.
- Tag a night by saying so: "tag last night as busy mind", "I had a blocked nose last night", "I took melatonin last night".
- Wrist temperature and breathing readings from before midnight now count towards the night they belong to. They were mixed into the night before.
- More done without the model: "clear the shopping list" (it asks first), "turn it up" for whatever's playing, "where's Sam" and "what time is sunset".
- A weekly or monthly job whose day went by while the server was off runs in the next few days instead of being skipped.
- Alerts name background jobs in plain words: "Finding trips in email keeps failing", not "The travel job keeps failing".

## 4.92.0 — 2026-12-27

- "Look into heat pump dryers and get back to me": SirisAI searches the web, reads several pages in the background, and answers with a notification, a card and a message in the conversation. The answer comes only from what it read and says which sites. It tries three times when the search or the model is down, then says so. Ask "what did you find out about ..." later.
- Email can be searched: "find the email from Sam about the quote", "has Sam replied?", "have I heard from Jo?". It covers sent and received mail, and on Gmail archived mail too.
- "Who hasn't replied to me?" and "who do I need to reply to?" answer from the last three weeks of email, by code and not a model. Each morning there's a quiet card for each, with a button that saves a short follow-up in Drafts (SIRISAI_EMAIL_WAITING_DAYS, 3 working days; 0 turns it off).
- New emails, not only replies: written to Drafts, or sent after your OK, which shows the address it goes to. A name is looked up in your email and never guessed.
- "What does my week look like?" puts the next seven days together: calendar, overlaps, bills due, parcels, birthdays, reminders, and rain or heat. A card has next week's every Sunday at 5 pm (SIRISAI_WEEK_AHEAD_HOUR_LOCAL).
- "Find an hour this week for the gym" offers up to three gaps and puts the one you choose in the calendar.
- About 30 background checks used to hide their own failures. They now show on the health page and in the breakage watch, and are tried again after 15 minutes. A daily job that fails is tried again up to three times that day.
- "Tell me when it stops raining" no longer goes off because the weather couldn't be read, and says when it hasn't been able to check for three hours.

## 4.91.0 — 2026-12-27

- **Change your calendar by saying so.** "Add dentist to my calendar on Friday at 3pm", "move my dentist appointment to 4" and "cancel my haircut on Saturday" are understood without the model. It says the day and time back, and tells you if something else is on then.
- **Moving or removing an event asks for your OK first,** and "undo that" puts it back. An event keeps its length, place and alerts. Events that repeat or have other people invited are left to your calendar app.
- **Ask about it:** "when's my dentist appointment?" and "am I free on Thursday afternoon?".
- **A calendar that can't be read is mentioned.** "Nothing on tomorrow" used to be said even when one of your calendars wasn't answering. "Good night" and the daily briefing say so too.
- **New events go in a real calendar.** iCloud lists its reminder lists as calendars as well, and the first in the list was used.
- **Small answers without the model:** "what day is Christmas?", "how many weeks until March?", "how long until 5pm?", "split $86.40 between 3", "flip a coin", "what alarms do I have?" and "say that again".
- **Changing your mind isn't taken as a mistake.** "Actually, make that 8" was filed as SirisAI having picked the wrong tool, and it learned from that.

## 4.90.2 — 2026-12-27

- **A repeating reminder moved "just this time" can be moved again.** There were then two with one name, and the model guessed, on the wrong day. "The bins reminder" is now the one coming up, and "cancel the bins reminder" asks which by their days.
- **"Add 5 minutes" to a timer says the time left.** The check on numbers took "45 minutes left" for a mistake and had the model rewrite it. Quick commands say what was worked out, so they aren't checked.
- **"Is the house locked up?" doesn't say yes when there's nothing to ask.** With no locks, or no door and window sensors, in Home Assistant, it says so. "Good night" and "I'm heading out" don't say locked or closed up then either.

## 4.90.1 — 2026-12-27

- **A draft reply shows up in Gmail's Drafts.** It was saved under a separate label called "Drafts" instead. Any mailbox's own drafts folder is used now, unless you chose another one in settings.
- **It stays in its conversation.** Replies to emails with long message ids, as Outlook's are, lost their link to the thread.
- **"Draft a reply to Sam"** finds Sam's newest email. It failed when the unread emails hadn't been listed first. If several people match, it asks which one.

## 4.90.0 — 2026-12-27

- **Change a reminder by saying so.** "Make that 8 instead", "move the bins reminder to Wednesday", "push it back an hour" and "bring the dentist reminder forward by 2 hours" work straight away, without the model. It says the new day and time back.
- **Timers too:** "add 5 minutes" and "make it 20 minutes".
- **It asks when it can't tell:** 9 in the morning or at night, which of two reminders, and for one that repeats, just this time or every time.
- **"Cancel that"** cancels the reminder you just set, and "undo that" now brings back a reminder you cancelled or moved.
- **More ways to repeat:** "every 3 days", "every other day", "every 3 months" and "every year on 5 March".

## 4.89.2 — 2026-12-27

- Put right after a test on the real house, with its own lights, lists and Home Assistant.
- **A room isn't another light.** One desk lamp on was "2 lights on: Office Desk Light and Office" in "good night", "I'm heading out", "turn everything off" and "what lights are on?". Rooms and groups are no longer counted with the lights in them.
- **Lights on a smart plug or relay count.** A switch called "Balcony Lights" or "Xmas Tree" is in those lists, and "turn off all the lights" turns it off too.
- **"Make it a bit warmer" about a light** changes its colour. The model had turned the brightness up and said it was warmer. "A bit brighter" and "is it on?" work on the last light too.
- **"Turn on the AC"** means the AC, not the switches for its timer. "TV Lights", "the Christmas tree" (called Xmas Tree) and "a ten minute pasta timer" are understood, and "the TV" isn't the lights behind it.
- **"Add milk and eggs to the list" asked for approval,** and added nothing, once any list or calendar had been read: that text was held against every later command.
- **A machine that doesn't answer at all is given up on sooner:** the model after 5 seconds instead of 60, so "my model isn't answering" takes about 40 seconds instead of 90 (the search of your notes still waits for it). A model that's only stopped is reported at once.
- **Snoozing twice** moves the reminder instead of leaving two. "Undo that" brings the first one back.
- **The Today card comes at 7am when morning triage is turned off.** It never came at all.
- The weekly report was two cards. No more "today.." or "on hold?." in what's read out.
- The weekly chartership drafts failed when another note had a name like theirs.

## 4.89.1 — 2026-12-27

- **"Good night", "I'm heading out" and "is the house locked up?" only say what was really checked.** If Home Assistant didn't answer, they said everything was off and locked. Now they say what couldn't be checked, and a lock that isn't answering is named instead of counted as locked.
- **They use the names you know:** "Laundry Window", not `binary_sensor.laundry_window`. A doorbell seeing someone no longer counts as an open door.
- **Email replies** work in longer threads. Before, saving or sending a reply failed there with an error about line breaks. A sender shown as "Smith, Jo" is no longer taken for two people.
- **One odd email doesn't hide the rest.** A message in an unknown character set, or one deleted at that moment, stopped the whole list of unread email.
- **The monthly house list stays** until you deal with it. It was closed a minute after it appeared.
- A leak, fridge or door sensor that drops offline keeps its alert, instead of being called back to normal.

## 4.89.0 — 2026-12-27

- **Repeating reminders:** "remind me every second Tuesday at 7pm to put the bins out", "every weekday at 8:30", "on the 1st of every month". They keep their time when the clocks change, and "cancel the bins reminder" ends them. Marking one done in SirisOS only skips that one.
- **Reminders for another day** no longer need the model: "remind me on Friday at 3 to ring the bank". It says the day and time it settled on. When it could be two ("tomorrow at 7", "next Tuesday"), it asks which. With no time given it's 9 am.
- **Snooze:** say "snooze that", "snooze for 20 minutes" or "remind me again in an hour". If your phone can reach SirisAI (`SIRISAI_PUBLIC_BASE_URL`), the notification has a "Snooze 10 min" button too.
- **"Wake me up at 7"** and "set an alarm for 6:30" send a notification at that time, and it says so: use the phone's own alarm for anything you can't miss.
- **"Turn everything off"** lists the lights, speakers, TVs and heaters that are on, then asks.
- **Fixed:** the Today card never showed reminders due that day.

## 4.88.0 — 2026-12-27

- **"Good night"** answers straight away: what's still on, what's unlocked or open, the first thing tomorrow, the weather and reminders, then "Shall I turn them off?" Say yes and it does exactly that. If you have your own Good Night scene or protocol, that's used as before.
- **"I'm heading out"** does the same for leaving, heaters included. It doesn't offer to turn things off while someone else is home.
- **"Anything I need to know?"**, "what did I miss?" and "is everything okay?" read out what needs you, and "dismiss the second one" works straight after.
- **When the model isn't answering, it says so,** and says what still works, instead of "LLM backend call failed." or "Sorry, I couldn't do that." For a question it quotes the closest of your notes.
- A yes only counts when it's plainly a yes. "Yes, but leave the kitchen on" goes to the model. An offer lasts five minutes, and only things that need no OK are offered.

## 4.87.0 — 2026-12-27

- **It understands the way you talk.** "Can you turn the kitchen light off for me", "kitchen light off", "turn the lights off in the lounge", "lounge lights to fifty percent" and the like now work straight away, without the model. Of 120 everyday requests tried, 85 used to need it.
- **"It" and "them"** mean the last thing you did or asked about in that conversation: "is the bedroom fan on?", then "turn it on".
- **Brighter, warmer, louder.** "Dim the lounge lights", "make it a bit warmer", "turn the tv down", "turn the lamp blue", "close the blinds". The level now is read and the new one worked out.
- **Timers, reminders and lists.** "Set a ten minute pasta timer", "how long left?", "remind me to call mum at 5", "add milk and eggs to the shopping list", "take the milk off the list". A time that could mean two things still goes to the model.
- **Sums, units and days to go** are worked out, not guessed: "15% of 80", "5 miles in km", "how many days until Christmas".
- More questions answered straight away: the next appointment, a jacket, the temperature in a room, what the heater is set to, steps today, what's on a list.
- Something that needs your OK, like a lock, asks for it at once with the right thing named, instead of the model choosing it. It still waits for your OK.
- Fixed: "turn it off" could switch off the kitchen light, because "it" is in "kitchen". Short words now have to be whole words or the start of one.
- Fixed: "undo that" after switching a group of lights undid something older. Groups and "all the lights" can now be undone, and each light goes back to how it was.

## 4.86.0 — 2026-12-26

- **Alcohol counts in readiness.** The drinks you log, in SirisOS or Apple Health, take points off the next morning: 3 for each of the first two and 4 for each after, up to 20. What HRV and resting heart rate already lost comes out of that first, but at least half always counts. The Alcohol tag with no number counts as two drinks.
- **How rested you feel counts**: up to 10 points off when tired, up to 5 on when rested. Tired after drinks counts as one bad night, not two.
- **A logged symptom holds the score down.** Fever, vomiting, flu and the like: 40 at most that day and the next, then 60. A cold, cough or migraine: 60 at most for two days. A sore knee does nothing.
- **Three more parts:** your HRV over the week, how restful the night was (time awake, wake-ups, deep sleep), and how hard the last three days' training was instead of only yesterday's minutes.
- New weights: HRV 28% (was 35), HRV week 6%, resting heart rate 19% (20), sleep 25% (30), restful sleep 8%, vitals 7% (10), recent training 7% (5). A usual morning scores about as it did. Sleep debt works as before.
- **Every kept morning is scored again** by the new rule, this morning's included. Nothing you logged is changed.
- Fixed: a drink logged in SirisOS was ignored when Apple Health already had one that day. One after midnight counts for the evening before.
- A drink or a health note logged by mistake can be taken back.

## 4.85.1 — 2026-12-25

- Documents filed in the morning are dated today, not yesterday
- Until 11am in Melbourne a filed document said it was added the day before, and a car service with no date of its own went on Car Servicing under yesterday. Both now use your time zone.
- pypdf 7.4.2, a security update for the part that reads PDFs.

## 4.85.0 — 2026-12-25

- **Several commands at once, and commands for later, without the model.** "Turn off the lounge lights and the TV", "turn the heater off in 30 minutes", "lights off at 11", "turn the fan on for 20 minutes". The answer says when it will happen. "What's planned?" lists them, "cancel the heater timer" or "undo that" stops one, and they survive a restart. If any part isn't understood the whole message goes to the model. Only things that need no OK can wait. TVs, speakers and heaters can now be turned on and off by quick command too.
- **Interrupt a spoken reply.** On the web page the speaker button becomes Stop, and Escape, typing or the microphone stops it too. Turn on "Talk over replies" and it goes quiet when you start speaking, then answers what you said; "stop" just stops. On the room speakers, "stop" after the wake word now ends the conversation instead of listening for more.
- **New models are compared by themselves,** once, overnight. With only one model installed, a card offers to download another to try. The checks page has "Copy the result". `SIRISAI_COMPARE_NEW_MODELS`.
- **Events from email.** Bookings and invitations become a card: "Dentist, Tue 3 Nov at 2:30 pm. Add it?" Nothing is added without a tap, the day and time must be written in the email, and email text only goes to your own model. `SIRISAI_EMAIL_EVENTS_MINUTES`.
- **When to leave.** "Leave by 8:45 am for Dentist: about 25 minutes' drive, 10 more than usual with the traffic." Off until you set `SIRISAI_LEAVE_BY=waze`, which uses Home Assistant's Waze Travel Time. Waze sees the zone you're in and the event's address.
- **Price watch.** "Tell me when this drops below $300", with a link. Checked daily from the price the shop publishes; one that blocks or doesn't publish it is said straight away.
- **Trial runs.** The approval for a new Home Assistant automation says how often it would have run in the past week, from Home Assistant's history. A new routine says how often it will run and which steps will stop for your OK. The web page shows approvals in plain words.
- Fixed: saying "undo that" taught SirisAI that undoing was the right answer to the request before it, which could skew which tool it picks. What it had learned that way is ignored.
- **One Today card.** Problems, clashes, events, bills, parcels, emails to answer, birthdays and reminders in one card, instead of a card each. "Show each one" brings the separate cards back. `SIRISAI_TODAY_CARD`.

## 4.84.0 — 2026-12-25

- **What woke you up:** the times you were awake for 5 minutes or more, against the bedroom's temperature, noise and movement in Home Assistant (`GET /siris/hub/v1/health/woke`). It compares with your unbroken nights and the rest of the night, so a room that's always warm or noisy isn't blamed
- The bedroom's sensors are found by name, or you choose them. Each night is read once, the morning after, because Home Assistant only keeps about 10 days
- **A check-up for a plant** (`POST /siris/plants/check-up`): from a photo and how it's watered, how it looks, what's likely wrong, what to do, and whether to water it more or less
- **Safe shutdown in a power cut** (`POST /siris/servers/{name}/power-cut`): sets a Debian or Ubuntu server up to turn itself off before the UPS runs out, with a practice run that goes all the way to the shutdown command without turning anything off
- What's costing your sleep looks back a year for anything too rare to weigh over 6 weeks, and says so

## 4.83.0 — 2026-12-25

- **"Brief me on Melrose East"**: one page from Siris with where it stands, the latest, decisions, people, what's open and lessons, each linked to its note
- **"What did I know about the GVW Dashboard in October?"**: what a note said on a past date, and what has changed since
- Once a week the daily question is a fact that has probably gone out of date, such as the car's kilometres. "Still right" leaves it for six months, and a new figure goes on the note
- When you mention someone whose note says very little, a card offers to add your sentence to it. Nothing is added without a tap
- In early January, "2026 in review" is written to Siris: what you decided and how it turned out, lessons, and what you finished and learned. No tasks
- The monthly test of the notes' backup is watched, and you hear about it only if it fails

## 4.82.0 — 2026-12-24

- Last night's tags beside How rested, filled in from Apple Health: awake over an hour, how many times you woke, slow to fall asleep, late to bed, awake early and little deep sleep
- The number of wake-ups that counts as a lot is learned from the mornings you felt less rested; it's 3 until there's enough to go on
- What's costing your sleep weighs them too, by how rested you felt and your readiness

## 4.81.1 — 2026-12-24

- Restarting a service asks for the password on a server that only allows reboots without one
- The list of services on a busy server came back empty: only the last 6,000 characters of it were kept

## 4.81.0 — 2026-12-24

- **SirisAI asks for a server's sudo password when it needs one**, instead of stopping at "needs passwordless sudo". Restarting a service, installing updates, restarting or shutting down a server, one `sudo` command in chat, and changing a job in a system cron file all do it. A server with a passwordless rule still never asks.
- The password is used once and never kept. It isn't in the audit log, the chat, the attention feed or anything the model reads, and it reaches the server on ssh's stdin, not in a command. Five wrong ones stop it for 10 minutes. It comes after the approval PIN, not instead of it.
- **`ssh_restart_service`**: "restart nginx on the NAS" has its own tool, and the feed's Restart button uses it. It needs the PIN and is never approved by voice.
- `GET /siris/servers/{name}/controls`: the services that can be restarted, failed ones first, and a restart or shutdown that's waiting.
- A server that can't be reached says which and why from `/siris/tools/{name}/run`, not just "failed".

## 4.80.2 — 2026-12-24

- Pages that wait for your calendar are quick: today's plan, trips, health, the summary and SirisOS's Home. SirisAI signed in to iCloud and listed your calendars again for every question, about 2 to 3 seconds each time. It now keeps the last answer, refreshes it behind the scenes every 5 minutes, and reads the calendars side by side
- An event you add through SirisAI shows straight away, and checking for clashes still asks the calendar itself
- The same weather question within 5 minutes is answered from the last one
- To-do lists Home Assistant calls unavailable aren't asked for, so they no longer fail on every read

## 4.80.1 — 2026-12-24

- SirisGym is called SETSTRA in SirisAI's answers and reports
- Chat replies no longer wait for the server's temperature sensors, which take up to half a second to answer on some
  machines. They're read in the background and the last reading is used. This is also what kept failing the tests now
  and then.

## 4.80.0 — 2026-12-24

- **Names the plant in a photo**, for SirisOS's new Plants page: what it looks like, how sure it is, what else it could be, how thirsty that kind of plant is, the light it likes and a tip.
- The photo is read by the vision model on your own machine (SIRISAI_VISION_MODEL) and isn't kept by SirisAI. It's a guess to check, and SirisOS says so.
- `POST /siris/plants/identify` (a photo). No new settings.

## 4.79.0 — 2026-12-24

- Toothbrushing from Apple Health is kept, for the "electric toothbrush at least 80% of nights" goal in SirisOS.
- Only a brush at night counts: from 5pm, and until 4am, which is still the night before. Twice in a night is one night.
- The SirisOS iPhone app sends it from version 0.22.0.

## 4.78.1 — 2026-12-23

- When Hermes can't do a task, SirisAI says so and why. A failed run used to come back looking like an answer, so a rebuild that never happened could be reported as done
- "Rebuild and restart" uses SirisAI's own updater when it's running (checked, and rolled back if it isn't healthy), and says when SirisAI is already on the newest version. Without the updater, Hermes still does it
- "Fix it" on a card about something else no longer offers to rebuild SirisAI
- A server that's on but turns SirisAI's login down says that, with what to do, in one quiet card. It used to say the server "isn't answering"
- "Test my services" gives Hermes a word to answer, instead of only checking it's there
- A failed approval is explained in plain words, without the web address

## 4.78.0 — 2026-12-23

- Siris AI knows your body measurements: ask "what's my waist", "are my arms growing" or "how close am I to my waist goal" and it answers from the Body tab in My SETSTRA, left and right included
- They count in your health in general: the health overview mentions a recent measurement, and Insights says when your waist is changing and what your weight did over the same time
- The monthly report shows each measurement in its own unit; body fat used to say "cm"

They don't change your readiness score, and they stay off cloud models like the rest of your health data.

## 4.77.0 — 2026-12-23

- Ask how your week is looking and SirisAI answers from SirisOS Health's "Your week, together" card: recovery, training, sleep and body measurements, and what stands out across them.
- New tool `health_week`. SirisOS does the sums by rules; SirisAI only reads them. It's private health data, so it never goes to a cloud model, and guests can't ask for it.
- Once this is running, the card in SirisOS shows **Ask SirisAI about it**.

## 4.76.0 — 2026-12-23

- Say "dig deeper" and SirisAI takes a hard question apart, looks each part up in your notes and gives a fuller answer.
- It works on your last question ("dig deeper"), or on one of its own ("dig deeper: why did the design change, and what did it cost?").
- It ends with the notes it used, and says which parts your notes had nothing on. Those lines are written by code, not the model.
- A fact is only used if it points at a note that was really read, and any figure in it is in that note.
- It takes longer than a normal answer, as it asks the model several short things in turn. After two minutes it stops starting new parts and says what it didn't get to.
- The same model as now, loaded the same way. No new settings.

## 4.75.0 — 2026-12-22

- SirisAI and SirisOS update themselves overnight, at 4 am after both apps' backups. If a new version doesn't start properly, both go back to the version before, and you're told why. Turn it on once with `make auto-update` in `deploy/`
- SirisOS updates on its own too: before, nothing noticed a new SirisOS unless SirisAI had one as well
- A version that was rolled back isn't tried again until there's a newer one, and an update missed overnight waits for the next night rather than restarting things in the day
- There's always a backup from the last 12 hours before an automatic update; one is made if not
- The updater and `make update` now work when SirisAI and SirisOS each run from their own folder. Before, both only worked for the two together from `deploy/`
- "Update by themselves" is in Settings: auto, notify or off
- An update cut off by the server restarting no longer stops every later one
- Two changes waiting for a version number each get their own, and the number is never written into a workflow file, which GitHub refuses

## 4.74.2 — 2026-12-22

- The folder for changes waiting for a number is kept when it's empty, so the next branch's note never conflicts.

## 4.74.1 — 2026-12-22

- Version numbers are given on `main` when a change merges, one at a time, so two sessions can't claim the same one.
- A change brings a note in `changes/` instead of a number. Its README milestone gets its number then too.

## 4.74.0 — 2026-12-22

- Siris asks about one project at a time, and can undo a change to your notes.
- **Is it finished?** When every task on a project is ticked, a card asks once: Finished (its note goes to the archive) or Still going.
- **Active or on hold?** Idle projects come one at a time as a card, longest idle first, instead of three together in Sunday's message. One card waits at a time, and a project isn't asked about again for four weeks.
- **"Undo the last change to the Vehicles note"** in chat takes back what was learned, edited, merged, ticked or moved. What was added since stays.
- You're told when the nightly copy of the notes on the NAS hasn't worked for two days.
- Needs Siris 3.64, which SirisAI pulls by itself.

## 4.73.0 — 2026-12-22

- The weekly review in Siris keeps what you learned, and no tasks.
- It holds what was learned about each GVW project, decisions, lessons, and what you learned at work, in life and in the home lab. Gone from it: finished and open tasks, overdue items, idle projects, training, sleep and app release counts. SirisOS, the morning brief and "how was my week?" still have those.
- A week that taught nothing gets no note.

## 4.72.0 — 2026-12-22

- The morning tags look after themselves: more that Apple Health fills in, unused ones go, and one is offered instead.
- **More from Apple Health:** naps are ticked for you now (a sleep that starts between 9am and 9pm, 10 minutes to 4 hours; still not counted in the night). New tags it can fill in: Little daylight, Hard day, Mindful session and Low mood when it already sends them; Lots of caffeine and 10,000 steps are kept for later.
- **What you never use goes:** once a week, a tag you've never tapped and Apple Health hasn't ticked in 60 days comes off, after 21 mornings of using the tags or rating your sleep. What you recorded stays, and you can put it back.
- **One is offered instead,** those Apple Health can fill in first. Turn it down and it's never offered again.
- `GET /siris/hub/v1/health/tags` adds `front` (the ten to show first) and `auto` to each tag, plus `suggest` and `removed`. `PUT .../health/tags/list` adds a tag or turns a suggestion down.
- **Fixed:** late workouts had not been weighed against your sleep since 4.63, as an evening without one counted as "not known".

## 4.71.0 — 2026-12-22

- Energy in SirisOS Health is the same number as the charge in My SETSTRA.
- **Why they differed:** they were two different sums. The charge starts at your readiness and takes 2.5 an hour, plus something for each workout. Energy started higher (25 + three quarters of readiness), took 1.6 an hour, and counted active energy, stress and rest.
- My SETSTRA now sends today's charge (`PUT /siris/hub/v1/health/charge/app`): where it started, when you woke and what each workout took. Energy counts down from those by the app's rule, so it's right while the app is closed. Chat and the voice morning say the same number.
- Before the app has sent anything that day, the app's rule runs on what SirisAI knows, marked as estimated. Without My SETSTRA, or after a week without it, energy is worked out as before.

## 4.70.0 — 2026-12-22

- Reply on a card in SirisOS: SirisAI knows which card you mean, and an answer to its daily question is saved straight away.
- **The daily question** ("Siris doesn't know this yet"): what you type on its card is saved to the note it's about, in your words, without waiting on the model. The card goes, and it isn't asked again. "Not sure", or a question back, is answered as usual and the card stays.
- **Any other card:** SirisAI reads what you typed together with the card's title and text, and keeps its tools, so a few words are enough.
- `POST /siris/chat` and `/chat/stream` take `card` (`id` for one of SirisAI's own, or `title`, `body` and `app`). See `app/cortex/card_reply.py`.

## 4.69.0 — 2026-12-22

- SirisAI carries on a conversation, and stops saying "I can't do that" or making up a lookup when you were only talking.
- **Just talking gets no tools.** Ollama tells llama3.1 to answer any message sent with tools with a function call, and SirisAI sent some with every message. "I've had a pretty rough day at work" got an invented web search and yoga class. Small talk, how you feel, opinions, jokes, writing and follow-ups on what it just said now go without. Anything naming something it can look up or do keeps its tools: no test question that needs one lost it.
- **A second try.** If it still says "none of these functions can help", or says it searched when nothing ran, it's asked once more without tools.
- **It no longer loses the question.** When a chat or a lookup was too long for the model's memory, Ollama quietly dropped the oldest messages, even the question being answered. SirisAI now cuts long results and old exchanges itself, and always keeps the question.
- A short follow-up is sent to the model its question would go to, not always the fast one, when two models are set up.

## 4.68.0 — 2026-12-22

- Siris asks one good question a day, writes a weekly review about your work and life, and keeps app releases apart.
- **One question a day** at 7 pm, the best one, instead of three on Sunday: first anything you asked that Siris had no answer to. Reply in chat with a few words. None on Fridays or Sundays, which have their own.
- **The weekly review** says what changed on each GVW project, what you decided, what you learned and what's still open, in your notes' own words, with the apps in one line. The model only writes the opening.
- **App releases move to each app's history note** overnight, once its current state is up to date, so the app's note says what's true now.
- **Marked an answer wrong?** The next morning a card asks which note has the right one. Your pick comes first next time, and the nightly search test asks that question from then on.

## 4.67.0 — 2026-12-22

- Your top 20 tested every night, asking when it isn't sure, checking whole answers, and fewer tools and cards.

- **Your top 20**, on the checks page (`/checks`): the things you ask or say most, yours to change. Everyday questions (weather, lights, locks, who's home, what's playing, downloads, episodes, sleep, bills, parcels, the server) are now read straight from the service and answered without the model. All 20 are tested every night, reading only; one that fails two nights running is a card.
- **"Did you mean the Lounge Lamp or the Lounge Lights?"** SirisAI asks when two or more devices fit about equally well, whether a quick command or the model chose one. Answer with a name, "both" or "neither"; it remembers what you meant. "Turn on the lounge lights" does all of them, and "turn off all the lights" no longer needs the model.
- The weekly test of choosing tools also checks the details: the right room, person or time. Some of its requests use your own lights and switches. Nothing is switched.
- Questions you marked wrong are asked again at night and the whole answer is checked, by rule and then by the model on your own machine. Three right nights and it's put right.
- **Tools** on the checks page: the ones nobody uses, to hide in one go. A hidden one you ask for by name still works, and comes back once it's used.
- **Cards** on the checks page: which kinds you act on and which you don't. Turn a kind off and it goes in the weekly summary; anything urgent or waiting for your OK is still a card. New setting `SIRISAI_QUIET_CARDS`.
- SirisAI's own nightly tests no longer show in the chat history or the speed figures.

## 4.66.3 — 2026-12-21

- Every kept morning is scored again by the new sleep rules, this morning's included, and all sleep is scored against your target.
- This morning was left out when the rules changed, so 7.3 h against a 7.5 h target still scored 100 for the rest of the day. It's now scored again with the rest of the history (up to 120 mornings) the first time readiness is asked for after the update.
- A morning My SETSTRA scored by the old rule isn't used until the app sends it scored again.
- The sleep score's Duration, the week's report, "You need", the bedtime suggestion and the gym coach's sleep advice go by the sleep target set in Health (7.5 h unless changed). They went by what you usually sleep.

## 4.66.2 — 2026-12-21

- A date that doesn't exist, such as 30 February, is refused clearly instead of answering with a server error.

## 4.66.1 — 2026-12-21

- Three crashes the first weekly fault tests found: a blank name when asking about people, a Synology that sends no details, and speech-to-text that hears nothing.

## 4.66.0 — 2026-12-21

- Why an answer was given, a test of your real services, where the time goes, meeting prep and one weekly summary.
- **"Why did you say that?"** (or "how do you know?", "where did you get that?") answers from a record of the turn, not the model: the tools it used, the notes and memories it had, or that it looked nothing up.
- **A checks page at `/checks`** (linked from the web UI):
  - **Test my services** makes one safe read from everything that's set up, and says what's broken and how to fix it. "Test my services" in chat does the same.
  - **Speed** shows where a typical reply's time goes, the slowest recent questions and the slowest lookups.
  - **Compare models** tries each installed model that can use tools on the test questions and your own recent ones, then gives a card with a switch button when one is clearly better. "Compare the models" in chat starts it too.
- **Meeting prep:** half an hour before a meeting, a card with what Siris says about it, open tasks, who's coming and when it last met. Only when there's something to say, and it never pushes (`SIRISAI_MEETING_PREP_MINUTES`, 0 = off).
- **One weekly summary** on Sunday: what to fix, what SirisAI did, what it learned and how it ran. The audit digest no longer has a card of its own while it's on.
- **Fewer tools offered per question** (about 15% fewer tool tokens), with none of the test questions losing the tool they need (`SIRISAI_TOOL_SELECTION_NARROW`).
- **Fault tests every week** (`tests/faults/`, `.github/workflows/faults.yml`): every tool and route against services that are down, refusing the key, answering with a login page, empty or missing values.
- **Fixed: the Synology NAS only answered once after each restart.** Reading its status closed the connection for good. The new service test found it.
- **Fixed: switching to a trial model lost its settings** (keep loaded, context size, thinking, fallback address).
- UniFi lists go past 200 devices, and the Radarr and Sonarr calendars start from today in your time zone, not yesterday in the morning.
- The weekly tool-choice check no longer holds up chat while it ranks tools.

## 4.65.0 — 2026-12-21

- A stability sweep of every tool, route and job, and what it found. All 248 tools and 241 routes were run against stand-ins for every service answering well, wrongly, emptily and not at all.
- **Background jobs no longer lose the model.** Email reply drafts, memory suggestions, the memory tidy-up, receipts and the nightly tool-choice check each opened the model's connections in a way that failed every second call ("Event loop is closed"). They share the app's now.
- **Faster answers.** Siris's engine stays loaded for lookups (`SIRISAI_BRAIN_KEEP_WARM`, on), so the notes lookup before each answer is about five times quicker. It uses about 60 MB of memory.
- **The daily brief:** "Today" is only today's events (it read the next 24 hours, so tomorrow's early flight sounded like today's), times read as 09:30 or "all day", and queued notifications are cleared only once they're in the brief.
- **Radarr and Sonarr's whole download queue is read,** not the first 10.
- **Tautulli refusing a request says so,** instead of "nothing watched".
- **Failures in plain words.** A tool says "Plex refused SirisAI's key or login (error 401); it may have expired", not the raw error with its address. The audit log keeps the original.
- **A job stuck for two hours is reported** in the breakage alerts. Before, a job that never finished raised nothing.
- Missing or empty fields from Home Assistant, Plex, Docker, Frigate, UniFi and others no longer fail the whole tool, and a failing service gives a clear 502 instead of "Internal Server Error".
- Numbers that are far too big, made-up document ids and unreadable request bodies are refused clearly.
- FastAPI, Starlette, python-multipart, pypdf and Pillow are updated, clearing their known security advisories.

## 4.64.0 — 2026-12-21

- Looks after Siris: checks the notes for faults every night (the morning brief says if something needs you), makes photos smaller before keeping them, only files something from the day's chats when it can quote you saying it, and once a week raises notes that disagree so you can say which is right

## 4.63.1 — 2026-12-21

- Second Brain: no more nightly "cleared (empty)" saves when nothing was cleared, and the nightly digest counts only what the brain kept.

## 4.63.0 — 2026-12-21

- Readiness scores last night's sleep against the sleep target set in Health (7.5 h unless changed), not what you
  usually sleep: 7.3 h against 7.5 h now scores 93, not 100. Any sleep debt takes points off (3 for every 7 h owed,
  up to 15), not only from 7 h owed. Every kept morning is scored again (`RULES` 6). The same rule as SETSTRA 0.83.
- My SETSTRA's kept mornings are used as they are (`PUT /siris/hub/v1/health/readiness/app`), so SirisOS and the
  app never show different readiness again (they were 91 and 93). Days it didn't send are worked out here.
- Yesterday's tags (`GET`/`PUT /siris/hub/v1/health/tags`): late caffeine, alcohol, enough water, a late meal,
  late screen time, a late workout, stressed, a nap, feeling sick, travel. Ticked from Apple Health where it knows;
  yours win. Sleep factors weigh each against the next night.
- What your mornings say (`rested_learning` in the health overview and the sleep plan): how readiness and hours
  slept follow How rested you feel, the sleep you had on rested and tired mornings, and a suggested target.
- Cron: Hermes Agent's own scheduled jobs (its jobs.json) show in the overview and can be changed, paused,
  resumed, run and removed through `hermes cron`. The system's jobs in /etc/crontab and /etc/cron.d can be changed
  and removed where SirisAI connects as root or has sudo without a password. A failed Hermes job is raised.

- Readiness against your sleep target and any sleep debt; My SETSTRA's mornings used as they are; yesterday's tags; learning from How rested; Hermes Agent and system cron jobs

## 4.62.0 — 2026-12-21

- Gym effort: SETSTRA's own score, sent by SirisOS with the workout, is reported as it is
- Fixed a test that failed only in the full run: the sleep-debt rescore test now starts from the default settings, as the suite shares one database.

## 4.61.0 — 2026-12-21

- Bills and calendar trips can be deleted from Life Admin
- `DELETE /siris/bills/{id}`: the bill is kept as `removed`, so it leaves every list (even `?all=true`) and Needs you,
  and checking email again doesn't add it back.
- `POST /siris/travel/hide {key}`: a trip from the calendar leaves Life Admin and Needs you. The calendar event isn't
  touched, and "Away while I'm gone" for that trip is turned off.

## 4.60.0 — 2026-12-20

- Sleep debt is the hours owed against 7.5 h a night over 14 nights, with a sleep target and an on/off for readiness, kept in step with My SETSTRA
- Sleep debt is now the total owed, not an average: the sum of (target − hours slept) over the nights on file in the
  last 14 (at least 7), never below nothing. It counts in readiness (15%) from 7 h owed, which scores 80; 35 h scores
  nothing.
- New settings `health_sleep_debt` (target_h, 7.5 by default; in_readiness, on by default), with
  `GET`/`PUT /siris/hub/v1/health/sleep-debt`. The newer change wins (`updated_at`), so SirisOS and My SETSTRA stay in
  step whichever app changed them. A change scores every kept readiness morning again, this morning's included.
- The overview's `sleep` carries `debt_h`, `debt_nights`, `debt_target_h`, `debt_in_readiness`, and the overview has
  `sleep_debt_settings`. Tonight's bedtime and the bedtime nags use the hours owed.
- Readiness `RULES` is 5, so the kept mornings are scored again once by the new rule.

## 4.59.0 — 2026-12-20

- Cron jobs can be added, changed, switched off, watched and removed from SirisOS's Server tab (needs SirisOS 12.58)
- A job's name is the comment above it: it can be changed, and it goes when the job does
- Jobs say what would stop them working: a reboot that needs root, sudo, a % that isn't escaped, a ./ path
- An ordinary comment is no longer listed as a switched-off job
- A watched job stays watched when its command changes

## 4.58.2 — 2026-12-20

- Siris notes: a clash between two saves keeps both sides, instead of leaving conflict markers in the note or blocking every save
- "What have I watched?" is always your own Plex account, whoever's name came up before

## 4.58.1 — 2026-12-20

- Learning from a chat: when the model is busy SirisAI waits and tries again, instead of saving something vague from the weaker model
- "Learn from this" itself, and what was said back to it, is no longer part of what's learned; a lesson has to name who or what it's about

## 4.58.0 — 2026-12-20

- Siris keeps what Brad tells it, not what he asks
- The nightly dream, and learning from a quiet chat, use only Brad's statements: not his questions (with or without a question mark), SirisAI's answers, or test runs.
- Notes about what someone watched, "nothing found", how the assistant should behave, passing status and passwords are refused, in chat too.
- The weekly health snapshot, monthly health note and weekly home lab log no longer go in Siris. Health and the audit log already have them; the monthly report still shows in SirisOS.

## 4.57.0 — 2026-12-20

- Learns from conversations by itself: once a chat has been quiet for half an hour it files lasting facts on the right Siris note and remembers your preferences and corrections. "Learn from this" does the same at once, instead of saving an empty note
- Every fact or preference it keeps has to be in your own words in the chat; text from web pages and emails is never learned from, nor are passwords. `SIRISAI_LEARN_FROM_CHATS=false` turns it off
- Your preferences are read on every turn, a short follow-up ("who made it?") is looked up with the question before it, twice as much of a chat is remembered, and "what did we decide about..." brings back earlier chats
- Before saying it couldn't find something, SirisAI looks in your notes with your own question, then with other words for it
- Self-tests: a wrong answer is asked again before it counts, nights are counted by date and by question, and the card names the question
- Notifications: repeats are held back; secrets are hidden from stored messages, memories and logs
- `GET /siris/brain/archived` lists archived notes, for SirisOS's Archive list

## 4.56.0 — 2026-12-20

- Where you are: SirisOS can pick which Home Assistant person is you
- `GET /siris/hub/v1/whereabouts` lists `people`, and `?person=` follows that one; `SIRISAI_WHEREABOUTS_PERSON` is used when none is picked
- `.env.example` has the two whereabouts lines, which worked but were never listed

## 4.55.0 — 2026-12-20

- Every thing from a receipt carries its receipt, and things without one can be given it
- A thing already in the list with no receipt is given the one just added, instead of being skipped
- A tax invoice read as a bill keeps its file, so the things from it open the receipt
- Things with no receipt are matched once, then daily, to a kept receipt: only when two of its name, price and shop agree and the dates are within two weeks
- `POST /siris/things/{id}/receipt` keeps a photo or PDF as a thing's receipt; `PUT /siris/things/{id}` takes `document_id`; `GET /siris/things` carries `receipt` and lists up to 500

## 4.54.0 — 2026-12-20

- Receipts added by hand: a photo or PDF kept with its file, and what was bought added to Things
- `POST /siris/documents/receipts` (`from_email.upload`): things already in Things from the same purchase aren't added again; kept even when the local model's down
- A letter that turns out to be a receipt keeps its file and skips things already there

## 4.53.1 — 2026-12-19

- Readiness kept from part of last night is worked out again when the night arrives; a night counts once it's 3 hours
- Tests: `test_slow_second_brain_jobs_do_not_hold_up_the_scheduler` runs only the proactive job beside the brain jobs; the other real jobs started at boot took the scheduler's threads on CI, so the proactive check ran too few times in its 0.15 s.

## 4.53.0 — 2026-12-19

- Sleep debt in readiness: the average a night short of 8 hours over the last 14 nights; significant debt is a factor of its own, and kept mornings are scored again
- `scores.sleep_debt` and a `sleep_debt` readiness factor (15%) when the 14-night average is 0.75 h a night or more short of 8 h; the same rule as SETSTRA's.
- `overview.RULES = 3`: every kept morning is scored again once, this morning's kept as it was.

## 4.52.0 — 2026-12-19

- Sleep counted and scored as My SETSTRA does, and readiness history scored again
- A night sent a segment per stage (the SirisOS iPhone app) is worked out as My SETSTRA works it out: the pieces
  asleep less than two hours apart, time recorded by both the iPhone and the Watch counted once (it used to be added
  twice), and awake or in-bed pieces no longer stretch the night. The app's nights always replace the one on file.
- The sleep score is My SETSTRA's: duration (50%), restful (15%), deep and REM (15%) and regular bedtime (20%), with
  Good, Fair or Poor, its parts and advice (`sleep.band`, `sleep.parts`, `sleep.advice`).
- The kept readiness history is scored again once by the new rules, and again from any past day whose figures change
  (a night sent again), so the trend lines up with the app's. This morning's stays as it was kept.

## 4.51.0 — 2026-12-18

- Spoken conversations keep listening for a follow-up until they end
- `/siris/voice/converse`'s final event adds `ends_conversation`: true when you close it on its own ("thanks",
  "that's it", "no", "goodnight"), SirisAI's whole answer is a goodbye ("You're welcome, sir."), you said "stop",
  nothing was heard, or the turn failed; never while SirisAI has just asked something. `expects_reply` is unchanged.
- The HUD keeps listening after each answer while `ends_conversation` is false, and stops when you're quiet for 8 s.
  A follow-up now waits 8 s for you to start, then gives you the full 12 s to say it (it used to cut off at 8 s).
- SirisOS 12.46 does the same on its Siris screen and in the iPhone app.

## 4.50.0 — 2026-12-18

- Go-to-bed nudges: after lights out, up to four more while you're still up, each one different
  - Every 20 minutes while Home Assistant shows a light on or the TV playing, firmer each time, written from
    tomorrow (the first event, the wake-up, the week's sleep and the rested score), never the same line two nights running.
  - They stop when the lights go off, on "Going now", or after the fourth. One at most when Home Assistant can't say.
  - Lights out and its follow-ups now reach the phone through SirisOS (12.45 never holds them for "asleep"), not ntfy,
    which held them in quiet hours. They carry on past midnight.
  - `SIRISAI_HEALTH_BEDTIME_NAGS=off` keeps just the one lights-out cue.

## 4.49.0 — 2026-12-18

- **Sleep: an 8-hour plan** (`app/health/sleep_plan.py`). It takes a target (8 hours) and a wake-up time (set, or your usual one) and works out the lights-out time to aim for: wake minus the hours minus 15 minutes to fall asleep. Tonight's lights-out starts at the time you usually fall asleep and moves 15 minutes earlier each week, once you've been asleep by it on 5 nights. It stops at the goal. A calendar event early tomorrow still brings it forward.
- **Lights out, in place of winding down.** When the plan is on, the wind-down nudge goes. Instead, one "Lights out" card and notification comes at lights-out, and only while a light or TV is still on in Home Assistant. It offers nothing to ask SirisAI, and it closes itself an hour later. With the plan off, wind-down works as before.
- **The caffeine cut-off:** 8 hours before tonight's lights-out.
- **How rested you feel:** a morning rating from 1 to 5, kept as the day's `rested` metric (4 is 80%). After three weeks averaging close to the target while rating most mornings tired, the plan suggests a GP, as guidance and not a diagnosis.
- **More of Apple Health in what's costing your sleep.** `sleep_factors` now also weighs caffeine after 2pm, eating after 8pm, little daylight, a mindful session, a low mood day and a hard day, and reports how rested you felt the next morning. Apple Health's alcoholic drinks and sleeping breathing disturbances now come in, and caffeine and food after 2pm and 8pm are worked out from when each was logged.
- Hub: `sleep_plan` on the health overview; `PUT /siris/hub/v1/health/sleep-plan` and `POST /siris/hub/v1/health/rested`.

## 4.48.3 — 2026-12-17

- **Brain self-test (Glenbrook kennel, wrong 4 nights):** the model asked `recall` (saved memories), which only held something unrelated, and gave up. `recall` now looks in Brad's Siris notes too (top 3 matches as `from_your_notes`), so a question about his world finds the note whichever tool it picks.
- **Plex self-test (wrong 3 nights):** the check counted only Brad's last 5 as his, while the model read 10, so a right answer naming Iron Flame (his 7th) was judged "someone else's". It now counts his last 50.
- Once every question is right, the "After updating to 4.48.0" card closes itself.

## 4.48.2 — 2026-12-17

- Plex questions about people by the names you use: Dom, Ryan, Mum, a close spelling; who's watching now and their stats too
- On 18 Dec "What did Dom watch last?" and "What was the last thing Ryan watched?" were answered "hasn't watched anything" while "What did I watch last?" worked. Dom and Ryan are Tautulli display names (Brad's names for his Plex users), not usernames.
- `TautulliClient.find_people`: a display name, username or email exactly; else whole words of it ("Vy", "Gatsby and Vy"); else a word starting with it ("Mum" is "Dad & Mum", "Rosie" is rosiem433); else a close spelling with the same first letter ("Terry" is Terrie, "Mikhael" is "Mikael & Lavina", but "Sarah" isn't Mariah).
- History, what's playing now (`tautulli_current_activity`) and stats (`tautulli_home_stats`) all take a person's name. A name nobody has answers "Nobody on Plex is called X" with the list of people, instead of an empty history the model read as "watched nothing"; someone who really watched nothing gets a note saying so.
- History and current streams carry each person's display name (`name`) beside the username. The tool descriptions tell the model to pass the person's name.
- New tool-choice cases for "what did Dom watch last?" and "what is Ryan watching right now?".

## 4.48.1 — 2026-12-17

- Wind-down card goes at bedtime and never fails into Ask SirisAI; Fix it restarts every exited container on a card, and Stop tracking them
- The "Time to wind down" card closes itself once bedtime has passed (it stayed until tapped, so it was still there the next morning).
- Wind down never ends in an error: when Home Assistant can't be reached the card still closes, saying the lights weren't dimmed. Before, a failure became a "That didn't work" card offering Ask SirisAI.
- A health warning listing several exited containers ("Container 'radarr' is exited; … 'stirling-pdf' …; … 'sonarr' …"): Fix it restarts every one and only calls it fixed when they're all running. Before, it fixed one (Radarr, as a service) and the card came back at the next check for the others.
- Those cards also offer "Stop tracking them", for containers stopped on purpose.

## 4.48.0 — 2026-12-17

- Reliability from a full test of SirisAI: every chat turn ends with an answer (a failed or made-up tool is read back to the model, which can try another, and plain words follow if it can't); a question can't record anything (a made-up decision was filed in Siris); Home Assistant lists the real lights, doors and sensors instead of a guessed id answering 'off'; your own calendar over Home Assistant's media one; Plex history finds people by nickname; number checks rewrite the answer instead of a contradicting 'Correction'; an evening brief about tomorrow, with what the urgent item is; gym 'this week'; sharper routing for movies, TV and weight

## 4.47.1 — 2026-12-11

- The SirisOS apps tool no longer lists the Engineering Reviewer, APD PM or GVW Timesheets, which SirisOS has removed

## 4.47.0 — 2026-12-11

- Model server watch: the GPU gone, missing models and the context size; container setup drift; Obsidian reached directly
- **The GPU gone** (`app/upkeep/model_server.py`, every 15 minutes): when Ollama has models loaded and none is on the GPU, or `nvidia-smi` on the server hosting Ollama fails (matched to `SIRISAI_SSH_HOSTS` by address, or `SIRISAI_GPU_SERVER`), one urgent push and card say why, e.g. "an NVIDIA driver update is waiting for a reboot", with a reboot of that server to approve (`ssh_power`, which always asks). On 4 Dec an automatic NVIDIA update without a reboot left Ollama on the CPU, and only Hermes noticed. Sunday's report now also says when an NVIDIA update is installed and waiting for a reboot, or available. The GPU reload fix (4.30.0) leaves a GPU that's gone altogether to this.
- **Missing models**: every model SirisAI is set to use (chat, fast, vision, embeddings) is checked against Ollama's list; a missing one is a card, and **Pull it** downloads it. The 4 Dec container reset came back with no models.
- **The context matches the server**: `SIRISAI_OLLAMA_NUM_CTX` now defaults to -1, which reads the context Ollama uses for the chat model and sends none of its own, so every app shares one loaded copy (8,192 is asked for only when the server's is smaller; a number still forces one). SirisAI's 8,192 against Ollama's 16,000 made Ollama load llama3.1 twice and push the vision and embedding models off the GPU. The setup check says when a forced context differs from the server's, or the server's is too small.
- **Container setup drift** (`app/upkeep/drift.py`, hourly): a known-good snapshot of the setup of the containers in `SIRISAI_DRIFT_CONTAINERS` (ollama, sirisai, sirisos, obsidian): the environment they were given (not the image's own), the GPU, restart policy, network, storage and ports. Anything lost or changed is a card with the old values to put back ("ollama lost the GPU and LLAMA_ARG_CACHE_RAM=0"); **This is fine** takes the new setup. Secret values are never kept, only whether they changed.
- **Obsidian directly** (`app/upkeep/obsidian_direct.py`): once Obsidian's Local REST API is bound to all interfaces, SirisAI finds it answering at the obsidian container (checked to be the Local REST API) and offers **Use it**: it switches over without a restart, drops Obsidian from `SIRISAI_INTEGRATION_COMPANIONS` and stops the relay, which dies whenever Obsidian restarts.

## 4.46.0 — 2026-12-11

- Receipts and bills stay documents, not notes in Siris; empty captures cleared nightly; summaries that echo the prompt aren't written
- **Receipts and bills aren't notes** (`documents/service.py`):
  - A photographed or uploaded receipt or bill, or anything titled a (tax) invoice, is kept in the document store (`documents_search`) and SirisOS, not filed as a note in Siris.
  - Email receipts already worked this way.
  - Only a lasting fact reaches Siris, as one line on its note: a car service, log book service or tyres goes on Car Servicing, with the date, the work, the garage and the amount. Fuel adds nothing.
  - Between 10 and 11 December the inbox had made six receipt notes, and "TAX INVOICE" had been filed as an active project under Career.
- **Empty captures cleared nightly:** an inbox capture with nothing in it, older than a day, is deleted restorably before the sort (vault engine 3.06, `empty-captures`). One had waited since 28 November.
- **Summaries must say something:** a summary needs two bullets of four or more words that aren't headings. One had come back as the prompt's own headings ("The current state is:"), so a reply like that is skipped and tried again another night.

## 4.45.0 — 2026-12-10

- Whereabouts lists Home Assistant's zone names (`zones`), so SirisOS can ask which ones are the gym and work
- Self-healing: a service is only offered (or switched) at a new address that names itself as that service, and Fix it goes for what the card's title or its failing line names, so Homarr is no longer taken for Obsidian

## 4.44.0 — 2026-12-10

- Health: the overview carries `readiness_history`, the kept readiness of the last 90 mornings, for the trend graph in SirisOS Health
- Health: an overnight HRV sent by the SirisOS iPhone app (worked out from the readings taken asleep) stands in for the hourly guess, so readiness with direct Apple Health uses the night's HRV

## 4.43.0 — 2026-12-10

- The departure heads-up no longer goes by itself when the house empties (SIRISAI_DEPARTURE_ON_LEAVE turns it back on)

## 4.42.2 — 2026-12-07

- Meeting learning goes only into notes about the same subject, never actions, and a meeting files once
- The first real meeting (Basis of Design Workshop 2, 4 Dec 2026) filed its learning into "GVW Dashboard – History", "SirisOS – History", "Digital Presence & Downtime Protocol", "Diving Works" and others: the search's loose matches were offered as candidates and the model picked one even when none fitted.
- Candidates are now only knowledge notes (not History logs, generated topic pages, software or home projects, people, daily notes or the inbox) whose title shares a real subject word with the learning; otherwise the learning gets a new note of its own subject.
- "Learnings" that read as actions or this project's own decisions ("Investigate...", "Conduct a hydraulic check...", "Update the basis of design...") are dropped; the prompt asks for generalised facts and rules.
- The same meeting minuted twice files its learning once (state `meeting_learning_filed`).

## 4.42.1 — 2026-12-06

- CLAUDE.md: SirisOS's iPhone and Watch apps, and where to note features for them

## 4.42.0 — 2026-12-06

- Health goals can be removed; energy shown in kcal instead of kJ
- New tool `health_remove_goal` (goal_id): stops tracking a health goal, marks its goal abandoned and closes its weekly progress card. SirisOS 12.20's Health goals have a Remove button.
- Active energy is said and shown in kcal, as Apple Health keeps it, everywhere: health summaries, the week's trends, energy goals' titles (older ones titled in kJ are retitled) and meal estimates. Brad's choice; it was kJ since 4.05.

## 4.41.1 — 2026-12-06

- Home questions find a device by its name however it's asked (the Bat Symbol self-test)
- The nightly self-test asked "Is the Bat Symbol on or off right now?" (light.office_bat_symbol, named Bat Symbol) and got "I was unable to determine the status" three nights running. The lookups failed whenever the model sent the name without a domain (`bat_symbol`, `Bat Symbol`), with filler in a guessed id (`light.the_bat_symbol`), or searched "the Bat Symbol" (every word, "the" included, had to match), and a plain "Bat Symbol" search came back ambiguous with "Bat Symbol Plug".
- `home_assistant_get_state` now looks an unknown entity_id up by name: filler words and punctuation dropped, an exact friendly name first, the guessed domain first and then every domain; several near misses come back with their states.
- `home_assistant_resolve_entity` ignores filler words, lists an exact friendly name first and marks it `best` (not ambiguous).
- A wrong self-test answer's card now lists the tools it used and what each gave back, instead of "check the tool it used".

## 4.41.0 — 2026-12-05

- Whereabouts carry your location, and home watch picks out appliances' own state sensors (for SirisOS 12.16)
- `GET /siris/hub/v1/whereabouts` adds `latitude`, `longitude` and `accuracy_m` from your person entity, so SirisOS can keep the places you've been.
- `GET /siris/hub/v1/home/watch` adds kind `appliance`: a washer's, dryer's or dishwasher's own state sensor (e.g. `sensor.washer_run_state`), so SirisOS can say when the washing's done. Power sensors named for them already came through as `power`.

## 4.40.0 — 2026-12-05

- Meetings: technical learning from SirisOS's meeting minutes, filed in Siris

## 4.39.1 — 2026-12-05

- Photos, documents and camera snapshots read without the model thinking first: seconds instead of 30 s or more. On the server SIRISAI_VISION_MODEL is now qwen3.5:4b, which stays on the GPU beside llama3.1 and read timesheet screenshots more accurately than gemma4 (86% against 68% of hour cells matching qwen3.5).

## 4.39.0 — 2026-12-04

- SirisGym effort against what each exercise usually gets your heart rate to (or, before it has history, what a lift that size usually reaches), with sets rated 0-1 reps left marking its real top.
- `app/health/gym_effort.py`: an exercise's effort is now against its usual top (the 80th percentile of its set peaks, from 2 earlier sessions; or the average peak of sets rated RPE 9+ or 0-1 reps left, kept as a third value in `gym_hr_history`): the usual top reads 9, past it up to 10, 30 bpm under it 0 (`scale`). Before that, against `expected_share` of your maximum by the lift's size (legs and full-body 0.86, small single-joint lifts 0.66, the rest 0.76). Before, an exercise without 3 earlier sessions was against your maximum (a 130 bpm shoulder raise read 4.7/10), and only the highest-ever peak read 10.
- Each exercise now says `effort_basis` (expected, personal or rated), `usual_top`, `rated_hard` and `method: 2`, so SirisOS 12.15 asks again about workouts scored the old way. A set's `rir` (reps left) counts as RPE 10 minus it.
- `gym_coach.session_advice` speaks of the usual top, or says a lift with no history yet is judged by its size.

## 4.38.0 — 2026-12-04

- Fix it learns (a fix that worked is tried by itself next time; a weekly 'keeps breaking' card with the likely cause), and done-for-you and on-this-day for SirisOS 12.14.
- `app/hub/fixes.py`: `remember` keeps what fixed each thing (and the logs of a try that didn't); `auto_fix` tries a learned fix by itself on the next card about the same thing (pushes and upkeep alerts), at most 3 a day per thing and only with `SIRISAI_AUTO_FIX_KNOWN` on, then raises an info card "Fixed by itself: ..."; three fixes in a week raise "<thing> keeps breaking" once a week, with the likely cause read from the logs (`likely_cause`).
- `GET /siris/hub/v1/done-for-you?days=7` (contract `DoneForYou`): the autonomy timeline, each action still undoable numbered as `app/core/undo.py` numbers it, and the fixes learned; `POST /siris/hub/v1/done-for-you/undo` {number}.
- `GET /siris/hub/v1/on-this-day?limit=5` (contract `OnThisDay`): the vault engine's on-this-day.
- `fix_service`'s settle time is read when it runs, so the tests that set it to 0 no longer wait 30 s per restart.

## 4.37.0 — 2026-12-04

- Fix it on Needs You cards: a problem card offers to fix itself (restart the service it names, look for it at a new address), and a chat model outage is no longer scored as worse tool choice.
- `app/hub/fixes.py`: a problem card (a push, an upkeep alert, or an older card with only Got it) about a service rediscovery knows (Ollama, Home Assistant, Plex, Hermes...), or the chat model behind a ConnectError, or a container by name, gets **Fix it**: check it answers; restart its container and wait for it; look for it at a new address. Fixed: the card closes saying what fixed it (and the tool-choice check runs again). Not fixed: the card stays with what was tried and the last log lines, with **Ask SirisAI** and **Try again**. Other problem cards get **Ask SirisAI**. At most 4 restarts a day per container from Fix it.
- `POST /siris/hub/v1/fix` {title, body, app}: the same for SirisOS's own cards (contract `FixRequest`, `FixResult`).
- The nightly tool-choice check no longer scores a run where the chat model didn't answer (ConnectError) as accuracy 0: it raises "SirisAI's chat model isn't answering" (with Fix it) and keeps the last real score.

## 4.36.0 — 2026-12-04

- SirisOS 12.12 support: Home Assistant sensors to watch and where you are for SirisOS, and a Siris note's history with putting a version back.
- `GET /siris/hub/v1/home/watch`: the power, fridge/freezer temperature, door, leak and water sensors SirisOS watches for anything unusual (hub contract `HomeWatch`).
- `GET /siris/hub/v1/whereabouts`: the Home Assistant person's zone and whether the phone says it's driving (`SIRISAI_WHEREABOUTS_PERSON`, `SIRISAI_WHEREABOUTS_ACTIVITY`).
- `GET /siris/brain/note/history?title=` (a note's changes from the vault's git history) and `POST /siris/brain/note/restore` {title, commit} (put a version back, through the engine).

## 4.35.0 — 2026-11-29

- SirisOS facts: any day and search, from SirisOS's timeline

## 4.34.0 — 2026-11-28

- SirisOS facts: walks from SirisTrails

## 4.33.0 — 2026-11-28

- Receipts: one per purchase, the actual receipt; order, invoice and shipping emails are grouped

## 4.32.0 — 2026-11-28

- Container updates: a history with roll-back any time, and ports checked before and after

## 4.31.2 — 2026-11-28

- Container updates: containers sharing another's network (wg-easy behind gluetun) are recreated on the new one, not left on a network that's gone

## 4.31.1 — 2026-11-27

- The brief all day: "Since last night" after noon, each item once, and its news summary on the app's loop

## 4.31.0 — 2026-11-27

- "Brief me" answers at once, one card per thing, and Home Assistant calls retried when the Pi is slow to answer
- **"Brief me" at once** (`app/voice/brief_cache.py`, tool `brief_me`, job `brief_ready`): it was the request said most (4 of 7 spoken, 13-22 Nov) and took 12-19 s to the first word (the full briefing skill gathered everything in 6-11 s, then the model summarised it). The short spoken brief (weather, today's events, readiness and strain, news, the inbox) is now rebuilt every 10 minutes from 5 am to 11 pm, and "brief me", "give me my briefing", "what's my day look like?" are quick commands that read it with no model call. "Good afternoon/evening" by the hour; built on the spot if it's stale or overnight. Anything more ("brief me for tomorrow", "the full briefing") still goes to the model. Personal, so not in guest mode.
- **One card per thing:** a push is no longer copied into the feed as an alert when the same source already has an open card with that title ("Time to wind down" was on Home twice).
- **Home Assistant retries a connection it couldn't make** (3 times, short backoff): 13 of 18 Home Assistant failures in a fortnight were "[Errno 113] No route to host" on the first call after a quiet spell (the 7 am briefing's to-do lists, wind down), while calls a moment later worked.

## 4.30.0 — 2026-11-27

- **Known fixes, applied** (`app/upkeep/known_fixes.py`, `SIRISAI_AUTO_FIX_KNOWN`, on by default and on the Settings page). Three fixes that always work waited on Brad this week; now:
  - a stopped companion container (the Obsidian relay, after the Obsidian container is recreated) is restarted, and the service is checked to answer again;
  - a service that moved to another address on this server (Hermes, after SirisAI's Docker network moved) is switched over. Only an address on this server: the service's own container, or `SIRISAI_SERVER_LAN_HOST`. Anywhere else still asks first;
  - an Ollama model partly in system RAM (31 of 33 layers on the GPU on 13 Nov) is unloaded and loaded again, at most once every six hours, and checked.
  Each fix is tried at most three times a day per thing, then asks with what was tried. A fix that works is a quiet note in the feed and a line in Sunday's report; one that doesn't is pushed.
- **One wrong self-test answer goes to Sunday's report**, not a card on Home: three of them filled "Needs you" on 22-23 Nov. Wrong three nights running, it's a card; a real error (the turn or a tool failing) is pushed after two nights, as before. The report lists the wrong answers, and fixes that didn't work.

- Known fixes applied by themselves (a stopped companion restarted, a moved service switched on this server, a model reloaded onto the GPU), and one wrong self-test answer goes to Sunday's report

## 4.29.0 — 2026-11-26

- Failures that repeat get louder, secrets scrubbed everywhere, services that moved are found, real failures kept as tests, every tool call checked, and the week's what-broke note
- **Failures that repeat get louder.** The nightly self-test's Plex question failed four nights running (22-25 Nov) with only a feed card to show for it. Now a question that fails with a real error (the turn failing, the check failing, or a tool erroring) two nights running is pushed to your phone with the error, and on the third it's proposed as a GitHub issue (filed straight away with `SIRISAI_GITHUB_ISSUES_MODE=auto`). A wrong answer without an error stays a feed card.
- **Secrets scrubbed everywhere** (`app/core/secrets.py`): every configured key, token and password, and anything that looks like a credential in a URL (`?apikey=`, `user:pass@`) or a header (`Bearer ...`), is replaced with `<secret>` in tool errors (before the model sees them), the audit log, feed items and GitHub issues. 4.27.1 fixed Tautulli on its own; this covers every integration.
- **Services that moved are found** (`app/upkeep/rediscover.py`, every 15 minutes): an integration that doesn't answer is looked for at its container's current Docker address, by container name, and on the server's LAN address (`SIRISAI_SERVER_LAN_HOST`) on its published ports. The first that answers goes in the feed ("Hermes seems to have moved"); **Use it** saves the address as a Settings override and switches over without a restart. A stopped companion container (`SIRISAI_INTEGRATION_COMPANIONS`, e.g. `Obsidian=obsidian-relay`, or one named after the service) is offered as a restart to approve. The integration addresses are now on the Settings page under Connections.
- **Real failures kept** (`app/learning/tool_failures.py`): every tool failure in real use is grouped by tool and error shape. A code bug (TypeError, KeyError, IndexError...) that happens twice is raised and proposed as an issue. `GET /siris/learning/tool-failures?format=replay` exports the calls for `tests/replays/`, which `tests/test_replays.py` checks still get through argument checking; the first two are this week's.
- **Every tool call checked** (`app/core/tool_args.py`): before a tool runs, required arguments must be there, numbers and yes/no values must be numbers and yes/no, enum values must be listed ("Movie" is taken as "movie"), and numbers must be in range. A bad call gets "Can't run X: 'what' is required. Correct the arguments and call it again." instead of an error from inside the tool. `SIRISAI_CHECK_TOOL_ARGUMENTS`.
- **What broke this week** (`app/upkeep/week_review.py`): the Sunday report now says how many self-test nights were all right, what broke and came back (and for how long), what's still broken, services found at a new address, code bugs real use turned up, and the versions it ran.

## 4.28.1 — 2026-11-26

- Notes on the 4.28.0 effort change carry its released version

## 4.28.0 — 2026-11-26

- SirisGym effort is rated against each exercise's own heart-rate range (lowest to highest peaks seen for it), not your maximum

## 4.27.1 — 2026-11-26

- **Tool numbers written as text.** Arguments a tool types as integer, number or boolean are converted when the model writes them as "5", 5.0 or "true" (`app/core/tool_args.py`). The nightly self-test's Plex question failed every night from 22 Nov ("slice indices must be integers") because `length` came as "5".
- **A tool call written with broken JSON** (`{"name": "get_current_time", "parameters": {"}}`, the 23 Nov day-of-the-week answer) is made as a call with no arguments, when it names a tool offered that turn; longer garbled arguments aren't guessed at.
- **Tautulli's key is kept out of error messages**, which carried the whole request URL into the model, the audit log and the inbox.
- **The after-update check** names only what broke with the update in its title (things already down before are listed after), and its alert closes by itself once a self-test is all right and every integration answers.
- Live (not code): Hermes is reached at the server's LAN address (SirisAI's Docker network had moved to a new subnet), and the Obsidian relay was started again after the Obsidian container was recreated on 25 Nov.

- Live fixes: tool numbers written as text, broken written tool calls, Tautulli key kept out of errors, a quieter update check

## 4.27.0 — 2026-11-22

- Smarter answers from Siris: note cards, questions it couldn't answer come back, answer checks about you, and short summaries on busy notes
- **Note cards in chat** (`context/engine.py`):
  - Each matching note now comes to the model as its card from vault engine 3.02: its status and due date, what's true now, and its newest update. The best match gets up to 800 characters, the rest 300, and notes you've checked are marked so.
  - Before, each note was one 300-character keyword snippet. "What's the status of SirisHydro?" had the SirisHydro note third, with nothing saying it's on hold.
- **Questions Siris couldn't answer come back:**
  - A question about your own world ("my", "I", "we" plus a question) that found no good note is kept, up to 30.
  - The weekly gap questions now start with up to two of them: `On 2026-11-20 you asked "…" and Siris had nothing on it. What's the answer?`
  - Live data (weather, lights, calendar, spending, Plex) and the self-test's own questions are left out.
- **Answer checks about you:**
  - The nightly self-test now also asks three rotating questions from the vault's search check that have an expected `answer`: "What's my brother's name?" should say Ryan, "When are we getting a puppy?" should say March.
  - A wrong answer goes to the feed like the other self-test checks.
- **Short summaries on busy notes:**
  - Each night, up to three notes with 4 or more dated updates whose summary is missing or out of date get an "In short" block, written by the local model from the note (`write_summaries`, engine `summaries`).
  - Search snippets and cards read it first.

## 4.26.0 — 2026-11-22

- The README no longer says the old GitHub tags and releases were recreated: they keep their old numbers for now.
- Siris link suggestions end: Skip and Looks right, and the links card only asks about this week's batch and unsure auto links

## 4.25.0 — 2026-11-22

- SirisAI answers from SirisOS's own data: what you spent, the budget, subscriptions, dinners, goals and today's plan (sirisos_facts)

## 4.24.2 — 2026-11-22

- Versions are now Section.Feature.Fix, and the whole history renumbered that way (7.61 became 4.24.1)

## 4.24.1 — 2026-11-22

_Was 7.61 before the 2026-11-22 renumbering (a fix)._

- Wind down (and any protocol) carries on when Home Assistant can't be reached, and says so plainly instead of '[Errno 113] No route to host'

## 4.24.0 — 2026-11-21

_Was 7.6 before the 2026-11-22 renumbering (a feature)._

- Long conversations stay sharp, "tell me when...", a memory tidy-up, who's at the door, what's not set up, can't-do requests turned into suggestions, and shopping and meals
- **Long conversations stay sharp**: every turn used to replay the whole conversation and every tool result, and Ollama's small default window dropped the oldest part first: the personality and instructions. Now the last 12 messages are replayed word for word (`SIRISAI_HISTORY_KEEP_MESSAGES`), older tool results are cut to 1,500 characters, the rest is one short summary (written by the model in the background after a reply, or a plain digest until then), and the model's window is set to 8,192 tokens (`SIRISAI_OLLAMA_NUM_CTX`; 0 for Ollama's default).
- **"Tell me when..."** (`watch_for`, `watches`): re-runs any read-only tool every 15 minutes (at least 5) and tells you once when a condition holds: text appears ("Dune is on Plex"), text goes ("the download finished"), or a number goes below or above a value ("under 100 GB free"). Told straight away if it's already true; gives up after 7 days.
- **Memory tidy-up**: on the 2nd of each month, up to 8 feed cards: memories that sound out of date or haven't come up in six months (Still true / Forget it), ones saved twice (Keep the newest), and ones that contradict each other (Keep the newer / Both are right). Kept ones aren't asked about for a year.
- **Who's at the door**: in the day, with someone home, a person on a door camera (`SIRISAI_DOOR_CAMERAS`, or any named door, porch, front or doorbell) is described and announced on the HUD and the speaker in your room, with the snapshot in the feed. A courier while a parcel is out for delivery: "Probably your new headphones from DHL". Away and night stay with the intruder alert. `SIRISAI_DOOR_ANNOUNCE`.
- **What's not set up** (`setup_check`, "what am I missing?", `GET /siris/upkeep/setup`): every optional part, whether it's set up, what it unlocks and the settings to change, plus settings that look wrong (a Plex name Tautulli doesn't know, a door camera Frigate doesn't have, a hosted model without its address, a model window too small for tool turns).
- **Can't-do requests become suggestions**: on the 3rd of each month, requests SirisAI had no tool for (last 60 days) are grouped and put in the feed with a next step: a setting to turn on, "this works now" (and the requests are marked resolved), or something to build.
- **Shopping and meals** (`meal_context`, `meal_plan_save`, `meal_plan`): "what can I cook with what's in the fridge?" and "plan dinners for the week" use what's in (a pantry or fridge to-do list), the shopping list, busy evenings and `SIRISAI_MEAL_PREFERENCES`. Saving a plan adds what you don't have to the shopping list, and the brief says what's for dinner.
## 4.23.1 — 2026-11-21

_Was 7.5 before the 2026-11-22 renumbering (a fix)._

- Debriefs go on the project they name, and the first pull after a boot is no longer skipped
- **Debrief with no project picked:** it now goes on the GVW project its answers name, matched on distinctive title words (SPS02, SPS07, Melrose, Cobram…, not "pump" or "station"). A tie or no match still goes to Work Debriefs. The first debrief named "SPS02 & SPS07" but had been filed on Work Debriefs, and its CPEng evidence pointed there too.
- **First pull after a boot:** the client's "last pull" started at 0.0, and `time.monotonic()` counts from boot, so for the first 60 seconds after a machine started nothing was pulled. This was the cause of `test_reads_pull_in_the_background` failing now and then on freshly started runners and containers. It also affected the server's first minute after a reboot. It now starts as "never pulled", with a regression test.

## 4.23.0 — 2026-11-21

_Was 7.49 before the 2026-11-22 renumbering (a feature)._

- An honest weekly review, and a running status for apps that are built and in use
- **Weekly review facts grouped by who did what** (`_weekly_facts`):
  - **What you did:** tasks ticked, decisions, lessons dated this week, and whether you answered the Friday debrief.
  - **Coming up:** deadlines, overdue tasks, and tasks due in the next two weeks.
  - **Idle projects.**
  - **Siris' own upkeep:** auto-links and notes waiting in the inbox.

  The prompt says "you" only for what you did, and never infers time spent from links or note counts. Next week is planned only from what's coming up, idle projects and decisions, never note tidying. Last week's review had said "you linked 30 pairs of notes", called inbox notes "unread messages", and planned the week around merging notes.
- **`running` status:** `brain_project_status` takes `running`, for apps that are built and in use. Vault 2.91 leaves them, and generated GVW project pages, out of the idle projects the weekly question asks about.

## 4.22.0 — 2026-11-21

_Was 7.39 before the 2026-11-22 renumbering (a feature)._

- Hub: hourly forecast, watch tonight, container updates, internet history and sensor readings for SirisOS

## 4.21.1 — 2026-11-20

_Was 7.29 before the 2026-11-22 renumbering (a fix)._

- Friday debrief: open on Friday only, and can be dismissed for the week

## 4.21.0 — 2026-11-19

_Was 7.28 before the 2026-11-22 renumbering (a feature)._

- Doctor's summary: worth mentioning, month by month, one A4 page

## 4.20.0 — 2026-11-19

_Was 7.27 before the 2026-11-22 renumbering (a feature)._

- Learns from your corrections, hides tools you don't use, "me" follows whoever's speaking, an optional hosted model for hard questions, number checks, next seasons and a watchlist, music by voice, and a speed target for voice
- **Learns from corrections**: when the same tool was the right answer to two or more requests it missed (from 👎 with the right tool, or a correction in chat), SirisAI tries adding those requests to the tool's description as examples. If that fixes them (on the tool selector, and on the real model when there is one) and nothing else gets worse, it asks in the feed: "Learn this". Approved fixes are listed at `GET /siris/learning/fixes` and can be forgotten.
- **Hides tools you don't use**: on the 1st of each month, once the audit log covers 60 days (`SIRISAI_TOOL_TRIM_AFTER_DAYS`), the feed lists tools that never ran, to hide with one tap. Hidden tools (`SIRISAI_HIDDEN_TOOLS`, on the Settings page) aren't offered to the model but still work from routines and the feed. Tools that ask first, restricted ones and the core ones are never suggested.
- **"Me" is whoever's speaking**: `SIRISAI_PEOPLE_ACCOUNTS` (e.g. `sam: plex=Sam | jo: plex=Jo`) and `SIRISAI_OWNER_USER_IDS`. When voice recognition knows it's Sam, "my history" is Sam's. Until anyone else is listed, every turn is yours, as before.
- **A hosted model, if you want one** (off by default): `SIRISAI_CLOUD_LLM_WHEN` = `fallback` (only when the local model fails) or `hard` (also long questions and ones asking to plan, write, explain why, compare, summarise...). Any OpenAI-compatible API (`SIRISAI_CLOUD_LLM_BASE_URL`, `_MODEL`, `_API_KEY`). Questions about health, sleep, training, money or passwords, guest and child turns, and the self-test always stay local, and health data is always answered locally. Capped at `SIRISAI_CLOUD_LLM_MONTHLY_CALLS` (200) a month, shown on the health page.
- **Numbers are checked**: every number in an answer must be in what the tools returned (allowing for rounding, counts and units). If one isn't, the local model is asked once for a correction, added as "Correction: ...", so a spoken reply hears it straight after. `SIRISAI_CHECK_NUMBERS`.
- **Next seasons**: daily, when you've watched the last episode of a season and Sonarr has the next one aired but missing, the feed asks "Get season 5 of Slow Horses?"; Get it monitors and searches for that season.
- **Watchlist**: "remind me to watch Dune" (`watchlist_add`, `watchlist`). `plex_suggest` puts watchlist titles on Plex first, the feed says when one arrives, and it's crossed off once you've watched it.
- **Music by voice**: `music_play` ("play some jazz in the lounge", via Music Assistant), `music_now_playing` ("what's this song?"), `music_pause_all` and `music_move`. With `SIRISAI_MUSIC_FOLLOW_ME`, music moves to the room you last spoke in.
- **Speed target**: the time from your recording arriving to the first thing heard is measured on every spoken reply (`voice_first_audio_ms`, and `voice_first_answer_ms` for the answer itself). The health page and weekly report show it against `SIRISAI_VOICE_TARGET_MS` (1000) and flag it when replies are typically slower.

## 4.19.0 — 2026-11-19

_Was 7.17 before the 2026-11-22 renumbering (a feature)._

- Dependable answers: a "Not right" button that teaches it, nightly tool tests, a voice you can interrupt that never sits silent, "me" on every service, what to watch tonight, and a guard against version clashes
- **"Not right"**: a 👎 under each answer on the HUD (and in SirisOS) saves the request. If a tool ran, it becomes a test that it isn't picked again for that request; with the right tool given (`right_tool`), a test that it is. Both are checked by the tool tests every night. `POST /siris/learning/feedback`, listed at `GET /siris/learning/feedback`.
- **Tool tests every night**: the tool-choice tests now run nightly (`SIRISAI_EVAL_INTERVAL_DAYS`, was weekly) and within 10 minutes of the chat model changing. A tool call written as text counts as the choice. New cases for your watch history, notes and what to watch.
- **Fewer tools**: SirisAI already offered only the ~20 tools that fit each request. The one place that still sent all of them, carrying on after you confirm something, now does the same.
- **Never silent**: when a tool is slow and nothing's been said yet, it says "One moment, sir." after 1.5 s (`SIRISAI_VOICE_FILLER_SECONDS`, on the Settings page).
- **Interrupt it**: tap the orb while it's talking to cut it off and speak straight away. Saying "stop", "never mind" or "that's all" ends a spoken turn without asking the model.
- **One voice**: room announcements (`speak_in_current_room`) now use the current voice, pace and effect, like replies, instead of the voice set at start-up at normal speed.
- **"Me" everywhere**: `SIRISAI_MY_ACCOUNTS` (Settings, "Your accounts"), e.g. `plex=Brad,brad6491`. What's playing (Tautulli and Plex), your history and your stats ("my most watched") all take `user: "me"`. `SIRISAI_PLEX_USERNAME` still works.
- **What to watch tonight** (`plex_suggest`): what you're part-way through, new episodes of shows you watch, then unwatched new films closest to the genres you've watched.
- **Checked against your setup**: the nightly self-test also asks "What have I watched on Plex recently?" and checks the answer names something you watched, not someone else's viewing.
- **Unused tools**: `GET /siris/upkeep/tool-usage` lists which tools ran over the last 60 days, which never did, and whole families nobody used: candidates to trim. Nothing is removed automatically.
- **No more version clashes**: CI fails a PR whose version isn't above main's and says to run `python scripts/bump_version.py rebase <main's version>`, which renumbers the branch's version, changelog heading and README milestone, keeping its size.

## 4.18.0 — 2026-11-19

_Was 7.07 before the 2026-11-22 renumbering (a feature)._

- Friday debrief card routes, calendar birthdays onto people notes, family questions, and no more fragment notes from the digest
- **Friday debrief card** (for SirisOS):
  - `GET /siris/brain/debrief` says whether this week's debrief is open (from Friday until it's answered), lists the GVW projects to pick from, and gives the CPEng question that went with the push.
  - `POST /siris/brain/debrief {project, decided, went_wrong, differently, cpeng}` files it:
    - one dated entry on the project's note, or "Work Debriefs" when no project is picked
    - the decision into the Decision Log
    - what you'd do differently as a **Lesson:**, so Lessons Learned picks it up
    - the CPEng example, labelled with its element, for the nightly evidence check
- **Calendar birthdays onto people notes:** each week, the birthdays SirisAI's People list knows from "X's birthday" calendar events are copied onto the matching Siris notes (`set-birthday`, vault engine 2.81). Siris' reminders and answers then have them. A birthday already on a note is kept.
- **Filling in family notes:** the weekly people push now asks one thing about a close person whose note is thin, the first missing of birthday, where they live, and work (each person at most every four weeks). The answer in chat goes onto their note.
- **No more fragment notes from the nightly digest:**
  - The self-test's own conversations (`self-test-<date>`) are left out.
  - Readings like "Day of Week" and wind speeds are dropped.
  - A new note needs at least 6 words. On 16 and 19 November the digest had made "Day of Week" ("Monday"), "Payday" ("Dom as payee", filed as a person) and "Wind Speed" ("6.6 kilometers per hour").

## 4.17.0 — 2026-11-19

_Was 6.97 before the 2026-11-22 renumbering (a feature)._

- Home Assistant to-do lists through the hub, and UV in the forecast

## 4.16.0 — 2026-11-19

_Was 6.87 before the 2026-11-22 renumbering (a feature)._

- Health insights: next-morning HRV and resting heart rate, active days, monthly trends; the brief compares yesterday's steps, not today's so far

## 4.15.7 — 2026-11-17

_Was 6.77 before the 2026-11-22 renumbering (a fix)._

- No workout logs in Siris: the nightly dream and health snapshots leave SirisGym's sessions to SirisGym

## 4.15.6 — 2026-11-16

_Was 6.76 before the 2026-11-22 renumbering (a fix)._

- The morning brief's Plex section is only what you watched, not everyone on the server
- The brief now asks Tautulli for your history only (`user: "me"`) and lists each title once, without a name after it: "You recently watched: The Bear; Dune: Part Two."
- "Me" is the Plex server's owner unless `SIRISAI_PLEX_USERNAME` is set. That setting can now list several accounts, comma-separated, each a username, display name or email, and it's on the Settings page under Morning brief, taking effect at once.

## 4.15.5 — 2026-11-16

_Was 6.75 before the 2026-11-22 renumbering (a fix)._

- The daily briefing is one tidy card with Read it to me, instead of its full text

## 4.15.4 — 2026-11-16

_Was 6.74 before the 2026-11-22 renumbering (a fix)._

- The daily briefing push no longer lands in the feed; it lives on SirisOS's Brief page

## 4.15.3 — 2026-11-15

_Was 6.73 before the 2026-11-22 renumbering (a fix)._

- Weekly reports in plain words, one card a week; pushes always fit ntfy; no temperatures or device states in Siris

## 4.15.2 — 2026-11-15

_Was 6.72 before the 2026-11-22 renumbering (a fix)._

- The nightly 'What I learned' report says what changed, in words, instead of the same list of keys every day

## 4.15.1 — 2026-11-13

_Was 6.71 before the 2026-11-22 renumbering (a fix)._

- Other Siris apps can set a reminder (POST /siris/hub/v1/reminders): SirisOS uses it for pay day

## 4.15.0 — 2026-11-13

_Was 6.7 before the 2026-11-22 renumbering (a feature)._

- Proper replies instead of code, a Jarvis-like voice, Plex history that's yours, and the microphone working after idle
- **No more code in replies**: a tool call the model writes as text (`{"name": "brain_get_note", ...}`, even after a sentence or in a ```json block) is now run instead of shown. While streaming, anything that might be one is held back until it's clear. When an answer asks for one more tool ("let me check that note"), it's run and answered from, up to 2 in a row.
- **Sounds like Jarvis**: a new `SIRISAI_PERSONA_STYLE` (`jarvis` by default, or `plain`): calm, brief, dry British wit, "sir", reports what it did, and never shows tool names, JSON or code. `SIRISAI_PERSONA` is added after it.
- **Speaks faster**: the jarvis style speaks at 1.2× unless `SIRISAI_TTS_SPEED` is set. The style, persona, voice and pace are on the Settings page and change live. `bm_lewis` or `bm_george` give a British voice.
- **Your Plex history**: `tautulli_recent_history` takes `user`; "me" means `SIRISAI_PLEX_USERNAME`, or the Plex server's owner when that's blank.
- **The microphone after a pause**: the HUD reopens or resumes the iPhone audio context when it was interrupted after playback or idle, instead of recording silence and answering "I didn't catch that". If nothing was picked up, it says so and resets.
- **4.14.1's security fixes are back** (#158 had undone them): signed action tokens instead of the API key in notification buttons, loopback-only access when no key is set (`SIRISAI_ALLOW_UNAUTHENTICATED` to open it), and the ntfy token.

## 4.14.3 — 2026-11-13

_Was 6.6 before the 2026-11-22 renumbering (a fix)._

- Home controls report a light's new state, not the old one: a toggle waits for Home Assistant to catch up

## 4.14.2 — 2026-11-13

_Was 6.59 before the 2026-11-22 renumbering (a fix)._

- Safer as a public repo: the API key is compared in constant time, a loud warning without one, read-only CI, and no personal email in the README or tests

## 4.14.0 — 2026-11-13

_Was 6.58 before the 2026-11-22 renumbering (a feature)._

- Backups restored and compared, disks forecast, update notes, device costs, a network map, training plans, sleep factors, a rest timer, a brief that adapts, state reminders, undo history, answers ready early and a health page
- **Backups restored**: the monthly backup test now restores its random file to a scratch folder and checks the copy's checksum. For a ZFS snapshot it also compares the file with the live one: the same, changed since, or gone. A copy that doesn't match, or a snapshot that differs from an unchanged live file, fails the test.
- **When disks fill** (`disk_forecast`): the health check keeps each disk's exact size once a day (`df -kP`). A disk that will be full within `SIRISAI_DISK_FORECAST_DAYS` (30) at its current rate is raised early, e.g. "/mnt/media on nas fills in about 3 weeks at this rate".
- **What an update changes**: before offering a container update, SirisAI reads that project's GitHub releases newer than the running version (from the image's labels) and links them in the feed item. Any release mentioning a breaking change is flagged. Turn this off with `SIRISAI_CONTAINER_RELEASE_NOTES=false`.
- **What each device costs** (`energy_by_device`): each device's kWh and monthly cost over 30 days, what draws power overnight, and what was on while everyone was out. Away mode now records when the house was empty.
- **Network map** (`network_map`): servers, their containers and published ports, and which services (Home Assistant, Plex, SirisOS...) run where. "What breaks if the NAS goes down?" lists its services, its containers, and SirisAI itself when it's SirisAI's own server.
- **Plan the training week** (`gym_plan_week`): picks the training days around early starts, packed days, taken evenings and low readiness, and avoids two days in a row.
- **What helps sleep** (`health_sleep_factors`): compares sleep and readiness after evenings with and without drinks, lots of caffeine, a late workout or more screen time, over 6 weeks, and reports the two clearest differences.
- **Rest timer** (`gym_rest_timer`, or "start a 2-minute rest" with no model): says "Rest's up", or sooner, "go when ready", once live heart rate is back under `SIRISAI_REST_RECOVERED_BPM` (110).
- **A month of training** (`gym_month_report`): workouts, sets, records and how each lift moved. This is now also in the monthly Health note, the second brain's monthly review, and the feed (so SirisOS shows it).
- **The brief adapts**: what changed since yesterday comes first, and parts that are the same fold into "Same as yesterday: to-do, goals". `briefing_preferences` hides parts or puts some first.
- **Reminders on a device** (`create_state_reminder`): "remind me to hang the washing out when the washing machine finishes", using a state change or a power reading dropping below a threshold.
- **Undo history** (`undo_history`, `undo_last` with `which`): undo by number, "the lights" or "10 minutes ago", not just the last thing.
- **Weekly review**: Siris's weekly review note now also covers what got done, the servers, training and sleep. `weekly_review` shows it at any time.
- **Answers ready early**: the weather, calendar and readiness are fetched 5 minutes before the hours you usually ask (learned from 14 days), and handed back for `SIRISAI_PREFETCH_FRESH_SECONDS` (600).
- **SirisAI's health page** (Status tab, `GET /siris/upkeep/dashboard`, `sirisai_health`): reply times and whether they're getting slower, failing and paused tools, model fallbacks, background jobs, and the self-test history.

## 4.13.0 — 2026-11-13

_Was 6.48 before the 2026-11-22 renumbering (a feature)._

- Monthly review note and a weekly question about tasks open over a month
- **Monthly review** (`jobs.monthly_review`): on the 1st at the weekly hour, Siris writes `03-Resources/Monthly Reviews/<YYYY-MM> review`. It brings together:
  - active goals and their steps (done of total, next step)
  - health goals (percent, on pace or not)
  - SirisGym's best and latest lifts
  - the month's lines from the Decision Log and Lessons Learned
  - what the notes recorded

  The general model writes it as This month / Goals / Decisions and lessons / Next month. Without a model it's the facts as a list.
- **Old tasks** (`ask_about_old_tasks`, weekly): tasks written over 30 days ago with no due date. It asks about the five oldest ("done, keep, or drop"), each at most every four weeks. Answers go through brain_done. Needs vault engine 2.71, which gives each task a `since` date.

## 4.12.0 — 2026-11-13

_Was 6.38 before the 2026-11-22 renumbering (a feature)._

- Cron alerts and editing, scheduled and one-at-a-time reboots, server timelines, workout comparisons, quicker SSH, and actions followed up
- **Cron jobs that didn't run or failed** (`app/cron/watch.py`, job `cron_watch`, every `SIRISAI_CRON_WATCH_MINUTES`, 30): a job that runs at most hourly and has no run in the cron log at its last scheduled time raises "The 03:00 backup on nas didn't run". `cron_watch_job` wraps a job so its exit code is logged (`logger -t siris-cron`), and a failed run raises an alert. Both clear by themselves.
- **Edit cron jobs** with `cron_edit_job` (add, change, delete, always asking first), or from the Cron tab's New job, Edit, Watch and Delete buttons. The schedule is checked first and described back to you.
- **Reboots at a set time**: `ssh_power` takes `at` ("reboot the NAS at 3am Sunday"). SirisAI does it then and checks the server came back. If SirisAI wasn't running at that time, it won't do it late. `ssh_power_scheduled` lists what's planned, and cancelling also clears scheduled reboots.
- **One at a time**: `ssh_reboot_needed` reboots the servers that need it after updates (or the ones named), now or at a set time. Each server has to come back before the next goes down, SirisAI's own server goes last, and it stops if one doesn't come back. When two or more servers need a reboot, the feed offers "Reboot them one at a time".
- **Server timeline** (`server_timeline`, `GET /siris/servers/{name}/timeline`): reboots and whether they came back, updates installed, failed services, full disks, not answering, disk trouble and cron runs, newest first, kept for 30 days.
- **Workouts compared** (`gym_compare`): a workout against the last one with the same name, exercise by exercise. `stalls=true` lists lifts whose estimated 1RM hasn't gone up in 3 weeks.
- **Mid-workout**: "what did I lift last time on incline press?" is answered straight away, without the model, from the last two sessions with that exercise.
- **Training in the morning brief**: on Mondays, last week's workouts, sets, records, the muscles under or over their targets, and one change. On a training day when readiness is in Recover, it suggests a lighter version: a third fewer sets and about 10% lighter. `gym_progress` says the same.
- **Faster SSH**: one connection per server is kept open for `SIRISAI_SSH_REUSE_SECONDS` (120; 0 turns it off) and reused (OpenSSH ControlMaster). When it isn't there, commands connect as before.
- **Cron tab**: the servers are asked at the same time, and the last overview is shown straight away while a fresh one loads (`?cached=true`).
- **After each update**: once per new version, `SIRISAI_RELEASE_CHECK_DELAY_SECONDS` (120) after starting, SirisAI checks every integration and runs the self-test. It pushes one alert saying what broke since the last version, or posts a quiet notice that all is well.
- **Actions followed up** (`app/core/followup.py`): any action whose own check fails (a light, lock or cover that didn't change, including protocol steps) is checked again after 30 seconds and after 2 minutes. If it still hasn't happened, the feed says "That didn't happen: turn off kitchen light".
- **What I did, by area**: `what_did_you_do` groups actions by area (Home, Servers, Containers...). Each has a details link (`/siris/activity?id=`), and the last one says whether it can be undone.
- **"Anything I need to know?"**: `attention_summary` reads the feed out, urgent first and numbered, with what can be done about each. `attention_act` dismisses or acknowledges by number, by voice. Anything else, like a reboot or an install, asks first and is only done in the app.

## 4.11.0 — 2026-11-13

_Was 6.28 before the 2026-11-22 renumbering (a feature)._

- Friday work debrief with a CPEng gap question; memories never filed on a note they only share a date with
- **Work debrief** (`jobs.work_debrief`): every Friday at 4 pm (`SIRISAI_BRAIN_DEBRIEF_DAY`, `SIRISAI_BRAIN_DEBRIEF_HOUR_LOCAL`), a push with three questions: what you decided and why, what went wrong, what you'd do differently. It also lists your GVW projects so each answer can name its project. Answers in chat are filed by brain_learn.
- **CPEng gap question**: the same push asks about one element that CPEng Chartership's coverage table lists under "No evidence yet", the longest-unasked first. Each of the 16 elements has its own question. `SIRISAI_BRAIN_CPENG_QUESTIONS=false` turns it off.
- **Memory filing guard** (`_fits`): the model's pick of an existing note is kept only if a word of the note's title (not a date, a weekday or "session") is in the memory, or a search for the memory finds that note. Otherwise the memory waits in the inbox. "Tuesday 10 November 2026: Had a pretty good day at GVW." had been filed on "SirisGym Session (2026-11-10)".
- The nightly digest is told that titles name the thing, never a day or a session: a workout goes on Gym Training. (Vault 2.61 also folds session notes into Gym Training.)

## 4.10.5 — 2026-11-12

_Was 6.18 before the 2026-11-22 renumbering (a fix)._

- Reads Apple Health's State of Mind (mood) from Health Auto Export, as a day's mood_valence and mood_entries

## 4.10.4 — 2026-11-13

_Was 6.08 before the 2026-11-22 renumbering (a fix)._

- The weather outside goes to weather_current, not Home Assistant

## 4.10.3 — 2026-11-13

_Was 6.07 before the 2026-11-22 renumbering (a fix)._

- A guessed Home Assistant entity id finds the real one instead of failing the turn

## 4.10.2 — 2026-11-13

_Was 6.06 before the 2026-11-22 renumbering (a fix)._

- State questions (on or off, open, locked, a reading) are offered Home Assistant's get_state

## 4.10.1 — 2026-11-13

_Was 6.05 before the 2026-11-22 renumbering (a fix)._

- The self-test runs on the app's loop, and a tool call written as text is taken as the call
- Found by the first live self-test: llama3.1 sometimes answered with just `{"name": "home_assistant_get_state", "parameters": {...}}` as text, which was shown as the answer. A reply that is exactly one call to an offered tool is now made as that call (app/llm/ollama.py, `text_tool_call`).
- Model calls from background jobs run on the app's own event loop (`scheduler.run_on_main_loop`); a loop per call failed with "Event loop is closed" from the second question on.

## 4.10.0 — 2026-11-13

_Was 6.04 before the 2026-11-22 renumbering (a feature)._

- Faster tool turns, a nightly self-test, approvals from anywhere, and ready for a second AI machine
- 20 tools a turn instead of 32 (SIRISAI_TOOL_SELECTION_MAX): measured on the server, llama3.1:8b picked the right tool 88.7% of the time at 20 against 83.1% at 32, and 35% faster. gemma4 (thinking off) scored 78.9% at 20, so chat stays on llama3.1.
- The tool-choice eval cases are now in the Docker image (the weekly eval was failing without them).
- Nightly self-test (app/upkeep/self_test.py, SIRISAI_SELF_TEST_HOUR_LOCAL=4): asks about the weather, a light and the day, checks against the weather service, Home Assistant and the clock; wrong answers go to the attention feed. Its turns may only use READ tools.
- Approval pushes get an "Open in SirisOS" button (SIRISAI_SIRISOS_PUBLIC_URL), which works away from home; Approve/Decline still post to SIRISAI_PUBLIC_BASE_URL.
- SIRISAI_EMBEDDING_BASE_URL, and a "Two AI machines" guide in deploy/README.md.

## 4.9.1 — 2026-11-12

_Was 5.94 before the 2026-11-22 renumbering (a fix)._

- Return windows on things you bought: read from the receipt, with a last-chance alert

## 4.9.0 — 2026-11-12

_Was 5.93 before the 2026-11-22 renumbering (a feature)._

- Reliability fixes, faster replies, a second AI machine, breakage alerts, notifications where you are, Hey Siris, and OneNote removed
- Pushes fit ntfy (long briefings were refused for a week), a shortened one opens SirisOS, and a push that fails lands in the feed.
- Presence holds its state through the gateway's nightly restart; one unreadable to-do list no longer hides the rest.
- Faster: the fast role can be the same model with thinking off (SIRISAI_FAST_LLM_THINK, SIRISAI_OLLAMA_THINK).
- A second AI machine: SIRISAI_OLLAMA_FALLBACK_BASE_URLS, tried when one is down or erroring.
- Breakage watch: something broken is pushed within the hour with its likely fix, daily while it lasts, and when it's fixed.
- Notifications go where you are: held overnight (SIRISAI_QUIET_HOURS), spoken on the HUD at home, reminders and urgent ones always pushed.
- "Hey Siris" on the HUD: listens for the wake phrase, transcribed locally; everything else is dropped.
- Removed: the OneNote import and the handwriting review routes.

## 4.8.0 — 2026-11-12

_Was 5.83 before the 2026-11-22 renumbering (a feature)._

- **Brain watch:** every 15 minutes, checks the Obsidian sync, server inventory and secrets backup heartbeats (from the vault's `.siris-heartbeats.json`), the dream and upkeep, and unpushed vault commits. Pushes an alert when one goes quiet, again daily while it lasts, and "back to normal" when it clears.
- **One git at a time:** the brain client takes the vault's shared `.git/siris-git.lock` (the engine's Obsidian sync uses the same file), so two pulls no longer collide.
- **Batched commits:** vault changes are committed together every `SIRISAI_BRAIN_COMMIT_INTERVAL_SECONDS` (900) instead of once per write.
- **Decisions:** `brain_record_decision` tool and capture `kind: "decision"` write to the Decision Log.
- **Stalled projects:** the weekly job asks carry on, pause or archive (each project at most every 4 weeks); `brain_project_status` acts on the answer.
- **People:** birthdays this week in the briefing; a weekly nudge with birthdays and people not heard about in 90 days.
- **On this day** in the morning briefing.
- **Voice memos:** `POST /siris/brain/capture` takes `audio` (a data URL), transcribed by the configured speech-to-text and kept in Attachments.
- **Weekly tidy:** the biggest notes get a model-written "Current state" block and their older updates move to a history note; weak automatic links are pruned. The rebuild readiness table is refreshed in the Home Lab Rebuild Guide.

## 4.7.0 — 2026-11-11

_Was 5.73 before the 2026-11-22 renumbering (a feature)._

- Cron details and adding servers, reboots that are checked through, and asking about SirisGym workouts
- **Cron details**: the Cron tab (and `cron_list_jobs`) now shows each server's name, time zone and uptime, and for every job the schedule in words ("Every weekday at 08:00"), the next run in the server's time, when it last ran (from the cron log, last 3 days), who it runs as and where it's from. System jobs in `/etc/crontab` and `/etc/cron.d` are listed too (read only). `GET /siris/cron_jobs/overview`.
- **Add a cron server** from the Cron tab: `POST /siris/cron_jobs/hosts` tests the connection first, then saves `SIRISAI_CRON_HOSTS` through the Settings store and starts using it at once (no restart). A server that refuses SirisAI's key gets the public key to add to `authorized_keys`. Remove with `DELETE /siris/cron_jobs/hosts/{user@host}`. Both take the PIN.
- **Reboot fixed**: an immediate reboot ran as a background job that logind could kill when the SSH session closed, so nothing happened, or the server dropping the connection was reported as a failure. Now `systemctl reboot` runs in the foreground, a dropped connection counts as started, and every reboot or shutdown is followed up by the server's boot id: "nas rebooted and is back (1m 40s)", or an alert when it didn't reboot or hasn't come back in 10 minutes (with Wake-on-LAN). The feed's Reboot button no longer closes as done when nothing happened.
- **Ask about SirisGym workouts**: new `gym_sessions` tool for "what did I do at the gym on Monday", "show me my last leg day", "what did I bench last week": every exercise and set, records, notes and the Watch's effort. Reads SirisOS with the service key (SirisOS 9.7.0), falling back to the workouts kept here. Private health data, like `gym_progress`.

## 4.6.4 — 2026-11-11

_Was 5.63 before the 2026-11-22 renumbering (a fix)._

- OneNote import off unless switched on; presence waits 10 minutes before everyone's out; away mode from SirisOS

## 4.6.3 — 2026-11-08

_Was 5.53 before the 2026-11-22 renumbering (a fix)._

- Web search always returns at least five results; the model used to ask for one and get a footnote

## 4.6.2 — 2026-11-08

_Was 5.52 before the 2026-11-22 renumbering (a fix)._

- Web search is offered on every turn, so questions about anything after 2023 get looked up

## 4.6.1 — 2026-11-08

_Was 5.51 before the 2026-11-22 renumbering (a fix)._

- Stop tracking things you removed on purpose

## 4.6.0 — 2026-11-08

_Was 5.41 before the 2026-11-22 renumbering (a feature)._

- Receipts show the receipt itself (the invoice PDF, a photo, or the email), pictures put back in the email, and new projects from SirisOS

## 4.5.0 — 2026-11-07

_Was 5.31 before the 2026-11-22 renumbering (a feature)._

- Receipts found in email are kept, with the email and attachments, and linked from Things; everything in the Gmail Receipts label is read

## 4.4.0 — 2026-11-07

_Was 5.21 before the 2026-11-22 renumbering (a feature)._

- Receipts in email become Things: read-only, once a day and on request, with scripts/setup_gmail.sh to connect Gmail

## 4.3.2 — 2026-11-07

_Was 5.11 before the 2026-11-22 renumbering (a fix)._

- Protocols can be turned off, and their notifications too

## 4.3.1 — 2026-11-07

_Was 5.01 before the 2026-11-22 renumbering (a fix)._

- Health Auto Export grouped by minute: syncs split mid-hour add up, switching from hours never doubles, per-second workout heart rate thinned to 5 s

## 4.3.0 — 2026-11-07

_Was 5.0 before the 2026-11-22 renumbering (a feature)._

- A speed trial that proves (or disproves) the speed work, quick commands for scenes, media and the thermostat that also learn, undo by voice, a weekly reliability report, things and warranties, people and birthdays, a house watch for leaks and doors, news in the morning brief, and roles for who's speaking
- Speed trial: POST/GET/DELETE /siris/timings/trial; verdict and fitted SIRISAI_OLLAMA_WARM_HOURS in the feed when it ends
- Quick commands: scenes, media, volume, thermostat, "undo that", and phrases learned after three identical model answers
- Undo: undo_last and "undo that" for home actions, reminders, automations, scenes, documents and settings; never unlocks or disarms
- GET /siris/reliability and a Sunday report (SIRISAI_RELIABILITY_HOUR_LOCAL)
- Things: /siris/things, from receipts too; warranty warnings (SIRISAI_WARRANTY_WARN_DAYS)
- People: /siris/people, birthdays from the calendar, gift ideas, last seen, keep in touch (SIRISAI_PEOPLE_REMIND_DAYS)
- House watch: leaks, warm fridge/freezer, doors left open, low batteries, monthly house health (SIRISAI_HOUSE_WATCH_SECONDS and limits)
- News: SIRISAI_NEWS_FEEDS, SIRISAI_NEWS_TOPICS, SIRISAI_PODCAST_FEEDS; GET /siris/news; in the spoken brief
- Who's speaking: SIRISAI_VOICE_ROLES, SIRISAI_VOICE_UNKNOWN_AS_GUEST
- Fixed: 4.0.0's document and speed-trial attention items used a kind the hub contract doesn't allow

## 4.2.0 — 2026-11-07

_Was 4.9 before the 2026-11-22 renumbering (a feature)._

- Stricter CPEng evidence (re-checked, Brad can reject a note), a coverage table, and handwriting review routes for SirisOS
- The nightly CPEng step only counts notes showing Brad's own engineering on a real job, re-reads the existing list and removes lines that no longer count; `brain_not_cpeng_evidence` rejects one for good.
- *CPEng Chartership* gets a coverage table: notes per element, and the elements with none yet.
- `/siris/brain/handwriting` (queue), `/handwriting/image` (the page drawn from OneNote) and `/handwriting/check`, for SirisOS 8.3.0's handwriting review. Needs the vault engine 2.28.

## 4.1.1 — 2026-11-06

_Was 4.8 before the 2026-11-22 renumbering (a fix)._

- Recently updated notes by folder (GET /siris/brain/recent), for SirisOS's Work page

## 4.1.0 — 2026-11-06

_Was 4.7 before the 2026-11-22 renumbering (a feature)._

- Topic summaries, CPEng competency drafts, a past-projects search in chat, and date-only OneNote titles named after their series
- Weekly: a "what you've learned" summary on each topic page in Siris (Culverts, Stormwater and Hydrology…), and a first draft of each CPEng competency element with enough evidence, on *CPEng Competency Drafts*.
- Chat: `brain_past_projects` answers "have I dealt with this before?" from project and topic pages. Needs the vault engine 2.08.

## 4.0.0 — 2026-11-06

_Was 4.6 before the 2026-11-22 renumbering (a section)._

- Faster replies (model kept warm, cache-friendly prompts, instant home commands, per-turn timings), a scheduler where one stuck job can't hold up the rest, and life admin: safe automations from speech, a document inbox, bills from email, travel mode, and conversation summaries
- Speed: SIRISAI_OLLAMA_KEEP_ALIVE (30m) and SIRISAI_OLLAMA_WARM_HOURS (6-23); the context block moved next to the newest message so Ollama can reuse its cache; tools chosen while context is gathered; one embedding per message; quick home commands (SIRISAI_QUICK_COMMANDS); GET /siris/timings
- Steadier: every background job on its own loop, never overlapping itself; GET /siris/scheduler/jobs; pooled TTS connection; daily PRAGMA optimize and WAL checkpoint
- Automations: plain-English draft in the approval; never unlock, open or disarm by themselves
- Pushes describe the request in words; "Approve in SirisOS" for PIN approvals (SIRISAI_SIRISOS_PUBLIC_URL)
- Conversations: titles and summaries by the local model; GET /siris/conversations/search with dates
- Document inbox: POST /siris/documents, filed in Siris, reminders before due dates; documents_search
- Bills from email: GET /siris/bills, raised SIRISAI_BILLS_WARN_DAYS ahead; bills_upcoming
- Travel mode: GET /siris/travel, weather, packing and house lists, "Away while I'm gone"; travel_upcoming

## 3.10.1 — 2026-11-05

_Was 4.5 before the 2026-11-22 renumbering (a fix)._

- Updates check through git when the repo is private, and make update installs the updater

## 3.10.0 — 2026-11-05

_Was 4.49 before the 2026-11-22 renumbering (a feature)._

- Edit Siris notes and memories from SirisOS, and the phones that count as home (Dom's iPhone added)

## 3.9.0 — 2026-11-05

_Was 4.39 before the 2026-11-22 renumbering (a feature)._

- Set-by-set heart rate from each Watch reading, the settle time that teaches SirisGym's rest timer, and cardio, niggles and same-weight fitness in training answers

## 3.8.0 — 2026-11-05

_Was 4.29 before the 2026-11-22 renumbering (a feature)._

- SirisGym's coach: plain advice after a workout from the set-by-set analysis (rest longer, reps falling away, room to add weight), and GET /siris/health/gym/coach, at most two changes for the week from training, sleep, recovery and protein. GET /siris/brain/inbox/count for a light badge.

## 3.7.0 — 2026-11-05

_Was 4.28 before the 2026-11-22 renumbering (a feature)._

- Set-by-set effort: links SirisGym sessions to the Watch workout and lines heart rate up with each set

## 3.6.1 — 2026-11-05

_Was 4.18 before the 2026-11-22 renumbering (a fix)._

- SirisGYM is now SirisGym; gym_progress says when today's a rest day and when the next workout is

## 3.6.0 — 2026-11-01

_Was 4.17 before the 2026-11-22 renumbering (a feature)._

- Health data you can trust: split syncs add up, faster stalled/today-missing alerts, per-source inspector, dry runs, why readiness was low, a monthly report

## 3.5.0 — 2026-11-01

_Was 4.16 before the 2026-11-22 renumbering (a feature)._

- Ask about your training: gym_progress answers from SirisGYM's summary (lift trends, what to lift next, muscles under target, records, deloads)

## 3.4.3 — 2026-11-01

_Was 4.06 before the 2026-11-22 renumbering (a fix)._

- SirisGYM sessions count in strain (not twice with the Watch); recent mornings' readiness for the deload check

## 3.4.2 — 2026-11-01

_Was 4.05 before the 2026-11-22 renumbering (a fix)._

- SI units everywhere: energy said and shown in kJ, car range in km

## 3.4.1 — 2026-11-01

_Was 4.04 before the 2026-11-22 renumbering (a fix)._

- Health Auto Export: today arrives again (Date Range Default, not Previous 7 Days), and hourly-grouped or per-stage sleep is read as one night
- The setup check flags an export sent today that stops at yesterday, and names Date Range Default
- Bedtime ignores an event that started today and runs over tomorrow morning

## 3.4.0 — 2026-10-31

_Was 4.03 before the 2026-11-22 renumbering (a feature)._

- Strain, a weekly sleep report, a Health Auto Export setup check, the morning brief spoken, an updater heartbeat, and a pre-push check

## 3.3.2 — 2026-10-31

_Was 3.93 before the 2026-11-22 renumbering (a fix)._

- health_history: your health over any stretch of days against the month before, for questions about the past

## 3.3.1 — 2026-10-31

_Was 3.83 before the 2026-11-22 renumbering (a fix)._

- Network nodes carry UniFi's name flag and first-seen date, and the network says whether SirisAI alerts on new devices

## 3.3.0 — 2026-10-31

_Was 3.82 before the 2026-11-22 renumbering (a feature)._

- Health trends (this week against your month) and an early heads-up a day before the getting-sick warning

## 3.2.0 — 2026-10-31

_Was 3.72 before the 2026-11-22 renumbering (a feature)._

- Container updates show live progress, and anything that falls over afterwards is rolled back
- Any feed action that takes over 20 seconds answers "still working" and reports with a notice, instead of the phone giving up ("Load failed")

## 3.1.0 — 2026-10-31

_Was 3.62 before the 2026-11-22 renumbering (a feature)._

- Readiness from the night (kept once the morning is over) and an energy score for the day

## 3.0.1 — 2026-10-31

_Was 3.52 before the 2026-11-22 renumbering (a fix)._

- New-device alerts only for devices new to UniFi; container updates run in the background

## 3.0.0 — 2026-10-30

_Was 3.51 before the 2026-11-22 renumbering (a section)._

- Health in one place, with insights: every Apple Health metric, workouts and sleep in SirisAI; readiness for chat and voice; backfill, illness warning, sleep insights, bedtime, goals, quick logs, privacy, export
- One health store for SirisAI and SirisOS: every metric Apple Health gives, sleep times and stages, workouts and voice-logged notes, per person, with source priority so two imports of the same day don't double up.
- Readiness, sleep score, training load, vitals, a smoothed weight trend and a getting-sick check, worked out in SirisAI and shared at `/siris/hub/v1/health/overview`, so "how ready am I?" works in chat and by voice.
- Backfill years of history from the Health app's `export.zip` (phone and watch steps not doubled).
- "Health data hasn't arrived" in the feed when Health Auto Export stops for 36 hours.
- Insights: a getting-sick warning with **Block my evening**, what your sleep goes with (late meetings, workouts, caffeine, drinks, a warm room, late TV), tonight's bedtime with a wind-down nudge and protocol, and goals like "run 1,000 km this year".
- Log water, caffeine, drinks, mood, symptoms, supplements and meals by voice; a meal photo gets a rough estimate from the local vision model.
- Health answers never go to a cloud model (`SIRISAI_HEALTH_PRIVATE`); CSV export, a printable doctor summary, and delete by date range or source.

## 2.13.0 — 2026-10-30

_Was 3.41 before the 2026-11-22 renumbering (a feature)._

- Home and safety: a weekly energy report, away mode, a camera digest, a weekly audit digest, and settings history with undo
- Energy report (Mondays, `energy_report`): kWh and cost against the week before, the biggest users, and anything left on overnight, from Home Assistant's energy and power sensors.
- Away mode (`SIRISAI_AWAY_MODE`): when everyone leaves, offer (or run) the away protocol; undo it when someone's back, keeping doors locked and the garage shut.
- Camera digest (12pm, 6pm, 10pm; `camera_summary`): one message saying what Frigate saw, with couriers and known faces, instead of an alert per event.
- Weekly audit digest (Sundays, `audit_digest`): what SirisAI did on its own, held for your OK or was refused, plus wrong PINs and settings changes.
- Settings history: every change on the Settings page is listed with **Undo**, which puts back what it replaced (needs the PIN, like saving).

## 2.12.0 — 2026-10-30

_Was 3.31 before the 2026-11-22 renumbering (a feature)._

- Homelab upkeep: container updates with roll-back, server backup checks and tests, new network devices, an internet outage log, expiring certificates and domains
- Container updates: a daily check for newer images, **Update all** in the feed, each container recreated with its own settings and rolled back automatically if it doesn't come up healthy (`docker_check_updates`, `docker_update_containers`).
- Server backups (`SIRISAI_SERVER_BACKUPS`: ZFS snapshots or backup folders): overdue ones go to the feed, and on the 1st of each month a random file is read back out of each.
- New devices on the network, from UniFi, with **Name it** and **Block** (`network_name_device` from chat).
- An internet outage log: a probe every minute, "The internet is down" while it is, speed tests every 6 hours, and a weekly summary for your ISP (`internet_outages`).
- Certificates (including HTTPS on each server) and domains (RDAP) expiring within 14 days go to the feed (`expiry_check`).
- Updating containers and blocking devices need the approval PIN when one is set. The new settings are on the Settings page.

## 2.11.0 — 2026-10-30

_Was 3.21 before the 2026-11-22 renumbering (a feature)._

- OneNote tidied: clearer titles, deleted pages stay deleted, action items, CPEng evidence, handwriting checks
- New OneNote pages get their section in front of generic titles, and dates as YYYY-MM-DD.
- The nightly upkeep adds tasks from recent emails, OneNote pages and photos, and lists work notes that evidence the CPEng competencies on *CPEng Chartership*.
- The weekly note check starts with a handwritten page. Needs the vault engine 1.86.

## 2.10.0 — 2026-10-30

_Was 3.11 before the 2026-11-22 renumbering (a feature)._

- Network alerts (block by MAC), power use from Home Assistant, and Health Auto Export's JSON for Apple Health

## 2.9.1 — 2026-10-29

_Was 3.01 before the 2026-11-22 renumbering (a fix)._

- Waking a server or computer (`ssh_wake`) now asks first, like reboot and shutdown already did. A spoken "yes" is enough to wake something; reboot and shutdown still have to be confirmed in the app. The attention feed's Wake button counts as the confirmation.
- Any computer on the LAN can be woken by name, not just SSH servers: list it in `SIRISAI_SSH_WAKE_MACS` as `name=MAC` or `name=MAC@address` (also editable in Settings). With an address, SirisAI watches for it to come up by whether it answers on a common port.
- Voice: a reply counts as a question when its last sentence asks one, or the one before a sign-off does ("Shall I turn them off? Just say the word."), so the HUD and satellites listen for the answer more often.
- The HUD now starts listening by itself after SirisAI asks something, instead of waiting for a tap, and gives up quietly after 8 seconds of silence. It keeps one microphone audio context from the first tap, so this also works on iPhone.

## 2.9.0 — 2026-10-25

_Was 2.91 before the 2026-11-22 renumbering (a feature)._

- Protocols can be made and changed from SirisOS: the hub lists every protocol with its steps and what a step can do, and saves or deletes them, allowing only device, notification and guest-mode steps (anything else is kept as made in chat).

## 2.8.3 — 2026-10-25

_Was 2.9 before the 2026-11-22 renumbering (a fix)._

- Sudo checks over SSH mean passwordless now: an account allowed a command only with a password (pi-1's apt-get) is told so before anything runs, instead of the background update failing. A failed update says why, with the sudoers line to add.

## 2.8.2 — 2026-10-25

_Was 2.89 before the 2026-11-22 renumbering (a fix)._

- Presence says when you got home (or left): the hub's presence has `since`, and the first check after setup is marked as a baseline, not an arrival. For SirisOS 3.4.0's welcome home.

## 2.8.1 — 2026-10-25

_Was 2.88 before the 2026-11-22 renumbering (a fix)._

- OneNote pages are split across the notes they cover, like captures: the sort now sees long pages whole (Second Brain 1.76), splits only when the pieces hold most of the note, and an edit to a page that was split goes to the inbox to be sorted the same way.

## 2.8.0 — 2026-10-25

_Was 2.87 before the 2026-11-22 renumbering (a feature)._

- Siris splits a capture about several things across the notes it's about: each piece, in your own words, becomes a dated update on its note (or a new note), and the original is archived. Needs Second Brain 1.74.

## 2.7.1 — 2026-10-24

_Was 2.77 before the 2026-11-22 renumbering (a fix)._

- Live network: real WAN and device rates on a Cloud Gateway Ultra
- **WAN:** it's now read from the gateway's `wan1` (plus `wan2`) record, which holds a steady rate. `stat/health`'s `wan` figure, used before, reads 0 between the controller's refreshes on a UCG Ultra, so the house view showed no internet traffic most of the time. It stays as the fallback for older gateways.
- **Devices:** on a UCG Ultra the gateway, switches and access points don't report their own `rx/tx_bytes-r`; those figures are spread over port tables. Each device now carries the traffic flowing through it, which is what a link in the house view draws: the gateway carries the WAN rate, and a switch or access point carries its clients plus the devices below it. Devices that do report their own rate keep it.
- Checked live against the UCG Ultra: WAN is steady, and each access point and the switch match their clients.

## 2.7.0 — 2026-10-24

_Was 2.76 before the 2026-11-22 renumbering (a feature)._

- Live network for SirisOS's house view: UniFi gateway, APs, switches and clients with their traffic

## 2.6.1 — 2026-10-24

_Was 2.66 before the 2026-11-22 renumbering (a fix)._

- A tidier brain: calendar events don't become notes; memories from SirisOS's wrap-up

## 2.6.0 — 2026-10-23

_Was 2.56 before the 2026-11-22 renumbering (a feature)._

- Home controls for SirisOS: lights, garage, locks and scenes
  - `GET /siris/hub/v1/controls`; `SIRISAI_HUB_CONTROLS` picks which entities show.
  - `POST /siris/hub/v1/controls/{entity}`: garage doors and unlocking need `confirmed`; guest mode hides both.
  - `POST /siris/hub/v1/scenes/{id}/run` runs Siris and Home Assistant scenes.

## 2.5.0 — 2026-10-23

_Was 2.46 before the 2026-11-22 renumbering (a feature)._

- Safer approvals and a Settings page: an approval PIN, approvals that expire, and settings from the web UI
- `SIRISAI_APPROVAL_PIN`: rebooting or shutting down servers, installing updates, SSH commands that change things and saving settings need the PIN, wherever they're approved (chat, the feed, the API). Five wrong PINs lock them for 10 minutes and raise an urgent alert.
- Phone notification buttons offer only Decline for those actions, and a spoken "yes" never approves them (`ssh_install_updates` and `ssh_run` join `ssh_power`).
- Actions held for approval expire after `SIRISAI_APPROVAL_EXPIRY_MINUTES` (15). Approving one late returns 410 and closes it.
- The web UI's Settings tab edits server, approval and daily-job settings. Saved values win over `.env`, survive restarts, and mostly apply at once. Secrets and the PIN stay in `.env`.
- Hub contract: optional `pin` on `AttentionActRequest` (additive).

## 2.4.0 — 2026-10-23

_Was 2.36 before the 2026-11-22 renumbering (a feature)._

- Looking after the servers: Wake-on-LAN, a server watch, OS updates, disk health and sudo permissions
- `ssh_wake`: Wake-on-LAN with MACs learned automatically, sent via a relay server, Home Assistant or directly, then a check that it came back.
- The server watch (every 15 minutes) raises full disks, memory pressure, failed services (Restart) and servers that stop answering (Wake), and clears them when fixed.
- Daily OS update and disk health checks: "2 updates waiting (1 security)" with Install updates, "needs a reboot" with Reboot, SMART/NVMe/ZFS/RAID problems.
- `ssh_server_permissions` says which sudo permissions are missing and the exact rule to add. Works with sudo-rs (Ubuntu 25.10): every recommended rule names an exact command, since sudo-rs takes no wildcards.
- `/siris/servers` routes.

## 2.3.2 — 2026-10-23

_Was 2.26 before the 2026-11-22 renumbering (a fix)._

- Health by day for up to 400 days, for SirisOS's year view

## 2.3.1 — 2026-10-23

_Was 2.25 before the 2026-11-22 renumbering (a fix)._

- Project list and email by subject for SirisOS's Projects screen

## 2.3.0 — 2026-10-22

_Was 2.24 before the 2026-11-22 renumbering (a feature)._

- Email into Siris, photos read, real capture titles, duplicate merging and work project pages
- Label an email "Siris" in Gmail and it's in Siris' inbox the next morning (read-only IMAP with an app password; `SIRISAI_GMAIL_*`).
- The nightly upkeep reads inbox photos with the vision model, gives cut-off capture titles a real name, and refreshes the GVW project pages.
- Chat can merge duplicate notes (`brain_merge_notes`) or mark them different (`brain_notes_distinct`). Needs the vault engine 1.61.

## 2.2.0 — 2026-10-22

_Was 2.14 before the 2026-11-22 renumbering (a feature)._

- The hub for SirisOS's day: presence, reminders, emails with meeting attendees, upkeep, health by day, vault tasks, edited triage replies
- Calendar events carry `attendees`, from the event's attendee and organiser addresses.
- New hub endpoints (all additive):
  - `GET /presence`: home or away, from the last presence check.
  - `GET /reminders` and `POST /reminders/{id}/done`.
  - `GET /email/with?address=`: the latest emails from the people in a meeting.
  - `GET /upkeep`: backups, and whether an update is waiting.
  - `GET /health/days`: health metrics day by day.
- `POST /attention/{id}/act` takes an optional `body`, so a triage reply can be edited in SirisOS before it's sent.
- `GET /siris/brain/tasks` lists every open task in the vault. It needs vault engine 1.41.
- Health takes a new `running_km` metric (also accepted as `run_km`) from the iPhone shortcut.

## 2.1.0 — 2026-10-22

_Was 2.04 before the 2026-11-22 renumbering (a feature)._

- Reboot and shut down one, several or all servers, always asking first
- `ssh_power`: reboot, shutdown (now or after a delay) or cancel a pending one, on a server, a list, or all.
- Always needs a tap on Allow/Approve: never a spoken "yes", never on SirisAI's own initiative.
- Non-root accounts need passwordless sudo for just the power commands (deploy/README.md has the rule); the reply says so when it's missing.
- `SIRISAI_SSH_SELF_SERVER` makes "all" do SirisAI's own machine last; `SIRISAI_SSH_ALLOW_POWER=false` turns it off.

## 2.0.0 — 2026-10-22

_Was 1.94 before the 2026-11-22 renumbering (a section)._

- SSH to servers on your network: health checks and commands, with changes asking first
- `SIRISAI_SSH_HOSTS` names the servers (blank uses the cron hosts); same SSH key as the cron overview.
- `ssh_server_health` reports load, memory, disks and failed services with warnings; `ssh_run` runs a command.
- Look-only commands run straight away; anything else (or anything touching secrets) asks first. `SIRISAI_SSH_ALLOW_CHANGES=false` makes it look-only.
- Server output is treated as untrusted text.

## 1.8.0 — 2026-10-19

_Was 1.84 before the 2026-11-22 renumbering (a feature)._

- SirisAI's web UI, HUD and mind map now use SirisOS's Liquid Glass look
- A shared `/siris-glass.css` with SirisOS's tokens, wallpaper and glass material (SirisOS ADR 106).
- Glass header with the dock's active-tab lens, glass views and cards, tinted pill buttons, accent and glass chat bubbles, a pill composer.
- An opt-in light theme, as in SirisOS, from the settings row.

## 1.7.1 — 2026-10-18

_Was 1.74 before the 2026-11-22 renumbering (a fix)._

- OneNote sign-in steps name the right container for the deploy/ stack (sirisai)

## 1.7.0 — 2026-10-18

_Was 1.73 before the 2026-11-22 renumbering (a feature)._

- OneNote into Siris: nightly import of OneNote pages, handwriting transcribed by the local vision model
- New pages go to Siris' inbox to be sorted; edited pages add only what changed. Set up in README milestone 136.

## 1.6.1 — 2026-10-17

_Was 1.63 before the 2026-11-22 renumbering (a fix)._

- The second brain is called Siris everywhere you see it (vault 1.21); SirisAI keeps its name

## 1.6.0 — 2026-10-17

_Was 1.62 before the 2026-11-22 renumbering (a feature)._

- Mark tasks and projects done
- `POST /siris/brain/done` ticks an overdue task in its note, or marks a project finished so its deadline and leftover tasks leave insights. Chat can do it too (`brain_mark_done`). Needs the vault engine 1.3.

## 1.5.0 — 2026-10-17

_Was 1.52 before the 2026-11-22 renumbering (a feature)._

- More useful: calc notes, CPD and evidence capture, phone approvals, morning triage
- `engineering_calc_note`: runs a SirisOS calculator, checks the standards through SirisHydro with citations, ties it to a project and saves the write-up to the Second Brain.
- Evening capture offers CPD-looking calendar events as CPD entries and a day of engineering work as chartership evidence; `career_log_cpd`, `career_drafts` and a CSV export for Engineers Australia.
- Held actions get Approve and Decline buttons on the phone that act on the attention item itself.
- Morning triage drafts replies to the emails that need you (saved as drafts; Send asks first) and flags calendar clashes.

## 1.4.0 — 2026-10-17

_Was 1.42 before the 2026-11-22 renumbering (a feature)._

- Upkeep: SirisAI looks after itself
- Nightly database backups (consistent, gzipped, newest 14 kept, optional copy to a NAS folder) and a monthly restore drill that proves the newest one opens.
- Daily housekeeping: prunes old audit/metric/feed rows, watches disk space, database size and token use, and warns in the feed. Container logs capped in `deploy/`.
- Self-update with rollback: SirisAI offers new releases (or applies them with `SIRISAI_UPDATE_MODE=auto`); `deploy/updater.sh` (`make auto-update`) applies them and rolls back if the new version isn't healthy or picks tools worse.
- Files its own GitHub issues (asking first by default) for problems it can't fix, with secrets blanked.
- Model upgrades gated by the tool-choice evals; a better candidate is offered, a worse one left alone.
- `/siris/upkeep` routes and the `upkeep_status` tool.

## 1.3.0 — 2026-10-17

_Was 1.32 before the 2026-11-22 renumbering (a feature)._

- The learning loop: SirisAI learns from what you undo, correct, accept and ignore
- Outcomes are recorded for feed answers, ignored suggestions, autonomous actions you undo or keep, chat corrections and failed checks.
- An action it takes on its own that you keep undoing is held for your OK next time. Approvals earn it back.
- Habit suggestions you mostly turn down stop buzzing your phone and wait in the feed.
- Nightly reflection (3am) turns corrections into eval cases and proposes facts to remember, which you approve or decline in the feed.
- Chat says "I checked afterwards and..." when a change didn't take.
- A weekly goal review puts each goal's progress and next step in the feed.
- `/siris/learning` routes, the `what_have_you_learned` tool, and a once-a-day job runner other upkeep jobs build on.

## 1.2.2 — 2026-10-17

_Was 1.22 before the 2026-11-22 renumbering (a fix)._

- Photo capture: a photo sent to /siris/brain/capture is saved in the vault's Attachments/ and embedded in the note

## 1.2.1 — 2026-10-17

_Was 1.21 before the 2026-11-22 renumbering (a fix)._

- Hub calendar range: every event between two dates, for SirisOS's week view and CPD logging
- Hub forecast: `GET /siris/hub/v1/forecast?days=7`, the week's daily forecast for SirisOS's week view

## 1.2.0 — 2026-10-17

_Was 1.2 before the 2026-11-22 renumbering (a feature)._

- The second brain checks on itself, answers questions with sources, and takes Claude chats (vault 1.2)
- Nightly summary at low priority (notes learned in the last day, what the dream found, recall score). A high-priority alert when nothing has been learned for 3 days or recall drops by more than 5 points.
- Nightly recall check: the vault's 30 known questions, scored and recorded for the mind map.
- `POST /siris/brain/ask`: a short answer from the brain, with its sources and "as of" dates. Chat context shows "as of" too.
- Claude chats: capture with `"kind": "chat"`; the upkeep pulls out what's worth keeping and keeps the chat in 03-Resources/Claude Chats.
- A weekly "check these notes" push, plus `brain_mark_reviewed`, `GET /siris/brain/review` and `POST /siris/brain/reviewed`. Setting: `SIRISAI_BRAIN_REVIEW_NOTES` (default 3).

## 1.1.0 — 2026-10-16

_Was 1.1 before the 2026-11-22 renumbering (a feature)._

- Delete and restore Second Brain notes: routes, plus brain_delete_note (asks first) and brain_restore_note
- `POST /siris/brain/delete` `{title, permanent?}`, `/restore`, `/purge` and `GET /siris/brain/deleted`. They run the vault engine's new commands (Siris-Second-Brain 1.1, PR #7) and are committed and pushed like every vault write. A deleted note moves to the vault's `.deleted/` folder, with links to it removed; restore brings it back with its connections.
- Siris can delete a note when asked ("forget the note about X"). It always asks Allow / Cancel first, and it never deletes permanently; `brain_restore_note` undoes it.

## 1.0.0 — 2026-10-11

_Was 1.0 before the 2026-11-22 renumbering (the first release)._

The first numbered release: everything up to README milestone 128, plus
the calendar, career and second-brain changes merged since (#70–#73).

- **Assistant core.** Chat and streaming over a local model, with a planner, a fast-model router and tool selection that matches by meaning. There's long-term memory per user, explainable autonomy (an audit trail, undo and a trust ledger), a taint guard for untrusted content, and confirmation tiers for risky actions.
- **Voice.** Streaming spoken replies with barge-in and follow-ups; room satellites with wake words; speaker recognition by voice; voice confirmation for safe actions.
- **Home.** Home Assistant control, scenes, protocols (Lockdown, Away, Guest, Night) with undo, and guest mode. Also presence, geofence reminders, habit-based automation suggestions, energy-aware scheduling, and cameras with a vision model and intruder response.
- **Homelab.** Health checks, self-healing containers, a security briefing (certificates, SSH, IPS, Trivy, backups) and cron across hosts. Covers Docker, UniFi, Synology, Plex, the *arr apps and speed tests.
- **Daily life.** A morning briefing, calendars (CalDAV, Gmail and iCloud feeds, Home Assistant), email triage, health data from your phone, the car, parcels, reminders, routines, goals, and career CPD and chartership tracking.
- **Second Brain.** Reads and grows the Siris-Second-Brain vault: search, an inbox, auto-linking, meeting notes, nightly upkeep, a weekly review and a mind map.
- **SirisOS.** A versioned hub contract (`/siris/hub/v1`) tested on both sides, a live attention feed with approvals, and the engineering library (standards, calculators, SirisHydro) as tools.
- **Running it.** A web UI and HUD, a PWA, Siri Shortcuts and HTTPS. `deploy/` runs SirisAI and SirisOS together with Docker Compose.
