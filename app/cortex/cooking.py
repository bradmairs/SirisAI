"""Cooking along, by voice and without the model (4.127.0, app/household/cooking.py).

"How do I make pancakes?" finds a recipe; "next", "say that again", "how much flour?", "start the timer", "make it for
six" and "add the ingredients to my list" work while it's open. The short ones could mean something else, so they only
count soon after the last step, and a recipe that's been left alone goes quiet by itself.
"""

from __future__ import annotations

import re
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from app.core import guest
from app.cortex import here
from app.cortex.instant import Instant, _Miss, _rx

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan, Question

SOON = timedelta(minutes=90)      # "next", "say that again"
JUST = timedelta(minutes=30)      # "what's next?", which is the calendar's at any other time

_DISH = r"(?P<{0}>[a-z][\w' ,&-]{{2,60}}?)"
_FIND = _rx(rf"(?:find|get|look up|show|give)(?: me)? (?:a |an |the |some )?(?:good |easy |quick |simple |nice |new |different )*recipes? (?:for|to (?:make|cook)) (?:a |an |some |the )?{_DISH.format('d')}(?: (?:online|on the web))?"
            rf"|(?:a |an )?{_DISH.format('d2')} recipe|recipe for (?:a |an |some )?{_DISH.format('d3')}|(?:start|open|find|get|find me|give me|show me) (?:a |an |the |my )?{_DISH.format('d4')} recipe")
_COOK = _rx(rf"(?:let's|lets|let us|help me|i want to|i'd like to|i'm going to|i'm gonna|we're going to|time to|i'm|start) (?:cook(?:ing)?|bak(?:e|ing)|mak(?:e|ing)|roast(?:ing)?) (?:a |an |some |the |my |our )?{_DISH.format('d')}(?: with me)?(?P<again> again)?(?: (?:tonight|now|for (?:dinner|lunch|tea|breakfast)))?")
_HOW = _rx(rf"how (?:to|(?:do|would|should|can) (?:i|you|we)) (?P<v>cook|bake|roast|grill|fry|boil|poach|steam|barbecue|prepare|make) (?:a |an |some |the )?{_DISH.format('d')}")
# "Make" is said of a good deal more than food.
_NOT_FOOD = re.compile(r"\b(?:my|this|that|it|you|your|me|sure|money|friends?|time|work|call|calls|appointment|plan|plans|bed|list|lists|note|notes|backup|backups|copy|file|files|folder|website|app|account|password|call|complaint|decision|"
                       r"difference|mess|noise|space|room|rooms|house|lights?|lamp|brighter|warmer|cooler|colder|louder|quieter|quiet|faster|slower|automation|automations|script|scene|routine|protocol|reminder|reminders|timer|alarm|event|meeting|"
                       r"payment|will|video|photo|table|chart|spreadsheet|presentation|report|letter|phone|sense|better|happy|sleep|fire|paper|card|cards|bomb|gun|drugs?|explosives?|poison|meth|progress|changes?|living|up)\b", re.I)

