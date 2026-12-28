"""Reminders for another day, ones that repeat, alarms and snoozing, without the model (4.89.0).

"Remind me on Friday at 3 to ring the bank", "remind me every second Tuesday at 7pm to put the bins out", "wake me up at
6:30", "snooze that". The day, the repeat and the time are taken off either end of the sentence, and what's left is the
reminder. When a time or a day could be two it asks which ("at 7": morning or evening?), and the answer always says the
day and time it settled on. Anything left over that's about time or a condition goes to the model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock
from app.cortex import later
from app.cortex.clarify import Option, Question
from app.reminders import repeat

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan

_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
_MONTH = rf"(?:{'|'.join(_MONTHS)}|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)"
_NTH = r"\d{1,2}(?:st|nd|rd|th)"
_LIST = rf"{repeat.DAY}(?:(?:,? and |, ?){repeat.DAY})*"
_PIECES = [(kind, body) for kind, body in (
    ("every", rf"(?:every|each) (?:(?:second|other|third|fourth|two|three|four|\d{{1,2}}) )?(?:{_LIST}|weekdays?|weekends?|days?|years?|months?|week(?: on {_LIST})?|fortnight(?: on {_LIST})?|weeks(?: on {_LIST})?|month(?: on the {_NTH})?)"),
    ("every", rf"(?:on )?the {_NTH} of (?:every|each) month"), ("every", rf"fortnightly(?: on {_LIST})?|weekly(?: on {_LIST})?|daily|monthly|yearly|annually"),
    ("everypart", r"(?:every|each) (?P<everypart>morning|afternoon|evening|night)"),
    ("day", rf"(?:on |this |next |on next )?{repeat.DAY}"), ("day", rf"(?:on )?(?:the )?{_NTH}(?: of)?(?: {_MONTH})?"), ("day", rf"(?:on )?(?:\d{{1,2}} {_MONTH}|{_MONTH} \d{{1,2}}(?:st|nd|rd|th)?)"),
    ("day", r"tomorrow|today|tonight"),
    ("time", r"(?:at|for) \d{1,2}(?:[:.][0-5]\d)? ?(?:[ap]\.?m\.?)?(?: ?o'?clock)?|\d{1,2}(?:[:.][0-5]\d)? ?[ap]\.?m\.?|(?:at )?(?:midday|noon|midnight)"),
    ("part", r"(?:in the |this )?(?:morning|afternoon|evening)|at night|night"),
)]
_FRONT = [(k, re.compile(rf"^(?:{b})(?=$|[, ])[, ]*", re.I)) for k, b in _PIECES]
_BACK = [(k, re.compile(rf"(?:^|[, ]+)(?:{b})$", re.I)) for k, b in _PIECES]
_HANGING = re.compile(r"\b(?:about|for|before|until|till|by|from|of|the|after|since|on|at|in|to|and|or|every|last|next|this|than|with)$", re.I)
_LEFT_OVER = re.compile(rf"\b(?:{repeat.DAY}|tomorrow|tonight|every|each|unless|until|when|whenever|if|before|after|except)\b|\b(?:at|in) \d", re.I)
_PART_HOURS = {"morning": 8, "afternoon": 14, "evening": 19, "night": 20}
_WAKE = re.compile(r"^wake me(?: up)?(?: (?P<rest>.+))?$", re.I)
_ALARM = re.compile(r"^(?:set|make|create|give me|put)(?: me)? (?:an|my|the) alarm (?P<rest>.+)$", re.I)
_STOP_ALARM = re.compile(r"^(?:cancel|delete|clear|remove) (?:my|the) (?:wake[- ]?up )?alarm$", re.I)
_SNOOZE = re.compile(r"^(?:snooze(?: (?:it|that|this|the (?:reminder|alarm|timer)))?(?: for| by)?|remind me (?:about (?:that|it|this) )?again(?: in)?|(?:give me |another )(?=\w)(?:another )?)(?: ?(?P<len>.+?))?(?: more)?$", re.I)
ALARMS = ("Alarm", "Time to wake up")
NOT_AN_ALARM = "It's a notification on your phone, so use the phone's own alarm for anything you can't miss."


@dataclass
class Said:
    rest: str
    got: dict[str, str] = field(default_factory=dict)


def take(text: str) -> Said | None:
    """The time words off both ends. None when the same kind of thing is said twice."""
    text = re.sub(rf"\bon (weekdays|weekends|(?:mon|tues|wednes|thurs|fri|satur|sun)days)\b", lambda m: f"every {m.group(1)[:-1]}", text, flags=re.I)   # 4.109.0
    said, going = Said(" ".join(text.split())), True
    while going and said.rest:
        going = False
        for shapes in (_FRONT, _BACK):
            for kind, shape in shapes:
                m = shape.search(said.rest)
                if m is None:
                    continue
                if kind in said.got:
                    return None
                said.got[kind] = m.group(0).strip(" ,").lower()
                said.rest = (said.rest[:m.start()] + said.rest[m.end():]).strip(" ,")
                going = True
                break
            if going:
                break
    return said


def _hours(got: dict[str, str], wake: bool) -> tuple[list[int], int] | None:
    """(the hours it could be, minute); None when it isn't a time."""
    part = next((p for p in _PART_HOURS if p in f"{got.get('part', '')} {got.get('everypart', '')}" or (p == "night" and got.get("day") == "tonight")), None)
    said = got.get("time")
    if said is None:
        return ([_PART_HOURS[part]], 0) if part else ([9], 0)
    if "midnight" in said:
        return None   # the start of the day or the end of it?
    if "noon" in said or "midday" in said:
        return [12], 0
    m = re.search(r"(\d{1,2})(?:[:.](\d\d))? ?([ap])?", said)
    if m is None or int(m.group(1)) > 23:
        return None
    h, minute, half = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if half:
        return ([h % 12 + (12 if half == "p" else 0)], minute) if 1 <= h <= 12 else None
    if h == 0 or h > 12:
        return [h], minute
    if part:
        return ([h % 12] if part == "morning" else [h % 12 + 12] if h != 12 or part == "afternoon" else [0]), minute
    if wake:
        return [h % 12 if h != 12 else 12], minute
    if 5 <= h <= 8:
        return [h, h + 12], minute
    return [h if h >= 9 else h + 12], minute   # 9 to 12 in the day, 1 to 4 in the afternoon


