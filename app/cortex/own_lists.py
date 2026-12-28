"""Your own lists, by voice and without the model (4.128.0, app/household/own_lists.py).

"Make a packing list for Bali", "add sunscreen to it", "what's left to pack?", "go through my packing list". A name that's
one of Home Assistant's lists stays there: this is for the ones that aren't.
"""

from __future__ import annotations

import re
from datetime import timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan

_L = r"(?:check ?list|list)"
# Somebody else's: tasks, shopping, what to watch and listen to.
_NOT_OURS = re.compile(r"\b(?:shopping|grocer(?:y|ies)|to[- ]?dos?|tasks?|reminders?|watch|play|wait(?:ing)?|contacts?|guest|black|white|allow|block|mailing|price|parcels?|bills?|email|download|subscriptions?|entity|device)\b", re.I)
_THE = r"(?:the |my |our |a |an )?"
_NAME = r"(?P<{0}>[\w'&\- ]{{2,40}}?)"
_MAKE = re.compile(rf"^(?:make|start|create|write|begin|set up|give me|i need|i want)(?: me)? (?:(?:a|an|my|our|another) )?(?:new )?(?:{_NAME.format('n')} )?(?P<l>{_L})(?: (?:called|named) {_NAME.format('n2')})?(?: for (?:my |the |our )?{_NAME.format('for')})?"
                   rf"(?:(?:,)? (?:with|of|containing)(?: (?:the )?(?:following|items?))?:? (?P<items>.+))?$", re.I)
_VAGUE = re.compile(r"\b(?:everything|anything|whatever|what (?:i|we)|things|stuff|ideas?|suggest\w*|essentials|usual)\b", re.I)
_ADD = re.compile(rf"^(?:add|put|stick|chuck|pop) (?P<items>.+?) (?:to|on|onto|in) (?:(?P<it>it|that|there)|{_THE}(?:{_NAME.format('n')} )?{_L}(?: for (?:my |the )?{_NAME.format('for')})?)$", re.I)
_ADD_BARE = re.compile(r"^(?:and |also )*(?:add|put) (?P<items>.+?)(?: (?:too|as well|on there))?$", re.I)
_MORE = re.compile(r"^(?:and|also|oh and|plus) (?P<items>(?!what|how|why|who|when|where|then|now|is|are|do|does|did|can|could|will)[a-z].+)$", re.I)
_OFF = re.compile(rf"^(?P<v>take|tick|cross|mark|remove|check|delete|untick|uncheck)(?: off)? (?P<items>.+?)(?: (?:off|from|on|as done on)(?: of)? (?:(?P<it>it|that)|{_THE}(?:{_NAME.format('n')} )?{_L}(?: for (?:my |the )?{_NAME.format('for')})?))$", re.I)
_OFF_BARE = re.compile(r"^(?P<v>tick|cross|check|untick|uncheck|take|remove)(?: off)? (?P<items>.+?)(?: off)?$", re.I)
_SHOW = re.compile(rf"^(?:what(?:'s| is| are)(?: (?P<left>left|still|not done|to go))?(?: to (?:do|pack))?(?: on)?|show me|read(?: me)?(?: out)?|open|how(?:'s| is)) {_THE}(?:{_NAME.format('n')} )?{_L}(?: for (?:my |the )?{_NAME.format('for')})?(?: (?:going|looking|say))?$", re.I)
_TO_PACK = re.compile(r"^what (?:do|have) (?:i|we) (?:still )?(?:(?:have|need|got) )?(?:left )?to pack(?: still)?$|^what(?:'s| is) (?:still )?left to pack$|^have (?:i|we) packed everything$|^what haven't (?:i|we) packed(?: yet)?$", re.I)
_PACKED = re.compile(r"^(?:(?:i|we)(?:'ve| have)? (?:just )?packed (?:the |my |our )?(?P<items>.+)|(?:the |my )?(?P<items2>[\w' ]+?) (?:is|are) packed)$", re.I)
_LEFT_BARE = re.compile(r"^(?:how many (?:are |have i got |do i have )?(?:still )?(?:left|to go)|what(?:'s| is) (?:still )?left(?: on (?:it|the list|there))?|read it(?: out| back)?(?: to me)?|what(?:'s| is) on (?:it|there|the list))$", re.I)
_WALK = re.compile(rf"^(?:let's )?(?:go|run|step|take me|walk me|talk me|read) through (?:(?P<it>it|the list|that)|{_THE}(?:{_NAME.format('n')} )?{_L}(?: for (?:my |the )?{_NAME.format('for')})?)(?: (?:with me|one (?:at a time|by one)))?$", re.I)
_START = re.compile(rf"^(?:start|do|begin|run) (?:the |my |our )(?:{_NAME.format('n')} ){_L}$", re.I)
_AGAIN = re.compile(rf"^(?:start (?P<it>it) again|untick (?:everything|(?:it )?all)(?: on (?P<it2>it))?|reset (?P<it3>it)|(?:reset|restart|untick (?:everything|all) on|reuse|use) {_THE}(?:{_NAME.format('n')} )?{_L}(?: again)?|start {_THE}{_NAME.format('n2')} {_L} again)$", re.I)
_DELETE = re.compile(rf"^(?:delete|remove|get rid of|bin|scrap|throw away) (?:(?P<it>that list|the list)|{_THE}{_NAME.format('n')} {_L}(?: for (?:my |the )?{_NAME.format('for')})?)$", re.I)
_BACK = re.compile(rf"^(?:bring back|restore|undelete|get back) {_THE}(?:[\w'&\- ]+ )?{_L}(?: for .+)?$", re.I)
_ALL = re.compile(r"^(?:what|which) (?:check)?lists (?:do|have) (?:i|you|we) (?:have|got|keep)(?: of mine)?|^(?:show me|what are) (?:all )?my (?:check)?lists$", re.I)

