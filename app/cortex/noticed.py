"""Three more "why" questions (4.113.0): that notification, today's power, and Plex buffering.

"What was that notification?" reads what was really sent (app/notify/sent.py). "Why is the power use so high today?" sets
each device against its own usual by this time of day (energy.against_usual). "Why is Plex buffering?" looks at what each
stream is making the server do, and how busy it is. Each says only what was measured.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import TYPE_CHECKING, Any

from app.core import guest
from app.cortex.instant import Instant, _join, _now, _rx, _some
from app.cortex.mine import _asks

if TYPE_CHECKING:
    from app.core.siris import SirisAI

_THING = r"(?:notification|alert|message|push|buzz|ping)"
_THAT = _rx(rf"what (?:was|is|did) (?:that|the|my) (?:last |latest )?{_THING}(?: (?:about|for|say|from you|i (?:just )?got|you (?:just )?sent)(?: me)?)*|what did (?:you|my phone) (?:just |last )*(?:send|tell|notify|alert|buzz|ping|say)(?: (?:me|to me))?(?: (?:just now|about|for))*|why did (?:i (?:just )?get (?:that|a|an|the)(?: last)? {_THING}|you (?:just )?(?:send|notify|alert|message|ping|buzz) me(?: (?:that|just now))?|my phone (?:just )?(?:buzz|go off|ping))(?: just now)?")
_SENT = _rx(rf"what (?:notifications?|alerts?|messages) (?:did (?:i get|you send(?: me)?)|have (?:i had|you sent(?: me)?)|were (?:there|sent))(?: (?P<when>today|yesterday|last night|overnight|lately))?|(?:did i miss|have i missed|show me|list|(?:are there |do i have |have i got )?(?=any)) ?(?:any |my |the )?(?:new |recent |last |latest )?(?:notifications|alerts)(?: (?P<when2>today|yesterday|last night|overnight|lately))?")


def _line(siris: "SirisAI", row: dict[str, Any]) -> str:
    from app.cortex.house_history import _when

    text = row["message"].strip()
    said = f"\"{row['title'].strip().rstrip('.')}: {text}\"" if row["title"] and row["title"].lower() not in text.lower() else f"\"{text}\""
    return f"{_when(siris, row['at'])}: {said}"


def _that(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if guest.is_on(siris) or not _asks(siris, "notifications_lately"):
        return None

    def say(got: Any) -> str:
        if not got["sent"]:
            return "I haven't sent you anything in the last two days, so that one came from another app."
        row = got["sent"][0]
        line = _line(siris, row)
        how = {"held": " I held that one instead of buzzing your phone.", "spoken": " I said that one out loud here."}.get(row["where"], "")
        return f"The last thing I sent was {line}{how} If it was something else, it came from another app."

    return Instant([("notifications_lately", {"hours": 48})], say)


def _sent(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if guest.is_on(siris) or not _asks(siris, "notifications_lately"):
        return None
    from app.cortex import back_then

    when, now = (m.group("when") or m.group("when2") or "today").lower(), _now(siris)
    start, end, said = (now.replace(hour=0, minute=0), now, "in the last two days") if when == "lately" else back_then.stretch(now, when)

    def say(got: Any) -> str:
        rows = [r for r in got["sent"] if when == "lately" or start <= datetime.fromisoformat(r["at"]) <= end]
        if not rows:
            return f"I didn't send you anything {said}."
        lines = [_line(siris, {**r, "message": r["message"][:90].rstrip()}) for r in rows[:5]]
        return f"{len(rows)} {said}, newest first. {'; '.join(x[0].upper() + x[1:] for x in lines)}{'; and earlier ones' if len(rows) > 5 else ''}."

    return Instant([("notifications_lately", {"hours": 48})], say)


# ---- power ----

_POWER = _rx(r"why(?:'s| is| are| was) (?:the |my |our )?(?:power|electricity|energy)(?: (?:use|usage|bill|consumption|costs?))? (?:so |this |up |really )*(?:high|up|expensive|much)(?: (?:today|right now|now|at the moment|lately|this week))?|(?:are|have) we (?:using|used) (?:a lot|more|too much|loads)(?: of)?(?: (?:power|electricity|energy))?(?: than (?:usual|normal))?(?: today)?|is (?:the |our |my )?(?:power|electricity|energy) (?:use |usage )?(?:higher|lower|more|less) than (?:usual|normal)(?: today)?|what(?:'s| is) (?:using|drawing) (?:more|so much) (?:power|electricity|energy)(?: than (?:usual|normal))?(?: today)?")


def _power(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if guest.is_on(siris) or not _asks(siris, "energy_report"):
        return None

    def say(got: Any) -> str:
        from app.cortex.premises import _WHOLE, _kwh

        usual = got.get("usual")
        if not got.get("kwh") and not usual:
            return "I have no power readings from today. They come from Home Assistant's energy sensors."
        if not usual or not usual["days"]:
            return f"{_kwh(got['kwh'])} today so far. I need at least two earlier days of readings to say if that's a lot."
        gap = usual["kwh_now"] - usual["kwh"]
        lead = f"{_kwh(round(usual['kwh_now'], 1))} so far today, against {_kwh(round(usual['kwh'], 1))} by this time on a usual day"
        if gap < max(0.3, usual["kwh"] * 0.1):
            return f"It isn't high: {lead}." if gap > -max(0.3, usual["kwh"] * 0.1) else f"It's lower than usual: {lead}."
        more = [d for d in usual["devices"] if d["more"] >= max(0.1, gap * 0.1) and not _WHOLE.search(d["name"])][:3]
        known = _join([f"{d['name']} ({_kwh(round(d['more'], 1))} more)" for d in more])
        rest = gap - sum(d["more"] for d in more)
        tail = f" Most of the extra: {known}." if more else " None of the devices that measure their own power explain it, so it's something without a meter."
        return f"It's up: {lead}.{tail}" + (f" About {_kwh(round(rest, 1))} of it is from something that doesn't measure its power." if more and rest > gap * 0.4 else "")

    return Instant([("energy_report", {"period": "today", "against_usual": True})], say)


# ---- Plex ----

_PLEX = _rx(r"why(?:'s| is| does| did) (?:my |the )?(?:plex|movie|film|show|stream)(?: (?:so|being|keeps?|keep|always|really))* (?:buffering|buffer|slow|laggy|lagging|stuttering|stutter|freezing|freeze|pausing|stopping|choppy)(?: (?:so much|today|tonight|now|all the time))?|(?:is )?plex(?:'s| is| keeps)? (?:buffering|slow|laggy|stuttering|freezing)(?: again)?")


def _plex(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "tautulli_current_activity"):
        return None
    calls: list[tuple[str, dict[str, Any]]] = [("tautulli_current_activity", {}), ("system_info", {})]

    def say(streams: Any, machine: Any = None) -> str:
        rows = [s for s in (streams if isinstance(streams, list) else [])]
        cpu = (machine or {}).get("cpu_percent") if isinstance(machine, dict) else None
        busy = f" The server's processor is at {cpu:.0f}%." if isinstance(cpu, (int, float)) else ""
        if not rows:
            return f"Nothing is playing on Plex right now, so I can't see what went wrong. Ask me while it's happening.{busy}"
        heavy = [s for s in rows if s.get("decision") == "transcode"]
        slow = [s for s in heavy if s.get("speed") is not None and s["speed"] < 1]
        away = [s for s in rows if s.get("where") == "wan"]
        title = lambda s: f"{s.get('title') or 'one stream'}" + (f" on {s['player']}" if s.get("player") else "")  # noqa: E731
        if slow:
            return f"The server can't convert {title(slow[0])} fast enough: it's at {slow[0]['speed']:g}x, and needs 1x to keep up.{busy} On that player, set the quality to Original (Settings, Quality), or play a smaller version."
        if heavy and isinstance(cpu, (int, float)) and cpu >= 85:
            return f"The server is flat out converting {_some([title(s) for s in heavy], 3)}.{busy} Setting the quality to Original on that player stops the converting."
        if heavy:
            return f"{title(heavy[0])[0].upper()}{title(heavy[0])[1:]} is being converted as it plays, but the server is keeping up.{busy} So it's more likely the player's Wi-Fi. Setting its quality to Original also helps."
        if away:
            return f"{title(away[0])[0].upper()}{title(away[0])[1:]} is playing away from home, without converting. So the limit is your upload speed or their internet.{busy}"
        return f"{title(rows[0])[0].upper()}{title(rows[0])[1:]} is playing without any converting, so the server has almost nothing to do.{busy} That points to the player's Wi-Fi or network cable."

    return Instant(calls, say, optional=True)


SHAPES = [("that notification", _THAT, _that), ("notifications sent", _SENT, _sent), ("power up", _POWER, _power), ("plex slow", _PLEX, _plex)]

__all__ = ["SHAPES"]