def _dates(said: str | None, now: datetime) -> list[date] | None:
    """`now` is local. The dates a day could be, soonest first; [] when no day was said."""
    if said is None:
        return []
    today = now.date()
    if said in ("today", "tonight"):
        return [today]
    if said == "tomorrow":
        return [today + timedelta(days=1)]
    words = said.replace(",", " ").split()
    if (wanted := repeat.weekday(words[-1])) is not None:
        ahead = (wanted - today.weekday()) % 7
        if "next" in words:   # this coming one, or the one after?
            first = today + timedelta(days=ahead or 7)
            return [first, first + timedelta(days=7)] if ahead else [first]
        return [today + timedelta(days=ahead)] + ([today + timedelta(days=7)] if ahead == 0 else [])
    n = re.search(r"\d+", said)
    month = next((i + 1 for i, name in enumerate(_MONTHS) if any(len(w) >= 3 and name.startswith(w) for w in words)), None)
    if n is None:
        return None
    d = today
    for _ in range(367):
        if d.day == int(n.group(0)) and (month is None or d.month == month):
            return [d]
        d += timedelta(days=1)
    return None


def _moment(d: date, hour: int, minute: int, zone: Any) -> datetime:
    return datetime(d.year, d.month, d.day, hour, minute, tzinfo=zone).astimezone(UTC)


def _said_at(at: datetime, now: datetime, zone: Any) -> str:
    """With the date when it's a week or more away."""
    there, here = at.astimezone(zone), now.astimezone(zone)
    text = later.said_when(at, now, zone)
    return text if (there.date() - here.date()).days < 7 else text.replace(f"on {there:%A}", f"on {there:%A} {there.day} {there:%B}")


