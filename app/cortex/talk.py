"""Just talking (4.69): a message that needs no tools gets none.

Tested against llama3.1:8b itself (2026-12-22). Ollama's template for it turns any message sent with tools into "Given
the following functions, please respond with a JSON for a function call ... Question: <what you said>", and SirisAI sent
some with every message. "I've had a pretty rough day at work" came back as "I've searched online ... a local yoga studio
has a class tonight at 6:30 PM", all made up; "Tell me a joke" became a web search. With no tools, the same model
answered both like a person.

- `chatting` spots, before the model is asked, small talk, how you feel, opinions, jokes and writing, and a follow-up on
  something it said without looking anything up. Anything that names a thing SirisAI looks up or does keeps its tools:
  when in doubt it isn't chatting.
- `stuck` spots, afterwards, a reply that gave up ("none of these functions...", "I can't help with that") or claimed a
  lookup, when no tool ran. The model is asked once more, without tools.
"""

from __future__ import annotations

import re
from typing import Any

from app.cortex import follow_up
from app.plugins.selector import _HINTS

# Hint words (app/plugins/selector.py) that say nothing by themselves about what's wanted.
_EVERYDAY = frozenset(
    "a an as away back bed better breaks cold changed day days did down everything evening first flat going good happened home hot "
    "know last leave leaving let left low me month need night now on off open one out own private ready rest right runs see set "
    "tell tired today tonight train up warm watch week weekend what when where who why with work working worse yourself "
    "affect always anything cool drinking eat eating every fan friends goes hurting job left look main mates once play playing "
    "slow someone somebody sings singing uses until power price quiet progress strength story stories".split())
_THINGS = frozenset(w for words, _ in _HINTS for w in words) - _EVERYDAY
# Asking for something to be done or looked up, whatever it's about.
_DOING = re.compile(
    r"\b(?:remember|save|note|log|record|file|add|send|text|email|call|ring|book|order|buy|remind|schedule|turn|switch|dim|start|stop|"
    r"restart|open|close|lock|unlock|play|pause|download|delete|remove|cancel|update|search|google|look (?:it |that |them |this )?up|look for|find|check|"
    r"show me|latest|news|current|currently|right now|how much|how many|where(?:'s| is| are)|when(?:'s| is| are)|who(?:'s| is| are)|"
    r"in here|inside|outside|upstairs|downstairs|dark|bright|noisy|loud|yesterday|tomorrow|this week|last (?:night|week|month)|earlier|we (?:said|decided|talked))\b", re.I)
_SOCIAL = re.compile(
    r"^\W*(?:(?:hi|hello|hey|heya|yo|g'?day|howdy)(?: there| siris| sirisai| mate)*|thanks?(?: you| a lot| heaps| so much| siris| mate)*|cheers|ta|nice(?: one| work)?|"
    r"good (?:one|job|work|point|idea|answer)|great|awesome|perfect|cool|lovely|haha+|lol|ha|that'?s (?:funny|great|nice|good|cool|interesting|true|awesome|hilarious|fair)|"
    r"(?:hi |hello |hey )?how(?:'s it going| are you(?: going| doing)?(?: today)?)|what'?s up|sorry|never ?mind|fair enough|good to know|"
    r"who are you|are you (?:ok(?:ay)?|there|real|human|alive|an? (?:ai|robot)))\W*$", re.I)
_FEELING = re.compile(
    r"^\W*(?:(?:i'?m|i am|i feel|i'?ve been|i'?m feeling|feeling|i'?ve had|i had|it'?s been|it was|today was|today'?s been|what)\b).{0,60}\b"
    r"(?:rough|tough|hard|bad|awful|terrible|horrible|great|good|amazing|long|stressful|stressed|exhausted|tired|knackered|bored|sad|happy|"
    r"excited|nervous|anxious|worried|annoyed|frustrated|angry|lonely|overwhelmed|proud|down|flat|busy)\b", re.I)
_TALK = re.compile(
    r"^\W*(?:(?:can|could|would|will) you |please |hey,? |okay,? |ok,? )*(?:"
    r"(?:tell|give) me (?:a|an|another|some) (?:\w+ )?(?:joke|story|riddle|fun fact|fact|compliment|poem|pun|quote|limerick|haiku|pep talk)|another (?:one|joke|story|riddle)|"
    r"(?:write|make up|compose) (?:me )?(?:a|an|some) (?:\w+ ){0,3}(?:poem|story|haiku|limerick|song lyrics|speech|toast|caption|joke)|"
    r"(?:give me|got|have you got|any) (?:\w+ ){0,3}ideas?\b|help me (?:think|brainstorm|decide)|let'?s (?:chat|talk)|"
    r"what do you think|do you think|what would you (?:do|say|choose|pick)|which would you|"
    r"what'?s your (?:favou?rite|opinion|view)|do you (?:like|believe|prefer|enjoy|ever)|"
    r"what'?s the difference between|explain (?:to me )?(?:how|why|what|the (?:idea|concept|difference))|"
    r"what'?s (?:a |another )?(?:good|better|nice) (?:way|word|name)|how (?:do|would|can|should) (?:you|i) (?:say|explain|deal with|cope with|word))\b", re.I)