_YES = re.compile(r"^(?:yes|yep|yeah|yup|got (?:it|them|that|those)|have (?:it|them)|check|done|packed|tick|in|sorted|ok(?:ay)?|next|(?:it's|they're|that's) (?:in|done|packed))(?:,? (?:next|sir|thanks|siris))*$", re.I)
_SKIP = re.compile(r"^(?:no|nope|nah|skip(?: (?:it|that|that one))?|not yet|later|pass|not needed|don't (?:need|have) (?:it|them|that)|no,? (?:skip|not yet|next)|come back to (?:it|that))$", re.I)
_STOP = re.compile(r"^(?:stop|stop there|that's (?:enough|all|it)(?: for now)?|pause(?: the list)?|leave it there|never mind|finish|i'll finish later)$", re.I)
_GO_BACK = re.compile(r"^(?:go back|back|previous|the last one|undo that)$", re.I)
_REPEAT = re.compile(r"^(?:what|say that again|repeat(?: that)?|what was that|again|pardon|sorry)$", re.I)
_RESUME = re.compile(rf"^(?:continue|resume|carry on|keep going|go on|back to|go back to)(?: with)? (?:going through )?(?:the |my |our )?(?:[\w'&\- ]+ )?{_L}$", re.I)
_NOT_ITEMS = re.compile(r"^(?:what|how|why|who|when|where|which|turn|switch|play|set|remind|tell|can|could|is|are|do|does|did|will|would|should|no|nope|yes|yep|nothing|never|stop|cancel|forget|thanks?|ok|okay|pause|open|close|lock|show|read|go|call|hey|hi|hello|good|i|i'm|it|it's|that|that's|let|let's|you|we|make|start|find|search|give)\b|\?", re.I)


def _called(m: re.Match[str]) -> str | None:
    """The list's name, as it was said. None when it was "it", or nothing."""
    got = m.groupdict()
    name, where = (got.get("n") or got.get("n2") or "").strip(), (got.get("for") or "").strip()
    return " for ".join(p for p in (f"{name} list" if name and where else name, where) if p) or None