_NEXT = re.compile(r"^(?:ok(?:ay)?,? |right,? |alright,? |done,? (?:and )?|yep,? |yes,? )*(?:next(?: step| one| please)*|what(?:'s| is) (?:the )?next step|what do i do next|then what|and then|now what|go on|keep going|continue|start cooking|(?:what(?:'s| is) )?(?:the )?first step|(?:let's )?start|i'm ready|ready|done|done that|that's done|finished that)$", re.I)
_NEXT_ASKED = re.compile(r"^(?:ok(?:ay)?,? )?what(?:'s| is) next$", re.I)
_NEXT_SURE = re.compile(r"^(?:.*\b)?(?:next|first) step(?: please)?$", re.I)
_MORE = re.compile(r"^(?:go on|keep going|continue|more|(?:the )?(?:next few|rest|others)|what else|and then|yes|yep|yeah|ok(?:ay)?|next (?:ones?|ingredients?))(?: please)?$", re.I)
_BACK = re.compile(r"^(?:(?:go )?back(?: (?:a|one) step)?|(?:the |what was the )?(?:previous|last) step(?: again)?|step back)$", re.I)
_REPEAT = re.compile(r"^(?:(?:say|read|tell me) (?:that|it|the step|that step|this step)(?: (?:again|once more))?|repeat(?: (?:that|it|the step|that step|this step))?|what (?:was|is) (?:that|this|the) step(?: again)?|again|what was that(?: again)?|which step (?:am i|are we) (?:on|up to|at)|what step (?:am i|are we) (?:on|up to|at)|where (?:was i|were we)|what (?:am i|are we) (?:doing|up to))$", re.I)
_STEP = re.compile(r"^(?:go to |read (?:me )?|what(?:'s| is) |show me |back to |skip to )?(?:the )?(?:step (?:number )?(?P<n>\d{1,2})|(?P<w>first|second|third|fourth|fifth|sixth|seventh|eighth|last) step)$", re.I)
_INGREDIENTS = re.compile(r"^(?:(?:what(?:'s| are| is)|read(?: me)?|tell me|list|show me|say) (?:out )?(?:the |my |all the )?ingredients(?: again)?|what (?:do i need|goes in(?:to)? it|is in it|'s in it)(?: for (?:it|this|that|the recipe))?|ingredients)$", re.I)
_MUCH = re.compile(r"^(?:and )?how (?:much|many) (?P<n>[a-z][\w' -]{2,40}?)(?: (?:do i (?:need|use|add|put in)|do we need|does it (?:need|take|say)|is (?:it|there|needed)|goes in|go in|are there|should i (?:use|add)|was it|again|for (?:this|it)))*$", re.I)
_FOR = re.compile(r"^(?:make|do|change|scale|adjust) (?:it|this|that|the recipe) (?:for|to serve|to|up to|down to) (?P<n>\d{1,2})(?: (?:people|of us|serves|servings|persons?))?(?: instead)?$|^(?:there(?:'s| are|'re)|we(?:'re| are)|it's for|for) (?P<n2>\d{1,2})(?: (?:people|of us))$", re.I)
_TIMES = re.compile(r"^(?P<w>double|halve|triple|quadruple|half) (?:it|this|that|the recipe|the amounts|the ingredients)$|^make (?P<w2>double|half|twice)(?: (?:of )?(?:it|that|the recipe|the amounts?))?$", re.I)
_TIMER = re.compile(r"^(?:start|set|put on|begin) (?:a |the |that |my )?timer(?: (?:for (?:that|it|this(?: step)?|the step)|now|please))*$|^(?:time (?:it|that)|timer(?: please)?)$|^(?:start|set) (?:a |the )?(?P<n>\d{1,3})[ -]min(?:ute)?s? (?:timer|one)$", re.I)
_SHOP = re.compile(r"^(?:add|put) (?:all )?(?:(?:the|these|those|its|their|all the) )?(?:missing )?(?:ingredients|what(?:'s| is) missing|what i(?:'m| am) missing|what i (?:need|don't have)|everything|them all)(?: i need)? (?:to|on|onto) (?:the |my |our )?(?:shopping |grocery |groceries )?list$|^what do i need to buy(?: for (?:it|this|that|the recipe))?$", re.I)
_ANOTHER = re.compile(r"^(?:(?:find|show|give)(?: me)? )?(?:another|a different|a new)(?: (?:one|recipe))(?: please)?$|^(?:not that one|try another|i don't like that one|something else)$", re.I)
_STOP = re.compile(r"^(?:(?:i'm|we're|i've|we've)? ?(?:finished|done) (?:cooking|with (?:the|that|this) recipe)|stop (?:cooking|the recipe)|close (?:the|that|this) recipe|(?:put|clear) (?:the|that) recipe away|forget the recipe|never mind the recipe)$", re.I)
_SHOW = re.compile(r"^(?:show me|read(?: me)?|give me) (?:the )?(?:whole|full|entire) recipe$|^(?:show me|open) the recipe$|^what(?:'s| is) the recipe$", re.I)
_NAMED = {w: i for i, w in enumerate(("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth"), 1)}


def command(siris: "SirisAI", text: str) -> "QuickPlan | Question | None":
    """While a recipe's open. None at any other time, so nothing here is in the way of anything else."""
    from app.cortex.quick import QuickPlan
    from app.household import cooking

    if siris.tools.get("cook") is None or (now := cooking.current(siris)) is None:
        return None

    def cook(action: str, **more: Any) -> QuickPlan:
        return QuickPlan("cook", {"action": action, **more}, None)

    text = " ".join(text.replace("\u2019", "'").split()).strip(" .!?,")
    if _STOP.match(text):
        return cook("stop")
    if _SHOW.match(text):
        return cook("show")
    if _SHOP.match(text):
        return None if guest.is_on(siris) else cook("shop")
    if m := _STEP.match(text):
        n = int(m.group("n")) if m.group("n") else len(now["steps"]) if m.group("w").lower() == "last" else _NAMED[m.group("w").lower()]
        if (m.group("w") or "").lower() != "last" or re.match(r"(?:go|skip) to", text, re.I):
            return cook("step", number=n)
    if _NEXT_SURE.match(text) and _NEXT.match(text):
        return cook("next") if "first" not in text.lower() else cook("step", number=1)
    if (m := _MUCH.match(text)) and cooking.of(siris, m.group("n")) is not None:
        return cook("ingredients", what=m.group("n"))
    if cooking.current(siris, SOON) is None:
        return None
    if here.room() and now.get("room") and here.room() != now["room"]:
        return None   # NEXT_VERSION: "next" in the lounge is a song, while somebody's cooking in the kitchen
    if now.get("told") and _MORE.match(text):
        return cook("more")
    if _NEXT.match(text) or _NEXT_ASKED.match(text) and cooking.current(siris, JUST) is not None:
        return cook("next")
    if _BACK.match(text):
        return cook("back")
    if _REPEAT.match(text) and now["at"]:
        return cook("repeat")
    if _INGREDIENTS.match(text):
        return cook("ingredients")
    if m := _FOR.match(text):
        return cook("serves", people=int(m.group("n") or m.group("n2")))
    if m := _TIMES.match(text):
        return cook("times", factor={"double": "2", "twice": "2", "triple": "3", "quadruple": "4"}.get((m.group("w") or m.group("w2")).lower(), "1/2"))
    if _ANOTHER.match(text):
        return cook("another")
    if (m := _TIMER.match(text)) and now["at"]:
        return _timer(siris, now, m.group("n"))
    return None