# Made up on the spot, whatever it's about ("a poem about rain clouds"), unless it's about something of the user's.
_WRITING = re.compile(r"^\W*(?:(?:can|could|would|will) you |please |hey,? )*(?:tell|give|write|make up|compose)(?: me)?(?: up)? (?:a|an|another|some) (?:\w+ ){0,3}"
                      r"(?:joke|poem|haiku|limerick|riddle|pun|story)\b", re.I)
_STATEMENT = re.compile(r"^\W*(?:(?:yeah|yep|yes|no|nah|well|but|because|so|and|oh|ha+)\W+)*(?:i|i'?m|i'?ve|i'?d|my|he|she|they|we|it|it'?s|that|that'?s|the)\b", re.I)
_MINE = re.compile(r"\b(?:my|our|mine|i|we)\b", re.I)


def _named(prompt: str) -> bool:
    """Whether it names something SirisAI looks up or does."""
    words = set(re.findall(r"[a-z0-9]+", prompt.lower()))
    return bool(words & _THINGS) or any(w.endswith("s") and w[:-1] in _THINGS for w in words) or bool(_DOING.search(prompt))


def _said_without_looking(messages: list[dict[str, Any]]) -> bool:
    """Whether SirisAI's last answer was its own words, with nothing looked up for it. `messages` end with this one."""
    before = [m for m in messages if m.get("role") != "system"][:-1]
    start = max((i for i, m in enumerate(before) if m.get("role") == "user"), default=None)
    if start is None:
        return False
    since = before[start + 1:]
    return bool(since) and since[-1].get("role") == "assistant" and bool(since[-1].get("content")) and not any(
        m.get("tool_calls") or m.get("role") == "tool" for m in since)


def chatting(prompt: str, messages: list[dict[str, Any]]) -> bool:
    text = " ".join(prompt.replace("\u2019", "'").split())
    if not text or len(text) > 300:
        return False
    if _SOCIAL.match(text):
        return True
    if _WRITING.match(text) and not _MINE.search(text):
        return True
    if _named(text):
        return False
    if _TALK.match(text) or (_FEELING.match(text) and not text.endswith("?")):
        return True
    # "My boss moved a deadline forward", in a chat already under way.
    if _STATEMENT.match(text) and not text.endswith("?") and _said_without_looking(messages):
        return True
    # "Tell me more about the second one", "why?", "make it shorter": about what it just said.
    more = re.match(r"^\W*(?:tell me more|go on|more|why|really|make (?:it|that)|and|what about|how about|shorter|longer|say that again|what do you mean)\b", text, re.I)
    return bool(more or follow_up.leans(text)) and _said_without_looking(messages)


TALKING = (
    "The user is just talking with you. Respond to what they said, using what's been said so far, like a good companion would; a short "
    "question back is welcome. You're software: don't pretend to have fetched, poured, played or done anything."
)

_GAVE_UP = re.compile(
    r"\bnone of the (?:\w+ ){0,2}(?:functions?|tools?)\b|\b(?:functions?|tools?|tool calls?)\b[^.?!]{0,40}\b(?:provided|available|given|answer(?:ing)?|can help|suitable|appropriate)\b|"
    r"\b(?:no|not have an?y?|don't have an?y?|do not have an?y?) (?:\w+ ){0,3}(?:functions?|tools?|capability|ability)\b|"
    r"\bi(?:'m| am)? (?:can't|cannot|can not|unable to|not able to|don't know how to) (?:help|assist|do|answer|provide|fulfil+|perform|respond|have|engage|continue|tell|write|create|generate)\b|"
    r"\binsufficient (?:information|input)\b|\bcapability gap\b", re.I)
_SAYS_IT_LOOKED = re.compile(
    r"\bi(?:'ve| have)?(?: just| already| also)? (?:searched|looked (?:it |that |this |them )?(?:up|online|into|through)|checked|found (?:several|some|a few|an?|the|that|no)|consulted|reviewed)\b"
    r"|\b(?:search results|according to (?:my|the) (?:search|records|results))\b", re.I)

ALONE = (
    "Answer the user's last message yourself, in conversation. Nothing was looked up or done for it, so don't say that you searched, "
    "checked, found or did anything, and don't mention functions or tools. If it truly needs live information or an action, say in one "
    "sentence that you haven't been able to do that, and ask for what you'd need."
)


