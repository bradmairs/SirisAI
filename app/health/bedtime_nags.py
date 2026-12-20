"""Go to bed (4.50): after lights out, while you're clearly still up, a few more nudges, each different.

The 8-hour plan's "Lights out" (4.49) comes once. When Home Assistant still shows a light on or the TV playing, a
follow-up comes every NAG_EVERY minutes, at most NAG_MOST times, each one firmer than the last. They're written from
what SirisAI knows about tomorrow: the wake-up, the first event, this week's sleep, the plan's progress. Each night's
wording is picked so the same line doesn't come back for a while. They stop when everything goes off (you went to
bed), when you tap "Going now", or after the last one.

When Home Assistant can't say whether anything's on, only one follow-up comes: never a string of them at someone who
may be asleep. SIRISAI_HEALTH_BEDTIME_NAGS=off turns the follow-ups off and keeps the one lights-out cue.

Guidance, not diagnosis: these are reasons to go to bed, not health claims about you.
"""

from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

NAG_EVERY = 20  # minutes between follow-ups
NAG_MOST = 4  # follow-ups after lights out: 20, 40, 60 and 80 minutes in
RECENT_KEY = "health_bedtime_nags_recent"  # the lines used lately, so they vary night to night
RECENT_KEEP = 24

# Each line is (id, level, template). Level 1 is gentle, 3 the firmest; a follow-up picks from its own level and the one
# below. Templates use {late} (minutes past lights out), {left} (hours of sleep still possible), {wake}, {target},
# and, where a line needs them, {event}, {event_at}, {debt}, {made}, {needed} and {rested}. A line whose fields aren't
# known tonight isn't used.
LINES: list[tuple[str, int, str]] = [
    ("still-up", 1, "Still up? It's {late} minutes past lights out. Bed now still gets you {left} before {wake}."),
    ("every-minute", 1, "Every minute now comes off tomorrow. {left} left before {wake} if you go now."),
    ("future-you", 1, "Tomorrow's you is asking nicely: bed. {left} is still on the table."),
    ("phone-down", 1, "Phone down, lights off. You'll thank yourself at {wake}."),
    ("nothing-better", 1, "Nothing on that screen is worth feeling flat tomorrow. Bed."),
    ("one-more", 1, "'Just one more' is how {late} minutes went. Lights off, and {left} is still yours."),
    ("tomorrow-feel", 1, "You know how tomorrow feels when you stay up. Bed now, and it doesn't have to."),
    ("still-time", 1, "Still time to make tonight a good one: {left} before {wake}. Bed."),
    ("event", 2, "{event} at {event_at} tomorrow. Do you want to walk in tired? Bed now gives you {left}."),
    ("event-sharp", 2, "You'll want to be sharp for {event} at {event_at}. That starts with going to bed now."),
    ("foggy", 2, "Short sleep means a foggy head, slower thinking and a shorter fuse tomorrow. {left} left if you go now."),
    ("debt", 2, "You already owe {debt} of sleep over the last two weeks. Tonight was meant to win some back."),
    ("made", 2, "You've made lights out on {made} nights this week. You need {needed}. Don't let this one slip."),
    ("rested", 2, "You've been rating your mornings {rested}% rested. This is exactly how that number stays low."),
    ("tired-all-the-time", 2, "This is the bit where 'tired all the time' comes from. Lights off."),
    ("coffee", 2, "Stay up now and tomorrow runs on coffee. Bed, and {left} of real sleep instead."),
    ("goal", 2, "Your 2027 goal is 8 hours a night. Tonight it's {left}, and shrinking."),
    ("an-hour", 3, "{late} minutes past lights out. That's {late} minutes you'll feel at {wake}."),
    ("decisions", 3, "Tired-you makes worse calls, eats worse and snaps quicker. Rested-you is one 'lights off' away."),
    ("no-more", 3, "Last nudge from me tonight. You know what tomorrow feels like on {left}. Go to bed."),
    ("honest", 3, "Honestly: whatever it is can wait until tomorrow. Your sleep can't."),
    ("alarm", 3, "Your alarm doesn't care that you stayed up. {wake} is coming either way."),
]


def _hm(hours: float) -> str:
    whole = int(hours)
    mins = int(round((hours - whole) * 60))
    if mins == 60:
        whole, mins = whole + 1, 0
    return f"{whole}h {mins:02d}m" if mins else f"{whole} hours"


