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