def _theirs(siris: "SirisAI", name: str | None) -> bool:
    """One of Home Assistant's lists goes by that name, or it's a kind that isn't kept here."""
    from app.cortex import jot

    if not name:
        return False
    if _NOT_OURS.search(name) or len(re.findall(r"\blists?\b", name, re.I)) > 1 or re.match(r"(?:the )?lists? (?!for\b)", name, re.I):
        return True
    try:
        return jot.the_list(siris, re.sub(r" list\b.*", "", name)) is not None
    except Exception:  # noqa: BLE001 - Home Assistant is away: these lists don't need it
        return False


def _being_asked(siris: "SirisAI", conversation_id: str | None) -> bool:
    """Whether the last thing said here was the list's question: "yes" after anything else, or in another conversation,
    is the answer to something else."""
    from app.cortex.instant import _last_said
    from app.household import own_lists as lists

    now = lists.walking(siris)
    if now is None:
        return False
    if conversation_id is None:
        return True
    items, last = lists.every(siris)[now["id"]]["items"], _last_said(siris, conversation_id) or ""
    return now["walk"] < len(items) and last.rstrip().endswith(f"{items[now['walk']]['text']}?")


def _house_list(siris: "SirisAI") -> bool:
    """Home Assistant has lists too, so "the list" means one of these only straight after it was used."""
    from app.cortex import clarify
    from app.household import own_lists as lists

    if lists.current(siris, timedelta(minutes=5)) is not None:
        return False
    try:
        return any(s["entity_id"].startswith("todo.") for s in clarify.states(siris))
    except Exception:  # noqa: BLE001 - Home Assistant is away: its lists are too
        return False


def command(siris: "SirisAI", text: str, conversation_id: str | None = None) -> "QuickPlan | None":
    from app.cortex import jot
    from app.cortex.quick import QuickPlan
    from app.household import own_lists as lists

    if siris.tools.get("my_lists") is None:
        return None

    def do(action: str, **more: Any) -> QuickPlan:
        return QuickPlan("my_lists", {"action": action, **{k: v for k, v in more.items() if v}}, None)

    text = " ".join(text.replace("\u2019", "'").split()).strip(" .!?,")
    if _being_asked(siris, conversation_id):
        for shape, how in ((_YES, "yes"), (_SKIP, "skip"), (_STOP, "stop"), (_GO_BACK, "back"), (_REPEAT, "again")):
            if shape.match(text):
                return QuickPlan("my_lists", {"action": "walk", "reply": how}, None)
    if lists.walking(siris) is not None and _RESUME.match(text):
        return QuickPlan("my_lists", {"action": "walk", "reply": "again"}, None)
    if re.search(r"list|pack", text, re.I):
        if _ALL.match(text):
            return do("all")
        if _BACK.match(text):
            return do("restore") if siris.state.get(lists.GONE_KEY) else None
        if _TO_PACK.match(text):
            return do("show", name="packing", only_left=True) if lists.find(siris, "packing") else None
        if (m := _PACKED.match(text)) and (row := lists.find(siris, "packing")):
            said = jot.items(m.group("items") or m.group("items2"))
            try:
                for s in said:
                    lists._item(row[1], s)  # noqa: SLF001
            except ValueError:
                return None
            return do("tick", items=said, name=row[1]["name"])
        for shape, action in ((_WALK, "walk"), (_AGAIN, "again"), (_START, "walk"), (_DELETE, "delete"), (_SHOW, "show"), (_ADD, "add"), (_OFF, "off"), (_MAKE, "make")):
            m = shape.match(text)
            if m is None:
                continue
            name = _called(m)
            if _theirs(siris, name) or name is None and not m.groupdict().get("it") and _house_list(siris):
                return None
            known = lists.find(siris, name)
            if action == "make":
                if not name:
                    continue
                said = m.group("items")
                if said and _VAGUE.search(said):
                    return None   # the model has the ideas, and the tool to keep them
                if "check" in m.group("l").lower() and "check" not in name.lower():
                    name = re.sub(r" list\b", " checklist", name) if " list" in name else f"{name} checklist"
                return do("make", name=name, items=jot.items(said) if said else None)
            if action in ("add", "off"):
                said = jot.items(m.group("items"))
                if not said or len(said) > 20 or {s.lower() for s in said} & {"it", "that", "this", "them", "those", "these"} or known is None and (action == "off" or not name):
                    return None
                if action == "add":
                    return do("add", items=said, name=known[1]["name"] if known else name)
                verb = m.group("v").lower()
                if not name and not any(lists.words(s) <= lists.words(i["text"]) for s in said for i in known[1]["items"]):   # type: ignore[index]
                    return None   # NEXT_VERSION: "take the eggs off the list" is the shopping list's, when they aren't on this one
                return do("untick" if verb.startswith("un") else "remove" if verb in ("take", "remove", "delete") else "tick", items=said, name=known[1]["name"])   # type: ignore[index]
            if known is None:
                continue
            return do(action, name=known[1]["name"], only_left=action == "show" and bool(m.groupdict().get("left")))
        return None
    if lists.current(siris) is None:
        return None
    # With one open: the short ways of saying it, for things that are on it.
    if (m := _AGAIN.match(text)) or (m := _WALK.match(text)):
        return do("again" if m.re is _AGAIN else "walk") if any(v for k, v in m.groupdict().items() if k.startswith("it")) or m.re is _AGAIN else None
    if _LEFT_BARE.match(text):
        return do("show", only_left=bool(re.search(r"\bleft\b", text, re.I)))
    if (m := _ADD.match(text)) and m.group("it"):
        return do("add", items=jot.items(m.group("items")))
    if (m := _OFF.match(text)) and m.group("it") or (m := _OFF_BARE.match(text)):
        said, row, verb = jot.items(m.group("items")), lists.find(siris, None), m.group("v").lower()
        try:
            for s in said:
                lists._item(row[1], s)   # type: ignore[index]  # noqa: SLF001
        except ValueError:
            return None
        return do("untick" if verb.startswith("un") else "remove" if verb in ("take", "remove") else "tick", items=said)
    return None


