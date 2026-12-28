"""Music and films, announcements, quiet for a while, and who has what, without the model (4.98.0).

"Play some jazz in the lounge", "who sings this?", "move the music to the kitchen", "add Dune to my watchlist", "tell
everyone dinner's ready", "don't disturb me for an hour", "I lent the drill to Sam", "who has my drill?", "start a
stopwatch", "when is bin night?". Found the same way as app/cortex/everyday.py's. When any part isn't understood, the
whole sentence goes to the model.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _day, _join, _Miss, _now, _rows, _rx

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.clarify import Question
    from app.cortex.quick import QuickPlan

_LATER = re.compile(r"\b(?:tomorrow|tonight|later|when|until|unless|if|after|before|every|(?:in|for) (?:\d+|an?|half an) (?:sec|min|hour|hr)\w*|at \d[\d:]*(?: ?[ap]m)?$)\b", re.I)


# ---- music ----

_PLAY = re.compile(r"^(?:play|listen to|i want to (?:hear|listen to)|let's (?:hear|listen to)|can i hear) (?:me )?(?:(?:some|a bit of|a little|the music of|music by|songs by|something by) )?(?P<what>.+)$", re.I)
_PUT_ON = re.compile(r"^(?:put|stick|chuck|whack) on (?P<some>some |a bit of |a little )?(?P<what>.+)$|^(?:put|stick|chuck|whack) (?P<some2>some |a bit of |a little )(?P<what2>.+?) on(?P<in> (?:in|on|through) (?:the |my )?[\w' ]+)?$", re.I)
_MUSICAL = re.compile(r"\b(?:music|radio|playlist|album|songs?|tunes|soundtrack|jazz|rock|pop|blues|classical|country|metal|punk|soul|funk|reggae|hip hop|rap|techno|house music|ambient|folk|disco|lo-?fi|piano|triple j|triple m|(?:something|anything) \w+)\b", re.I)
_NOT_MUSIC = re.compile(r"^(?:it|(?:that|this|it|them) again|that|this|them|again|on|along|dead|nice|safe|next|the next(?: \w+)?|previous|something|anything|music|songs?|tunes|a (?:game|trick|joke|video|film|movie|show|sound|quiz).*|games?|(?:the )?(?:lights?|radio|weather|forecast|news|headlines|speakers?|doorbell|alarm)|me|us|you|him|her|it \w+|cool|along .*|.*\b(?:game|trailer|film|movie|episode|season|video|voicemail|message|recording|briefing)\b.*)$|"
                        r"\bon (?:the |my )?(?:tv|telly|television|plex|netflix|youtube|stan|binge|kayo|disney.*|apple tv|prime.*|projector|xbox|playstation|phone)$", re.I)
_VERB = r"(?:turn|switch|dim|set|play|put|stop|pause|open|close|lock|unlock|make|add|remind|tell|start|run|announce|cancel|move)"
_KIND = re.compile(r"^(?:the )?(?P<kind>album|song|track|playlist|artist) (?:called )?(?P<name>.+)$|^(?:my |the )?(?P<name2>.+?) (?P<kind2>playlist)$", re.I)
_KINDS = {"song": "track"}
_MOVE = re.compile(r"^(?:move|send|transfer|switch|bring) (?:the |my |this )?(?:music|song|tunes|radio|playlist|it|this) (?:over )?(?:to|into) (?:the |my )?(?P<room>[\w' ]+?)(?: speakers?)?$", re.I)
_PAUSE_ALL = re.compile(r"^(?:pause|stop|silence|quiet) (?:everything|all (?:of )?(?:the )?(?:music|speakers|media|players)|(?:the )?(?:music|speakers) everywhere|the whole house|the music in every room)(?: that's playing| playing)?$", re.I)


def _speakers(siris: "SirisAI") -> list[dict[str, Any]]:
    from app.cortex import clarify

    return [s for s in clarify.states(siris) if s["entity_id"].startswith("media_player.") and s.get("state") != "unavailable"]


def _speaker_in(siris: "SirisAI", name: str) -> dict[str, Any] | None:
    """The speaker a place names: by its own name, else the one Home Assistant has in that room."""
    from app.cortex import here
    from app.plugins.builtin import music

    name = re.sub(r"^(?:the|my|our) | speakers?$", "", name.strip(), flags=re.I)
    words = [w for w in name.lower().split() if w not in ("the", "room", "speaker", "speakers")]
    if not words:
        return None
    all_of_them = _speakers(siris)
    hits = [p for p in all_of_them if set(words) <= set(re.findall(r"[\w']+", f"{p['entity_id'].split('.', 1)[1].replace('_', ' ')} {music._name(p)}".lower()))]  # noqa: SLF001
    if not hits:
        there = set(here.inside(siris, name) or [])
        hits = [p for p in all_of_them if p["entity_id"] in there]
    if len(hits) > 1:
        hits = [p for p in hits if p.get("state") in ("playing", "paused")][:1] or [p for p in hits if not re.search(r"\b(?:tv|television|telly)\b", music._name(p), re.I)][:1] or hits  # noqa: SLF001
    return hits[0] if hits else None


_JUST_MUSIC = re.compile(r"^(?:play|put on|start|resume)(?: (?:some|the|my))? (?:music|tunes|songs)(?: again)?(?: (?:in|on) (?:the |my )?(?P<room>[\w' ]+?))?$", re.I)


def _carry_on(siris: "SirisAI", text: str) -> "QuickPlan | None":
    """"Play some music": what was paused there. With nothing to carry on, what to play is a question for the model."""
    from app.cortex import here
    from app.cortex.quick import QuickPlan
    from app.plugins.builtin import music

    m = _JUST_MUSIC.match(text)
    if m is None or siris.tools.get("home_assistant_media_control") is None:
        return None
    where = _speaker_in(siris, m.group("room") or here.room() or "")
    paused = [p for p in _speakers(siris) if p.get("state") == "paused" and (where is None or p is where)]
    if len(paused) != 1 or m.group("room") and where is None:
        return None
    return QuickPlan("home_assistant_media_control", {"player": paused[0]["entity_id"], "action": "play"}, f"Done, the {music._name(paused[0])} is playing.")  # noqa: SLF001


def _play(siris: "SirisAI", text: str) -> "QuickPlan | Question | None":
    from app.cortex import here
    from app.cortex.clarify import Option, Question
    from app.cortex.quick import QuickPlan
    from app.plugins.builtin import music

    m = _PLAY.match(text)
    what = m.group("what") if m else None
    if what is None:
        put = _PUT_ON.match(text)
        what = (put.group("what") or f"{put.group('what2')}{put.group('in') or ''}") if put else None
        if what is None or not _MUSICAL.search(what):   # "put on the kettle"
            return None
    if siris.tools.get("music_play") is None or _LATER.search(text) or re.search(rf"(?:,| and| then) {_VERB}\b", what, re.I):
        return None
    if _NOT_MUSIC.search(what):   # "on the TV" is a film, not a speaker
        return None
    room, where = "", None
    if (at := re.match(r"^(?P<what>.+) (?:in|on|through) (?P<room>(?:the |my |our )?[\w' ]+?)$", what, re.I)) and (where := _speaker_in(siris, at.group("room"))) is not None:
        what, room = at.group("what"), re.sub(r"^(?:the|my|our) ", "", at.group("room"), flags=re.I)   # else it's "Smoke on the Water"
    what = what.strip(" \"'")
    if not re.search(r"\w", what) or _NOT_MUSIC.search(what):
        return None
    arguments: dict[str, Any] = {}
    if kind := _KIND.match(what):
        arguments["media_type"] = _KINDS.get(k := (kind.group("kind") or kind.group("kind2")).lower(), k)
        what = kind.group("name") or kind.group("name2")
    if loose := re.match(r"^(?:something|anything|music that's) (?!by\b)(?P<how>\w+(?: \w+)?)$", what, re.I):
        what = f"{loose.group('how')} music"
    if where is not None:
        arguments["room"] = room
    elif here.room() and _speaker_in(siris, here.room() or "") is not None:
        arguments["room"] = here.room()
    elif len(_speakers(siris)) != 1 and sum(p.get("state") not in ("off", "unknown") for p in _speakers(siris)) != 1:
        choice = [p for p in _speakers(siris) if p.get("state") not in ("off", "unknown")] or _speakers(siris)
        choice = list({music._name(p): p for p in choice}.values())  # noqa: SLF001
        if not 2 <= len(choice) <= 5:
            return None
        return Question([Option(music._name(p), "music_play", {"query": what, **arguments, "room": music._name(p)}) for p in choice],  # noqa: SLF001
                        text=f"Where: {', '.join(f'the {music._name(p)}' for p in choice[:-1])} or the {music._name(choice[-1])}?")  # noqa: SLF001
    return QuickPlan("music_play", {"query": what, **arguments}, None)


def _music(siris: "SirisAI", text: str) -> "QuickPlan | Question | None":
    from app.cortex.quick import QuickPlan

    if _PAUSE_ALL.match(text):
        return QuickPlan("music_pause_all", {}, None)
    if (m := _MOVE.match(text)) and _speaker_in(siris, m.group("room")) is not None and any(p.get("state") == "playing" for p in _speakers(siris)):
        return QuickPlan("music_move", {"to_room": m.group("room")}, None)
    return _carry_on(siris, text) or _play(siris, text)


_SINGS = _rx(r"who(?:'s| is| sings| sang| wrote| does)(?: singing)? (?:this|that|it)(?: song| one| track)?|(?:what|which) (?:album|artist|band|singer)(?: is| 's)? (?:this|that)(?: (?:song |track )?(?:from|on|by))?")
_ON_IN = _rx(r"what(?:'s| is) (?:playing|on)(?: right now)? (?:in|on) (?:the |my )?(?P<room>[\w' ]+?)")


def _sings(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not re.search(r"\b(?:sing|sang|album|artist|band|song|track)", m.group(0), re.I):
        return None   # "who is this": a photo, or the door
    album = "album" in m.group(0).lower()

    def say(found: Any) -> str:
        rows = [r for r in _rows(found) if r.get("title")]
        if not rows:
            return "No music is playing."
        r = rows[0]
        if album:
            return f"It's from {r['album']}" + (f" by {r['artist']}." if r.get("artist") else ".") if r.get("album") else f"I can't tell which album {r['title']} is from."
        return f"That's {r['artist']}, with {r['title']}." if r.get("artist") else f"It's {r['title']}, but the speaker doesn't say who by."

    return Instant([("music_now_playing", {})], say)


def _on_in(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.plugins.builtin import music

    room = m.group("room")
    speaker = _speaker_in(siris, room)
    if speaker is None:
        return None
    name = music._name(speaker)  # noqa: SLF001

    def say(found: Any) -> str:
        there = next((r for r in _rows(found) if r.get("where") == name), None)
        if there is None:
            return f"Nothing's playing on the {name}."
        if not there.get("title"):
            return f"The {name} is playing, but it doesn't say what."
        return f"{there['title']}" + (f" by {there['artist']}" if there.get("artist") else "") + f", on the {name}."

    return Instant([("music_now_playing", {})], say)


# ---- what to watch ----

_WATCH_ADD = re.compile(r"^(?:add|put|stick) (?P<title>.+?) (?:to|on|onto) (?:the |my |our )?watch ?list$|^(?:remind me|i want) to watch (?P<title2>.+)$", re.I)
_WATCH_OFF = re.compile(r"^(?:take|remove|cross|delete|tick) (?:off )?(?P<title>.+?) (?:off|from)(?: of)? (?:the |my |our )?watch ?list$", re.I)
_WATCH_LIST = _rx(r"what(?:'s| is) on (?:the |my |our )?watch ?list|(?:show|read)(?: me)? (?:the |my |our )?watch ?list|what (?:do|did) i want to watch")
_SUGGEST = _rx(r"(?:what|which (?P<k2>film|movie|show)) (?:should|can|could) (?:i|we) watch(?: (?:tonight|now|next|today|this evening))?|(?:is there )?anything (?:good |new )?to watch(?: tonight)?|what(?:'s| is) (?:good|worth watching)(?: (?:on plex|tonight))+|"
               r"(?:suggest|recommend|pick)(?: me| us)? (?:something|a (?P<k>film|movie|show|series))(?: to watch)?(?: (?:for )?tonight)?")


def _watching(siris: "SirisAI", text: str) -> "QuickPlan | None":
    from app.cortex.quick import QuickPlan
    from app.media import watching

    if m := _WATCH_ADD.match(text):
        title = (m.group("title") or m.group("title2")).strip(" \"'")
        if m.group("title2") and re.match(r"^(?:the|my|our|out|over|for|it|how|what|where|\w+ing)\b", title, re.I):
            return None   # "remind me to watch the oven"
        if m.group("title2") and _LATER.search(title) or re.search(r"\b(?:at \d|on \w+day)\b", title, re.I) and m.group("title2"):
            return None   # that's a reminder
        if title.lower() in ("it", "that", "this", "tv", "something", "a film", "a movie") or siris.tools.get("watchlist_add") is None:
            return None
        title = title if title != title.lower() else " ".join(w if w in ("of", "the", "and", "a", "an", "in", "to", "on") and i else w.capitalize() for i, w in enumerate(title.split()))
        return QuickPlan("watchlist_add", {"title": title}, f"Done, {title} is on your watchlist.")
    if (m := _WATCH_OFF.match(text)) and siris.tools.get("watchlist") is not None:
        there = [i["title"] for i in watching.watchlist(siris) if m.group("title").lower().strip() in i["title"].lower()]
        return QuickPlan("watchlist", {"remove": there[0]}, f"Done, {there[0]} is off your watchlist.") if len(there) == 1 else None
    return None


def _watchlist(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        titles = [i["title"] for i in found["watchlist"]]
        return f"On your watchlist: {_join(titles[-12:][::-1])}." if titles else "Your watchlist is empty. Say \"add Dune to my watchlist\"."

    return Instant([("watchlist", {})], say)


def _suggest(siris: "SirisAI", m: re.Match[str]) -> Instant:
    kind = (m.group("k") or m.group("k2") or "").lower()
    kind = "movie" if kind in ("film", "movie") else "show" if kind in ("show", "series") else "any"

    def say(found: Any) -> str:
        rows = found["suggestions"]
        if not rows:
            return "There's nothing new or part-watched on Plex."
        return "How about: " + "; ".join(f"{r.get('show') or r['title']}" + (f" ({r['why']})" if r.get("why") else "") for r in rows[:3]) + "."

    return Instant([("plex_suggest", {"kind": kind, "count": 3})], say)


# ---- announcements, and quiet ----

_EVERYONE = re.compile(r"^(?:tell|let) (?:everyone|everybody|the (?:whole )?(?:house|family)|them all)(?: know)?(?: that)? (?P<what>.+)$|^(?:announce|broadcast)(?: that| to everyone(?: that)?)?:? (?P<what2>.+)$|^say (?P<what3>.+) (?:everywhere|in every room|to everyone|on all the speakers|throughout the house)$", re.I)
_TO_ROOM = re.compile(r"^(?:tell|let) (?:everyone in )?(?:the |my )?(?P<room>[\w' ]+?)(?: know)?(?: that) (?P<what>.+)$|^(?:say|announce) (?P<what2>.+) (?:in|to) (?:the |my )?(?P<room2>[\w' ]+?)$|^(?:tell|let) (?:the |my )(?P<rest>.+)$", re.I)
_QUIET = re.compile(r"^(?:(?:please )?(?:don't|do not) (?:disturb|interrupt|bother|notify)(?: me)?|be quiet|stay quiet|keep quiet|quiet(?: mode| time)?(?: on)?|no (?:interruptions|notifications)|hold (?:my |all )?(?:notifications|alerts)|(?:turn on |start )?(?:do not disturb|dnd|quiet (?:mode|time))(?: on)?|leave me alone|(?:mute|turn off|switch off|stop|silence|pause) (?:my |all |the )?(?:notifications|alerts))(?P<when> .+)?$", re.I)
_LOUD = re.compile(r"^(?:you can (?:talk|speak|notify me|disturb me) (?:again|now)|(?:turn off|end|stop|cancel) (?:do not disturb|dnd|quiet(?: mode| time)?|being quiet)|(?:do not disturb|dnd|quiet(?: mode| time)?) off|unmute (?:my )?notifications)$", re.I)


def _said_aloud(what: str) -> str:
    what = what.strip(" \"'")
    return what[0].upper() + what[1:] + ("" if what[-1] in ".!?" else ".")


def _announce(siris: "SirisAI", text: str) -> "QuickPlan | None":
    from app.cortex.quick import QuickPlan
    from app.satellites import everywhere

    if siris.tools.get("announce") is None or not re.match(r"^(?:tell|let|say|announce|broadcast)\b", text, re.I):
        return None
    if re.search(rf"(?:,| and| then) {_VERB} (?:the|my|on|off|all|me)\b|\b(?:when|once|as soon as|if|unless)\b", text, re.I):
        return None   # two things, or not yet
    places = everywhere.rooms(siris)
    if not places:
        return None
    if m := _TO_ROOM.match(text):
        room, what = m.group("room") or m.group("room2"), m.group("what") or m.group("what2")
        if m.group("rest"):   # "tell the kitchen dinner is ready"
            words = m.group("rest").split()
            room, what = next(((" ".join(words[:n]), " ".join(words[n:])) for n in range(min(4, len(words) - 1), 0, -1) if everywhere._plain(" ".join(words[:n])) in places), ("", ""))  # noqa: SLF001
        if re.match(r"^\w+ to \w+", what or ""):   # "tell the kitchen lights to turn off"
            return None
        if room and what and everywhere._plain(room) in places:  # noqa: SLF001
            return QuickPlan("announce", {"message": _said_aloud(re.sub(r"^(?:that|to say) ", "", what, flags=re.I)), "room": everywhere._plain(room)}, None)  # noqa: SLF001
    if m := _EVERYONE.match(text):
        what = next(g for g in m.groups() if g)
        what = re.sub(r"^to (?=(?!the\b|my\b|a\b|an\b)\w+)", "", what, flags=re.I)   # 4.106.0: "tell everyone to come downstairs"
        return None if re.match(r"^(?:about|when|if|what|how|why|to)\b", what, re.I) else QuickPlan("announce", {"message": _said_aloud(what)}, None)
    return None


def _quiet(siris: "SirisAI", text: str) -> "QuickPlan | None":
    from app.core import clock
    from app.cortex import jot, later
    from app.cortex.quick import QuickPlan

    if _LOUD.match(text):
        return QuickPlan("be_quiet", {"minutes": 0}, None)
    m = _QUIET.match(text)
    if m is None:
        return None
    when, now = (m.group("when") or "").strip(), datetime.now(UTC)
    if not when:   # "be quiet" by itself is for what it's saying now
        return QuickPlan("be_quiet", {"minutes": 60}, None) if re.search(r"disturb|interrupt|bother|notif|dnd|mode|alerts", text, re.I) else None
    if re.fullmatch(r"(?:for (?:the next )?)?(?:an?|\d{1,3}|half an) ?-?(?:minutes?|mins?|hours?|hrs?)(?: and a half)?(?:(?: and|,)? (?:an?|\d{1,2}|half an) (?:minutes?|mins?))?", re.sub(r"^for the next", "for", when), re.I):
        length = jot.length(when)
        return QuickPlan("be_quiet", {"minutes": round(length.total_seconds() / 60)}, None) if length else None
    if until := re.match(r"^(?:until|till|til) (?P<at>.+)$", when, re.I):
        said = until.group("at")
        if m2 := re.match(r"^(?:tomorrow|the morning|tomorrow morning)(?: at (?P<h>\d{1,2}(?::\d\d)?(?: ?[ap]m)?))?$", said, re.I):
            zone = clock.get_zone(siris.settings.timezone)
            midnight = datetime.combine(now.astimezone(zone).date() + timedelta(days=1), datetime.min.time(), zone)
            hour = later.split_time(f"x at {m2.group('h') or '8am'}", midnight, zone)
            if hour is not None and timedelta() < hour.at - now <= timedelta(hours=36):
                return QuickPlan("be_quiet", {"minutes": max(1, round((hour.at - now).total_seconds() / 60))}, None)
            return None
        split = later.split_time(f"x at {said}" if re.match(r"\d", said) else f"x {said}", now, clock.get_zone(siris.settings.timezone))
        if split is not None and split.rest == "x" and timedelta() < split.at - now <= timedelta(hours=24):
            return QuickPlan("be_quiet", {"minutes": max(1, round((split.at - now).total_seconds() / 60))}, None)
    return None


# ---- who has what ----

_WHO = r"(?P<who>(?!the\b|my\b|our\b|a\b|an\b|some\b|it\b|you\b|them\b|him\b|her\b|me\b|us\b)[a-z][\w'\-]+)"
_THING = r"(?P<what>(?:(?:the|my|our|a|an|some) )?[$\w][\w' \-.]*?)"
_LENT = [re.compile(rf"^(?:i|we)(?:'ve| have)?(?: just)? (?:lent|loaned|gave) {_THING} to {_WHO}$", re.I), re.compile(rf"^(?:i|we)(?:'ve| have)?(?: just)? (?:lent|loaned) {_WHO} {_THING}$", re.I),
         re.compile(rf"^{_WHO} (?:has |'s )?(?:just )?(?:borrowed|has(?: got)?) (?P<what>(?:my|our) [\w' \-]+?)$", re.I)]
_BORROWED = [re.compile(rf"^(?:i|we)(?:'ve| have)?(?: just)? borrowed {_THING} (?:from|off) {_WHO}$", re.I), re.compile(r"^(?:i|we)(?:'ve| have)?(?: just)? (?:borrowed|got) (?P<who>[a-z][\w\-]+)'s (?P<what>[\w' \-]+?)$", re.I),
             re.compile(rf"^{_WHO} lent me {_THING}$", re.I)]
_BACK = [re.compile(rf"^{_WHO} (?:has |'s )?(?:just )?(?:gave|given|brought|returned)(?: me| us)?(?: back)? {_THING}(?: back)?$", re.I),
         re.compile(rf"^(?:i|we)(?:'ve| have)?(?: just)? (?:got|gotten) {_THING} back(?: from {_WHO})?$", re.I), re.compile(rf"^(?:i|we)(?:'ve| have)?(?: just)? (?:gave|given|returned|took) (?:(?P<who2>(?!(?:the|my|our|a|an|it|that)\b)[a-z][\w\-]+)(?:'s)? )?{_THING}(?: back)?(?: to {_WHO})?$", re.I),
         re.compile(rf"^{_THING} (?:is|are) back(?: from {_WHO})?$", re.I)]
_WHO_HAS = _rx(r"who(?:'s| has| is)?(?: got| has| borrowed| borrowing)? (?:my |our |the )(?P<what>[\w' \-]+?)")
_LOANS = _rx(r"what (?:have i|did i|have we) (?P<way>len[td]|loaned|borrow(?:ed)?)(?: out)?|who has (?:borrowed )?(?:my (?:stuff|things)|anything of mine)|who have i lent (?:things|stuff|anything) to|what (?:does|has) (?P<who>[a-z][\w'\-]+) (?:have|got) of mine")


def _loan(siris: "SirisAI", text: str) -> "QuickPlan | None":
    from app.cortex.quick import QuickPlan
    from app.household import loans

    if _LATER.search(text) or siris.tools.get("lend") is None:
        return None
    for shapes, borrowed in ((_LENT, False), (_BORROWED, True)):
        for shape in shapes:
            if m := shape.match(text):
                what, who = loans.bare(m.group("what")), m.group("who")
                if re.search(r"\bback$", what, re.I):
                    continue   # "I gave the ladder back to Jo"
                if re.match(r"^i (?:just )?gave ", text, re.I) or what.lower() in ("it", "that", "this", "them", "hand", "idea") or who.lower() in ("someone", "somebody", "everyone", "nobody", "who", "what"):
                    return None   # a present isn't a loan
                return QuickPlan("lend", {"what": what, "who": who[0].upper() + who[1:], **({"borrowed": True} if borrowed else {})}, None)
    for shape in _BACK:
        if m := shape.match(text):
            groups = m.groupdict()
            who = groups.get("who") or groups.get("who2") or ""
            found = loans.find(siris, m.group("what"), who)
            if len(found) == 1 and re.search(r"\b(?:back|returned)\b", text, re.I):   # only a thing it knows is out
                return QuickPlan("returned", {"what": found[0]["what"], "who": found[0]["who"]}, None)
    return None


def _since(siris: "SirisAI", r: dict[str, Any]) -> str:
    from app.core import clock

    at = datetime.fromisoformat(r["since"]).astimezone(clock.get_zone(siris.settings.timezone)).date()
    today = _now(siris).date()
    return f"since {at:%-d %B}" if (today - at).days > 6 else f"since {_day(at, today).removeprefix('on ')}"


def _who_has(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.household import loans

    if not (rows := [r for r in loans.find(siris, m.group("what")) if not r["borrowed"]]):
        return None   # it may be in the notes
    return Instant([("lent_and_borrowed", {})], lambda _: f"{_join([r['who'] + ' has your ' + r['what'] + ', ' + _since(siris, r) for r in rows[:3]])}.")


def _loans(siris: "SirisAI", m: re.Match[str]) -> Instant:
    borrowed = "borrow" in (m.group("way") or "")
    who = (m.group("who") or "").lower()

    def say(found: Any) -> str:
        rows = [r for r in found["things"] if r["borrowed"] == borrowed and (not who or r["who"].lower() == who)]
        if not rows:
            return "Nothing, as far as I know. Tell me when you do: \"I borrowed Sam's ladder\"." if borrowed else "Nothing, as far as I know. Tell me when you do: \"I lent the drill to Sam\"."
        return "; ".join(f"{r['what'][0].upper()}{r['what'][1:]}, {'from' if borrowed else 'to'} {r['who']}, {_since(siris, r)}" for r in rows[:12]) + "."

    return Instant([("lent_and_borrowed", {})], say)


# ---- what it's been told ----

_REMEMBER = re.compile(r"^(?:remember|note|keep in mind|don't forget|make a note)(?: down)? that (?P<what>.+)$", re.I)
_TAKE_NOTE = re.compile(r"^(?:note(?: to self)?(?: ?[:,-] ?| that )|(?:take|make|write|jot down|add|save) (?:me )?a (?:quick |new )?note(?: down)?(?: to self)?(?: ?[:,-] ?| that | saying | to say | about ))(?P<what>.+)$", re.I)   # 4.105.0
_PRIVATE = re.compile(r"\b(?:passwords?|passcodes?|pins?|codes?|combination|api key|token|birthday|appointment|meeting|flight|party|bill|due)\b|\bat \d|\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b", re.I)
_ABOUT = _rx(r"what (?:do you (?:remember|know)|have i told you|did i (?:tell you|say)) about (?:the |my |our )?(?P<what>[\w' \-]+?)")
_FORGET_IT = re.compile(r"^(?:forget (?:that|it|what i (?:just )?said)|don't remember that|scratch that)$", re.I)


def _remember(siris: "SirisAI", text: str) -> "QuickPlan | None":
    from app.cortex.quick import QuickPlan

    m = _REMEMBER.match(text) or _TAKE_NOTE.match(text)
    if m is None or len(m.group("what").split()) < 3 or _PRIVATE.search(m.group("what")) or siris.tools.get("remember") is None:
        return None   # a date is a calendar's or a person's, and a secret wants thinking about
    what = m.group("what").strip()
    return QuickPlan("remember", {"content": what[0].upper() + what[1:]}, "Okay, I'll remember that.")


def _about(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.memory.service import _content_words

    wanted = _content_words(m.group("what"))
    known = [str(r["content"]) for r in siris.memory.list_all() if wanted and wanted <= _content_words(str(r["content"]))] if siris.tools.get("recall") is not None else []
    if not known or len(known) > 4 or getattr(siris, "second_brain", None) is not None:
        return None   # with the notes connected, or a lot to say, the model puts it together
    return Instant([("recall", {"query": m.group("what")})], lambda _: "You told me: " + " ".join(k.rstrip(". ") + "." for k in known))


def forget_it(siris: "SirisAI", text: str, conversation_id: str | None) -> "QuickPlan | None":
    """"Forget that", straight after it was told something."""
    from app.cortex import change
    from app.cortex.quick import QuickPlan

    if not _FORGET_IT.match(text):
        return None
    told = change.last_result(siris, conversation_id, ("remember",), datetime.now(UTC))
    return QuickPlan("delete_memory", {"memory_id": int(told["id"])}, "Okay, I've forgotten it.") if told and told.get("id") else None


# ---- odds and ends ----

_WATCH = re.compile(r"^(?P<a>start|begin|stop|end|reset|restart|check) (?:a |the |my )?stop ?watch$|^stop ?watch(?: (?P<b>start|stop|on|off))?$|^how long(?:'s| has| is)? (?:on the stop ?watch|(?:the )?stop ?watch(?: been (?:going|running))?)$", re.I)
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
_SINCE = _rx(rf"how (?:many (?P<unit>days|weeks|months|years)|long)(?: (?:is it|has it been|ago was|was it))?(?: since)? (?:the )?(?P<d>\d{{1,2}})(?:st|nd|rd|th)? (?:of )?(?P<mon>{'|'.join(_MONTHS)})(?:,? (?P<y>\d{{4}}))?(?: ago)?")
_BINS = _rx(r"(?:is it|is tonight|when(?:'s| is)) (?:the )?bin (?:night|day)(?: (?:tonight|today|tomorrow))?|(?:which|what) bins?(?: is it| goes out| go out| do (?:i|we) put out| is(?: it)?| are out| needs? to go out)?(?: (?:this week|tonight|tomorrow|today))?|do (?:i|we) (?:need to |have to )?(?:put|take) the bins? out(?: (?:tonight|today|tomorrow))?|when do the bins go out")
_NONE_SET = re.compile(r"^(?:cancel|stop|clear|delete|turn off) (?:the |my |that )?(?:(?P<what>.+?) )?(?P<kind>timer|alarm)$", re.I)


_STILL_ON = _rx(r"what(?:'s| is| have i| did i)? (?:still|left)(?: left)?(?: turned)? on(?: (?:in the house|at home|right now|now|downstairs))?|is (?:anything|there anything) (?:still |left )+on")
_DINNER = _rx(r"what(?:'s| is| are we having)(?: planned)? for (?:dinner|tea)(?: (?:tonight|today))?|what are we (?:eating|having)(?: tonight)?")


def _still_on(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import instant

    if getattr(siris, "_home_assistant_client", None) is None and siris.tools.get("home_assistant_call_service") is None:
        return None
    return instant._everything_off(siris) or Instant([], lambda: "Nothing I can see is on.")  # noqa: SLF001


def _dinner(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        today = _now(siris).strftime("%a").lower()
        meal = next((p["meal"] for p in found["plan"] if str(p.get("day") or "").lower().startswith(today)), None)
        saved = found.get("saved")
        if not meal or not saved or (_now(siris).date() - date.fromisoformat(saved)).days > 7:
            raise _Miss   # nothing planned: the model can suggest something
        return f"{meal[0].upper()}{meal[1:]}, by your meal plan."

    return Instant([("meal_plan", {})], say)


def _stopwatch(siris: "SirisAI", text: str) -> "QuickPlan | None":
    from app.cortex.quick import QuickPlan

    m = _WATCH.match(text)
    if m is None:
        return None
    said = (m.group("a") or m.group("b") or "").lower()
    return QuickPlan("stopwatch", {"action": "start" if said in ("start", "begin", "on", "reset", "restart") else "stop" if said in ("stop", "end", "off") else "check"}, None)


def _how_long_since(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not re.search(r"\b(?:since|ago)\b", m.group(0), re.I):
        return None
    today = _now(siris).date()
    try:
        on = date(int(m.group("y") or today.year), _MONTHS.index(m.group("mon").lower()) + 1, int(m.group("d")))
        if on > today and not m.group("y"):
            on = on.replace(year=today.year - 1)
    except ValueError:
        return None
    if on > today:
        return None
    days, unit = (today - on).days, (m.group("unit") or "").lower()
    months = (today.year - on.year) * 12 + today.month - on.month - (today.day < on.day)

    def n(count: int, word: str) -> str:
        return f"{count:,} {word}{'' if count == 1 else 's'}"

    said = n(days // 7, "week") + (f" and {n(days % 7, 'day')}" if days % 7 else "") if unit == "weeks" else n(months, "month") if unit == "months" else n(months // 12, "year") if unit == "years" else n(days, "day")
    if not unit and days > 60:
        said += f", about {n(months // 12, 'year')}" + (f" and {n(months % 12, 'month')}" if months % 12 else "") if months >= 12 else f", about {n(months, 'month')}"
    return Instant([], lambda: f"{said}, since {on:%A} {on.day} {on:%B %Y}.")


def _bins(siris: "SirisAI", m: re.Match[str]) -> Instant:
    """Bin night, when it's in the calendar."""
    def say(found: Any) -> str:
        from app.cortex.instant import _at

        today, out = _now(siris).date(), []
        for r in _rows(found):
            if re.search(r"\b(?:bins?|recycling|rubbish|green waste|garbage)\b", str(r.get("summary") or ""), re.I):
                out.append((_at(siris, str(r["start"]))[0], str(r["summary"])))
        if not out:   # 4.105.2: the model made something up
            return "Bin night isn't in your calendar. Put it there, as something that repeats, and I'll know."
        first = min(d for d, _ in out)
        names = list(dict.fromkeys(n for d, n in out if d == first))
        lead = "" if first <= today + timedelta(days=1) or not re.search(r"\btonight|is it|today|tomorrow\b|^do ", m.group(0), re.I) else "Not yet. "
        return f"{lead}{_join(names)}: {_day(first, today)}."

    return Instant([("calendar_find_event", {"name": "bin"})], say)


