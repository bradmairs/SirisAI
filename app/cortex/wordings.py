"""The everyday questions SirisAI answers by itself, one plain wording of each (4.112.0).

app/cortex/reworded.py matches another way of saying one of these to it. {room}, {person}, {thing}, {day}, {past} and
{on} are only ever filled with words that were said. A line starting with "!" does something, so it's always asked about
first. Nothing here unlocks, opens or disarms anything, and tests/test_reworded.py checks each one is still understood.
"""

QUESTIONS = """
what's the weather {day}|what's the weather|will it rain {day}|will it rain today|do I need an umbrella {day}|what's the temperature outside
how windy is it|is it windy {day}|how hot will it get {day}|how hot will it get today|what's the uv today|when's the next rain|how humid is it outside
should I hang the washing out|is it a good day for a run|when is sunset|when is sunrise|when is the best time to hang the washing out
what's the temperature in the {room}|what's the temperature inside|which room is the warmest|which room is the coldest|is it warmer inside or outside|should I open the windows
is anyone in the {room}|which rooms are empty|what's on in the {room}|what's still on|are any lights on|did I leave anything on|what can you do in the {room}
why is the {room} so cold|why is the {room} so hot|how long does it take to heat the {room}|is the heater working|was anyone in the {room} {past}|when was the last movement in the {room}
what changed in the last hour|what lights were on last night|who opened the front door|what was that notification|what notifications did you send me today
are all the doors locked|is the house locked|is the garage door open|did anyone come to the door {past}|when did the front door last open
how much power are we using|how much power did we use {past}|how much did we spend on power {past}|what's using the most power|why is the power use so high today|why is plex buffering
when did the washing machine finish|is the washing machine done|is the dishwasher done|is the dryer still going
who's home|is {person} home|where is {person}|when did {person} get home|when will {person} be home|what do you know about {person}|when is {person}'s birthday
where is my phone|did {person} email me|when did I last see {person}|what's the traffic like|how long to get to work
what's on {day}|what's on today|what do I need to do {day}|what do I need to do today|when is my next meeting|when is my first meeting {day}|when am I free {day}|how much free time do I have today
what's on this week|who am I meeting this week|what time do I start {day}|summarise my day|what's coming up|what needs my attention|did I miss anything
what's on my to do list|what's overdue|what's my next task|how many tasks do I have|what's due this week|what's due {day}|what should I do first|what have I ticked off today|which tasks have no date
what reminders do I have|what alarms do I have|what time is my alarm|how long left on the timer|what did you remind me about today
what's on the shopping list|how many things are on the shopping list|what's for dinner|what's for dinner {day}
any new emails|do I have any important emails|how many unread emails do I have|any parcels coming|where's my parcel|did I hear back from {person}
which bin is it this week|when do the bins go out|is it bin night|when is the next public holiday
what bills are due|which bills are unpaid|how much do I owe in bills|when is the next bill due|when do I get paid|what subscriptions do I have
what did I spend {past}|what did I spend today|what did I spend on {on} {past}|what did I spend on {on} this month|what did I spend the most on|am I over budget|where is my money going|how much do I have left to spend this month
how did I sleep last night|how did I sleep {past}|am I sleeping better than last month|what's my readiness|what's my recovery|what's my resting heart rate|how's my hrv
how many steps have I done today|how many steps did I do {past}|how many calories have I had|how many calories have I burned today|how much water have I had|what's my weight|am I losing weight
how many workouts this week|when did I last go to the gym|what did I do at the gym {past}|should I train today|how are my goals going|how much did I lift this week
what's playing|what song is this|what should I watch tonight|what's on my watchlist|what's new on plex|what's downloading|who's watching plex|is plex up
is everything ok with the server|how hot is the server|how much disk space is left|which containers are down|how much memory is free|when was the server last rebooted|why is the server slow
is the internet working|how fast is the internet|why is the internet slow|how many devices are on the wifi|who's on the wifi
is anything broken|what went wrong today|what went wrong {past}|which automations ran today|are there any updates|what have you done for me this week|what did you do last night
what happened while I was out|what happened overnight|what time is it|what day is it|what week is it|what version are you|what can you do|what do you know about me
what have I lent out|what have I borrowed|when is the car service due|when is the rego due|how much is left in the tank|where did I park
"""

COMMANDS = """
turn on the {room} lights|turn off the {room} lights|turn on the {thing}|turn off the {thing}|turn off everything in the {room}|turn off all the lights
turn off the lights in empty rooms|lock everything|pause the music|make it warmer|make it cooler|good night|turn off notifications for an hour
"""


def lines() -> list[str]:
    """Every one, with "!" in front of those that do something."""
    asks = [q.strip() for row in QUESTIONS.strip().splitlines() for q in row.split("|")]
    does = [f"!{q.strip()}" for row in COMMANDS.strip().splitlines() for q in row.split("|")]
    return list(dict.fromkeys([*asks, *does]))