def _build(siris: "SirisAI", got: dict[str, str], message: str, lead: str, tail: str, now: datetime, wake: bool) -> "QuickPlan | Question | None":
    from app.cortex.quick import QuickPlan

    zone = clock.get_zone(siris.settings.timezone)
    hours = _hours(got, wake)
    yearly = "day" in got and bool(re.fullmatch(r"(?:every|each) year|yearly|annually", got.get("every", ""))) and bool(re.search(_MONTH, got["day"]))
    if hours is None or ("day" in got and not yearly and ("every" in got or "everypart" in got)) or ("every" in got and "everypart" in got):
        return None
    again = got.get("every") or ("daily" if "everypart" in got else None)
    plans: list[tuple[str, QuickPlan]] = []
    local = now.astimezone(zone)
    if again:
        for h in hours[0]:
            on = (_dates(got["day"], local) or [local.date()])[0] if yearly else local.date()
            try:
                rule = repeat.rule(again, datetime(on.year, on.month, on.day, h, hours[1], tzinfo=zone))
            except ValueError:
                return None
            if yearly:
                at = repeat.following(rule, _moment(on, h, hours[1], zone) - timedelta(seconds=61), zone)
                at = at if at > now else repeat.following(rule, now, zone, at)
            elif rule.startswith("monthly") and "/" in rule and " on the " not in again:   # "every 3 months": the first is 3 months away
                at = repeat.following(rule, now + timedelta(days=1), zone, now)
            else:
                at = repeat.following(rule, now, zone)
            there = at.astimezone(zone)
            when = f"{repeat.words(rule)} {later.said_when(at, at, zone)}, starting {'today' if there.date() == local.date() else 'tomorrow' if (there.date() - local.date()).days == 1 else f'{there:%A} {there.day} {there:%B}'}"
            plans.append((there.strftime("%p"), QuickPlan("set_reminder", {"message": message, "at": there.strftime("%Y-%m-%dT%H:%M"), "repeat": repeat.words(rule)},
                                                          f"{lead} {when}.{tail}")))
        by_date = False
    else:
        days = _dates(got.get("day"), local)
        if days is None:
            return None
        next_one = "next" in got.get("day", "").split() and len(days) > 1
        moments = [m for d in (days or [local.date(), local.date() + timedelta(days=1)]) for h in hours[0] if (m := _moment(d, h, hours[1], zone)) > now]
        if not next_one and moments:   # the first day it fits, at either time
            first = moments[0].astimezone(zone).date()
            moments = [m for m in moments if m.astimezone(zone).date() == first]
        for at in moments:
            there = at.astimezone(zone)
            plans.append((there.strftime("%p") if not next_one else f"{there:%A} {there.day} {there:%B}",
                          QuickPlan("set_reminder", {"message": message, "at": there.strftime("%Y-%m-%dT%H:%M")}, f"{lead} {_said_at(at, now, zone)}.{tail}")))
        by_date = next_one
    if len(plans) == 1:
        return plans[0][1]
    if len(plans) != 2:
        return None
    if by_date:
        names = [label for label, _ in plans]
        return Question([Option(f"{label} {repeat.nth(int(label.split()[1]))} {which}", p.tool, p.arguments, p.reply) for (label, p), which in zip(plans, ("this", "after"), strict=True)], text=f"Do you mean {names[0]} or {names[1]}?")
    shown = f"{hours[0][0]}{f':{hours[1]:02d}' if hours[1] else ''}"
    return Question([Option(f"{'morning' if label == 'AM' else 'evening night'} {label} {shown}{label}", p.tool, p.arguments, p.reply) for label, p in plans],
                    text=f"{shown} in the morning or {shown} in the evening?")


def nothing_said(what: str) -> bool:
    """"Remind me about that tomorrow", with nothing here to say what that is: a reminder that says "That" is no use."""
    return re.fullmatch(r"(?:it|that|this|them|those|these)(?: one)?", what.strip(" .!?"), re.I) is not None