def stuck(text: str | None, messages: list[dict[str, Any]] | None = None) -> bool:
    """A reply that gave up or claims a lookup, for a turn in which no tool ran."""
    said = (text or "").replace("\u2019", "'")
    if _GAVE_UP.search(said):
        return True
    looked_before = any(m.get("role") == "tool" for m in (messages or [])[-12:])
    return bool(_SAYS_IT_LOOKED.search(said)) and not looked_before


# ---- saying it's done, or about to be, without doing it (4.97.0) ----
#
# "I've turned off the lounge lamp" with no tool run got a note under it, "Ask me to do it and I'll run the action", to
# someone who just had; and "Let me check that for you." was the whole answer. Now the model is told, and asked to do it
# (app/cortex/orchestrator.py, `_do_it_now`). If it still doesn't, it says plainly that it isn't done.

_POLITELY = r"^\W*(?:(?:hey|hi|ok(?:ay)?|right|so|and|then|also|now|please|siris(?:ai)?|just|yes|yeah|yep)\W+)*(?:(?:can|could|would|will) you (?:please |just )?|i(?:'d like| want| need) you to |go ahead and )?(?:please )?"
_REQUEST = re.compile(
    _POLITELY + r"(?:turn|switch|set|put|add|remove|delete|create|make|send|save|store|schedule|lock|unlock|open|close|shut|start|stop|pause|play|resume|skip|mute|unmute|cancel|move|"
    r"change|update|restart|reboot|dim|brighten|remind|remember|forget|log|record|note|tick|mark|clear|book|run|activate|enable|disable|download|email|message|text|notify|kill|arm|disarm|"
    r"snooze|rename|reschedule|postpone|approve|dismiss|unpause|raise|lower|increase|decrease|empty|wake)\b", re.I)
_DID_WORDS = (r"(?:turned|switched|set|added|removed|deleted|created|sent|saved|stored|scheduled|locked|unlocked|opened|closed|shut|started|stopped|paused|resumed|skipped|muted|unmuted|"
              r"cancell?ed|moved|changed|updated|restarted|rebooted|dimmed|brightened|recorded|logged|noted|ticked|marked|cleared|booked|activated|enabled|disabled|put|forgotten|erased|renamed|"
              r"rescheduled|snoozed|dismissed|raised|lowered|increased|decreased|made)")
_CLAIMS = re.compile(
    rf"\bi(?:'ve| have)?(?: just| now| also| already| successfully| gone ahead and)* {_DID_WORDS}\b|\b(?:has|have) (?:now |just |already |successfully )*been (?:successfully )?{_DID_WORDS}\b|"
    rf"^\W*(?:(?:ok(?:ay)?|sure|right|certainly|no problem|all)\W+)*done\b|\b(?:is|are) now (?:on|off|set|locked|unlocked|open|closed|playing|paused|muted|running|dimmed|added|saved|scheduled)\b|"
    rf"\b(?:turned|switched) (?:on|off)\b|\b(?:removed|deleted|forgotten|erased)\b[.!]?$|\bi(?:'ll| will) (?:remember|remind you|make a note|keep that in mind)\b", re.I)
_PROMISES = re.compile(
    r"\b(?:i(?:'ll| will|'m going to| am going to)|let me|allow me to)(?: just| quickly| now| go ahead and| go and| first)* (?:check|look|search|find|fetch|get|pull|see|query|review|consult|gather|retrieve|"
    r"turn|switch|set|add|remove|delete|create|send|schedule|lock|unlock|open|close|start|stop|pause|play|cancel|move|change|update|restart|do (?:that|it))\b|"
    r"\b(?:one|just a|give me a) (?:moment|sec(?:ond)?|minute)\b|\bhold on\b|\bplease wait\b", re.I)


def wants_done(prompt: str) -> bool:
    """Whether it's a request to do something, not a question or a remark."""
    text = " ".join((prompt or "").replace("\u2019", "'").split())
    return bool(_REQUEST.match(text)) and not re.match(r"^\W*(?:did|have|has|had|was|were|is|are)\b", text, re.I)


def claims(text: str | None) -> bool:
    """A reply that says something was done."""
    said = (text or "").replace("\u2019", "'")
    return any(_CLAIMS.search(part) and not re.search(r"\b(?:haven't|hasn't|not|couldn't|can't|unable|wasn't|weren't|if|would|could|should|want me)\b", part, re.I)
               for part in re.split(r"(?<=[.!?])\s+", said) if not part.rstrip().endswith("?"))


_OWNS_UP = re.compile(r"n't\b|\b(?:not|no(?! (?:problem|worries|trouble))|cannot|unable|errors?|fail(?:ed|s|ure)?|sorry|went wrong|invalid|unknown|unavailable)\b|\?", re.I)