def _none(siris: "SirisAI", m: Any) -> Any:
    """"What's on the camping list?" with no such list: that's the answer (4.131.0)."""
    from app.cortex.instant import Instant
    from app.household import own_lists as lists

    name = _called(m)
    if siris.tools.get("my_lists") is None or not name or lists.find(siris, name) is not None or _theirs(siris, name) or not re.search(r"\blist", m.group(0), re.I):
        return None
    client = getattr(siris, "_home_assistant_client", None)
    if client is not None and getattr(client, "silent", lambda: None)() is not None:
        return None   # it may be one of its lists
    said = re.sub(r" list\b(?= for |$)", "", name, count=1)
    have = [r["name"] for r in lists.every(siris).values()]
    also = f" You have {', '.join(have[:4])}." if have else ""
    return Instant([("my_lists", {"action": "all"})], lambda _f: f"There's no {said} list.{also} Say \"make a {said} list\" and I'll start one.")


SHAPES = [("no such list", _SHOW, _none)]


def told(siris: "SirisAI", text: str) -> "QuickPlan | None":
    """"What goes on it?" was the question, and nothing else fits what was said: that's what goes on it."""
    from app.cortex import jot
    from app.cortex.quick import QuickPlan
    from app.household import own_lists as lists

    now = lists.current(siris, lists.WALK_FOR)
    text = " ".join(text.split()).strip(" .!,")
    if now is None or siris.tools.get("my_lists") is None:
        return None
    m = _ADD_BARE.match(text) or _MORE.match(text)
    if not m and not now.get("asked"):
        return None
    said = m.group("items") if m else text
    if re.search(r"\blist$", said, re.I):   # NEXT_VERSION: "add coffee to the Aldi list" is about that one
        return None
    if not m and _NOT_ITEMS.search(said):
        return None
    items = jot.items(said)
    if not 1 <= len(items) <= 30 or any(len(i.split()) > 6 for i in items):
        return None
    return QuickPlan("my_lists", {"action": "add", "items": items}, None)