def _nothing_set(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import jot

    kind = m.group("kind").lower()
    rows = siris.reminders.list_pending()
    if any((jot._is_timer(r) if kind == "timer" else re.search(r"\b(?:alarm|wake)\b", str(r.get("message") or ""), re.I)) for r in rows):  # noqa: SLF001
        return None
    return Instant([], lambda: "There's no timer running." if kind == "timer" else "There's no alarm set.")


# ---- damp air and flat batteries (4.101.0) ----

_HUMID = _rx(r"(?:how humid is it|what(?:'s| is) the humidity)(?: (?:inside|indoors|in the house|in (?:the |my )?(?P<room>[\w' ]+?)))?(?: (?:right now|now))?")
_LOW = _rx(r"(?:which|what|(?:are there |do i have |have i got )?any) batteries (?:are |need |that are )?(?:low|flat|dying|running (?:low|out)|need(?:ing)? (?:changing|replacing|charging)|(?:to be )?(?:changing|replacing|charging|changed|replaced|charged))|(?:do|does) any(?:thing| batteries) need (?:new batteries|a new battery|changing|charging)|(?:any|which) (?:low|flat) batteries")
_CHARGE = _rx(r"(?:what(?:'s| is) the battery(?: level)?(?: (?:on|of|in|at on))?|how (?:much (?:battery|charge) (?:does|is left (?:on|in))|charged is)) (?:the |my )?(?P<name>[\w' ]+?)(?: have| got)?(?: left)?|what(?:'s| is) (?:the |my )?(?P<name2>[\w' ]+?) battery(?: (?:at|level|like))?")
_STUMBLES = _rx(r"what (?:couldn't|can't|didn't) you (?:do|answer|understand|manage|work out|get right)(?: (?P<w>today|this week|this month|lately|recently))?|what (?:do|did) you (?:get|keep getting) wrong(?: (?P<w2>today|this week|this month|lately|recently))?|what have you (?:got|gotten|been getting) wrong(?: (?P<w3>today|this week|this month|lately|recently))?|what(?:'s| have you| do you) (?:struggled?|struggling)(?: with)?(?: (?P<w4>today|this week|this month|lately|recently))?")
FLAT = 20   # percent


_WAITED = _rx(r"what (?:was|has been|have you been) slow(?: (?:today|this week|lately))?|what (?:did|does) the model (?:have to )?(?:answer|do)(?: (?:today|this week|lately))?|(?:which|what) questions (?:were|are|went to the model|took the longest|are the slowest|were (?:the )?slow(?:est)?)(?: slow)?(?: this week| lately)?|what (?:couldn't|can't|don't) you answer (?:by yourself|instantly|straight away|quickly|without the model)(?: yet)?")


def _waited(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """4.111.0: app/learning/to_model.py."""
    from app.core import guest
    from app.core.user_context import get_turn_role
    from app.learning import to_model

    if get_turn_role() != "adult" or guest.is_on(siris):
        return None
    return Instant([], lambda: to_model.told(siris))


def _stumbles(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.core import guest
    from app.core.user_context import get_turn_role
    from app.learning import stumbles

    if get_turn_role() != "adult" or guest.is_on(siris):
        return None
    when = next((g.lower() for g in m.groups() if g), "this week")
    now = _now(siris)
    days = {"today": 1, "this month": 31}.get(when, 7)
    rows = [r for r in stumbles.every(siris, days=days) if when != "today" or datetime.fromisoformat(r["at"]).astimezone(now.tzinfo).date() == now.date()]
    return Instant([], lambda: stumbles.told(rows, "in the last week" if days == 7 else when))


def _sensors(siris: "SirisAI", kind: str) -> list[dict[str, Any]]:
    from app.cortex import clarify

    def number(s: dict[str, Any]) -> bool:
        return re.fullmatch(r"-?\d+(?:\.\d+)?", str(s.get("state"))) is not None

    return [s for s in clarify.states(siris) if s["entity_id"].startswith("sensor.") and (s.get("attributes") or {}).get("device_class") == kind and number(s)]


def _bare_name(s: dict[str, Any], kind: str) -> str:
    from app.cortex import clarify

    return re.sub(rf"\s*\b{kind}(?: level)?$", "", clarify.label(s), flags=re.I) or clarify.label(s)


def _humid(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    found, room = _sensors(siris, "humidity"), (m.group("room") or "").lower()
    if room:
        found = clarify.matching(found, f"{room} humidity", ("sensor",)) or clarify.matching(found, room, ("sensor",))
    found = [s for s in found if room or not re.search(r"\b(?:outside|outdoor|garden|weather|forecast)\b", clarify.label(s), re.I)]
    if not 1 <= len(found) <= (1 if room else 6):
        return None

    def say(*now: Any) -> str:
        parts = [f"{float(n['state']):.0f}%" + (f" in the {room}" if room else f" at the {_bare_name(s, 'humidity')}") for s, n in zip(found, now, strict=True)]
        return f"{_join(parts)}." + (" That's damp." if any(float(n["state"]) >= 70 for n in now) else "")

    return Instant([("home_assistant_get_state", {"entity_id": s["entity_id"]}) for s in found], say)


def _low(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if siris.tools.get("home_assistant_get_state") is None or not (every := _sensors(siris, "battery")):
        return None
    flat = sorted((float(s["state"]), _bare_name(s, "battery")) for s in every if float(s["state"]) <= FLAT)
    if not flat:
        lowest, name = min((float(s["state"]), _bare_name(s, "battery")) for s in every)
        return Instant([], lambda: f"None of the {len(every)} I can see is low. The lowest is the {name}, at {lowest:.0f}%." if len(every) > 1 else f"No, the {name} is at {lowest:.0f}%.")
    return Instant([], lambda: f"{_join([f'{name} ({value:.0f}%)' for value, name in flat[:8]])}{f', and {len(flat) - 8} more' if len(flat) > 8 else ''}.")


def _charge(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    from app.cortex import phones

    if (phone := phones._BATTERY.match(m.string.strip(" ?.!"))) and (theirs := phones._battery(siris, phone)) is not None:  # noqa: SLF001
        return theirs   # 4.105.2: "your phone", not "the Sam's iPhone"
    name = (m.group("name") or m.group("name2")).strip()
    every = _sensors(siris, "battery")
    found = clarify.matching(every, f"{name} battery", ("sensor",)) or clarify.matching(every, name, ("sensor",))
    if len(found) != 1:
        return None
    s = found[0]
    return Instant([("home_assistant_get_state", {"entity_id": s["entity_id"]})], lambda now: f"The {_bare_name(s, 'battery')} is at {float(now['state']):.0f}%.")


def command(siris: "SirisAI", text: str) -> "QuickPlan | Question | None":
    """One plain thing to do, for app/cortex/quick.py."""
    from app.cortex import manner

    return manner.command(siris, text) or _quiet(siris, text) or _announce(siris, text) or _music(siris, text) or _watching(siris, text) or _loan(siris, text) or _remember(siris, text) or _stopwatch(siris, text)


_SPELL = _rx(r"(?:how (?:do (?:you|i)|is|would you) spell|how(?:'s| is)|spell(?: out)?(?: the word)?|what(?:'s| is) the spelling of) (?P<w>[a-z][a-z'\-]{2,30})(?P<how> spelled| spelt)?")


def _spell(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """NEXT_VERSION. Said aloud, the word was heard and spelled properly already. Typed, it may be the misspelling."""
    from app.cortex import here

    if not here.aloud() or m.group(0).lower().startswith("how's") or re.match(r"how is \S+$", m.group(0), re.I) or m.group("w").lower() in ("it", "that", "this", "your", "his", "her"):
        return None
    letters = [{"-": "hyphen", "'": "apostrophe"}.get(ch, ch.upper()) for ch in m.group("w")]
    return Instant([], lambda: f"{m.group('w').capitalize()}: {', '.join(letters)}.", as_is=True)


SHAPES = [("spell", _SPELL, _spell), ("waited", _WAITED, _waited), ("stumbles", _STUMBLES, _stumbles), ("humid", _HUMID, _humid), ("low batteries", _LOW, _low), ("battery", _CHARGE, _charge), ("sings", _SINGS, _sings), ("on in", _ON_IN, _on_in), ("watchlist", _WATCH_LIST, _watchlist), ("suggest", _SUGGEST, _suggest), ("who has", _WHO_HAS, _who_has), ("loans", _LOANS, _loans),
          ("about", _ABOUT, _about), ("since", _SINCE, _how_long_since), ("bins", _BINS, _bins), ("nothing set", _NONE_SET, _nothing_set), ("still on", _STILL_ON, _still_on), ("dinner", _DINNER, _dinner)]

__all__ = ["SHAPES", "command", "forget_it"]