def _reminder(siris: "SirisAI", text: str, now: datetime) -> "QuickPlan | Question | None":
    m = re.match(r"^(?:remind me|(?:set|make|create|add) (?:me )?a reminder) (?P<rest>.+)$", text, re.I)
    said = take(m.group("rest")) if m else None
    if said is None or not said.got or set(said.got) == {"time"}:   # a time alone is jot.py's
        return None
    how = re.match(r"^(to|about|that) (?P<what>.+)$", said.rest, re.I)
    if how is None:
        return None
    what, word = how.group("what").strip(), how.group(1).lower()
    if nothing_said(what):
        return None
    if _HANGING.search(what) or _LEFT_OVER.search(what):
        return None
    yours = re.sub(r"\bmy\b", "your", re.sub(r"\bi'm\b", "you're", what, flags=re.I), flags=re.I)
    return _build(siris, said.got, what[0].upper() + what[1:], f"Okay, I'll remind you {word} {yours}", "", now, False)


_OFTEN = r"every (?:(?P<n>\d{1,3}|two|three|four|six) )?(?P<unit>min(?:ute)?s?|hours?)|(?P<hourly>hourly)"
_UNTIL = r"(?: (?:until|till) (?P<until>\d{1,2}(?:[:.][0-5]\d)? ?(?:[ap]\.?m\.?)?|midday|noon))"
_HOURLY = [re.compile(rf"^remind me (?:{_OFTEN}){_UNTIL}? (?P<w>to|about) (?P<what>.+?){_UNTIL.replace('<until>', '<until2>')}?$", re.I),
           re.compile(rf"^remind me (?P<w>to|about) (?P<what>.+?) (?:{_OFTEN}){_UNTIL}?$", re.I)]


def _through_the_day(siris: "SirisAI", text: str, now: datetime) -> "QuickPlan | None":
    """"Remind me every 2 hours to stretch" (4.112.0): in waking hours, every day, or only today with an "until"."""
    from app.cortex.quick import QuickPlan

    m = next((m for shape in _HOURLY if (m := shape.match(text))), None)
    if m is None:
        return None
    zone = clock.get_zone(siris.settings.timezone)
    local, what, got = now.astimezone(zone), m.group("what").strip(), m.groupdict()
    n = {None: 1, "two": 2, "three": 3, "four": 4, "six": 6}.get(got["n"]) or int(got["n"] or 1)
    minutes = n if (got["unit"] or "h").lower().startswith("m") else n * 60
    if _HANGING.search(what) or _LEFT_OVER.search(what) or minutes < repeat.LEAST or minutes > 720:
        return None
    first = (local + timedelta(minutes=minutes)).replace(second=0, microsecond=0)
    lead = f"Okay, I'll remind you {m.group('w').lower()} {re.sub(r'\bmy\b', 'your', what, flags=re.I)}"
    until = got.get("until") or got.get("until2")
    if until:
        hours = _hours({"time": until.lower()}, False)
        if hours is None:
            return None
        ends = [t for h in sorted(hours[0]) if (t := local.replace(hour=h, minute=hours[1], second=0, microsecond=0)) > local]
        if not ends or first > ends[0]:
            return None
        rule = f"every {minutes} minutes from {local:%H:%M} to {ends[0]:%H:%M} only on {local.date().isoformat()}"
        tail = "."
    else:
        rule = f"every {minutes} minutes from {repeat.WAKING[0]} to {repeat.WAKING[1]}"
        first = repeat.following(repeat.rule(rule, first), first.astimezone(UTC) - timedelta(seconds=61), zone).astimezone(zone)
        tail = f". To end it, say \"cancel the {re.sub(r'^(?:the|my|a) ', '', what, flags=re.I)} reminder\"."
    said = repeat.words(repeat.rule(rule, first))
    day = "" if first.date() == local.date() else " tomorrow"
    return QuickPlan("set_reminder", {"message": what[0].upper() + what[1:], "at": first.strftime("%Y-%m-%dT%H:%M"), "repeat": rule},
                     f"{lead} {said}, starting{day} {later.said_when(first.astimezone(UTC), first.astimezone(UTC), zone)}{tail}")


