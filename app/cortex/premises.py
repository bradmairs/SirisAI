"""The cameras, the Wi-Fi, power use and what needs updating, answered as asked (4.104.0).

"Did anyone come to the door today?", "is there a car in the driveway?", "is Sam's phone on the Wi-Fi?", "why is the internet
slow?", "how much power did we use yesterday?", "are there any updates?", "how much space is left on the NAS?".

"Did anyone come to the door?" was answered with who got home, and the space on the NAS with the server's own disk.
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _clock, _count, _day, _join, _Miss, _now, _rows, _rx, _some

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan, Question

_WHEN = r"(?P<when>today|this morning|this afternoon|tonight|last night|overnight|yesterday|this week)"
CAMERAS_SECONDS = 300
VISIT = timedelta(minutes=3)   # sightings this close together are one visit
_cameras: dict[int, tuple[float, list[str]]] = {}


def _has(siris: "SirisAI", name: str) -> bool:
    return siris.tools.get(name) is not None


def _client(siris: "SirisAI", tool: str) -> Any:
    return getattr(siris.tools.get(tool), "_client", None)


# ---- cameras ----

def _names(siris: "SirisAI") -> list[str]:
    client = _client(siris, "frigate_list_cameras")
    if client is None:
        return []
    kept, now = _cameras.get(id(client)), time.monotonic()
    if kept is None or now - kept[0] > CAMERAS_SECONDS:
        kept = _cameras[id(client)] = (now, [str(c["name"]) for c in client.list_cameras() if c.get("enabled")])
    return kept[1]


def _camera(siris: "SirisAI", said: str) -> str | None:
    """The one camera meant by "the driveway" or "front camera"."""
    words = [w for w in re.findall(r"[a-z0-9]+", said.lower()) if w not in ("the", "camera", "cam", "my", "our", "at", "in", "on", "yard")] or re.findall(r"[a-z0-9]+", said.lower())
    fits = []
    for name in _names(siris):
        parts = re.findall(r"[a-z0-9]+", name.lower())
        if words and all(any(w == p or len(p) > 3 and w.startswith(p) or len(w) > 3 and p.startswith(w) for p in parts) for w in words):
            fits.append(name)
    return fits[0] if len(fits) == 1 else None


def _door(siris: "SirisAI") -> list[str]:
    from app.household.door import door_cameras

    names = _names(siris)
    return [n for n in door_cameras(siris, names) if n in names]


def _spoken(camera: str) -> str:
    name = camera.replace("_", " ").replace("-", " ").lower().strip()
    return name if name.endswith(("camera", "cam")) else f"{name} camera"


_LOOK = _rx(r"(?:show me|look at|check|have a look at|take a look at) (?:the )?(?P<c>[\w '\-]{2,30}?)(?: (?P<cam>camera|cam))?|(?:what(?:'s| is) (?:happening|going on)|what can you see) (?:in|at|on|out|outside|with)? ?(?:the )?(?P<c2>[\w '\-]{2,30}?)(?: (?:camera|cam))?(?: (?:right now|now|at the moment))?")
_AT_DOOR = _rx(r"(?:who(?:'s| is)|is (?:there )?(?:any|some)(?:one|body)|is there (?:a person|a courier|a parcel|a package)) (?:at|outside|by) (?:the |my |our )?(?:front )?door(?: (?:right now|now|at the moment))?")
_IS_THERE = _rx(r"(?:is|are) (?:there |the )?(?P<what>[\w '\-]{2,40}?) (?:still )?(?:in|on|at|out|down) (?:the |my |our )?(?P<c>[\w\-]+(?: [\w\-]+)?)(?: (?:right now|now|at the moment))?")


def _look(siris: "SirisAI", camera: str, question: str | None) -> Instant:
    def say(found: Any) -> str:
        text = " ".join(str((found or {}).get("description") or "").split())
        if not text:
            raise _Miss
        return text if len(text) <= 400 else text[:400].rsplit(". ", 1)[0].rstrip(".") + "."

    return Instant([("frigate_look_at_camera", {"camera": camera, **({"question": question} if question else {})})], say)


def _shown(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _has(siris, "frigate_look_at_camera"):
        return None
    camera = _camera(siris, m.group("c") or m.group("c2"))
    return _look(siris, camera, "Say in one or two short sentences what can be seen now.") if camera else None


def _at_door(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    doors = _door(siris) if _has(siris, "frigate_look_at_camera") else []
    return _look(siris, doors[0], "Is anyone at the door now? Answer in one short sentence, saying who it looks like (a courier, a neighbour) if there is.") if len(doors) == 1 else None


def _is_there(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _has(siris, "frigate_look_at_camera") or re.search(r"\b(?:light|lights|lamp|lock|door|heater|fan|tv|music|internet)\b", m.group("what"), re.I):
        return None   # those are the house's to say
    camera = _camera(siris, m.group("c"))
    return _look(siris, camera, f"{m.group(0).strip(' ?.!')}? Start with yes or no, then one short sentence.") if camera else None


def _window(siris: "SirisAI", when: str | None) -> tuple[datetime, datetime, str]:
    now = _now(siris)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    when = (when or "today").lower()
    start, end = {
        "this morning": (midnight, min(now, midnight + timedelta(hours=12))),
        "this afternoon": (midnight + timedelta(hours=12), now),
        "tonight": (midnight + timedelta(hours=17), now),
        "last night": (midnight - timedelta(hours=5), min(now, midnight + timedelta(hours=7))),
        "overnight": (midnight - timedelta(hours=2), min(now, midnight + timedelta(hours=7))),
        "yesterday": (midnight - timedelta(days=1), midnight),
        "this week": (now - timedelta(hours=72), now),   # as far back as the camera summary goes
    }.get(when, (midnight, now))
    return start, end, "in the last three days" if when == "this week" else when


def _hours_back(siris: "SirisAI", start: datetime) -> int:
    return max(1, min(72, int((_now(siris) - start).total_seconds() // 3600) + 1))


def _sightings(siris: "SirisAI", found: Any, start: datetime, end: datetime, cameras: list[str] | None, labels: set[str] | None) -> list[tuple[datetime, dict[str, Any]]]:
    """What was seen between those times, one for each visit rather than each time Frigate noticed."""
    rows = []
    for r in _rows(found["seen"]):
        if not r.get("at") or cameras is not None and r.get("camera") not in cameras:
            continue
        at = datetime.fromisoformat(str(r["at"])).astimezone(_now(siris).tzinfo)
        kinds = {str(r.get("label") or "").lower(), str(r.get("who") or "").lower()}
        if start <= at < end and (labels is None or kinds & labels):
            rows.append((at, r))
    out: list[tuple[datetime, dict[str, Any]]] = []
    last: dict[Any, datetime] = {}
    for at, r in sorted(rows, key=lambda x: x[0]):
        key = (r.get("camera"), r.get("label"))
        if key not in last or at - last[key] > VISIT:
            out.append((at, r))
        elif r.get("who") and not out[-1][1].get("who"):
            out[-1] = (out[-1][0], {**out[-1][1], "who": r["who"]})
        last[key] = at
    return out


def _named(siris: "SirisAI", at: datetime, r: dict[str, Any]) -> str:
    from app.household.cameras import COURIERS

    who, today = str(r.get("who") or "").strip(), _now(siris).date()
    courier = who.lower() in COURIERS or str(r.get("label") or "").lower() in COURIERS
    day = "" if at.date() == today else f" {_day(at.date(), today)}"
    return f"{_clock(at)}{day}" + (" (a courier)" if courier else f" ({who})" if who else "")


_CAME = _rx(rf"(?:who(?:'s| has| is)? ?(?:came|come|been|was)|(?:did|has|have|was|were)(?: there)? (?:any|some)(?:one|body)(?: (?:come|been|ring|knock))?) (?:to|at|on) (?:the |my |our )?(?:front )?door(?: {_WHEN})?")
_LAST_CAME = _rx(r"when (?:did|was) (?:some|any)(?:one|body) last (?:come to |at |knock (?:on|at) )(?:the |my )?(?:front )?door|when (?:did|was) (?:the last (?:time|visitor)|the last person)(?: (?:some|any)(?:one|body))?(?: came| come)?(?: to| at)? (?:the |my )?(?:front )?door")
_SAW = _rx(rf"(?:what (?:did|have) the cameras? (?:see|seen|pick(?:ed)? up|catch|caught)|(?:did|have) the cameras? (?:see|seen|pick(?:ed)? up|catch|caught) (?:anything|anyone|something)|(?:is |was |were )?(?:there )?any(?:thing|one| movement| activity| motion)? (?:on (?:the |my )?cameras?|(?:movement |motion )?(?:outside|out (?:the )?(?:front|back)))|any (?:movement|motion|activity) (?:outside|out (?:the )?(?:front|back)|on the cameras?))(?: {_WHEN})?")
_POST = _rx(rf"(?:did|has|have|was|were)(?: there)? (?:a |the |my |any )?(?P<what>parcels?|packages?|deliver(?:y|ies)|couriers?|postie|post ?(?:man|person|woman))(?: (?:come|been|arrived?|turn(?:ed)? up|delivered|left))?(?: (?:at|to) the (?:front )?door)?(?: yet)?(?: {_WHEN})?")
_CAR = _rx(rf"(?:did|has|have|was|were)(?: there)? (?:a |any |another )?(?P<what>cars?|trucks?|vans?|dogs?|cats?|people|person)(?: (?:come|been|gone|pull(?:ed)?|driven?|walk(?:ed)?))? (?:in(?:to)?|up|on|at|down|past|through|along) (?:the |my |our )?(?P<c>[\w\- ]{{2,25}}?)(?: {_WHEN})?")


def _seen(siris: "SirisAI", when: str | None, cameras: list[str] | None, labels: set[str] | None, yes: str, no: str) -> Instant | None:
    if not _has(siris, "camera_summary"):
        return None
    start, end, words = _window(siris, when)
    if end <= start:
        return None

    def say(found: Any) -> str:
        rows = _sightings(siris, found, start, end, cameras, labels)
        if not rows:
            return no.format(when=words)
        times = _some([_named(siris, at, r) for at, r in rows[-6:]], 6)
        more = f" (the last {6} of them)" if len(rows) > 6 else ""
        return yes.format(when=words, times=times, often="once" if len(rows) == 1 else "twice" if len(rows) == 2 else f"{len(rows)} times") + more + "."

    return Instant([("camera_summary", {"hours": _hours_back(siris, start)})], say)


def _came(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    doors = _door(siris) if _has(siris, "camera_summary") else []
    if not doors:
        return None
    from app.household.cameras import COURIERS

    return _seen(siris, m.group("when"), doors, {"person", *COURIERS}, "The door camera saw someone {often} {when}: {times}", "No, the door camera hasn't seen anyone {when}.")


def _last_came(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.household.cameras import COURIERS

    doors = _door(siris) if _has(siris, "camera_summary") else []
    if not doors:
        return None
    now = _now(siris)

    def say(found: Any) -> str:
        rows = _sightings(siris, found, now - timedelta(hours=72), now + timedelta(minutes=1), doors, {"person", *COURIERS})
        return f"The door camera last saw someone at {_named(siris, *rows[-1])}." if rows else "The door camera hasn't seen anyone in the last three days."

    return Instant([("camera_summary", {"hours": 72})], say)


def _saw(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _has(siris, "camera_summary"):
        return None
    start, end, words = _window(siris, m.group("when"))
    if end <= start:
        return None

    def say(found: Any) -> str:
        from app.household.cameras import _count as counted

        rows = _sightings(siris, found, start, end, None, None)
        if not rows:
            return f"Nothing on the cameras {words}."
        parts: list[str] = []
        for camera in dict.fromkeys(r["camera"] for _, r in rows):
            kinds: dict[str, list[datetime]] = {}
            for at, r in rows:
                if r["camera"] == camera:
                    kinds.setdefault(str(r.get("label") or "something").lower(), []).append(at)
            parts.append(f"{_spoken(str(camera)).capitalize()}{'' if parts else ' ' + words}: " + _join([f"{counted(k, len(t))}{', last' if len(t) > 1 else ''} at {_clock(t[-1])}" for k, t in kinds.items()]) + ".")
        return " ".join(parts[:5])

    return Instant([("camera_summary", {"hours": _hours_back(siris, start)})], say)


def _post(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.household.cameras import COURIERS

    if not _has(siris, "camera_summary"):
        return None
    start, end, words = _window(siris, m.group("when"))
    if end <= start:
        return None

    def say(found: Any, parcels: Any) -> str:
        if found is None:
            raise _Miss
        rows = _sightings(siris, found, start, end, None, {"package", *COURIERS})
        coming = [str(p.get("label") or "a parcel") for p in _rows(parcels or []) if p.get("status") == "OutForDelivery"]
        later = f" Out for delivery: {_some(coming, 3)}." if coming else ""
        if not rows:
            return f"Not that the cameras saw {words}.{later}"
        at, r = rows[-1]
        what = "a parcel" if str(r.get("label")).lower() == "package" else "a courier"
        return f"Yes, the {_spoken(str(r['camera']))} saw {what} at {_named(siris, at, {})}.{later}"

    return Instant([("camera_summary", {"hours": _hours_back(siris, start)}), ("parcel_list", {})], say, optional=True)


def _passed(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    camera = _camera(siris, m.group("c")) if _has(siris, "camera_summary") else None
    if camera is None:
        return None
    word = {"people": "person"}.get(m.group("what").lower(), m.group("what").lower().rstrip("s"))
    label = {"van": {"car", "truck"}, "truck": {"truck"}}.get(word, {word})
    return _seen(siris, m.group("when"), [camera], label, f"The {_spoken(camera)} saw a {word} {{often}} {{when}}: {{times}}", f"No, the {_spoken(camera)} hasn't seen a {word} {{when}}.")


# ---- the Wi-Fi ----

_NET = r"(?:the |my |our )?(?:home )?(?:wi-?fi|network)"
_WHO_ON = _rx(rf"(?:who|what)(?:'s| is| are)? ?(?:all )?(?:devices )?(?:are |is )?(?:connected |currently )?(?:on|to|using) {_NET}(?: (?:right now|now))?|how many (?:devices|things|people) (?:are )?(?:connected |currently )?(?:on|to|using) {_NET}(?: (?:right now|now))?|what devices are (?:connected (?:to|on)|on|using) {_NET}")
_IS_ON = _rx(rf"is (?P<n>[\w '\-.]{{2,40}}?) (?:connected |currently |still )?(?:on|to|online on|using) {_NET}(?: (?:right now|now))?")
_STRANGE = _rx(rf"(?:(?:are|is) (?:there )?)?(?:any(?:thing)?|some(?:thing)?) (?:new|strange|unknown|unfamiliar|unexpected|weird)(?: or (?:new|strange|unknown))?(?: devices?| things?)? (?:connected )?(?:on|to|joined) {_NET}(?: (?:lately|recently|today|this week))?|(?:has |have )?any(?:thing| devices?) new (?:joined|connected to|been on|on) {_NET}(?: (?:lately|recently|today|this week))?")
_BLOCK = _rx(rf"(?P<how>block|unblock|kick|boot|ban) (?P<n>[\w '\-.]{{2,40}}?) (?:from|off|on|out of|from using) (?:{_NET}|(?:the )?internet)")
_NOT_A_DEVICE = frozenset("it that this anyone anything everyone someone something everything he she they there all the siris sirisos plex internet".split())


def _devices(siris: "SirisAI", rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The clients, by the names given here first."""
    from app.homelab import devices

    given = devices.names(siris)
    return [{**r, "called": given.get(str(r.get("mac") or "").lower()) or r.get("name") or r.get("hostname") or r.get("vendor") or r.get("ip_address") or "Unknown"} for r in rows]


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", re.sub(r"['\u2019]s?\b", "", text.lower())) if w not in ("the", "my", "our")]


def _matching(rows: list[dict[str, Any]], said: str) -> list[dict[str, Any]]:
    wanted = _words(said)
    fits = [r for r in rows if wanted and all(any(w == p or w.rstrip("s") == p.rstrip("s") for p in _words(str(r["called"]))) for w in wanted)]
    exact = [r for r in fits if _words(str(r["called"])) == wanted]
    return exact or fits or [r for r in rows if wanted and "".join(wanted) in "".join(_words(str(r["called"])))]


def _who_on(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        rows = _devices(siris, _rows(found))
        return f"{_count(len(rows), 'device')}: {_some(sorted((str(r['called']) for r in rows), key=str.lower), 12)}." if rows else "I can't see anything on the network."

    return Instant([("unifi_list_clients", {})], say)


def _is_on(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    name = m.group("n")
    if not _words(name) or set(_words(name)) <= _NOT_A_DEVICE:
        return None

    def say(found: Any) -> str:
        fits = _matching(_devices(siris, _rows(found)), name)
        if not fits:
            return f"I can't see anything called {name} on the network right now."
        since = ""
        if len(fits) == 1 and fits[0].get("connected_at"):
            at = datetime.fromisoformat(str(fits[0]["connected_at"]).replace("Z", "+00:00")).astimezone(_now(siris).tzinfo)
            today = _now(siris).date()
            since = f", since {_clock(at)}{'' if at.date() == today else ' ' + _day(at.date(), today)}" if (today - at.date()).days < 7 else ""
        return f"Yes, {_some([str(r['called']) for r in fits], 4)} {'is' if len(fits) == 1 else 'are'} on the network{since}."

    return Instant([("unifi_list_clients", {})], say)


def _strange(siris: "SirisAI", m: re.Match[str]) -> Instant:
    days = 1 if "today" in m.group(0).lower() else 7

    def say(found: Any) -> str:
        when, today = "today" if days == 1 else "in the last week", _now(siris).date()
        rows = _devices(siris, _rows(found))
        if not rows:
            return f"No, nothing new has joined the network {when}."
        said = []
        for r in sorted(rows, key=lambda r: -float(r["first_seen"])):
            at = datetime.fromtimestamp(float(r["first_seen"]), _now(siris).tzinfo)
            said.append(f"{r['called']}" + (f" (made by {r['vendor']})" if r.get("vendor") and r["vendor"] != r["called"] else "") + f", {_day(at.date(), today)}")
        return f"{_count(len(rows), 'device')} new {when}: {_some(said, 5)}. If you don't know one, say \"block\" and its name."

    return Instant([("unifi_list_clients", {"new_days": days})], say)


def _block(siris: "SirisAI", text: str) -> "QuickPlan | Question | None":
    from app.cortex.clarify import MOST, Option, Question
    from app.cortex.quick import QuickPlan

    m = _BLOCK.match(text)
    if m is None or set(_words(m.group("n"))) <= _NOT_A_DEVICE:
        return None
    off = m.group("how").lower() != "unblock"
    tool = "unifi_block_client" if off else "unifi_unblock_client"
    client = _client(siris, tool)
    fits = [r for r in _matching(_devices(siris, client.list_clients() if off else client.blocked_clients()), m.group("n")) if r.get("id")] if client is not None else []
    if not fits or len(fits) > MOST:
        return None
    plans = [QuickPlan(tool, {"client_id": r["id"], "name": str(r["called"])}, f"Done, {r['called']} is {'blocked' if off else 'allowed back'}.") for r in fits]
    if len(plans) == 1:
        return plans[0]
    return Question([Option(f"{r['called']}{f' ({r["ip_address"]})' if r.get('ip_address') else ''}", p.tool, p.arguments, p.reply) for r, p in zip(fits, plans, strict=True)])


# ---- the internet ----

_LINE = r"(?:the |my |our )?(?:internet|wi-?fi|nbn|connection|broadband)"
_SLOW = _rx(rf"why(?:'s| is) {_LINE} (?:so |being |running )*(?:slow|bad|terrible|laggy|dropping out|patchy)(?: (?:today|tonight|right now|lately))?|(?:is )?{_LINE}(?:'s| is| seems| feels)? (?:being |really |so |very |running |a bit )*(?:slow|laggy|terrible|patchy)(?: (?:today|tonight|right now|lately|at the moment))?")
_FAST = _rx(rf"how (?:fast|quick|slow) is {_LINE}(?: (?:at the moment|right now|now|today|lately))?|what(?:'s| is) (?:the |my |our )?(?:internet|download|connection) speed(?: like)?")
_WAS_DOWN = _rx(rf"(?:was {_LINE} (?:down|out|off|working)|(?:did|has) {_LINE} (?:go(?:ne)? (?:down|out|off)|drop(?:ped)? ?(?:out)?|been (?:down|out)))(?: at all)?(?: {_WHEN})?")
_TEST = _rx(rf"(?:(?:can you )?(?:run|do|start) (?:a |an |another )?(?:internet |wi-?fi )?speed ?test|(?:test|check|measure) {_LINE}(?: speed)?|speed ?test)(?: now)?")


def _shall_test(siris: "SirisAI") -> Any:
    from app.cortex.quick import QuickPlan

    return (lambda: ([QuickPlan("run_speed_test", {}, None)], "Shall I run a speed test? It takes about half a minute.")) if _has(siris, "run_speed_test") else None


def _slow(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        if found.get("down_now_since"):
            return "It's down at the moment, not just slow."
        parts = []
        if found.get("average_down_mbps"):
            dips = len(found.get("dips") or [])
            parts.append(f"It's averaged {found['average_down_mbps']:g} Mbps down over the last week" + (f", with {_count(dips, 'slow spell')}" if dips else ", with no slow spells"))
        parts.append(f"it dropped out {'once' if found['drops'] == 1 else str(found['drops']) + ' times'} this week" if found.get("drops") else "it hasn't dropped out this week")
        text = ", and ".join(parts)
        return text[0].upper() + text[1:] + "."

    return Instant([("internet_outages", {"days": 7})], say, offer=_shall_test(siris))


def _fast(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    offer = _shall_test(siris)
    if offer is None:
        return None

    def say(found: Any) -> str:
        if not found.get("average_down_mbps"):
            return "I haven't measured it this week."
        up = f" and {found['average_up_mbps']:g} up" if found.get("average_up_mbps") else ""
        return f"It's averaged {found['average_down_mbps']:g} Mbps down{up} over the last week ({_count(found['speed_tests'], 'test')})."

    return Instant([("internet_outages", {"days": 7})], say, offer=offer)


def _was_down(siris: "SirisAI", m: re.Match[str]) -> Instant:
    from app.cortex.everyday import _length

    start, end, words = _window(siris, m.group("when"))
    if (m.group("when") or "").lower() == "this week":
        start, words = _now(siris) - timedelta(days=7), "in the last week"
    days = max(1, (_now(siris) - start).days + 1)
    working = m.group(0).lower().rstrip("?. ").split()[-1] == "working" or " working" in m.group(0).lower()

    def say(found: Any) -> str:
        rows, zone = [], _now(siris).tzinfo
        for o in _rows(found["outages"]):
            a, b = datetime.fromisoformat(o["start"]).astimezone(zone), datetime.fromisoformat(o["end"]).astimezone(zone)
            if a < end and b > start:
                rows.append((a, b))
        now_down = f" It's down right now, since {_clock(datetime.fromisoformat(found['down_now_since']).astimezone(zone))}." if found.get("down_now_since") else ""
        if not rows:
            return (now_down.strip() if now_down else f"{'Yes, it was up the whole time' if working else 'No, it was up the whole time'}{'' if words == 'today' else ' ' + words}.")
        said = _some([f"at {_clock(a)}{'' if a.date() == _now(siris).date() or words in ('yesterday', 'last night', 'overnight') else ' ' + _day(a.date(), _now(siris).date())} for {_length((b - a).total_seconds() / 60)}" for a, b in rows], 4)
        return f"{'Not all of it' if working else 'Yes'}: it dropped out {said}.{now_down}"

    return Instant([("internet_outages", {"days": days})], say)


# ---- power ----

_POWER = r"(?:power|electricity|energy)"
_PERIOD = r"(?P<period>today|yesterday|this week|last week|this month|last month|so far (?:today|this week|this month))"
_USED = _rx(rf"how much {_POWER} (?:did|have|has) (?:we|i|the house) (?:used?|been using|gone through)(?: so far)? {_PERIOD}|how much (?:did|has) (?:our |the |my )?{_POWER} costs?(?: (?:us|me))? {_PERIOD.replace('<period>', '<period2>')}|what did (?:our |the |my )?{_POWER} cost(?: us| me)? {_PERIOD.replace('<period>', '<period4>')}|what(?:'s| is| was) (?:our|the|my) {_POWER} (?:use|usage|cost|bill) (?:for |like )?{_PERIOD.replace('<period>', '<period3>')}")
_MOST = _rx(rf"what(?:'s| is|'s been| has been)? ?(?:used|uses|costing|costs|cost|using (?=.*\b(?:today|yesterday|week|month)\b)) ?(?:me |us )?(?:the )?most(?: {_POWER}| to run| money)*(?: {_PERIOD})?|(?:which|what) (?:device|appliance|thing)s? (?:uses?|costs?) (?:the )?most(?: {_POWER}| to run)*")
_COST = _rx(r"(?:how much (?:does|is) (?:the |my |our )?(?P<n>[\w '\-]{2,40}?) (?:cost(?:ing)?)(?: (?:me|us))? to run|what does (?:the |my |our )?(?P<n2>[\w '\-]{2,40}?) cost(?: (?:me|us))? to run)(?: (?:a|per|each) month)?")
_CHEAP = _rx(rf"is {_POWER} (?:cheap|off[- ]peak|expensive)(?: (?:right now|now|at the moment))?|when(?:'s| is| does) {_POWER} (?:be |get )?(?:next )?(?:the )?(?:cheap(?:est|er)?|off[- ]peak)(?: next)?|when(?:'s| is) (?:the )?(?:next )?(?:cheap|off[- ]peak) {_POWER}")
_SOLAR = _rx(r"how much (?:solar|power|electricity)(?: power| energy)? (?:are|is) (?:we|the (?:solar )?panels?|the solar|our panels|our solar) (?:making|producing|generating)(?: (?:right now|now|at the moment))?|(?:are|is) (?:the |our )?(?:solar|solar panels|panels) (?:making|producing|generating|working)(?: (?:anything|much|power))?(?: (?:right now|now))?|what(?:'s| is| are) (?:the |our )?(?:solar|solar panels|panels) (?:making|producing|generating|doing)(?: (?:right now|now))?")
_ON_NIGHTS = _rx(r"(?:did (?:we|i) leave|do (?:we|i) leave|have (?:we|i) (?:left|been leaving)|is|are|was|were) (?:anything|something|things) (?:left |been left )?(?:on|running) (?:overnight|at night|all night)")


_WHOLE = re.compile(r"\b(?:total|whole|house|mains|grid|meter)\b", re.I)   # everything, not one device


def _kwh(value: float) -> str:
    return f"{value:.0f} kWh" if value >= 20 else f"{value:g} kWh"


def _dollars(siris: "SirisAI", value: float) -> str:
    return f"{siris.settings.energy_currency}{value:,.2f}"


def _used(siris: "SirisAI", m: re.Match[str]) -> Instant:
    period = next(v for k in ("period", "period2", "period3", "period4") if (v := m.group(k))).lower().removeprefix("so far ")

    def say(found: Any) -> str:
        if not found["kwh"]:
            return f"I have no power readings {'for ' if period not in ('today', 'yesterday') else 'from '}{period}. They come from Home Assistant's energy sensors."
        cost = f", {_dollars(siris, found['cost'])}" if found.get("cost") is not None else ""
        change = found.get("change_percent")
        before = {"yesterday": "the day before", "last week": "the week before", "last month": "the month before"}.get(period, "before")
        than = "" if change is None else f", the same as {before}" if change == 0 else f", {abs(change)}% {'more' if change > 0 else 'less'} than {before}"
        so_far = " so far" if period in ("today", "this week", "this month") else ""
        most = [f"{d['name']} ({_kwh(d['kwh'])})" for d in found["biggest"][:3] if d["kwh"] > 0 and not _WHOLE.search(d["name"])]
        text = f"{_kwh(found['kwh'])}{cost} {period}{so_far}{than}."
        if found.get("from"):
            at = datetime.fromisoformat(found["from"]).astimezone(_now(siris).tzinfo)
            text = f"{_kwh(found['kwh'])}{cost} since {_day(at.date(), _now(siris).date()).removeprefix('on ')}, {at:%-d %B}, which is as far back as the readings go."
        return text + (f" Most of it: {_join(most)}." if most else "")

    return Instant([("energy_report", {"period": period})], say)


def _most(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    period = (m.group("period") or "").lower().removeprefix("so far ")
    if not re.search(rf"\b{_POWER}\b|to run|device|appliance", m.group(0), re.I):
        return None

    def named(rows: Any, cost: str | None) -> str:
        return _some([f"{d['name']} ({_kwh(d['kwh'])}" + (f", about {_dollars(siris, d[cost])} a month" if cost and d.get(cost) else "") + ")" for d in [d for d in rows if d["kwh"] > 0 and not _WHOLE.search(d["name"])][:4]], 4)

    if period:
        def in_period(found: Any) -> str:
            said = named(found["biggest"], None)
            return f"{period[0].upper()}{period[1:]}: {said}." if said else f"No device has power readings {period}."
        return Instant([("energy_report", {"period": period})], in_period)

    def say(found: Any) -> str:
        said = named(found["devices"], "cost_month")
        return f"Over the last month: {said}." if said else "No device here reports its own power use, so I can't tell them apart."

    return Instant([("energy_by_device", {})], say)


def _cost(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    name = m.group("n") or m.group("n2")

    def say(found: Any) -> str:
        fits = _matching([{**d, "called": d["name"]} for d in _rows(found["devices"])], name)
        if len(fits) != 1:
            raise _Miss
        d = fits[0]
        month = float(d["kwh"] if d.get("kwh_month") is None else d["kwh_month"])
        return f"{d['name']} uses about {_kwh(month)} a month" + (f", which costs {_dollars(siris, d['cost_month'])}." if d.get("cost_month") is not None else ". I don't have your power price, so I can't say what that costs.")

    return Instant([("energy_by_device", {})], say) if _has(siris, "energy_by_device") else None


def _cheap(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        if not found["configured"]:
            return "I don't know when your power is cheap. Add the times in Settings, under \"When electricity is cheap\", and I'll keep track."
        if found["cheap_now"]:
            return f"Yes, it's cheap now: {_join([str(r) for r in found['reasons']])}." if not re.search("expensive", m.group(0), re.I) else f"No, it's cheap now: {_join([str(r) for r in found['reasons']])}."
        if not found.get("next_cheap_window"):
            return "It isn't cheap right now."
        at, today = datetime.fromisoformat(found["next_cheap_window"]).astimezone(_now(siris).tzinfo), _now(siris).date()
        return f"Not now. It's next cheap from {_clock(at)} {_day(at.date(), today)}."

    return Instant([("energy_status", {})], say)


def _solar(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not siris.settings.energy_solar_entity_id:
        return None

    def say(found: Any) -> str:
        watts = found.get("solar_watts")
        if watts is None:
            raise _Miss
        return "Nothing at the moment." if watts < 5 else f"{watts / 1000:.1f} kW right now." if watts >= 1000 else f"{watts:.0f} watts right now."

    return Instant([("energy_status", {})], say)


def _on_nights(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        rows = found["left_on_overnight"]
        if not rows:
            return "Nothing I can measure is regularly left on overnight." if found["sensors"]["power"] else "No device here reports its own power, so I can't tell."
        return "Left on overnight this week: " + _some([f"{d['name']} ({_count(d['nights'], 'night')}, about {d['watts']:g} watts)" for d in rows], 4) + "."

    return Instant([("energy_report", {})], say)


# ---- updates, and the NAS ----

_UPDATES = _rx(r"(?:are there )?any (?:(?:docker|container|server|app|software) )?updates?(?: (?:available|waiting|to (?:do|install)|due))?|(?:does|do) (?:anything|any (?:containers?|apps?)) need (?:updating|an update)|what (?:needs updating|(?:needs|has) an update|updates (?:are there|are available|are waiting))|(?:are|is) (?:my |the |all )*(?:containers|everything|apps) up[- ]to[- ]date")
_CURRENT = _rx(r"is (?:the |my )?(?P<n>[\w \-]{2,30}?) (?:up[- ]to[- ]date|on the latest(?: version)?|out of date)|(?:does|is there|has) (?:the |my )?(?P<n2>[\w \-]{2,30}?) (?:need|got|have) an update|is there an update for (?:the |my )?(?P<n3>[\w \-]{2,30}?)")
_UPDATE = _rx(r"(?:update|upgrade) (?:(?P<all>(?:all )?(?:of )?(?:my |the )?(?:docker )?containers|(?:everything|all of them) (?:in|on) docker)|(?:the |my )?(?P<n>[\w \-]{2,30}?)(?: container)?)(?: now)?")
_NAS = _rx(r"how much (?:disk |storage |free )*(?:space|storage|room) (?:is |do (?:i|we) have |have (?:i|we) got )?(?:there )?(?:left|free|available|remaining)? ?(?:on|in) (?:the |my |our )?(?:nas|synology)|how full (?:is|are) (?:the |my |our )?(?:nas|synology)|is (?:the |my |our )?(?:nas|synology) (?:full|nearly full|getting full|running out of (?:space|room))")
_NAS_OK = _rx(r"(?:is|are) (?:the |my |our )?(?:nas|synology)(?:'s)?(?: (?:drives?|disks?))? (?:ok(?:ay)?|healthy|alright|all right|fine|good|working)|how(?:'s| is| are) (?:the |my |our )?(?:nas|synology)(?: (?:drives?|disks?|doing|going))*")
_HOT = _rx(r"how (?:hot|warm|cool) is (?:the |my |our )?(?P<n>server|nas|synology|computer|cpu|gpu)(?: running)?|what(?:'s| is) (?:the |my )?(?P<n2>server|nas|synology|cpu|gpu)(?:'s)? temp(?:erature)?")


def _notes(found: Any) -> str:
    if not isinstance(found, dict) or "updates" not in found:
        raise _Miss
    return ""


def _updates(siris: "SirisAI", m: re.Match[str]) -> Instant:
    asked_fine = "date" in m.group(0).lower()

    def say(found: Any) -> str:
        _notes(found)
        waiting = [str(u["container"]) for u in found["updates"]]
        unsure = [k for k, why in (found.get("skipped") or {}).items() if str(why).startswith("couldn't check")]
        also = f" I couldn't check {_some(unsure, 3)}." if unsure else ""
        if not waiting:
            return f"{'Yes' if asked_fine else 'No'}, all {len(found['up_to_date'])} containers I can check are up to date.{also}" if found["up_to_date"] else f"I couldn't find any containers to check.{also}"
        how = f" Say \"update {waiting[0]}\"" + (" or \"update all containers\"" if len(waiting) > 1 else "") + " and I'll do it." if _has(siris, "docker_update_containers") else ""
        return f"{_count(len(waiting), 'container has an update', 'containers have updates')}: {_some(waiting, 8)}.{also}{how}"

    return Instant([("docker_check_updates", {})], say)


def _one_container(siris: "SirisAI", said: str) -> str | None:
    from app.cortex.everyday import _containers

    found = _containers(siris, said) if _has(siris, "docker_list_containers") else []
    return str(found[0]["names"][0]).lstrip("/") if len(found) == 1 else None


def _current(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    name = _one_container(siris, m.group("n") or m.group("n2") or m.group("n3"))
    if name is None:
        return None

    def say(found: Any) -> str:
        _notes(found)
        update = next((u for u in found["updates"] if u["container"] == name), None)
        if update is not None:
            notes = " ".join(str(update.get("notes") or "").split())
            return f"There's an update for {name}." + (f" {notes[:200].rsplit('. ', 1)[0].rstrip('.')}." if notes else "") + f" Say \"update {name}\" and I'll do it."
        if name in found["up_to_date"]:
            return f"{name} is up to date."
        why = (found.get("skipped") or {}).get(name)
        if why is None:
            raise _Miss
        return f"I can't tell for {name}: {why}."

    return Instant([("docker_check_updates", {})], say)


def _update(siris: "SirisAI", text: str) -> "QuickPlan | None":
    from app.cortex.quick import QuickPlan

    m = _UPDATE.match(text)
    if m is None or not _has(siris, "docker_update_containers"):
        return None
    name = "all" if m.group("all") else _one_container(siris, m.group("n"))
    return QuickPlan("docker_update_containers", {"containers": name}, None) if name else None


def _nas_seen(siris: "SirisAI") -> list[dict[str, Any]]:
    """4.105.2: each volume as Home Assistant's own Synology integration has it: {name, percent, used_gb, status}."""
    from app.cortex import clarify

    if getattr(siris, "_home_assistant_client", None) is None:
        return []
    states = {s["entity_id"]: s for s in clarify.states(siris)}
    out = []
    for entity, s in sorted(states.items()):
        m = re.match(r"^(sensor\..+_volume_(\d+))_volume_used$", entity)
        try:
            percent = float(s["state"]) if m else None
        except ValueError:
            continue
        if m is None or percent is None:
            continue
        space = states.get(f"{m.group(1)}_used_space") or {}
        scale = {"tb": 1000.0, "tib": 1099.5, "gb": 1.0, "gib": 1.0737, "mb": 0.001}.get(str((space.get("attributes") or {}).get("unit_of_measurement") or "").lower())
        try:
            used = float(space["state"]) * scale if scale else None
        except (KeyError, ValueError):
            used = None
        out.append({"name": f"volume {m.group(2)}", "percent": percent, "used_gb": used, "status": str((states.get(f"{m.group(1)}_status") or {}).get("state") or "").lower()})
    return out


_NAS_BLIND = "I can't see the NAS from here. Connect it in Home Assistant (Synology DSM), or add its address in SirisAI's settings."


def _nas(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _has(siris, "synology_get_status"):
        from app.cortex.everyday import _size as size

        seen = _nas_seen(siris)
        said_ = []
        for v in seen:
            where = f" on {v['name']}" if len(seen) > 1 else ""
            total = v["used_gb"] / (v["percent"] / 100) if v["used_gb"] and v["percent"] else None
            said_.append(f"about {size(total - v['used_gb'])} free of {size(total)}{where} ({v['percent']:.0f}% used)" if total else f"{v['percent']:.0f}% full{where}")
        text = _join(said_)
        return Instant([], lambda: f"{text[0].upper()}{text[1:]}." if text else _NAS_BLIND)

    def say(found: Any) -> str:
        from app.cortex.everyday import _size

        said = []
        volumes = [v for v in (found["storage"].get("volumes") or []) if (v.get("size") or {}).get("total")]
        for v in volumes[:4]:
            total, used = float(v["size"]["total"]), float(v["size"]["used"])
            name = str(v.get("id") or "").replace("_", " ")
            said.append(f"{_size((total - used) / 1e9)} free of {_size(total / 1e9)}{f' on {name}' if len(volumes) > 1 else ''} ({used / total:.0%} used)")
        if not said:
            raise _Miss
        return f"{_join(said)}."

    return Instant([("synology_get_status", {})], say)


def _nas_ok(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _has(siris, "synology_get_status"):
        seen = _nas_seen(siris)
        off = [*(f"{v['name']} says \"{v['status']}\"" for v in seen if v["status"] not in ("", "normal", "unknown", "unavailable")), *(f"{v['name']} is {v['percent']:.0f}% full" for v in seen if v["percent"] > 85)]
        return Instant([], lambda: _NAS_BLIND if not seen else f"Something needs a look: {_join(off)}." if off else "Yes, it's healthy, with room to spare.")

    def say(found: Any) -> str:
        disks = [*(found["storage"].get("volumes") or []), *(found["storage"].get("disks") or [])]
        if not disks:
            raise _Miss
        bad = [f"{d.get('name') or str(d.get('id')).replace('_', ' ')} says {d.get('status')}" for d in disks if d.get("status") and str(d["status"]).lower() not in ("normal", "healthy", "ok")]
        bad += [f"{d.get('name') or d.get('id')} {'has too many bad sectors' if d.get('bad_sectors') else 'is nearly worn out'}" for d in disks if d.get("bad_sectors") or d.get("worn_out")]
        bad += ["it's running too hot"] if (found.get("system") or {}).get("too_hot") else []
        full = [str(v.get("id") or "").replace("_", " ") for v in found["storage"].get("volumes") or [] if (v.get("size") or {}).get("total") and float(v["size"]["used"]) / float(v["size"]["total"]) > 0.9]
        failed = [str(t.get("name")) for t in found.get("backup_tasks") or [] if str(t.get("last_bkp_result") or "").lower() in ("error", "failed", "fail")]
        wrong = [*bad, *(f"{v} is over 90% full" for v in full), *(f"the backup {t} failed last time" for t in failed)]
        return f"Something needs a look: {_join(wrong)}." if wrong else f"Yes, it's healthy: {_count(len(found['storage'].get('disks') or []), 'drive')} fine, and room to spare."

    return Instant([("synology_get_status", {})], say)


def _hot(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    what = (m.group("n") or m.group("n2")).lower()
    if what == "gpu":
        return None
    if what in ("nas", "synology"):
        def nas(found: Any) -> str:
            return f"The NAS is {float(found['system']['temperature']):.0f}°."
        return Instant([("synology_get_status", {})], nas) if _has(siris, "synology_get_status") else None

    def say(found: Any) -> str:
        temps = {str(k): float(v) for k, v in found["temperatures_celsius"].items() if v}
        cpu = [v for k, v in temps.items() if re.search(r"core|cpu|k10|tctl|package|x86", k, re.I)] or list(temps.values())
        if not cpu:
            return "The server isn't telling me its temperature."
        return f"The processor is {max(cpu):.0f}°" + (", which is hot." if max(cpu) >= 85 else ", which is fine.")

    return Instant([("system_info", {})], say)


def command(siris: "SirisAI", text: str) -> "QuickPlan | Question | None":
    """Blocking a device, updating a container and testing the speed, for app/cortex/quick.py."""
    from app.cortex.quick import QuickPlan

    if _TEST.match(text) and _has(siris, "run_speed_test"):
        return QuickPlan("run_speed_test", {}, None)
    return _block(siris, text) or _update(siris, text)


SHAPES = [("at the door", _AT_DOOR, _at_door), ("who came", _CAME, _came), ("last came", _LAST_CAME, _last_came), ("post", _POST, _post), ("cameras saw", _SAW, _saw), ("passed", _CAR, _passed),
          ("new devices", _STRANGE, _strange), ("on wifi", _WHO_ON, _who_on), ("is on wifi", _IS_ON, _is_on),
          ("slow", _SLOW, _slow), ("fast", _FAST, _fast), ("was down", _WAS_DOWN, _was_down),
          ("power used", _USED, _used), ("most power", _MOST, _most), ("cost to run", _COST, _cost), ("cheap power", _CHEAP, _cheap), ("solar", _SOLAR, _solar), ("left on nights", _ON_NIGHTS, _on_nights),
          ("updates", _UPDATES, _updates), ("up to date", _CURRENT, _current), ("nas space", _NAS, _nas), ("nas ok", _NAS_OK, _nas_ok), ("how hot", _HOT, _hot),
          ("look", _LOOK, _shown), ("is there", _IS_THERE, _is_there)]

__all__ = ["SHAPES", "command"]