def _first_event(siris: "SirisAI", tomorrow: date, zone: Any) -> tuple[str, str] | None:
    """Tomorrow morning's first timed event (before noon), if the calendar has one."""
    cal = getattr(siris, "calendar", None)
    if cal is None:
        return None
    try:
        lo, hi = datetime.combine(tomorrow, time(0), zone), datetime.combine(tomorrow, time(12), zone)
        events = [e for e in cal.events_between(lo, hi) if "T" in str(e.get("start") or "")]
    except Exception:  # noqa: BLE001
        return None
    if not events:
        return None
    first = min(events, key=lambda e: str(e.get("start")))
    try:
        at = datetime.fromisoformat(str(first["start"]).replace("Z", "+00:00")).astimezone(zone)
    except ValueError:
        return None
    return (str(first.get("summary") or "Your first event"), at.strftime("%H:%M"))


def facts(siris: "SirisAI", plan: dict[str, Any], now: datetime, zone: Any) -> dict[str, Any]:
    """What tonight's lines can say."""
    bed = datetime.fromisoformat(plan["bedtime_at"])
    local = now.astimezone(zone)
    wake_h, wake_m = (int(x) for x in str(plan.get("wake") or "07:00").split(":"))
    wake = datetime.combine(bed.astimezone(zone).date() + (timedelta(days=1) if bed.astimezone(zone).hour >= 12 else timedelta()),
                            time(wake_h, wake_m), zone)
    left = max(0.0, (wake - local).total_seconds() / 3600 - 0.25)  # 15 minutes to fall asleep
    out: dict[str, Any] = {"late": max(1, int((now - bed).total_seconds() // 60)), "left": _hm(left), "wake": plan.get("wake"),
                           "target": f"{plan.get('sleep_target_h', 8):g} hours"}
    event = _first_event(siris, wake.date(), zone)
    if event:
        out["event"], out["event_at"] = event
    debt = float(plan.get("debt_h") or 0)  # 4.60: the hours owed over two weeks
    if debt >= 2:
        out["debt"] = _hm(debt)
    try:
        from app.health import sleep_plan

        p = sleep_plan.build(siris, now) or {}
        week = p.get("week") or {}
        if week.get("nights") and week.get("made", 0) < p.get("made_needed", 5):
            out["made"], out["needed"] = week["made"], p.get("made_needed", 5)
        avg = (p.get("rested") or {}).get("average_pct")
        if avg is not None and avg < 70:
            out["rested"] = int(round(avg))
    except Exception:  # noqa: BLE001
        pass
    return out


def pick(siris: "SirisAI", n: int, known: dict[str, Any], rng: random.Random | None = None) -> tuple[str, str]:
    """The n-th follow-up's (id, text): firmer as n grows, never one used lately, and the last always says it's the last."""
    rng = rng or random.Random()
    recent = list(siris.state.get(RECENT_KEY) or [])
    level = 1 if n <= 1 else 2 if n == 2 else 3

    def usable(line: tuple[str, int, str]) -> bool:
        try:
            line[2].format(**known)
        except KeyError:
            return False
        return True

    if n >= NAG_MOST:
        pool = [ln for ln in LINES if ln[0] == "no-more"]
    else:
        pool = [ln for ln in LINES if ln[0] != "no-more" and level - 1 <= ln[1] <= level and usable(ln)]
        # The ones that name something about tomorrow first, when there are any not used lately.
        specific = [ln for ln in pool if any(f"{{{k}}}" in ln[2] for k in ("event", "debt", "made", "rested"))]
        fresh = [ln for ln in specific if ln[0] not in recent] or [ln for ln in pool if ln[0] not in recent] or pool
        pool = fresh
    line = rng.choice(pool)
    siris.state.set(RECENT_KEY, (recent + [line[0]])[-RECENT_KEEP:])
    return line[0], line[2].format(**known)


def due(done: dict[str, Any], plan: dict[str, Any], now: datetime) -> int | None:
    """Which follow-up is due now (1 to NAG_MOST), or None. A slot missed (the server was busy) is skipped, not sent late."""
    if done.get("stopped") or done.get("skipped"):
        return None
    sent = int(done.get("nags") or 0)
    slot = int((now - datetime.fromisoformat(plan["bedtime_at"])).total_seconds() // (NAG_EVERY * 60))
    if slot <= sent or slot < 1 or slot > NAG_MOST:
        return None
    return slot