def _alarm(siris: "SirisAI", text: str, now: datetime) -> "QuickPlan | Question | None":
    from app.cortex import jot
    from app.cortex.quick import QuickPlan

    wake = _WAKE.match(text)
    m = wake or _ALARM.match(text)
    if m is None or not m.group("rest"):
        return None
    message = ALARMS[1] if wake else ALARMS[0]
    lead, tail = ("Okay, I'll wake you" if wake else "Okay, your alarm is set for"), f" {NOT_AN_ALARM}"
    if soon := re.match(rf"^(?:for |in )+(?P<len>{jot.LENGTH})(?: from now)?$", m.group("rest"), re.I):
        span = jot.length(soon.group("len"))
        if span is None or span > timedelta(hours=24):
            return None
        until = later.said_when(now + span, now, clock.get_zone(siris.settings.timezone))
        return QuickPlan("set_reminder", {"message": message, "in_minutes": round(span.total_seconds() / 60, 3)}, f"{lead} {until}.{tail}".replace("for at ", "for "))
    said = take(m.group("rest"))
    if said is None or said.rest or "time" not in said.got:
        return None
    found = _build(siris, said.got, message, lead, tail, now, bool(wake))
    for p in found.options if isinstance(found, Question) else [found] if found else []:
        p.reply = (p.reply or "").replace("for at ", "for ").replace("for on ", "for ")
    return found


_ALARM_AT = re.compile(r"^(?P<v>skip|cancel|delete|clear|remove|turn off|switch off|stop) (?:my |the )?(?:(?P<day>tomorrow|today|(?:mon|tues|wednes|thurs|fri|satur|sun)day)(?:'s)? )?(?:(?P<at>\d{1,2}(?:[:.][0-5]\d)? ?(?:[ap]\.?m\.?)?(?: o'?clock)?) )?(?:wake[- ]?up )?alarm"
                       r"(?: (?:for |on )?(?P<day2>tomorrow|today|(?:mon|tues|wednes|thurs|fri|satur|sun)day)(?: morning)?)?(?: (?:at|for) (?P<at2>\d{1,2}(?:[:.][0-5]\d)? ?(?:[ap]\.?m\.?)?))?$", re.I)


def _that_alarm(siris: "SirisAI", text: str, now: datetime) -> "QuickPlan | Question | None":
    """"Skip tomorrow's alarm", "turn off my 6 am alarm" (NEXT_VERSION). Skipping leaves the other days as they are."""
    from app.cortex import jot
    from app.cortex.quick import QuickPlan

    m = _ALARM_AT.match(text)
    if m is None or siris.tools.get("cancel_reminder") is None:
        return None
    zone, day, at = clock.get_zone(siris.settings.timezone), (m.group("day") or m.group("day2") or "").lower(), m.group("at") or m.group("at2")
    skip = m.group("v").lower() == "skip" or bool(day)   # "cancel tomorrow's alarm" isn't every weekday's
    if not skip and not at:
        return None
    rows = [(jot._due(r).astimezone(zone), r) for r in siris.reminders.list_pending() if r["message"] in ALARMS]  # noqa: SLF001
    here = now.astimezone(zone)
    if day:
        on = here.date() if day == "today" else here.date() + timedelta(days=1) if day == "tomorrow" else None
        rows = [(d, r) for d, r in rows if (d.date() == on if on else d.strftime("%A").lower() == day and (d.date() - here.date()).days < 7)]
    if at and (t := re.match(r"(\d{1,2})(?:[:.](\d\d))? ?([ap])?", at.lower())):
        h, half = int(t.group(1)), t.group(3)
        rows = [(d, r) for d, r in rows if d.minute == int(t.group(2) or 0) and (d.hour == h % 12 + (12 if half == "p" else 0) if half else d.hour in (h, h + 12))]
    rows = sorted(rows, key=lambda r: r[0])

    def off(due: datetime, row: dict[str, Any]) -> tuple[dict[str, Any], str]:
        when = _said_at(due, now, zone)
        if skip and row.get("repeats"):
            return {"reminder_id": row["id"], "only_this_time": True}, f"Okay, I'll skip the alarm {when}. The rest carry on as usual."
        also = f" It was {row['repeats']}, so none of them will go off now." if row.get("repeats") else ""
        return {"reminder_id": row["id"]}, f"Okay, the alarm {when} is cancelled.{also}"

    if not rows or len(rows) > 4:
        return None
    if len({d for d, _ in rows}) > 1 and (at or day):
        said = [_said_at(d, now, zone) for d, _ in rows]
        return Question([Option(f"{w} {w.replace(':', ' ')} {n}", "cancel_reminder", *off(d, r)) for (d, r), w, n in zip(rows, said, ("first one", "second one", "third one", "fourth one"), strict=False)],
                        text=f"Which alarm: {', '.join(said[:-1])} or {said[-1]}?")
    arguments, reply = off(*rows[0])
    return QuickPlan("cancel_reminder", arguments, reply)