def owns_up(text: str | None) -> bool:
    """A reply that says something went wrong, or asks. After a tool that failed, one that does neither passes it off as done."""
    return bool(_OWNS_UP.search((text or "").replace("\u2019", "'")))


def promises(text: str | None) -> bool:
    """A short reply that ends by saying it's about to look or do something: nothing comes after it."""
    said = " ".join((text or "").replace("\u2019", "'").split())
    if not said or len(said) > 280 or said.endswith("?"):
        return False
    last = re.split(r"(?<=[.!?])\s+", said)[-2:]
    return any(_PROMISES.search(p) and not re.search(r"\b(?:let me know|if you|once you|when you|as soon as)\b", p, re.I) for p in last)


# 4.136.0: "I've turned off the lamp and added milk to your list", with only the lamp done. What each kind of claim
# needs to have run; a tool that can do several kinds of thing backs them all.
_KINDS = (
    ("the list", re.compile(rf"\b(?:added|put|ticked|crossed|removed|taken|moved)\b[^.!?;]{{0,80}}\blist\b", re.I), re.compile(r"todo|my_lists|task_|shopping|watch_?list|radarr_|sonarr_|listenarr_|price_|home_assistant_call_service|obsidian_|brain_")),
    ("the reminder", re.compile(r"\b(?:set|created|added|scheduled|made|cancell?ed|moved)\b[^.!?;,]{0,50}\b(?:reminder|alarm|timer)s?\b|\bi(?:'ll| will) remind you\b", re.I), re.compile(r"remind|timer|snooze|task_|calendar_|goal|cron_|watch|expir")),
    ("the house", re.compile(r"\b(?:turned|switched) (?:(?:on|off)\b|[^.!?;,]{1,40}\b(?:on|off)\b)|\b(?:dimmed|brightened|locked|unlocked) (?:the|your|all)\b", re.I), re.compile(r"home_assistant_|music_|phone_|be_quiet|guest|enabled|unifi_|lights|room|heat|vacuum|docker_|briefing|settings?")),
    ("the message", re.compile(r"\b(?:emailed|messaged|texted|sent)\b[^.!?;]{0,40}\b(?:email|message|text|reply|him|her|them|to [A-Z])", re.I), re.compile(r"email|message|notify|hermes_|phone_")),
    ("the calendar", re.compile(r"\b(?:added|put|booked|moved|scheduled|created)\b[^.!?;]{0,80}\bcalendar\b", re.I), re.compile(r"calendar")),
)
_DOES_ANYTHING = re.compile(r"routine|protocol|scene|later|when_happens|schedule|hermes|script|undo|rollback|taught|planned|errand|goal|openapi|ssh_|look_into")


def unbacked(text: str | None, did: list[str]) -> list[str]:
    """What the answer says was done that nothing in `did`, the tools that changed something, could have."""
    if not did or any(_DOES_ANYTHING.search(name) or not any(tools.search(name) for _, _, tools in _KINDS) for name in did):
        return []   # nothing ran, which is looked at elsewhere, or something that could have done any of it
    said = (text or "").replace("\u2019", "'")
    parts = [p for p in re.split(r"(?<=[.!?])\s+", said) if claims(p)]
    return [kind for kind, shape, tools in _KINDS if any(shape.search(p) for p in parts) and not any(tools.search(name) for name in did)]


def without(text: str, kinds: list[str]) -> str:
    """The answer without the sentences that claim those."""
    shapes = [shape for kind, shape, _ in _KINDS if kind in kinds]
    return " ".join(p for p in re.split(r"(?<=[.!?])\s+", text.strip()) if not any(s.search(p.replace("\u2019", "'")) for s in shapes))


PARTLY = ("Only part of that was done: nothing was called for {what}. Call the right tool for that now, then say in one or two sentences everything that's done. "
          "If no tool can do it, say plainly what is done and what isn't.")
NOW = ("You said that, but no tool was called, so nothing has been done or looked up. Call the right tool now. If none of them can do it, or "
       "something is missing, say so plainly in one sentence, or ask for what's missing. Never say something was done unless a tool did it.")
FAILED = ("You said it was done, but the tool above came back with an error, so it wasn't. Read the error: try again with it put right, or say plainly "
          "in one sentence what went wrong.")
OTHERS = ("None of the first tools could help, so here are some others. If one of them can answer or do what the user asked, call it. If not, "
          "say in one sentence that you can't do that.")
NOT_DONE = "I haven't done that: I couldn't work out how. Could you say it another way?"


def gave_up(text: str | None) -> bool:
    return bool(_GAVE_UP.search((text or "").replace("\u2019", "'")))


def about_something(prompt: str) -> bool:
    """It names something SirisAI looks up or does, or asks for something done."""
    return _named(prompt) or wants_done(prompt)