def _timer(siris: "SirisAI", now: dict[str, Any], minutes: str | None) -> "QuickPlan | Question | None":
    from app.cortex import jot
    from app.cortex.clarify import Option, Question
    from app.cortex.quick import QuickPlan
    from app.household import recipe

    if siris.tools.get("set_reminder") is None:
        return None
    times = recipe.waits(now["steps"][now["at"] - 1])
    if minutes:
        times = [t for t in times if t["minutes"] == int(minutes)]
    if not times:
        return None if minutes else QuickPlan("cook", {"action": "repeat"}, "This step doesn't say how long. Tell me, like \"set a timer for 10 minutes\".")
    name = " ".join(re.sub(r"\([^)]*\)|\brecipe\b", " ", now["name"], flags=re.I).split()[:4]).strip(" -,:&")

    def plan(t: dict[str, Any]) -> QuickPlan:
        said = jot.spoken(timedelta(minutes=t["minutes"]))
        least = " That's the least it says, so check then." if re.search(r"\d\s*(?:-|–|to|or)\s*\d", t["said"]) else ""
        return QuickPlan("set_reminder", {"message": f"{name} timer finished", "in_minutes": t["minutes"]}, f"Okay, {said} from now.{least}")

    if len(times) == 1:
        return plan(times[0])
    options = [Option(t["said"], p.tool, p.arguments, p.reply) for t in times[:4] for p in (plan(t),)]
    return Question(options, text=f"For {', '.join(o.label for o in options[:-1])} or {options[-1].label}?")


# ---- finding one ----

def _begin(siris: "SirisAI", dish: str, new: bool = False) -> Instant | None:
    dish = re.sub(r"\s+(?:please|from scratch|at home)$", "", dish.strip(" ,"), flags=re.I)
    if siris.tools.get("cook") is None or not dish:
        return None

    def say(found: Any) -> str:
        if not (found["found"] or found.get("asked")):
            raise _Miss   # the model knows one, and can open it with the tool
        return str(found["message"])

    return Instant([("cook", {"action": "start", "dish": dish, **({"new": True} if new else {})})], say, as_is=True)


def _dish(m: re.Match[str]) -> str:
    return next((v for k, v in m.groupdict().items() if k.startswith("d") and v), "")


def _find(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    dish = _dish(m)
    if re.fullmatch(r"(?:the|that|this|my|a|an|another|new|different|good)(?: \w+)?", dish, re.I) and dish.lower().split()[-1] in ("the", "that", "this", "my", "a", "an", "another", "new", "different", "good"):
        return None
    return _begin(siris, dish, bool(re.search(r"\b(?:new|different)\b", m.group(0), re.I)))


def _cook(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    dish = _dish(m)
    if not re.search(r"\b(?:cook|bak|roast)", m.group(0), re.I) and _NOT_FOOD.search(dish):
        return None
    if re.search(r"\bi'm (?:cook|bak|mak|roast)ing\b", m.group(0), re.I) and not m.group("again"):
        return None   # "I'm making dinner" tells you something: it doesn't ask for a recipe
    return _begin(siris, dish)


def _how(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    dish = _dish(m)
    if len(dish.split()) > 6 or m.group("v").lower() in ("make", "prepare", "fry", "boil") and _NOT_FOOD.search(dish):
        return None
    return _begin(siris, dish)


SHAPES = [("find a recipe", _FIND, _find), ("cook", _COOK, _cook), ("how to make", _HOW, _how)]