def _stop_alarm(siris: "SirisAI", text: str) -> "QuickPlan | None":
    from app.cortex.quick import QuickPlan

    if not _STOP_ALARM.match(text) or siris.tools.get("cancel_reminder") is None:
        return None
    mine = [r for r in siris.reminders.list_pending() if r["message"] in ALARMS]
    if 2 <= len(mine) <= 4:   # 4.134.0: it went to the model, which picked one or said it had
        from app.cortex import jot

        zone, now = clock.get_zone(siris.settings.timezone), datetime.now(UTC)
        rows = sorted(mine, key=lambda r: str(r["due_at"]))
        said = [_said_at(jot._due(r), now, zone) for r in rows]  # noqa: SLF001
        return Question([Option(f"{w} {w.replace(':', ' ')} {n}", "cancel_reminder", {"reminder_id": r["id"]}, f"Okay, the alarm {w} is cancelled.") for r, w, n in zip(rows, said, ("first one", "second one", "third one", "fourth one"), strict=False)],
                        text=f"Which alarm: {', '.join(said[:-1])} or {said[-1]}?")
    if len(mine) != 1:   # none: it may be the house alarm
        return None
    return QuickPlan("cancel_reminder", {"reminder_id": mine[0]["id"]}, "Okay, your alarm's cancelled.")


def _snooze(siris: "SirisAI", text: str, now: datetime) -> "QuickPlan | None":
    from app.cortex import jot
    from app.cortex.quick import QuickPlan
    from app.plugins.builtin.reminders import SNOOZE_MINUTES, SNOOZE_WITHIN

    m = _SNOOZE.match(text)
    if m is None or siris.tools.get("snooze_reminder") is None:
        return None
    if until := re.match(r"^(?:until|till|to) (?P<to>.+)$", m.group("len") or "", re.I):   # 4.101.0: "snooze it until 5"
        from app.cortex import change

        last = siris.reminders.last_sent(now - SNOOZE_WITHIN)
        there = change._when(until.group("to"), now, now, clock.get_zone(siris.settings.timezone)) if last else []  # noqa: SLF001
        if not there or last is None:
            return None
        there = there[:1]
        return QuickPlan("snooze_reminder", {"in_minutes": round((there[0] - now).total_seconds() / 60, 3), "reminder_id": last["id"]},
                         f"Okay, again {_said_at(there[0], now, clock.get_zone(siris.settings.timezone))}: {last['message']}.")
    said = re.sub(r"^(?:for|in|another) ", "", m.group("len") or "", flags=re.I)
    span = timedelta(minutes=SNOOZE_MINUTES) if not said else jot.length(said) if re.fullmatch(jot.LENGTH, said, re.I) else None
    if span is None or (not re.match(r"^(?:snooze|remind)", text, re.I) and "more" not in text.lower() and "another" not in text.lower()):
        return None
    last = siris.reminders.last_sent(now - SNOOZE_WITHIN)
    if last is None:
        return None
    at = later.said_when(now + span, now, clock.get_zone(siris.settings.timezone))
    return QuickPlan("snooze_reminder", {"in_minutes": round(span.total_seconds() / 60, 3), "reminder_id": last["id"]}, f"Okay, again {at}: {last['message']}.")


def plan(siris: "SirisAI", text: str, now: datetime | None = None) -> "QuickPlan | Question | None":
    """`text` as app/cortex/spoken.py's `tidy` leaves it."""
    now = now or datetime.now(UTC)
    if found := (_that_alarm(siris, text, now) or _stop_alarm(siris, text)) or _snooze(siris, text, now):
        return found
    return (_through_the_day(siris, text, now) or _alarm(siris, text, now) or _reminder(siris, text, now)) if siris.tools.get("set_reminder") is not None else None


__all__ = ["plan", "take"]
