"""Keeping up with a conversation (4.119.0).

"Turn on the lounge lamp." "A bit brighter." "Too much." "Now warm white." "Off in 20 minutes." "Make that 30." Each of
those leans on what was just said or done. Here such a message is put as the whole request it stands for, and that has
to be one the rest of SirisAI knows in full; otherwise it goes to the model, which reads the conversation, as before.

What each short message came to is kept for a few minutes, so the next one can lean on it in turn. `first` is for the
few that would mean something else by themselves: "stop it" after setting a timer isn't the music.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.later import Several

KEY = "carried"
_LEAD = r"(?:(?:and|also|now|ok(?:ay)?|then|actually|no|sorry|wait|hmm+|oh|maybe|just|yes|yeah|yep|but|that's|it's|still)[, ]+)*"
_BIT = r"(?:a (?:little |tiny )?bit|a little|a touch|slightly|much|way|a lot|even)"
_UP = r"brighter|higher|louder|up|warmer|hotter|faster|stronger"
_DOWN = r"lower|dimmer|darker|quieter|softer|down|cooler|colder|slower|gentler"
_TWEAK = re.compile(rf"^{_LEAD}(?:make it |turn it |go )?(?:(?P<bit>{_BIT}) )?(?:more )?(?P<way>{_UP}|{_DOWN})(?: (?P<bit2>{_BIT}))?(?: (?:again|still|please|then))?$", re.I)
_TOO = re.compile(rf"^{_LEAD}(?:(?:it's |that's |a bit |way |much |far )*(?:too|so) (?P<too>bright|dark|dim|loud|quiet|soft|hot|warm|cold|cool|fast|slow|high|low|strong)|not (?P<not>bright|loud|warm|hot|fast|cool|high|strong) enough)(?: now)?$|"
                  rf"^{_LEAD}(?:it's |that's )?not (?:so|that|as|quite so) (?P<less>bright|dark|loud|quiet|hot|warm|cold|fast|high|low)$", re.I)
_MORE = re.compile(rf"^{_LEAD}(?:{_BIT} |some )?(?:more|further)(?: (?:again|please|than that))?$|^{_LEAD}(?:keep going|(?:that's )?not (?:quite )?enough|(?:and )?again)$", re.I)
_LESS = re.compile(rf"^{_LEAD}(?:(?:a bit |way |far )?too (?:much|far)|not (?:that|so|quite (?:that|so)) (?:much|far)|back (?:a bit|a little)|a bit back)$", re.I)
_LESS_OF_IT = re.compile(rf"^{_LEAD}(?:(?:a )?(?:little |bit |lot )*less)$", re.I)
_LEVEL = re.compile(rf"^{_LEAD}(?:to |at |try |make (?:it|that) |go (?:to |for )?|say |how about |what about )*(?P<n>\d{{1,3}}) ?(?P<unit>%|percent|degrees?)?$", re.I)
_COLOUR = re.compile(rf"^{_LEAD}(?:to |try |make it |how about |what about |in |go )*(?P<c>(?:(?:warm|cool|soft|bright|cold|natural) )?white|warm|red|orange|yellow|green|blue|purple|pink|cyan|turquoise|teal|magenta|violet|daylight|candlelight)$", re.I)
_ON_OFF = re.compile(rf"^{_LEAD}(?:back |turn (?:it|them) (?:back )?)?(?P<state>on|off)(?: (?:again|then|now|please))*(?P<when> (?:in|at|for) .+)?$", re.I)
_FOR = re.compile(rf"^{_LEAD}(?:only |just |but only )?for (?P<long>(?:\d{{1,3}}|half an|an?|one|two|three|ten|twenty|thirty) ?(?:min(?:ute)?s?|hours?|hrs?)|the next .+)$", re.I)
_WHEN_IT = re.compile(rf"^{_LEAD}(?P<when>(?:in|at) .+?),? (?P<verb>(?:turn|switch) (?:it|them) (?:back )?(?:on|off)|(?:turn|switch) (?:on|off) (?:it|them))$", re.I)
_LIST_MORE = re.compile(r"^(?:ok(?:ay)?[, ]+|oh[, ]+)?(?:(?:and|also|plus)[, ]+(?:also[, ]+)?(?:add |put |some )?|(?:add|put) )(?P<x>[\w' &,-]{2,80}?)(?: (?:too|as well|on (?:there|it)|to (?:it|that)))*$", re.I)
_LIST_ANOTHER = re.compile(r"^(?:and )?(?:add )?(?:another|one more)(?: (?:one|thing|task))?[,: ]+(?P<x>.{3,100})$", re.I)
_LIST_OFF = re.compile(r"^(?:actually[, ]+|no[, ]+|sorry[, ]+)*(?:take|remove|scratch|delete|drop|cross|tick) (?:off )?(?:the |my )?(?P<x>[\w' -]{2,40}?)(?: off(?: (?:it|there|the list|that|again))?| from (?:it|there|the list|that))?(?: again)?$", re.I)
_WAIT_CHANGE = re.compile(r"^(?:(?:no|actually|sorry|wait|oh|hmm|ok(?:ay)?)[, ]+)*(?:make (?:it|that) |change (?:it|that) to |(?=in |at ))(?P<when>(?:in |at |for )?(?:\d[\w:. ]*|half an hour|an hour|midnight|noon|one hour|two hours|(?:ten|twenty|thirty) minutes))(?: instead)?$", re.I)
_DONT = re.compile(r"^(?:(?:no|actually|sorry|wait|oh|hmm|ok(?:ay)?|on second thoughts?)[, ]+)*(?:don't(?: (?:do (?:it|that)|bother|worry))?|leave (?:it|them)(?: (?:on|off|alone|as (?:it is|they are)))?|never ?mind(?: that)?|cancel (?:that|it)|forget (?:that|it)|scrap that)$", re.I)
_SUM = re.compile(r"^(?:and |then |now |ok(?:ay)?[, ]+)*(?P<op>plus|add|minus|less|take(?: away| off)?|subtract|times|multiplied by|multiply (?:it |that )?by|divided by|divide (?:it |that )?by|over)(?: another)? (?P<n>\$?\d[\d,.]*(?: ?%| percent)?)$", re.I)
_ALL_OF = re.compile(rf"^{_LEAD}(?:both(?: of them)?|(?:do |i (?:want|meant) )?both|the two of them)$", re.I)
_DO_IT = re.compile(r"^(?:yes|yep|yeah|ok(?:ay)?|sure)?[, ]*(?:please )?(?:do (?:it|that)|go (?:ahead|on|for it)|try (?:it|that)|yes|yep|yeah|sure|please(?: do)?|(?:let's|lets) do (?:it|that))(?:[, ]+(?:please|then|thanks))*$", re.I)
_RESTART_IT = re.compile(rf"^{_LEAD}(?P<verb>restart|start|stop|update) (?:it|that|that one)(?: (?:please|then|again))*$", re.I)
_WORKED = re.compile(r"^(?:did (?:it|that) (?:work|help|start|restart|come back)|is (?:it|that) (?:up|running|back|working|ok|okay|alive|fixed)(?: (?:now|again|yet|up|on))*|has it (?:started|restarted|come back)(?: yet)?|how(?:'s| is) it (?:now|going|looking))$", re.I)
_WHICH_ONES = re.compile(r"^(?:which|what) (?:ones?|things?)(?: (?:are|is) (?:they|it|that|those))?$|^(?:what|which) are they$|^like what$|^such as$", re.I)
_BRIGHT_IT = re.compile(r"^(?:how (?:bright|loud) is (?:it|that)|what(?:'s| is) (?:it|that) (?:set to|on|at))(?: now)?$", re.I)
_SUN = re.compile(r"^(?:and |what about |when does it )*(?:the )?(?:sun ?)?(?P<w>rise|set|sunrise|sunset)(?: time)?$", re.I)
_WHAT_TIME = re.compile(r"^(?:at |around )?(?:what time|when)(?: (?:about|exactly|roughly|will it (?:start|rain)))?$", re.I)
_AVERAGE = re.compile(r"^(?:and |so )?what(?:'s| is) (?:my |the )?(?:average|usual|normal)$", re.I)
_MEASURE = re.compile(r"\b(steps|sleep|weight|resting heart rate|heart rate|hrv)\b", re.I)
_THE_BILL = re.compile(r"^(?:and )?(?P<q>when(?:'s| is)|how much(?:'s| is)) (?:the )?(?P<x>[\w' ]{2,30}?) (?:one|bill)(?P<due> due)?$", re.I)
_IT_BILL = re.compile(r"^(?:and )?(?:how much(?:'s| is) (?:it|that|that one)|(?P<when>when(?:'s| is) (?:it|that|that one) due))$", re.I)
_ALL_BACK = re.compile(rf"^{_LEAD}(?:turn|switch) (?:them all|all of them|them|everything) (?:back )?(?P<state>on|off)(?: again)?$", re.I)
_EXCEPT = re.compile(r"^(?:but |oh |and )*(?:except(?: for)?|not|but not|all but|leave) (?P<x>(?:the |my )?[\w' ]{2,40}?)(?: (?:on|off))?$", re.I)

_JUST = re.compile(rf"^{_LEAD}(?:just|only) (?:the |my )?(?P<x>[\w' ]{{2,40}}?)(?: (?:one|light|lamp))?(?: (?:on|off))?$", re.I)
_ON_WHAT = re.compile(r"^(?:and |so )?(?:on what|what on|where did it (?:all )?go|what(?:'s| was) (?:it|that|the most) (?:for|on)|what did i (?:buy|spend it on))$", re.I)
_REST_OF_THEM = re.compile(r"^(?:and |so )?(?:(?:any(?:thing|one) else|what else|what(?:'s| is| about) the (?:other|others|rest|other ones?))(?: (?:in there|new))?|the (?:other|others|rest)|who else)$", re.I)
_WHEN_BORN = re.compile(r"^(?:and )?(?:when|what day)(?:'s| is) (?:it|that)(?: on)?$", re.I)
_ABOUT_IT = re.compile(r"^(?:and )?(?P<q>where(?:'s| is)|how long is|when does|who(?:'s| is) (?:at|going to))(?: (?:it|that))(?P<more> (?:finish|end))?$", re.I)
_TIMER_TOO = re.compile(r"^(?:(?:and|also|plus)[, ]+)+(?:set )?(?:another|one|a)(?: (?:one|timer))?(?: (?:for|of))? (?P<n>\d{1,3}|an?|half an|five|ten|fifteen|twenty|thirty)[ -](?P<u>sec(?:ond)?|min(?:ute)?|hour)s?(?: (?:timer|one))?(?: for (?P<x>[\w' ]{2,30}))?$", re.I)
_HOW_LONG_ON = re.compile(r"^(?:and )?how long(?:'s left| left| is left)? (?:on|for|with) (?:the |my )?(?P<x>[\w' ]{2,30}?)(?: (?:one|timer))?$", re.I)
_THE_TIME = re.compile(r"^(?:at |for )?(?:what time|when)(?: (?:is (?:it|that)|was that|exactly))?$", re.I)
_FULL = re.compile(rf"^{_LEAD}(?:make it |turn it |go |to |at |set it to )*(?:(?P<full>full(?: (?:brightness|volume|blast|speed|power))?|max(?:imum)?(?: brightness| volume)?|as (?:bright|loud|high) as (?:it goes|possible)|all the way(?: up)?|brightest|loudest)|(?P<half>half(?:way)?(?: (?:brightness|volume|way|speed))?)|(?P<low>(?:the )?(?:lowest|minimum|dimmest)|min(?:imum)? brightness|as (?:dim|low|dark) as (?:it goes|possible)|all the way down))$", re.I)
_CONVERT = re.compile(r"^(?:and |what about |how about )+(?P<n>\d[\d,.]*)(?: (?P<u>[a-z°]+))?$", re.I)
_CONVERTED = re.compile(r"^(?P<a>.*?)(?P<n>\d[\d,.]*) (?P<u>[a-z°]+) (?P<b>(?:to|in|into) [a-z° ]+)$", re.I)
_USUAL = re.compile(r"^(?:and |so )?(?:(?:is|was) (?:that|it) )?(?:(?:any )?(?:better|worse|more|less|higher|lower) than (?:usual|normal|average|my average|i usually do)|(?:good|normal|usual|average|a lot|enough|about normal)(?: for me)?|how does (?:that|it) compare)$", re.I)
_ON_THERE_NOW = re.compile(r"^(?:what did i just add|what(?:'s| is) (?:on (?:it|there)|the list)(?: now)?|read it (?:back|out)(?: to me)?|show me(?: the list)?)$", re.I)

_IT_IS = {"bright": "down", "dark": "up", "dim": "up", "loud": "down", "quiet": "up", "soft": "up", "hot": "down", "warm": "down", "cold": "up", "cool": "up", "fast": "down",
          "slow": "up", "high": "down", "low": "up", "strong": "down"}
_LIGHTS = {"bright", "dark", "dim", "brighter", "dimmer", "darker"}
_SOUNDS = {"loud", "quiet", "soft", "louder", "quieter", "softer"}
_WARMTH = {"hot", "warm", "cold", "cool", "warmer", "hotter", "cooler", "colder"}
_FANS = {"fast", "slow", "faster", "slower", "stronger", "gentler", "strong"}
_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


# ---- what was said, in full ----

def remember(siris: "SirisAI", conversation_id: str, said: str, whole: str) -> None:
    """`said` came to `whole`, for the next message to lean on."""
    kept = dict(siris.state.get(KEY) or {})
    before = [k for k in kept.pop(conversation_id, []) if k["said"].lower() != " ".join(said.split()).lower()]
    mine = [*before, {"said": " ".join(said.split()), "whole": whole, "at": datetime.now(UTC).isoformat()}][-6:]
    siris.state.set(KEY, dict([*kept.items(), (conversation_id, mine)][-20:]))


def in_full(siris: "SirisAI", conversation_id: str, said: str) -> str:
    """What an earlier message came to, or itself."""
    from app.cortex import corrected

    right = (siris.state.get(corrected.RIGHT) or {}).get(conversation_id) or {}
    if right.get("said") and right["said"].lower() == said.lower().strip(" .!?"):
        return str(right["whole"])
    return next((str(k["whole"]) for k in reversed((siris.state.get(KEY) or {}).get(conversation_id) or []) if k["said"].lower() == said.lower()), said)


class _Turn:
    """What was said just before, what it ran, and what was answered."""

    def __init__(self, siris: "SirisAI", conversation_id: str, text: str) -> None:
        from app.cortex import followed, voiced

        self.siris, self.conversation_id = siris, conversation_id
        self.said = followed.earlier(siris, conversation_id, text)
        self.raw = followed.earlier(siris, conversation_id, text, in_full=False)
        self.ran: list[dict[str, Any]] = []
        self.answer = ""
        messages = siris.conversation.get_messages(conversation_id)[-16:]
        if messages and messages[-1]["role"] == "user":
            messages = messages[:-1]
        now = datetime.now(UTC)
        for m in reversed(messages):
            at = datetime.fromisoformat(m["created_at"])
            if m["role"] == "user" or now - (at if at.tzinfo else at.replace(tzinfo=UTC)) > followed.STILL:
                break
            if m["role"] == "tool":
                self.ran.insert(0, m)
            elif m["role"] == "assistant" and not self.answer:
                self.answer = voiced.plain(str(m.get("content") or ""))

    @property
    def was(self) -> str:
        """The last request, in plain order."""
        from app.cortex import spoken

        return spoken.command(spoken.tidy(self.said[-1])) if self.said else ""

    @property
    def tools(self) -> list[str]:
        return [str(m.get("tool_name") or "") for m in self.ran]

    def result(self, *names: str) -> dict[str, Any]:
        for m in reversed(self.ran):
            if m.get("tool_name") in names:
                try:
                    found = json.loads(m.get("content") or "")
                except ValueError:
                    return {}
                return found if isinstance(found, dict) else {}
        return {}

    def things(self) -> list[tuple[str, str]]:
        """[(entity, what it's called)] of the last thing done or asked about."""
        from app.cortex import clarify, spoken

        ids = spoken.last_things(self.siris, self.conversation_id)
        names = {s["entity_id"]: clarify.label(s) for s in clarify.states(self.siris)} if ids else {}
        return [(i, names[i]) for i in ids if i in names]


# ---- a light, a speaker, a fan or the heating ----

def _tweaked(domain: str, name: str, up: bool, bit: str) -> list[str]:
    bit = f"{bit} " if bit else ""
    if domain == "light":
        return [f"make the {name} {bit}{'brighter' if up else 'dimmer'}", f"make the {name} light {bit}{'brighter' if up else 'dimmer'}"]
    if domain == "media_player":
        return [f"volume {'up' if up else 'down'}{' ' + bit.strip() if bit else ''} in the {name}"]
    if domain == "climate":
        return [f"turn the {name} {'up' if up else 'down'}", f"turn the heating {'up' if up else 'down'}"]
    return [f"turn the {name} {'up' if up else 'down'}{' ' + bit.strip() if bit else ''}"]


def _suits(word: str, domain: str) -> bool:
    """"Too loud" isn't about a light."""
    for words, only in ((_LIGHTS, "light"), (_SOUNDS, "media_player"), (_WARMTH, "climate"), (_FANS, "fan")):
        if word in words:
            return domain == only
    return True


def _way_before(was: str) -> bool | None:
    """Which way the last request went: up, down, or neither."""
    if m := _TOO.match(was):
        word = m.group("too") or m.group("less")
        return _IT_IS[word.lower()] == "up" if word else True
    up, down = (re.search(rf"\b(?:{w})\b", was, re.I) for w in (_UP + "|brighten|raise", _DOWN + "|dim|reduce"))
    return None if bool(up) == bool(down) else bool(up)


def _thing(turn: _Turn, text: str) -> list[str]:
    things = turn.things()
    if m := _ON_OFF.match(text):
        if not things or not (m.group("when") or re.search(r"\b(?:on|off|up|down|bright|dim|set|make)", turn.was, re.I)):
            return []
        return [f"turn {m.group('state').lower()} the {' and the '.join(n for _, n in things)}{m.group('when') or ''}"] if len(things) <= 4 else []
    if (m := _JUST.match(text)) and 2 <= len(things) <= 4 and (last := re.findall(r"\b(on|off)\b", turn.was, re.I)):   # 4.121.0: "no, just the kitchen"
        kept = [n for _, n in things if set(m.group("x").lower().split()) <= set(n.lower().split())]
        rest = [n for _, n in things if n not in kept]
        return [f"turn {'off' if last[-1].lower() == 'on' else 'on'} the {' and the '.join(rest)}"] if len(kept) == 1 else []
    if m := _WHEN_IT.match(text):
        state = re.search(r"\b(on|off)\b", m.group("verb"), re.I)
        return [f"turn {state.group(1).lower()} the {' and the '.join(n for _, n in things)} {m.group('when')}"] if state and 0 < len(things) <= 4 else []
    if len(things) != 1:
        return []
    entity, name = things[0]
    domain = entity.split(".", 1)[0]
    if domain not in ("light", "media_player", "climate", "fan"):
        return []
    if (m := _FOR.match(text)) and re.search(r"\bon\b", turn.was, re.I):
        return [f"turn off the {name} in {re.sub(r'^the next ', '', m.group('long'), flags=re.I)}"]
    if _BRIGHT_IT.match(text):
        return [f"how bright is the {name}", f"how bright is the {name} light"] if domain == "light" else []
    if m := _COLOUR.match(text):
        colour = "warm white" if m.group("c").lower() == "warm" else m.group("c").lower()
        return [f"make the {name} {colour}", f"make the {name} light {colour}"] if domain == "light" else []
    if (m := _FULL.match(text)) and domain in ("light", "media_player", "fan"):
        n = 100 if m.group("full") else 50 if m.group("half") else 10
        if domain == "media_player" and n == 100:
            return []   # said by accident, that's a loud one
        return [f"set the volume in the {name} to {n}%"] if domain == "media_player" else [f"set the {name} to {n}%", f"set the {name} light to {n}%"]
    if m := _LEVEL.match(text):
        n, degrees = int(m.group("n")), (m.group("unit") or "").lower().startswith("deg")
        if domain == "climate":
            return [f"set the {name} to {n} degrees", f"set the heating to {n}"] if 5 <= n <= 35 else []
        if degrees or n > 100:
            return []
        return [f"set the volume in the {name} to {n}%"] if domain == "media_player" else [f"set the {name} to {n}%", f"set the {name} light to {n}%"]
    if m := _TWEAK.match(text):
        way = m.group("way").lower()
        bit = (m.group("bit") or m.group("bit2") or "").lower()
        return _tweaked(domain, name, bool(re.fullmatch(_UP, way)), {"much": "a lot", "way": "a lot", "even": "", "a tiny bit": "a little bit", "a touch": "a little"}.get(bit, bit)) if _suits(way, domain) else []
    if m := _TOO.match(text):
        word = (m.group("too") or m.group("less") or m.group("not")).lower()
        return _tweaked(domain, name, _IT_IS[word] == ("down" if m.group("not") else "up"), "a bit") if _suits(word, domain) else []
    if _LESS_OF_IT.match(text):
        return _tweaked(domain, name, False, "a bit")
    more, less = bool(_MORE.match(text)), bool(_LESS.match(text))
    before = _way_before(turn.was) if more or less else None
    return _tweaked(domain, name, before if more else not before, "a bit") if before is not None else []


# ---- lists, plans, containers, sums ----

_ADDED = re.compile(r"^(?:add|put) (?P<x>.+?) (?P<to>to|on|onto) (?:the |my )?(?P<list>[\w' ]*?list)$", re.I)
_TASKED = re.compile(r"^(?:add|new|create|make) (?:a |another )?(?:new )?(?:task|to-?do)\b", re.I)
_NOT_A_THING = re.compile(r"^(?:the |on |in |for |at )?(?:today|tonight|tomorrow|yesterday|(?:this|next|last) \w+|(?:mon|tues|wednes|thurs|fri|satur|sun)day|weekend|\d+ ?(?:min|hour|sec)\w*|(?:it|that|them|this)\b.*)$", re.I)


def _lists(turn: _Turn, text: str) -> list[str]:
    from app.cortex import spoken

    tasks = bool(_TASKED.match(turn.was)) or turn.tools[-1:] == ["task_add"]
    was = _ADDED.match(turn.was)
    if not was and not tasks and not re.search(r"\blist\b", turn.was, re.I):
        return []
    called = was.group("list") if was else (re.search(r"((?:\w+ )?list)\b", turn.was, re.I) or [""])[0]
    called = re.sub(r"^(?:the|my|on|to|a) ", "", called, flags=re.I)
    if m := _LIST_ANOTHER.match(text) or _LIST_MORE.match(text):
        x = m.group("x").strip()
        if _NOT_A_THING.match(x) or spoken._QUESTION.match(x) or (spoken._VERBS.match(x) and not tasks):  # noqa: SLF001
            return []
        if tasks and not was:
            return [f"add a task to {re.sub(r'^to ', '', x, flags=re.I)}"] if len(x.split()) > 1 else []
        return [f"add {x} to the {called}"] if called else []
    if (m := _LIST_OFF.match(text)) and called and not _NOT_A_THING.match(m.group("x")):
        return [f"take {m.group('x')} off the {called}"]
    if _ON_THERE_NOW.match(text) and called and not tasks:
        return [f"what's on the {called}"]
    return []


def _planned(turn: _Turn, text: str) -> "Several | list[str]":
    """"Make that 30 minutes", after "turn it off in 20 minutes"."""
    from app.core import clock
    from app.cortex import later, plans, quick

    if not turn.tools or turn.tools[-1] not in ("do_later", "when_happens"):
        return []
    gone = plans.plan(turn.siris, "cancel that", turn.conversation_id)
    if not isinstance(gone, quick.QuickPlan):
        return []
    if _DONT.match(text):
        return later.Several([gone])
    m = _WAIT_CHANGE.match(text)
    when = later.split_time(turn.was, datetime.now(UTC), clock.get_zone(turn.siris.settings.timezone)) if m and turn.tools[-1] == "do_later" else None
    if m is None or when is None or when.kind == "for":
        return []
    to = m.group("when").strip()
    if re.fullmatch(r"\d{1,3}", to):   # "make it 30": minutes if it was minutes, a time if it was a time
        to = f"in {to} minutes" if re.search(r"\bin [\w ]*min", turn.was, re.I) else f"at {to}"
    elif not re.match(r"(?:in|at) ", to, re.I):
        to = f"{'in' if re.search(r'min|hour|hr|sec', to, re.I) else 'at'} {re.sub(r'^for ', '', to, flags=re.I)}"
    whole = f"{when.rest} {to}"
    again = quick.plan(turn.siris, whole)
    if not isinstance(again, quick.QuickPlan) or again.tool != "do_later" or not again.reply:
        return []
    turn.said.append(whole)
    return later.Several([gone, again], again.reply)


def _timed(turn: _Turn, text: str) -> "Several | None":
    """"Actually 10", after "set a timer for 5 minutes"."""
    from app.cortex import change, later, quick

    m = _LEVEL.match(text)
    if m is None or (m.group("unit") or "") or turn.tools[-1:] not in (["set_reminder"], ["change_reminder"]):
        return None
    found = change.plan(turn.siris, f"make it {m.group('n')}", turn.conversation_id)
    return later.Several([found]) if isinstance(found, quick.QuickPlan) else None


def _container(turn: _Turn) -> str:
    """The one container just talked about."""
    named = [str((json.loads(m["tool_arguments"]) if isinstance(m.get("tool_arguments"), str) else m.get("tool_arguments") or {}).get("name") or "") for m in turn.ran if str(m.get("tool_name")).startswith("docker_")]
    if named and named[-1]:
        return named[-1]
    if m := re.search(r"\b(?:restart|start|stop|update|is) (?:the )?([\w.-]+)(?: (?:running|up|ok|working))?$", turn.was, re.I):
        return m.group(1)
    return ""


def _boxes(turn: _Turn, text: str) -> list[str]:
    offered = re.findall(r"(?:\bSay|[,:] say) \"([^\"]{4,60})\"", turn.answer)
    if len(re.findall(r"\bsay \"", turn.answer, re.I)) > 1:   # which one?
        offered = []
    if _DO_IT.match(text) and len(offered) == 1 and not turn.answer.rstrip().endswith("?"):
        return offered
    if m := _RESTART_IT.match(text):
        if len(offered) == 1 and offered[0].lower().startswith(m.group("verb").lower()):
            return offered
        name = _container(turn)
        return [f"{m.group('verb').lower()} {name}"] if name else []
    if _WORKED.match(text) and (name := _container(turn)):
        return [f"is {name} running"]
    return []


def _sums(turn: _Turn, text: str) -> list[str]:
    from app.cortex import sums

    m = _SUM.match(text)
    if m is None or sums.answer(turn.was, date.today()) is None:
        return []
    got = re.findall(r"-?\d[\d,]*(?:\.\d+)?", turn.answer)
    if not got:
        return []
    op, n, by = m.group("op").lower(), got[-1].replace(",", ""), m.group("n").replace(" percent", "%")
    if by.endswith("%") and op in ("add", "plus", "minus", "less", "take", "take off", "take away", "subtract"):
        return [f"{n} {'plus' if op in ('add', 'plus') else 'minus'} {by}"]
    word = "plus" if op in ("plus", "add") else "times" if op.startswith(("times", "multipl")) else "divided by" if op.startswith(("div", "over")) else "minus"
    return [f"{n} {word} {by}"]


# ---- questions ----

_ABOUT_ONE = re.compile(r"^(?:when|where|what time|what day)(?:'s| is| are) (?:the |my )?(?P<x>[\w'& -]{3,40}?)(?: due| on| at)?$", re.I)
_GET_THERE = re.compile(r"^(?:and )?(?:how (?:long|far)(?: (?:will it take|does it take|is it|is the drive))?(?: to (?:get|drive))? there|when (?:should|do) i (?:need to |have to )?leave(?: for (?:it|that))?)$", re.I)
_REMIND_BEFORE = re.compile(r"^(?:and |ok(?:ay)? )?(?:remind me|set a reminder(?: for)?|give me a (?:nudge|heads up)) (?:(?P<len>(?:the|a|an|one|two|half an|\d{1,3}) ?(?:min(?:ute)?|hour|hr|day|week)s?) before(?:hand)?|beforehand|before (?:it|that))$", re.I)


def _one_thing(turn: _Turn, text: str) -> list[str]:
    """"How long will it take to get there?", "remind me an hour before", after "when's the dentist?"."""
    text = re.sub(r"^((?:and )?who(?:'s| is) (?:going|coming))$", r"\1 to it", text, flags=re.I).replace("coming to it", "going to it")
    m = next((m for s in reversed(turn.said[-4:]) if (m := _ABOUT_ONE.match(s.strip(" ?.!")))), None)
    born = re.findall(r"\b([A-Z][\w-]+)'s birthday\b", turn.answer)
    x = f"{born[0]}'s birthday" if len(set(born)) == 1 else m.group("x") if m else ""
    if len(set(born)) == 1 and _WHEN_BORN.match(text):
        return [f"when is {x}"]
    if _GET_THERE.match(text) and (not x or re.match(r"(?:it|that|this|they|next)\b", x, re.I)):   # 4.121.0: "when's my next meeting?" first
        from app.cortex import that

        event = that.one(turn.siris, turn.conversation_id, "it", "event")
        x = str(event["summary"]).strip().lower() if event else ""
    if not x or re.fullmatch(r"(?:it|that|this|they|next|sun\w*)", x, re.I):
        return []
    if _GET_THERE.match(text):
        return [f"when should i leave for {x}" if text.lower().startswith("when") else f"how long will it take to get to {x}", f"how long will it take to get to the {x}"]
    if a := _ABOUT_IT.match(text):   # 4.121.0
        return [f"{a.group('q')} the {x}{a.group('more') or ''}"]
    if b := _REMIND_BEFORE.match(text):
        return [f"remind me {(b.group('len') + ' ') if b.group('len') else ''}before {x}"]
    return []


def _clocks(turn: _Turn, text: str) -> list[str]:
    """"And another for 5 minutes for the pasta", "how long on the oven?" (4.121.0)."""
    if not any(re.search(r"\btimer\b", s, re.I) for s in turn.said[-4:]):
        return []
    if m := _TIMER_TOO.match(text):
        return [f"set a timer for {m.group('n')} {m.group('u')}{'' if m.group('n').lower() in ('1', 'a', 'an', 'half an') else 's'}{' for ' + m.group('x') if m.group('x') else ''}"]
    if m := _HOW_LONG_ON.match(text):
        return [f"how long left on the {m.group('x')} timer"]
    return []


def _asked(turn: _Turn, text: str) -> list[str]:
    was = turn.said[-1].strip(" ?.!")
    if _THE_TIME.match(text) and turn.tools[-1:] in (["set_reminder"], ["change_reminder"]) :
        return ["when is it"]
    if (m := _CONVERT.match(text)) and (c := _CONVERTED.match(was)) and (m.group("u") or c.group("u")).lower().rstrip("s") == c.group("u").lower().rstrip("s"):
        return [f"{c.group('a')}{m.group('n')} {c.group('u')} {c.group('b')}"]
    if _USUAL.match(text) and (kind := _MEASURE.search(was) or re.search(r"\b(sleep|steps)\b", turn.answer, re.I) if not re.search(r"\baverage\b", was, re.I) else None):
        return [f"what's my average {kind.group(1).lower()}"]
    if _WHICH_ONES.match(text):
        return [was] if re.match(r"^(?:is|are|any|how many|did|do)\b", was, re.I) else []
    if (m := _SUN.match(text)) and re.search(r"\bsun", was, re.I):
        return [f"when does the sun {'rise' if 'rise' in m.group('w').lower() else 'set'}"]
    if _WHAT_TIME.match(text) and re.search(r"\b(?:rain|umbrella|wet)\b", was, re.I):
        day = re.search(r"\b(?:tomorrow|today|tonight)\b", was, re.I)
        return [f"what time will it rain{' ' + day.group() if day else ''}", "when will it rain"]
    if _ON_WHAT.match(text) and re.search(r"\bspen[dt]\b", was, re.I):
        when = re.search(r"\b(?:this|last) (?:week|month|year)\b", was, re.I)
        return [f"what's my biggest expense{' ' + when.group().lower() if when else ''}"]
    if _REST_OF_THEM.match(text) and turn.tools[-1:] == ["email_list_unread"]:
        return ["who are the others from"]
    if re.match(r"^(?:and |just |what about )*(?:the )?important ones$", text, re.I) and turn.tools[-1:] == ["email_list_unread"]:
        return ["any important emails"]
    if _AVERAGE.match(text) and (kind := _MEASURE.search(was)):
        return [f"what's my average {kind.group(1).lower()}"]
    if re.search(r"\b(?:bills?|due|owe)\b", f"{was} {turn.answer}", re.I):
        if m := _THE_BILL.match(text):
            return [f"when is the {m.group('x')} bill due" if m.group("due") or m.group("q").lower().startswith("when") else f"how much is the {m.group('x')} bill"]
        if (m := _IT_BILL.match(text)) and (one := re.search(r"\bthe ([\w' ]+?) bill\b", was, re.I)):
            return [f"when is the {one.group(1)} bill due" if m.group("when") else f"how much is the {one.group(1)} bill"]
    return []


def _all_lights(turn: _Turn, text: str) -> list[str]:
    everything = re.compile(r"^(?:turn|switch|put) (?:(?P<s>on|off) all (?:of )?(?:the |my )?lights|all (?:of )?(?:the |my )?lights (?P<s2>on|off))$", re.I)
    if m := _ALL_BACK.match(text):
        return [f"turn {m.group('state').lower()} all the lights"] if any(everything.match(s) for s in turn.said[-3:]) else []
    state = everything.match(turn.said[-1])
    if (m := _EXCEPT.match(text)) and state:
        x = re.sub(r"^(?:the|my) ", "", m.group("x"), flags=re.I)
        other = "on" if (state.group("s") or state.group("s2")).lower() == "off" else "off"
        return [f"turn {other} the {x} light", f"turn {other} the {x}"]
    return []


# ---- all of them ----

def _knows(siris: "SirisAI", words: str, conversation_id: str | None = None) -> bool:
    from app.cortex import instant, quick

    return quick.plan(siris, words) is not None or instant.match(siris, words, conversation_id) is not None


def whole(siris: "SirisAI", conversation_id: str | None, text: str) -> "str | Several | None":
    """The whole request `text` stands for, or the steps it comes to; None when it's whole already or isn't known."""
    from app.cortex import corrected, leaning, spoken

    if not conversation_id or not siris.settings.quick_commands or len(text) > 120:
        return None
    turn = _Turn(siris, conversation_id, text)
    if not turn.said:
        return None
    plain = spoken.apostrophes(" ".join(text.split())).strip(" .!?")
    if _ALL_OF.match(plain) and len(turn.said) > 1 and corrected.says_so(turn.raw[-1]):
        ways: Any = [turn.said[-2]]
    else:
        ways = _planned(turn, plain)
        if not isinstance(ways, list):
            remember(siris, conversation_id, text, turn.said[-1])
            return ways
        if (timer := _timed(turn, plain)) is not None:
            return timer
        for rule in (_all_lights, _thing, _lists, _boxes, _sums, _clocks, _one_thing, _asked, leaning.ways):   # NEXT_VERSION: the last
            ways = ways or rule(turn, plain)
    for words in ways:
        if words.lower() != plain.lower() and _knows(siris, words, conversation_id):
            remember(siris, conversation_id, text, words)
            return str(words)
    return None


_STOP_IT = re.compile(r"^(?:ok(?:ay)?[, ]+|please )?(?:stop|cancel|end|kill)(?: (?:it|that))?(?: (?:now|please))?$", re.I)
_TURN_IT = re.compile(r"^(?:ok(?:ay)?[, ]+)?(?:turn|put) (?:it|that|this|the music) (?P<way>up|down)(?P<bit> a (?:little )?(?:bit|little|touch|notch)| a lot)?(?: please)?$|^(?:a bit |a little |much )?(?P<way2>louder|quieter)$", re.I)


def first(siris: "SirisAI", conversation_id: str | None, text: str) -> str | None:
    """The ones another part of SirisAI would take for something else: "stop it" straight after a timer is the timer."""
    from app.cortex import change

    if not conversation_id:
        return None
    plain = text.strip(" .!?")
    if _STOP_IT.match(plain):
        done = change.last_result(siris, conversation_id, ("set_reminder", "change_reminder"), datetime.now(UTC))
        return "cancel that" if done and re.search(r"\btimer\b", str(done.get("message") or ""), re.I) else None
    if _TIMER_TOO.match(plain) and re.search(r"\bfor\b", plain, re.I):   # 4.121.0: not a snooze of whatever went off last
        return next(iter(_clocks(_Turn(siris, conversation_id, text), plain)), None)
    if m := _TURN_IT.match(plain):
        turn = _Turn(siris, conversation_id, text)
        playing = turn.result("music_play", "music_move")
        room = str(playing.get("on") or playing.get("to") or "")
        way = (m.group("way") or ("up" if m.group("way2").lower() == "louder" else "down")).lower()
        return f"volume {way}{m.group('bit') or ''} in the {room}" if room else None
    return None


def asked_first(siris: "SirisAI", conversation_id: str | None, text: str) -> str | None:
    """"When does it finish?" just after a meeting is the meeting, not the rain (4.121.0)."""
    if not conversation_id or not re.match(r"^when (?:does|will|is) (?:it|that) (?:finish|end|over|be over|be done)(?: at)?$", text, re.I):
        return None
    turn = _Turn(siris, conversation_id, text)
    if not turn.said or re.search(r"\b(?:rain|raining|storm|wet|umbrella|weather|forecast|timer|wash|washing)\b", " ".join(turn.said[-1:]), re.I):
        return None
    ways = _one_thing(turn, "when does it finish")
    return ways[0] if ways and _knows(siris, ways[0], conversation_id) else None


# ---- days ----

def named_days(text: str, today: date) -> str:
    """"The day after tomorrow" -> "on Wednesday"."""
    text = re.sub(r"\b(?:on )?(?:the )?day after tomorrow\b", f"on {_DAYS[(today + timedelta(days=2)).weekday()].capitalize()}", text, flags=re.I)
    return text


def next_day(whole_: str, today: date) -> str | None:
    """The day after the one `whole_` was about, as you'd say it."""
    if re.search(r"\b(?:today|tonight)\b", whole_, re.I):
        return "tomorrow"
    if re.search(r"\btomorrow\b", whole_, re.I):
        return _DAYS[(today + timedelta(days=2)).weekday()]
    named = re.search(rf"\b({'|'.join(_DAYS)})\b", whole_, re.I)
    return _DAYS[(_DAYS.index(named.group(1).lower()) + 1) % 7] if named else None


__all__ = ["asked_first", "first", "in_full", "named_days", "next_day", "remember", "whole"]
