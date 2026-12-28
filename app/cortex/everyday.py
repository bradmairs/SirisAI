"""More of what gets said around the house, without the model (4.96.0).

"Is milk on the shopping list?", "we're out of milk", "take 5 minutes off the timer", "is Plex running?", "is the washing
done?", "where did I put the passport?", "I'm cold", "I'm home". Found by saying 160 everyday sentences to SirisAI and
seeing which ones were left to the model, which is slower and makes more mistakes. As everywhere here: when any part of
a sentence isn't understood, the whole of it goes to the model.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _clock, _count, _day, _join, _Miss, _now, _rows, _rx, _some

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.later import Several
    from app.cortex.quick import QuickPlan


def _states(siris: "SirisAI") -> list[dict[str, Any]]:
    from app.cortex import clarify

    return [s for s in clarify.states(siris) if s.get("state") not in ("unavailable", "unknown")]


def _number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _length(minutes: float) -> str:
    from app.cortex import jot

    return jot.spoken(timedelta(minutes=max(1, round(minutes))))


# ---- lists ----

_ON_IT = _rx(r"(?:is|are|have (?:we|i) (?:got|put|added)|did (?:we|i) (?:put|add)|do (?:we|i) have) (?:there )?(?:any |the |some )?(?P<item>[\w' \-]+?) (?:already )?(?:on|to) (?:the |my |our )(?:(?P<name>[\w' \-]+?) )?list(?: already)?")
_OUT_OF = re.compile(r"^(?:we're|we are|i'm|i am|we've|we have|i've) (?:(?:all |nearly |almost |just )?(?:out of|run out of|running (?:out of|low on)|low on)) (?:the |any )?(?P<item>[\w' \-]+?)$|"
                     r"^(?:we|i) need (?:(?:to (?:buy|get|pick up) )(?:some more|more|some)|some more|more) (?P<item2>[\w' \-]+?)$|^(?:we|i) need to (?:buy|pick up) (?P<item3>[\w' \-]+?)$", re.I)
_NOT_BOUGHT = frozenset("time help sleep space room money ideas idea patience options breath luck energy rest exercise light lights heat air fresh storage memory info information advice context it that this them one petrol fuel battery".split())


def _on_it(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import jot

    where, wanted = jot.the_list(siris, m.group("name")), m.group("item").lower()
    if where is None or wanted in ("anything", "it", "what", "something"):
        return None

    def say(found: Any) -> str:
        rows = _rows(found)
        if len(rows) != 1 or rows[0].get("error"):
            raise _Miss
        names = [str(i.get("summary") or i.get("item") or "") if isinstance(i, dict) else str(i) for i in rows[0].get("items") or []]
        stems = {w.rstrip("s") for w in wanted.split()}
        hits = [n for n in names if stems <= {w.rstrip("s") for w in re.findall(r"[\w']+", n.lower())}]
        return f"Yes: {_some(hits)}." if hits else f"No, {wanted} {'aren' if wanted.endswith('s') and not wanted.endswith('ss') else 'isn'}'t on {jot._on_list(where[1])}."  # noqa: SLF001

    return Instant([("home_assistant_get_todo_items", {"list_name": where[0]})], say)


def _run_out(siris: "SirisAI", text: str) -> "Several | QuickPlan | None":
    """"We're out of milk" puts it on the shopping list."""
    from app.cortex import jot

    m = _OUT_OF.match(text)
    item = next(g for g in m.groups() if g) if m else ""
    if not item or len(item.split()) > 5 or set(item.lower().split()) & _NOT_BOUGHT or jot.the_list(siris, "shopping") is None:
        return None
    return jot._add(siris, f"add {item} to the shopping list")  # noqa: SLF001


_BOUGHT = re.compile(r"^(?:i(?:'ve| have)?|we(?:'ve| have)?) (?:just |already )?(?:bought|got|picked up|grabbed) (?P<what>.+?)(?: (?:from|at) the (?:shops?|supermarket|store))?$", re.I)
_BOUGHT_ALL = re.compile(r"^(?:(?:i|we)(?:'ve| have)? )?(?:just )?(?:bought|got|picked up) (?:everything|it all|all of it)(?: (?:on|from|off) (?:the|my|our) (?:shopping )?list)?$|^(?:the )?shopping(?:'s| is) (?:all )?done$|^(?:i(?:'ve| have)?|we(?:'ve| have)?) (?:done|did|finished) the shopping$", re.I)


def _bought(siris: "SirisAI", text: str) -> "Several | QuickPlan | None":
    """4.111.0: "I got the milk and eggs" ticks them off, but only when every one of them is on the shopping list."""
    from app.cortex import jot
    from app.cortex.later import Several
    from app.cortex.quick import QuickPlan

    everything, m = _BOUGHT_ALL.match(text), _BOUGHT.match(text)
    client = getattr(siris, "_home_assistant_client", None)
    where = jot.the_list(siris, "shopping") if everything or m else None
    if where is None or client is None or siris.tools.get("home_assistant_complete_todo_item") is None:
        return None
    waiting = [str(i.get("summary") or "") for i in client.get_todo_items(where[0]) if i.get("status") != "completed" and i.get("summary")]
    if everything:
        items = waiting
    else:
        def bare(word: str) -> str:
            return re.sub(r"^(?:the|some|more|a|an|my|our) ", "", word.strip().lower()).rstrip("s")

        said = [bare(w) for w in re.split(r",? and |, ", m.group("what") if m else "") if w.strip()]
        found = [[i for i in waiting if bare(i) == w] or [i for i in waiting if w in {bare(x) for x in i.split()}] for w in said]
        if not said or any(len(f) != 1 for f in found):
            return None
        items = list(dict.fromkeys(f[0] for f in found))
    if not items or len(items) > 25:
        return None
    left = len(waiting) - len(items)
    rest = f" {left} left on the list." if left else " That's everything on the list."
    steps = [QuickPlan("home_assistant_complete_todo_item", {"item": i, "list_name": where[0]}, None) for i in items]
    return Several(steps, reply=f"Ticked off {', '.join(items[:-1]) + ' and ' + items[-1] if len(items) > 1 else items[0]}.{rest}")


# ---- timers and alarms ----

_LENGTH = r"(?:\d{1,3}|an?|half an) ?-?(?:seconds?|secs?|minutes?|mins?|hours?|hrs?)"
_LESS_TIME = re.compile(rf"^(?:take|knock|remove) (?P<len>{_LENGTH}) (?:off|from) (?:the |my )?(?:(?P<what>[\w' ]+?) )?timer$", re.I)
_ALARM = _rx(r"(?:(?:when|what time)(?:'s| is)|how long (?:until|till|before)) (?:my |the )?(?:next )?alarm(?: set(?: for)?)?|(?:do i have|have i got|is there|did i set) an alarm(?: set)?(?: for (?:tomorrow|the morning))?|what (?:time )?(?:have i set (?:my |the )?alarm for|am i (?:getting|waking) up)")


def _less_time(siris: "SirisAI", text: str) -> "QuickPlan | None":
    """"Take 5 minutes off the pasta timer" (adding is app/cortex/change.py's)."""
    from app.cortex import jot
    from app.cortex.quick import QuickPlan

    m = _LESS_TIME.match(text)
    if m is None or siris.tools.get("change_reminder") is None:
        return None
    span, what = jot.length(m.group("len")), m.group("what") or ""
    now = datetime.now(UTC)
    running = [r for r in siris.reminders.list_pending() if jot._is_timer(r) and jot._due(r) > now]  # noqa: SLF001
    rows = jot._named(running, what) if what else running  # noqa: SLF001
    if span is None or len(rows) != 1:
        return None
    due = jot._due(rows[0]) - span  # noqa: SLF001
    if due <= now + timedelta(seconds=5):
        return None
    name = re.sub(r"\s*timer(?: finished| done| is up)?\W*$", "", str(rows[0]["message"]), flags=re.I).strip().lower()
    return QuickPlan("change_reminder", {"reminder_id": rows[0]["id"], "at": due.isoformat(timespec="seconds")}, f"Okay, {jot.spoken(due - now)} left{f' on the {name} timer' if name else ''}.")


def _alarm(siris: "SirisAI", m: re.Match[str]) -> Instant:
    from app.cortex import dated, jot, later

    def say(found: Any) -> str:
        now = _now(siris)
        mine = [r for r in _rows(found) if r.get("message") in dated.ALARMS]
        if not mine:
            return "You haven't set one with me. I can't see your phone's own alarms."
        times = [later.said_when(jot._due(r), now.astimezone(UTC), now.tzinfo).removeprefix("at ") + (f", {r['repeats']}" if r.get("repeats") else "") for r in mine[:4]]  # noqa: SLF001
        return f"Your alarm's set for {_join(times)}."

    return Instant([("list_reminders", {"only_here": True})], say)


# ---- again ----

_AGAIN = re.compile(r"^(?:do (?:that|it|the same)(?: thing)? again|again|(?:and )?once more|one more time|same again|and again)$", re.I)
_AGAIN_TOOLS = {"home_assistant_media_control", "run_scene", "home_assistant_call_service", "set_reminder"}


def again(siris: "SirisAI", text: str, conversation_id: str | None) -> str | None:
    """"Again" straight after something was done is what was said then: the next song, a bit brighter still."""
    from app.cortex import spoken

    if not _AGAIN.match(text) or not conversation_id:
        return None
    now, did = datetime.now(UTC), False
    messages = siris.conversation.get_messages(conversation_id)[-20:]
    if messages and messages[-1]["role"] == "user":
        messages = messages[:-1]
    for m in reversed(messages):
        at = datetime.fromisoformat(m["created_at"])
        if now - (at if at.tzinfo else at.replace(tzinfo=UTC)) > spoken.STILL_IT:
            return None
        if m["role"] == "tool":
            did = did or m.get("tool_name") in _AGAIN_TOOLS
        elif m["role"] == "user":
            said = " ".join(str(m["content"]).split())
            if not did:
                return None
            if not _AGAIN.match(spoken.tidy(said)):
                return said
            did = False
    return None


# ---- the servers and the internet ----

_RUNNING = _rx(r"(?:is|are) (?:the |my )?(?P<name>[\w .+\-]+?)(?: container| server)? (?:running|up|down|working|online|offline|stopped)(?: (?:ok|okay|properly|right now|now|again|yet))?")
_RESTART = re.compile(r"^(?:restart|reboot|bounce) (?:the |my )?(?P<name>[\w .+\-]+?)(?: container| server| service)?$", re.I)
_SPACE = _rx(r"how much (?:disk |storage |free |hard drive )*(?:space|storage) (?:is |do (?:i|we) have |have (?:i|we) got )?(?:there )?(?:left|free|available|remaining)?(?: (?:on|in) (?:the |my )?(?:server|disks?|drives?))?|"
             r"(?:is|are) (?:the |my )?(?:server|disks?|drives?|storage)(?:'s)?(?: disks?| drives?)? (?:full|nearly full|running out(?: of space)?|getting full)|how full (?:is|are) (?:the |my )?(?:server|disks?|drives?|storage)")
_NET = _rx(r"how(?:'s| is) (?:the |my |our )?(?:internet|wi-?fi|nbn|connection|network)(?: (?:going|doing|looking|today|now|right now))*|is (?:the |my |our )?(?:internet|wi-?fi|nbn|connection|network) (?:working|up|down|ok(?:ay)?|on|back|out|back up)(?: (?:ok|okay|now|right now|again|yet))?|(?:has|did) (?:the |my )?(?:internet|nbn|connection) (?:been |go(?:ne)? |drop(?:ped)? ?)(?:down|out|off)?(?: (?:today|lately|last night|overnight))?")
_SPEED = _rx(r"how (?:fast|quick|slow) is (?:the |my |our )?(?:internet|wi-?fi|nbn|connection)(?: (?:at the moment|right now|now|today|lately))?|what(?:'s| is) (?:the |my |our )?(?:internet|download|connection) speed(?: like)?")
_BACKUPS = _rx(r"(?:did|have|has|are|is|do) (?:the |my |our |all )*(?:server |nightly |last )?backups? (?:run|work|working|done|ok(?:ay)?|finish|finished|been running|happen|current|up to date)(?: (?:last night|today|overnight|ok(?:ay)?|properly))?|"
               r"when (?:was|did) (?:the |my |our )?(?:last |latest |most recent |server )*backups?(?: (?:last )?(?:run|happen|finish))?")


_NOT_A_CONTAINER = frozenset("server servers nas computer pc router modem internet wifi machine house everything it that this siris sirisai home network phone tv".split())
_DOWN = re.compile(r"\b(?:down|offline|stopped|out|dropped|drop|gone|go)\b", re.I)


def _containers(siris: "SirisAI", name: str) -> list[dict[str, Any]]:
    """The container of that name, or the ones with all its words: "home assistant" is home-assistant."""
    client = getattr(siris.tools.get("docker_list_containers"), "_client", None)
    words = re.findall(r"[a-z0-9]+", name.lower())
    if client is None or not words or set(words) <= _NOT_A_CONTAINER:
        return []
    rows = [(c, [re.findall(r"[a-z0-9]+", str(n).lower()) for n in c.get("names") or []]) for c in client.list_containers(all_containers=True)]
    return [c for c, names in rows if "".join(words) in ["".join(n) for n in names]] or [c for c, names in rows if any(set(words) <= set(n) for n in names)]


def _running(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if (machine := _machine(siris, m.group("name"))) is not None:
        return machine
    found = _containers(siris, m.group("name")) if siris.tools.get("docker_list_containers") is not None else []
    if len(found) != 1:
        return None
    name = str(found[0]["names"][0]).lstrip("/")
    asked_down = bool(re.search(r"\b(?:down|offline|stopped)\b", m.group(0)[m.end("name") - m.start():], re.I))

    def say(rows: Any) -> str:
        row = next(c for c in _rows(rows) if name in [str(n).lstrip("/") for n in c.get("names") or []])
        status = str(row.get("status") or "")
        since = re.match(r"Up (.+?)(?: \((.+)\))?$", status)
        if row.get("state") != "running":
            return f"{'Yes' if asked_down else 'No'}, {name} is {row.get('state')}{f' ({status.lower()})' if status and str(row.get('state')) not in status.lower() else ''}."
        if since and since.group(2) == "unhealthy":
            return f"It's running, but its own health check is failing: {name} has been up {since.group(1).lower()}."
        return f"{'No' if asked_down else 'Yes'}, {name} is running{f' and has been up {since.group(1).lower()}' if since else ''}."

    return Instant([("docker_list_containers", {})], say)


_HOW_IS = _rx(r"how(?:'s| is) (?:the )?(?P<name>[\w.+\-]+)(?: container)?(?: (?:going|doing|running))?")


def _how_is(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"How's Sonarr?" (4.118.0), when there's a container called that."""
    found = _running(siris, m) if _containers(siris, m.group("name")) else None
    if found is None:
        return None
    said = found.say

    def say(*results: Any) -> str:
        text = str(said(*results)).removeprefix("Yes, ").removeprefix("No, ")
        return text[:1].upper() + text[1:]

    return Instant(found.calls, say)


def _restart(siris: "SirisAI", text: str) -> "QuickPlan | None":
    """"Restart Plex": the right container is named in the question; it still waits for your OK."""
    from app.cortex.quick import QuickPlan

    m = _RESTART.match(text)
    if m is None or siris.tools.get("docker_restart_container") is None:
        return None
    found = _containers(siris, m.group("name"))
    if len(found) != 1:
        return None
    name = str(found[0]["names"][0]).lstrip("/")
    return QuickPlan("docker_restart_container", {"container": name}, f"Done, {name} has restarted.")


def _size(gb: float) -> str:
    return f"{gb / 1000:.1f} TB" if gb >= 1000 else f"{gb:.0f} GB"


def _space(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        disks = [(path, d) for path, d in found["disk"].items() if isinstance(d, dict) and d.get("total_gb")]
        if not disks:
            raise _Miss

        parts = [f"{_size(d['total_gb'] - d['used_gb'])} free of {_size(d['total_gb'])}{'' if len(disks) == 1 else f' on {path}'} ({d['percent_used']:g}% used)" for path, d in disks[:5]]
        return f"{_join(parts)}."

    return Instant([("system_info", {})], say)


def _net(siris: "SirisAI", m: re.Match[str]) -> Instant:
    asked_down = bool(_DOWN.search(m.group(0)))
    how = m.group(0).lower().lstrip().startswith("how")   # 4.118.0

    def say(found: Any) -> str:
        if how and not found.get("down_now_since") and not found["drops"]:
            return "It's working, and it hasn't dropped out in the last day."
        if how and found.get("down_now_since"):
            return f"It's down, since {_clock(datetime.fromisoformat(found['down_now_since']).astimezone(_now(siris).tzinfo))}."
        if found.get("down_now_since"):
            return f"{'Yes' if asked_down else 'No'}, it's been down since {_clock(datetime.fromisoformat(found['down_now_since']).astimezone(_now(siris).tzinfo))}."
        if not found["drops"]:
            return "No, it hasn't dropped out in the last day." if asked_down else "Yes, and it hasn't dropped out in the last day."
        return f"It's working now. It dropped out {'once' if found['drops'] == 1 else 'twice' if found['drops'] == 2 else str(found['drops']) + ' times'} in the last day, for {_length(found['minutes_down'])} in all."

    return Instant([("internet_outages", {"days": 1})], say)


def _speed(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        if not found.get("average_down_mbps"):
            raise _Miss
        up = f" and {found['average_up_mbps']:g} up" if found.get("average_up_mbps") else ""
        return f"It's averaged {found['average_down_mbps']:g} Mbps down{up} over the last week ({_count(found['speed_tests'], 'test')})."

    return Instant([("internet_outages", {"days": 7})], say)


def _backups(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        if not isinstance(found, dict) or not found or not all(isinstance(r, dict) for r in found.values()):
            raise _Miss
        most = siris.settings.server_backup_max_age_hours or 48
        bad = [f"{name} couldn't be checked ({str(r['error'])[:80]})" if r.get("error") else f"{name} is {_length(r['hours_old'] * 60) if r['hours_old'] < 48 else str(round(r['hours_old'] / 24)) + ' days'} old"
               for name, r in found.items() if r.get("error") or r["hours_old"] > most]
        if bad:
            return f"Not all of them: {_join(bad)}."
        oldest = max(r["hours_old"] for r in found.values())
        return f"Yes, {'it is' if len(found) == 1 else f'all {len(found)} are'} up to date. The {'last one was' if len(found) == 1 else 'oldest is from'} {_length(oldest * 60)} ago."

    return Instant([("server_backups_check", {})], say)


# ---- machines ----

_FINISHED = _rx(r"(?:is|has) (?:the |my )?(?P<name>[\w ]+?) (?:done|finished|ready|still (?:going|running|on)|going|stopped)(?: yet)?")
_HOW_LONG = _rx(r"how (?:long|much longer)(?: is)?(?: left)?(?: (?:until|till|before|on|for|is|does))? (?:the |my )?(?P<name>[\w ]+?)(?: (?:finishes|is (?:done|finished|ready)|have left|has left|got left|have to go|to go|left|going to (?:take|be)))?")


def _machine(siris: "SirisAI", name: str, long: bool = False) -> Instant | None:
    """A washing machine, dryer or dishwasher, by its own status or its smart plug."""
    from app.cortex import whenever

    states = _states(siris)
    said = re.sub(r"^(?:washing|laundry)$", "washing machine", name.strip().lower())
    known = whenever._done_test(f"the {said} finishes", states)  # noqa: SLF001
    if known is None or siris.tools.get("home_assistant_get_state") is None:
        return None
    test = known[0]
    entity = test["entities"][0]
    left = _time_left(siris, said, states)

    def say(now: Any) -> str:
        if "is" in test:
            going, how = str(now["state"]).lower() not in {str(s).lower() for s in test["is"]}, f" ({str(now['state']).replace('_', ' ').lower()})"
        else:
            watts = _number(now["state"])
            if watts is None:
                raise _Miss
            going, how = watts >= test["below"], ""
        if not going:
            return f"The {said} isn't running: it's finished, or hasn't been started."
        return f"The {said} is still going{how}" + (f", with {_length(left)} left." if left else ", but I can't see how long it has left." if long else ".")

    return Instant([("home_assistant_get_state", {"entity_id": entity})], say)


def _time_left(siris: "SirisAI", name: str, states: list[dict[str, Any]]) -> float | None:
    """Minutes left, from the machine's own sensor for it."""
    from app.cortex import clarify

    for s in clarify.matching([s for s in states if re.search(r"remain|time_left|completion|finish_time|end_time|finishes", s["entity_id"])], name, ("sensor",)):
        more = s.get("attributes") or {}
        if more.get("device_class") == "timestamp" or "T" in str(s["state"]):
            try:
                at = datetime.fromisoformat(str(s["state"]).replace("Z", "+00:00"))
            except ValueError:
                continue
            minutes = (at - datetime.now(UTC)).total_seconds() / 60 if at.tzinfo else 0
        else:
            n = _number(s["state"])
            if n is None:
                continue
            minutes = n * {"h": 60, "s": 1 / 60, "min": 1}.get(str(more.get("unit_of_measurement") or "min"), 1)
        if 0 < minutes < 24 * 60:
            return minutes
    return None


def _how_long(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    return _machine(siris, m.group("name"), long=True)


# ---- power ----

_POWER = _rx(r"how much (?:power|electricity|energy) (?:are we|am i|is the house|is being) (?:using|used|drawing)(?: (?:right now|now|at the moment))?|what(?:'s| is) (?:using|drawing) (?:the most |so much |all the )?(?:power|electricity|energy)(?: (?:right now|now|at the moment))?|what(?:'s| is) (?:our|my|the) (?:power|electricity) (?:usage|use)(?: (?:right now|now|at the moment))?")


def _power(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.hub import compose

    use = compose.energy_usage(siris)
    if not use.configured or (use.house_watts is None and not use.power):
        return None

    def said(watts: float) -> str:
        return f"{watts / 1000:.1f} kW" if watts >= 1000 else f"{watts:.0f} W"

    house = siris.settings.energy_grid_entity_id
    most = [p for p in use.power if p.watts >= 5 and p.entity_id != house and not re.search(r"\b(?:solar|total|house|home|grid|mains|phase|export|battery)\b", p.name, re.I)][:3]
    top = _join([f"the {re.sub(r' (?:power|watts|consumption|current)$', '', p.name, flags=re.I)} ({said(p.watts)})" for p in most])
    if use.house_watts is None:
        return Instant([], lambda: f"I can't see the whole house, but the most is {top}.") if most else None
    lead = f"The house is using {said(use.house_watts)}" if use.house_watts >= 0 else f"You're sending {said(-use.house_watts)} back to the grid"
    solar = f", with {said(use.solar_watts)} from the solar" if use.solar_watts else ""
    return Instant([], lambda: f"{lead}{solar}.{f' The most is {top}.' if most else ''}")


# ---- where things are ----

_PLACE = r"(?:in|on|under|behind|beside|next to|inside|above|below|near|at|with|by)"
_KEEP_NOTE = re.compile(rf"^(?:remember|note(?: down)?|make a note|don't forget|keep in mind)(?: that)? (?:(?P<whose>the|my|our) )?(?P<what>[\w' \-]+?) (?P<be>is|are|lives?) (?P<where>{_PLACE} .+)$|"
                        rf"^(?:(?:remember|note)(?: that)? )?(?:i|we)(?:'ve|'ve just| just)? (?:put|left|hid|stored|kept|stashed) (?P<whose2>the|my|our) (?P<what2>[\w' \-]+?) (?P<where2>{_PLACE} .+)$", re.I)
# 4.127.0: said by itself, only for somewhere things are kept: "the kids are in the garden" isn't worth remembering.
_KEPT_IN = re.compile(r"^(?P<whose>the|my|our) (?P<what>(?!kids?\b|children\b|dogs?\b|cats?\b|cars?\b|light|washing\b|laundry\b|food\b|dinner\b)[\w' \-]{3,40}?) (?P<be>is|are|lives?) (?:kept |stored )?"
                      r"(?P<where>(?:in|on|under|behind|inside|at the back of) (?:the |my |our |a )?(?:[\w'\-]+ ){0,3}(?:drawers?|cupboards?|shelf|shelves|box|cabinet|wardrobe|safe|shed|toolbox|closet|tub|basket|bookcase|suitcase))$", re.I)
_WHERE = _rx(r"where(?:'s| is| are|'re| did (?:i|we) (?:put|leave|hide|store|stash)| do (?:i|we) keep| have (?:i|we) (?:put|left)) (?:the |my |our )(?P<name>[\w' \-]+?)(?: kept| again| now)?")


def _keep_note(siris: "SirisAI", text: str) -> "QuickPlan | None":
    from app.cortex.quick import QuickPlan

    m = _KEEP_NOTE.match(text) or _KEPT_IN.match(text)
    if m is None or siris.tools.get("remember") is None:
        return None
    what, where, whose = *(str(m.group(k) or m.groupdict().get(f"{k}2") or "").strip() for k in ("what", "where")), str(m.group("whose") or m.groupdict().get("whose2") or "").lower()
    if re.search(r"\b(?:birthday|appointment|meeting|flight|party|password|pin|code)\b", f"{what} {where}", re.I) or re.search(r"\bat \d|\bon (?:the \d|\w+day\b)", where, re.I):
        return None   # a date, or a secret
    be = (m.group("be") or ("are" if what.endswith("s") and not what.endswith("ss") else "is")).lower()
    lead = f"{whose} {what}".strip()
    yours = re.sub(r"\bmy\b", "your", f"{lead} {be} {where}", flags=re.I)
    return QuickPlan("remember", {"content": f"{lead[0].upper()}{lead[1:]} {be} {where}"}, f"Okay, I'll remember {yours}.")


def _where(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"Where's my passport?" from what it was told. With nothing remembered it's the model's: it may be a parcel or a place."""
    wanted = {w.rstrip("s") for w in re.findall(r"[\w']+", m.group("name").lower())}
    if siris.tools.get("recall") is None or not wanted:
        return None

    def fits(rows: list[dict[str, Any]]) -> list[str]:
        out = []
        for r in rows:
            said = re.match(rf"^(?P<what>.+?) (?:is|are|lives?)(?: parked| kept| stored| hidden)? {_PLACE} .+$", str(r.get("content") or ""), re.I)
            if said and wanted <= {w.rstrip("s") for w in re.findall(r"[\w']+", said.group("what").lower())}:
                out.append(str(r["content"]))
        return out

    known = fits(siris.memory.list_all())   # newest first
    from app.cortex import around   # 4.98.0: "where's my drill?" "Sam has it."

    if (out := around._who_has(siris, m_) if (m_ := around._WHO_HAS.match(f"who has my {m.group('name')}")) else None) is not None:  # noqa: SLF001
        return out
    if not known:
        return None
    text = re.sub(r"\bmy\b", "your", known[0].rstrip(". "), flags=re.I)
    return Instant([("recall", {"query": m.group("name")})], lambda _found: f"{text[0].upper()}{text[1:]}.")


# ---- people ----

_BIRTHDAY = _rx(r"(?:when|what day)(?:'s| is) (?P<name>[a-z][a-z'\-]+?)(?:'s|s') birthday|(?P<next>whose birthday(?:'s| is) (?:next|coming up)|when(?:'s| is) the next birthday|(?:are there )?any birthdays (?:coming up|soon|this (?:week|month)))")


def _birthday(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        today = _now(siris).date()
        people = [p for p in _rows(found) if p.get("days_to_birthday") is not None]
        if m.group("name"):
            people = [p for p in people if m.group("name").lower() in str(p["name"]).lower().split()]
            if len(people) != 1:
                raise _Miss   # it may be in the calendar
        if not people:
            return "I don't know of any birthdays yet. Tell me one: \"Sam's birthday is 14 March\"."
        parts = []
        for p in sorted(people, key=lambda p: p["days_to_birthday"])[:1 if m.group("name") or "any" not in m.group(0).lower() else 3]:
            on = today + timedelta(days=int(p["days_to_birthday"]))
            gap = int(p["days_to_birthday"])
            parts.append(f"{p['name']}'s birthday is {_day(on, today)}" + (f", in {gap} days" if gap > 7 else ""))
        return f"{'; '.join(parts)}."

    return Instant([("people_upcoming", {})], say)


# ---- days and weather ----

_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
_WHAT_DAY = _rx(rf"what day(?: of the week)?(?: is(?: it)?|'s| does| will)?(?: on)? (?:the )?(?:(?P<d>\d{{1,2}})(?:st|nd|rd|th)?(?: (?:of )?(?P<mon>{'|'.join(_MONTHS)}))?|(?P<mon2>{'|'.join(_MONTHS)}) (?:the )?(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?)(?: (?:fall on|be|on))?")
_OUTSIDE = _rx(r"(?:is it|how) (?P<how>cold|hot|warm|cool|chilly|freezing|raining|windy|humid|wet|nice)(?: is it)?(?: (?:outside|out|out there|at the moment|right now|now|today))*")


def _what_day(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    today = _now(siris).date()
    d, mon = int(m.group("d") or m.group("d2")), (m.group("mon") or m.group("mon2") or "").lower()
    year, month = today.year, _MONTHS.index(mon) + 1 if mon else today.month
    for _ in range(12 if not mon else 5):   # the next one there is: "the 31st" in a month without one
        try:
            on = date(year, month, d)
        except ValueError:
            on = None
        if on and on >= today:
            return Instant([], lambda: f"{on:%-d %B}{'' if on.year == today.year else f' {on.year}'} is a {on:%A}.")
        if mon:
            year += 1
        else:
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return None


def _outside(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    how = m.group("how").lower()
    if not re.search(r"\b(?:out|outside|raining|windy)\b", m.group(0), re.I):
        return None   # "is it cold?" may be about in here

    def say(now: Any) -> str:
        temp = _number(now.get("temperature_c"))
        sky = str(now.get("conditions") or "").lower()
        if how in ("raining", "wet"):
            wet = _number(now.get("precipitation_mm"))
            if wet is None and not sky:
                raise _Miss
            is_wet = bool(wet) or bool(re.search(r"rain|drizzle|shower|storm", sky))
            return f"{'Yes' if is_wet else 'No'}{f', {sky}' if sky else ''}{f', and {temp:.0f} °C' if temp is not None else ''}."
        if how in ("windy", "humid"):
            value = _number(now.get("wind_speed_kmh" if how == "windy" else "humidity_percent"))
            if value is None:
                raise _Miss
            said = f"the wind is {value:.0f} km/h" if how == "windy" else f"{value:.0f}% humidity"
            if m.group(0).lower().lstrip().startswith("how"):   # 4.108.0: "how windy is it?" isn't a yes or no
                return f"{said[0].upper()}{said[1:]}."
            return f"{'Yes' if value >= (30 if how == 'windy' else 70) else 'Not really'}: {said}."
        if temp is None:
            raise _Miss
        yes = {"cold": temp < 14, "chilly": temp < 16, "cool": temp < 19, "freezing": temp < 5, "hot": temp >= 28, "warm": temp >= 22, "nice": 18 <= temp <= 28}.get(how)
        lead = "" if m.group(0).lower().lstrip().startswith("how") else "Yes: " if yes else "Not really: "
        return f"{lead}{'It' if not lead else 'it'}'s {temp:.0f} °C{f' and {sky}' if sky else ''}."

    return Instant([("weather_current", {})], say)


_LINE = r"(?:the |my |our )?(?:internet|wi-?fi|nbn|connection|network)"
_SAME = [(re.compile(shape, re.I), plain) for shape, plain in (
    (r"^what(?:'s| is) my recovery(?: (?:score|today|like))*$|^how(?:'s| is) my recovery(?: today)?$|^how recovered am i$", "what's my readiness"),
    # 4.121.0, from here to the servers
    (r"^(?:what did (?:i|we) (?:do|get (?:done|up to)|get up to|accomplish|achieve)|what have i (?:got done|achieved|accomplished|been up to)) (?P<d>today|this week)$", "how was {d}"),
    (r"^(?:(?:can you |help me )?plan my day|what do i do today|what(?:'s| is) (?:first|important|on my list)(?: today)?|where (?:do|should) i start(?: today)?)$", "what do i need to do today"),
    (r"^(?:can you |help me )?plan my day(?: for)? tomorrow$", "what do i need to do tomorrow"),
    (r"^what(?:'s| have i got| do i have| is)(?: got)? (?:scheduled|booked(?: in)?)$|^(?:is |do i have |have i got )?anything (?:scheduled|booked(?: in)?|coming up)$", "what's coming up"),
    (r"^(?:read|show|check|list)(?: me)?(?: out)? my (?:new |unread |latest |recent )*(?:emails|messages|mail)$", "any new emails"),
    (r"^(?:(?:do i have|have i got|are there) )?any(?:thing)? important (?:in my (?:inbox|emails?)|(?:emails?|mail)(?: today)?)$|^(?:my |the )?important emails$", "any important emails"),
    (r"^what (?:did|have|do) (?:i|we) (?:spend|spent)(?: (?:it|(?:all )?(?:my|the|our) money|money))?(?: (?P<d>this month|last month|this week|last week|this year))? on$|^what (?:did|have|do) (?:i|we) (?:spend|spent) (?:it|(?:all )?(?:my|the|our) money|money) on(?: (?P<d2>this month|last month|this week|last week|this year))?$",
     "what's my biggest expense {d}"),
    (r"^(?:and )?what day (?:is it|will it be|is) (?:on )?(?P<d>tomorrow|today)$", "what day is {d}"),
    (r"^(?:who(?:'s| is) it by|who(?:'s| is) (?:singing|the (?:singer|artist|band))|who wrote this(?: song)?)$", "who sings this"),
    (r"^(?:what|which) containers (?:are|have i got|do i have)(?: (?:running|up|on))?$|^(?:list|show)(?: me)? (?:my |the |all )*(?:running )?containers$", "which containers are running"),
    (r"^(?:how many |my |what(?:'s| are| is) my )?steps(?: so far)? (?P<d>today|yesterday)$", "how many steps have i done {d}"),
    # 4.118.0, from here to the watching
    (rf"^(?:any|(?:were|are|have) there(?: been)? any) (?:internet |nbn |wi-?fi |connection )?(?:drop ?outs?|outages)(?: (?:today|lately|recently|last night))?$", "has the internet dropped out"),
    (r"^(?:is|are) (?:there |my |the |any )?(?:a |any )?(?:parcels?|packages?|deliver(?:y|ies))(?: (?:coming|due|on (?:its|the|their) way))(?: today)?$|^(?:is|are) (?:there )?(?:a|any) (?:parcels?|packages?|deliver(?:y|ies))(?: today)?$", "any parcels"),
    (r"^(?:the )?(?:weather|forecast)$|^what(?:'s| is) the forecast$|^(?:the )?(?:weather|forecast) (?:for )?today$", "what's the weather today"),
    (r"^(?:what(?:'s| is) )?(?:the )?(?:weather|forecast) (?:for )?(?P<d>tomorrow|tonight|this week|this weekend|the week|the weekend)$", "what's the weather {d}"),
    (r"^how are (?:my |the |our )?servers(?: (?:doing|going))?$", "how's the server"),
    (r"^(?:did|have) i (?:go(?:ne)? to the gym|been to the gym|work(?:ed)? ?out|train(?:ed)?|exercised?)(?: (?P<d>today|yesterday|this week|last week|this month))$", "how many workouts {d}"),
    (r"^what are you (?:watching(?: out)? for|keeping an eye on|looking out for)$", "what are you waiting for"),
    (r"^who(?:'s|se) birthday(?:'s| is) next$", "whose birthday is next"),
    (r"^is it (?:too )?(?:hot|cold|warm|cool|chilly|stuffy) (?:inside|in the house)$", "what's the temperature inside"),
    (r"^(?:read|open|show) me my (?P<d>latest|last|newest|most recent) (?:email|message)$", "read my {d} email"),
    (r"^what have i done (?P<d>today|this week)$", "what did i do {d}"),
    (r"^(?:(?:are there |do (?:i|we) have |have (?:i|we) got )?any(?:thing)? (?:plans|planned)|what(?:'s| is| are) (?:the|my|our) (?:plans|plan(?= (?:for )?this weekend))|what plans (?:do (?:i|we) have|have (?:i|we) got|are there)|what (?:have (?:i|we) got |do (?:i|we) have )?planned) (?:for )?(?P<d>(?:on )?(?:mon|tues|wednes|thurs|fri|satur|sun)day|tonight|tomorrow|this week|this weekend|next week)$", "what's on {d}"),   # 4.131.0
    (r"^how (?:did|well did) i sleep (?:the )?night before last$", "how did i sleep yesterday"),
    (r"^(?:is there |have i got |do i have |is )?anything on (?:on |for )?(?P<d>(?:on )?(?:mon|tues|wednes|thurs|fri|satur|sun)day|today|tonight|tomorrow|this week|this weekend|next week)$", "what's on {d}"),   # 4.119.0
    (r"^what(?:'s| is) (?:going on|happening) (?P<d>today|tomorrow|this week)$", "what's on {d}"),
    (r"^(?:did|have) (?:i|we) (?:leave|left) (?:anything|something|any lights) on$", "what's still on"),
    (r"^(?:is|are) (?:my|the|our) backups? (?:ok(?:ay)?|fine|good|all right|alright|working|running|healthy)$|^how are (?:my|the) backups(?: (?:going|looking))?$", "did the backup run"),   # 4.108.0
    (r"^how much (?:money )?(?:do (?:i|we) have|have (?:i|we) got|is)(?: left)?(?: to spend)?(?: left)? (?:this month|in (?:the|my) budget)$|^how much (?:can|could) (?:i|we)(?: still)? spend this month$", "am i over budget"),
    (r"^(?:is there|do i need) anything (?:i need |we need )?from the (?:shops?|supermarket|store)$|^how many things are on (?:the|my|our) shopping list$|^what do (?:i|we) need (?:from|at) the (?:shops?|supermarket|store)$", "what's on the shopping list"),   # 4.109.0
    (r"^(?:is )?(?:anything|something) wrong with the server$", "how's the server"),
    (r"^(?:what(?:'s| is) the )?chance of rain(?: today)?$", "will it rain today"),
    (r"^(?:will it be|is it going to be) (?:nice|good weather|fine)(?: this| on the| at the| over the)? weekend$", "what's the weather this weekend"),
    (r"^did (?:i|we) (?:lock up|lock the (?:house|doors?))$", "is the house locked"),   # 4.103.0
    (r"^what(?:'s| is) next(?: today)?$", "what's my next event"),
    (r"^did i miss (?:anything|something)(?: (?:today|important|while i was (?:out|away|gone)))*$", "what did i miss"),   # 4.106.0
    (r"^(?:are there |is there |do we have )?any (?:problems?|issues?|trouble|alerts|warnings)(?: (?:at home|in the house|with the house|today|right now|i should know about))+$", "any problems"),
    (r"^(?:has|have|did) (?:anything|something) (?:been delivered|arrived?|come|turned up)(?: in the (?:mail|post))?(?: today| yet)*$", "have any parcels arrived today"),
    (r"^what(?:'s| is) in the (?:inbox|mail)$|^(?:check|read)(?: me)? the (?:inbox|emails?)$", "what's in my inbox"),
    (r"^who was (?:the )?last (?:person|one|visitor)?(?: to (?:come|be))? ?(?:at|to) the (?:front )?door$|^who (?:last came|came last) to the (?:front )?door$", "when did someone last come to the door"),
    (r"^did (?:the |my |last night's )*backups? (?:work|run|finish|go through|succeed)(?: ok(?:ay)?)?(?: last night| overnight)?$", "did the backup run"),
    (r"^(?:what(?:'s| is)|how(?:'s| is)) the weekend(?: weather)?(?: (?:look|looking|like))*$|^what(?:'s| is) the weather(?: like)? (?:on|at|over|for) the weekend$", "what's the weather this weekend"),
    # 4.134.0
    (r"^(?:how much|what)(?:'s| is) the (?P<d>(?!server|nas|box|most\b)[\w' ]{3,30}?) using(?: (?:now|right now|at the moment))?$", "how much power is the {d} using"),
    (r"^(?:which|what) rooms? (?:are|is) (?:the )?(?:cold|cool|freezing|chilly)$", "which room is the coldest"),
    (r"^(?:which|what) rooms? (?:are|is) (?:the )?(?:hot|warm|stuffy)$", "which room is the warmest"),
    (r"^(?:how many people|how many|who all) (?:are|is) watching plex(?: (?:now|right now))?$", "who's watching plex"),
    (r"^what(?:'s| is) new (?:this week|lately|recently) on plex$|^what(?:'s| is) new on plex (?:this week|lately|recently)$", "what's new on plex"),
    (r"^what did i (?:last )?(?:train|work on|do at the gym)(?: last)?(?: time)?$", "what was my last workout"),
    (r"^(?:when|what time|what day) (?:does|will|is|do|are) (?:my |the )(?:parcels?|packages?|deliver(?:y|ies)|order) (?:arrive|come|coming|arriving|due|get here|getting here|be here)(?: today)?$", "where are my parcels"),
    (r"^when(?:'s| is) the next (?P<d>(?!new\b|big\b)[\w' :&!\-]{2,40}?) episode(?: (?:out|on|airing|coming))?$", "when is the next episode of {d}"),
    (r"^(?:is it going to|will it) be (?:hot|warm|cold|cool|sunny|wet|windy|dry)(?: this| on the| at the| over the)? weekend$", "what's the weather this weekend"),
)]


_DID_I = re.compile(r"^(?:did|have) (?:i|we) (?:(?P<did>lock|close|shut)(?:ed)? (?:the |my )?(?P<name2>[\w' ]+?)|"
                    r"(?:turn|switch)(?:ed)? (?:(?P<way>off|on) )?(?:the |my )?(?P<name3>[\w' ]+?)(?: (?P<way2>off|on))?)$", re.I)


def same(text: str) -> str:
    """The same question in words the shapes know. The forecast is by the day, so "this afternoon" is today's."""
    text = re.sub(r"\b(?:on|at|over|for) the weekend\b", "this weekend", text, flags=re.I)
    for shape, plain in _SAME:   # 4.98.0
        if m := shape.match(text):
            return plain.replace("{d}", (m.groupdict().get("d") or m.groupdict().get("d2") or "").lower().replace("the week", "this week")).strip()
    if m := re.match(r"^(?:do you know|can you remember|any idea|do you remember|tell me|have you seen) where (?P<it>(?:the|my|our|i) [\w' \-]+?)(?: (?P<be>is|are))?$", text, re.I):   # 4.106.0
        if m.group("be"):
            return f"where {m.group('be')} {m.group('it')}"
        if left := re.match(r"^i (put|left|kept) (.+)$", m.group("it"), re.I):
            return f"where is {left.group(2)}"
    if m := re.match(r"^(?:how busy (?:is|am i|are we)|am i busy|are we busy|is it busy|how(?:'s| is) my) (?P<d>tomorrow|today|this week|next week|this weekend|(?:on )?\w+day)(?: looking)?$", text, re.I):   # 4.111.0
        return f"what's on {m.group('d').lower().removeprefix('on ')}"
    if m := _DID_I.match(text):   # 4.103.0: "did I lock the front door?"
        name = m.group("name2") or m.group("name3")
        state = ({"lock": "locked", "close": "closed", "shut": "closed"}.get((m.group("did") or "").lower()) or m.group("way") or m.group("way2") or "off").lower()
        return f"is the {name} {state}"
    if re.match(r"^\W*(?:will it|is it going to|do i need|what(?:'s| is|'ll| will) the (?:weather|forecast)|how (?:hot|cold|warm))", text, re.I):
        text = re.sub(r"\b(?:later(?: today| on)?|this (?:morning|afternoon|evening))\b", "today", text, flags=re.I)
    return text


# ---- how it feels, and coming home ----

_FEELS = re.compile(r"^(?:i'm|i am|it's|it is|we're) (?:(?:too|really|so|very|a bit|a little|freezing|bloody|getting|pretty|a bit too) )*(?P<how>cold|freezing|chilly|hot|boiling)(?: in here| inside| in (?:the |my )?(?P<room>[\w' ]+?))?$", re.I)
_BACK = re.compile(r"^(?:i'm|we're|i am) (?:home|back(?: home)?)(?: now)?$", re.I)


def _feels(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"I'm cold": what the heating's set to, and an offer to turn it up. Nothing changes until you say yes."""
    from app.cortex import clarify, here
    from app.cortex.quick import QuickPlan

    heaters = [s for s in _states(siris) if s["entity_id"].startswith("climate.")]
    where = m.group("room") or here.room()
    if where and len(heaters) > 1:
        area = here.inside(siris, where) or set()
        heaters = [h for h in heaters if h["entity_id"] in area] or clarify.matching(heaters, where, ("climate",))
    if len(heaters) != 1 or siris.tools.get("home_assistant_call_service") is None:
        return None
    heater, cold = heaters[0], m.group("how").lower() in ("cold", "freezing", "chilly")
    more, name = heater.get("attributes") or {}, clarify.label(heater)
    now, target, mode = _number(more.get("current_temperature")), _number(more.get("temperature")), str(heater["state"])
    is_now = f" and it's {now:g}° there" if now is not None else ""
    mine = {"entity_id": heater["entity_id"]}
    if mode == "off":
        want = "heat" if cold else "cool"
        if want not in (more.get("hvac_modes") or []):
            return None
        step = QuickPlan("home_assistant_call_service", {"domain": "climate", "service": "set_hvac_mode", **mine, "service_data": {"hvac_mode": want}}, f"Done, the {name} is on, set to {want}.")
        return Instant([], lambda: f"The {name} is off{is_now}.", offer=lambda: ([step], f"Shall I turn it on to {want}?"))
    if target is None:
        return None
    to = target + (1 if cold else -1)
    if not 10 <= to <= 30:
        return None
    step = QuickPlan("home_assistant_call_service", {"domain": "climate", "service": "set_temperature", **mine, "service_data": {"temperature": to}}, f"Done, the {name} is set to {to:g}°.")
    return Instant([], lambda: f"The {name} is set to {target:g}°{is_now}.", offer=lambda: ([step], f"Shall I turn it {'up' if cold else 'down'} to {to:g}°?"))


def _home(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"I'm home": what happened while you were out, and what's waiting."""
    from app.cortex import instant, recap

    if instant._own(siris, "home", "im_home", "arrive_home", "arrived", "welcome_home"):  # noqa: SLF001
        return None
    happened, now = None, datetime.now(UTC)
    try:
        out = recap.last_out(siris, now)
        asked = recap._HAPPENED.match("what happened while i was out")  # noqa: SLF001
        if out is not None and asked and now - out[1] < timedelta(hours=1):
            happened = recap._recap(siris, asked)  # noqa: SLF001
    except Exception:  # noqa: BLE001 - no Home Assistant history: the rest still stands
        happened = None
    calls = [("attention_summary", {}), *(happened.calls if happened else [])]

    def say(waiting: Any, found: Any = None) -> str:
        parts = ["Welcome home."]
        if happened is not None and found is not None and "nothing much" not in (said := str(happened.say(found))):
            parts.append(said)
        if isinstance(waiting, dict) and waiting.get("count"):
            parts.append(f"{'One thing needs' if waiting['count'] == 1 else str(waiting['count']) + ' things need'} you: say \"what needs my attention\".")
        return " ".join(parts)

    return Instant(calls, say, optional=True)


# ---- all but one thing ----

_ALL_BUT = re.compile(r"^.*\beverything\b.* (?:except|but|apart from|besides|other than|bar) .+$", re.I)


def _all_but(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"Turn everything off except the heater": what that would be is said first, as for "everything off"."""
    from app.cortex import here, offer

    kept = here.everything_but(siris, m.group(0))
    if not kept:
        unknown = here.left_alone(siris, m.group(0))
        return Instant([], lambda: f"I don't know which one is {unknown}, so I've left everything as it is. What's it called in Home Assistant?") if unknown else None
    steps, names = offer.turn_off(siris, heaters=True, leave=kept)
    if not names:
        return Instant([], lambda: "Nothing else is on.")
    return Instant([], lambda: f"Also on: {_some(names, 8)}.", offer=lambda: (steps, f"Shall I turn {'it' if len(names) == 1 else 'both' if len(names) == 2 else f'all {len(names)}'} off?"))


def command(siris: "SirisAI", text: str) -> "Several | QuickPlan | None":
    """`text` as app/cortex/spoken.py's `tidy` leaves it."""
    from app.cortex.quick import QuickPlan

    if (m := re.match(r"^(?:turn|switch|put) (?P<s>on|off) guest mode$|^(?:turn|switch|put) guest mode (?P<s2>on|off)$|^guest mode (?P<s3>on|off)$", text, re.I)) and siris.tools.get("set_guest_mode") is not None:
        on = next(g for g in m.groups() if g).lower() == "on"
        return QuickPlan("set_guest_mode", {"on": on}, "Done, guest mode is on. I'll keep anything personal to myself." if on else "Done, guest mode is off.")
    return _run_out(siris, text) or _bought(siris, text) or _less_time(siris, text) or _restart(siris, text) or _keep_note(siris, text)


SHAPES = [
    ("on the list", _ON_IT, _on_it), ("alarm", _ALARM, _alarm), ("birthday", _BIRTHDAY, _birthday), ("what day", _WHAT_DAY, _what_day), ("outside", _OUTSIDE, _outside),
    ("net", _NET, _net), ("how is", _HOW_IS, _how_is), ("speed", _SPEED, _speed), ("backups", _BACKUPS, _backups), ("space", _SPACE, _space), ("power", _POWER, _power),
    ("finished", _FINISHED, lambda s, m: _machine(s, m.group("name"))), ("how long", _HOW_LONG, _how_long), ("running", _RUNNING, _running),
    ("where", _WHERE, _where), ("feels", _FEELS, _feels), ("back", _BACK, _home), ("all but", _ALL_BUT, _all_but),
]

__all__ = ["SHAPES", "again", "command", "same"]
