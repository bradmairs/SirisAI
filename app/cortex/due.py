"""When things are due (4.131.0): "when's my rego due?", "when does my passport expire?", "when is the car due for a
service?". It looks in what it's been told, your tasks, reminders, bills and calendar, without the model.

"My rego is due on 3 March" is how it's told. It's kept as one of your memories, with the year, and a reminder is offered.
Anything due within a fortnight is left alone: that's a task, not something to remember.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core.clock import get_zone
from app.cortex import sums
from app.cortex.instant import Instant, _now, _rx

if TYPE_CHECKING:
    from app.core.siris import SirisAI

_N = r"(?:(?:my|the|our|his|her|their) )?(?P<{0}>[\w'’ \-]{{2,40}}?)"
_FOR = r"(?: for (?:a |an |its |his |her )?(?P<{0}>[\w ]{{3,25}}?))?"
_RUN_OUT = r"(?:expire|run out|need(?:s)? renewing|need(?:s)? (?:to be )?(?:renewed|replaced|serviced))"
_WHEN = _rx(rf"(?:when|what (?:day|date))(?:'s| is| are) {_N.format('n')} (?:next )?(?:due|up)(?: next| again)?{_FOR.format('w')}(?: next| again)?"
            rf"|when (?:does|do|will) {_N.format('n2')} {_RUN_OUT}|when do (?:i|we) (?:need|have) to (?:renew|service|replace) {_N.format('n3')}(?: by| again| next)?"
            rf"|(?:is|are) {_N.format('n4')} due{_FOR.format('w4')}(?: (?:yet|soon|again|any time soon))")
_TOLD = _rx(rf"(?:remember(?: that)? |note(?: that)? )?(?P<n>(?:my|the|our) [\w'’ \-]{{2,40}}?|[a-z]+'s [\w \-]{{2,30}}?) (?P<how>(?:is|are|'s) (?:next )?(?:due|up)(?: for (?:a |an |its )?(?:[\w ]{{3,25}}?))?|(?:expires?|runs? out|ends?|needs? renewing))"
            r" (?:(?:on|by|in|at the (?P<edge>end|start) of) )?(?P<d>(?:the )?\d{1,2}(?:st|nd|rd|th)?(?: of)? [a-z]+(?: \d{4})?|[a-z]+ \d{1,2}(?:st|nd|rd|th)?(?:,? \d{4})?|[a-z]+(?: \d{4})?)")
_NOT_THINGS = re.compile(r"\b(?:it|that|this|he|she|they|next|train|bus|tram|flight|plane|parcels?|package|delivery|meeting|rain|timer|sun|moon|report|assignment|homework|essay|project|film|movie|episode|show|season|one)\b", re.I)
_ELSEWHERE = re.compile(r"\b(?:bills?|invoices?|renewals?|warranty|warranties|subscriptions?|tasks?|washing|dryer|dishwasher|cycle|battery|batteries)\b", re.I)   # answered better elsewhere
_SMALL = frozenset("my the our a an next again".split())
_MONTH_YEAR = re.compile(r"^([a-z]+)(?: (\d{4}))?$", re.I)
SOON = 14


def _day(said: str, today: date, edge: str | None = None) -> tuple[date, str] | None:
    """(the day, how it's written down). A month alone is its first day, written as the month."""
    said = re.sub(r",", "", said.lower()).strip()
    if m := _MONTH_YEAR.match(said):
        month = next((i for i, n in enumerate(sums._MONTHS, 1) if n == m.group(1) or len(m.group(1)) == 3 and n.startswith(m.group(1))), None)  # noqa: SLF001
        if month is None:
            return None
        year = int(m.group(2) or today.year + (month < today.month))
        first = date(year, month, 1)
        if edge == "end":
            first = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        return first, f"{'at the ' + edge + ' of' if edge else 'in'} {first:%B %Y}"
    try:
        found = sums._the_day(said, today)  # noqa: SLF001
    except ValueError:   # 31 April
        return None
    return (found, f"on {found.day} {found:%B %Y}") if found else None


_WRITTEN = re.compile(r"\b(?:on (?:the )?(\d{1,2}(?:st|nd|rd|th)?(?: of)? [a-z]+(?: \d{4})?)|(in|at the (?:end|start) of) ([a-z]+ \d{4}))\b", re.I)


def _dated(content: str, today: date) -> date | None:
    m = _WRITTEN.search(content)
    if m is None:
        return None
    edge = re.search("end|start", m.group(2) or "", re.I)
    found = _day(m.group(1) or m.group(3), today, edge.group().lower() if edge else None)
    return found[0] if found else None


def _away(day: date, today: date, by_month: bool = False) -> str:
    days = (day - today).days
    if days in (0, 1, -1):
        return {0: "today", 1: "tomorrow", -1: "yesterday"}[days]
    n = abs(days)
    said = f"{n} days" if n < 21 else f"{round(n / 7)} weeks" if n < 70 else f"{round(n / 30.4)} months" if n < 700 else f"{n / 365.25:.1f}".removesuffix(".0") + " years"
    about = "about " if by_month or n >= 21 else ""
    return f"in {about}{said}" if days > 0 else f"{about}{said} ago"


def _name(m: re.Match[str]) -> tuple[str, str]:
    got = m.groupdict()
    name = next((v for k, v in got.items() if k.startswith("n") and v), "")
    return name.strip(), (got.get("w") or got.get("w4") or "").strip()


_THEIRS = re.compile(r"^(?!(?:The|My|Our|It|What|That|Here|There)'?s?\b)([A-Z][a-z]+)'s\b")
_YEARLY = re.compile(r"\b(?:rego|registration|insurance|membership|service|check-?up|vaccinations?|vet|dentist|test|fee|licen[cs]e fee)\b", re.I)
_ABOUT = re.compile(r"\b(?:due|expir|run|renew|end|up for|service|valid)", re.I)


def _known(siris: "SirisAI", wanted: set[str]) -> list[dict[str, Any]]:
    """What it's been told about when `wanted` is due, the newest first. Somebody else's only when they were named."""
    from app.cortex import kept

    rows = [r for r in kept._every(siris) if wanted <= kept._stems(str(r["content"])) and _ABOUT.search(str(r["content"]))]  # noqa: SLF001
    return [r for r in rows if not (whose := _THEIRS.match(str(r["content"]))) or kept._stems(whose.group(1)) <= wanted]  # noqa: SLF001


def _when(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import kept
    from app.cortex.mine import _asks

    name, extra = _name(m)
    wanted = kept._stems(f"{name} {extra}") - _SMALL  # noqa: SLF001
    if not wanted or _NOT_THINGS.search(name) or _ELSEWHERE.search(name):
        return None
    today = _now(siris).date()
    told = _known(siris, wanted) if _asks(siris, "recall") else []
    full = f"{name} {extra}".strip()

    def fits(text: Any) -> bool:
        return wanted <= kept._stems(str(text or ""))  # noqa: SLF001

    def again(text: Any) -> bool:   # the reminder about it that was made when it was told
        return any(kept._stems(str(text)) == kept._stems(str(r["content"])) for r in told)  # noqa: SLF001

    def say(events: Any, tasks: Any, bills: Any) -> str | None:
        out = []
        if told:
            row = told[0]   # the newest: it was told again
            day = _dated(str(row["content"]), today)
            by_month = re.search(r"\bon \d", str(row["content"])) is None
            out.append(f"{kept._said(row)}{f', {_away(day, today, by_month)}' if day and day >= today else f': that was {_away(day, today, by_month)}' if day else ''}.")  # noqa: SLF001
        if isinstance(tasks, dict):
            for r in [r for g in ("overdue", "today", "week", "later") for r in tasks.get(g) or [] if isinstance(r, dict) and fits(r.get("title")) and not again(r["title"])][:2]:
                due = date.fromisoformat(str(r["due"])[:10]) if r.get("due") else None
                out.append(f"\"{str(r['title']).strip()}\" is on your list{f' for {sums._said(due, today)}, {_away(due, today)}' if due else ', without a date'}.")  # noqa: SLF001
        for b in [b for b in bills if fits(f"{b.get('service')} {b.get('label')}") and b.get("due_date")][:1] if isinstance(bills, list) else []:
            due = date.fromisoformat(str(b["due_date"])[:10])
            out.append(f"The {b.get('service') or name} {'renewal' if b.get('kind') == 'renewal' else 'bill'} is due {sums._said(due, today)}, {_away(due, today)}.")  # noqa: SLF001
        for e in events[:1] if isinstance(events, list) else []:
            if fits(e.get("summary")):
                on = datetime.fromisoformat(str(e["start"])).date()
                out.append(f"{e['summary']} is in your calendar for {sums._said(on, today)}, {_away(on, today)}.")  # noqa: SLF001
        if isinstance(tasks, dict) or not _asks(siris, "sirisos_facts"):
            for r in siris.reminders.list_pending():
                if fits(r["message"]) and not again(r["message"]) and not out:
                    at = datetime.fromisoformat(r["due_at"])
                    on = (at if at.tzinfo else at.replace(tzinfo=UTC)).astimezone(get_zone(siris.settings.timezone)).date()
                    out.append(f"You have a reminder, \"{r['message']}\", {sums._said(on, today)}.")  # noqa: SLF001
                    break
        if out:
            return " ".join(out[:3])
        if events is None and tasks is None and bills is None or re.search(r"\brun out\b", m.group(0), re.I):
            return None
        return (f"I don't know: it isn't in anything you've told me, your tasks, your bills or your calendar. "
                f"Tell me, like \"my {full} is due on 3 March\", and I'll remember.")

    return Instant([("calendar_find_event", {"name": full}), ("sirisos_facts", {"topic": "tasks"}), ("bills_upcoming", {})], say, optional=True)


def _tell(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import kept
    from app.cortex.quick import QuickPlan

    today = _now(siris).date()
    name = m.group("n")
    found = _day(m.group("d"), today, (m.group("edge") or "").lower() or None)
    if found is None or _NOT_THINGS.search(name):
        return None
    before_that = _replaced(siris, name)
    old = [kept._said(r) for r in _known(siris, kept._stems(name) - _SMALL)] if before_that else []  # noqa: SLF001
    if (found[0] - today).days <= SOON and not (before_that and found[0] >= today):
        return None
    day, written = found
    content = f"{name[0].upper()}{name[1:]} {m.group('how')} {written}"
    content = re.sub(r" 's ", "'s ", content)
    yours = re.sub(r"^my\b", "your", name, flags=re.I)
    message = f"{yours[0].upper()}{yours[1:]} {m.group('how')} {written}"
    month = (day - today).days > 300   # a passport takes longer to renew than a week
    before = datetime.combine(max(day - timedelta(days=30 if month else 7), today + timedelta(days=1)), datetime.min.time()).replace(hour=9)

    def offer() -> tuple[list[Any], str]:
        if siris.tools.get("set_reminder") is None:
            return [], ""
        step = QuickPlan("set_reminder", {"message": message, "at": before.strftime("%Y-%m-%dT%H:%M")}, f"Okay, I'll remind you on {sums._said(before.date(), today)}.")  # noqa: SLF001
        asks = f"Shall I remind you a {'month' if month else 'week'} before"
        if gone := _old_reminder(siris, old):   # only with a yes to exactly this
            return [step, QuickPlan("task_delete", {"task": gone["title"], "id": gone["id"]}, " ")], f"{asks}, and delete the old reminder, \"{gone['title']}\"?"
        return [step], f"{asks}?"

    return Instant([("remember", {"content": content}), *before_that], lambda *_f: f"I'll remember: {yours} {m.group('how')} {written}, {_away(day, today, written.startswith('in'))}{', instead of what you told me before' if before_that else ''}.",
                   offer=offer if (day - today).days > SOON else None)


def _old_reminder(siris: "SirisAI", old: list[str]) -> dict[str, Any] | None:
    """The one in Apple Reminders made from what's now out of date, when there's exactly one with those very words."""
    from app.cortex import tasks

    if not old or siris.tools.get("task_delete") is None or "task_delete" in siris.restricted_tool_names_to_exclude() | siris._guest_hidden_tools():  # noqa: SLF001
        return None
    try:
        same = [r for r in tasks.named(siris, old[0]) if str(r["title"]).strip().lower() == old[0].lower() and r.get("id")]
    except Exception:  # noqa: BLE001 - SirisOS isn't there: the new reminder is still offered
        return None
    return same[0] if len(same) == 1 else None


def _replaced(siris: "SirisAI", name: str) -> list[tuple[str, dict[str, Any]]]:
    """NEXT_VERSION: the calls that take away what it was told before, and the reminder made from it. Only a memory this
    file wrote itself, about exactly this: one with more in it is somebody's own note."""
    from app.cortex import kept
    from app.cortex.mine import _asks

    wanted = kept._stems(name) - _SMALL  # noqa: SLF001
    if not wanted or not _asks(siris, "recall", "delete_memory"):
        return []
    out: list[tuple[str, dict[str, Any]]] = []
    pending = siris.reminders.list_pending() if siris.tools.get("cancel_reminder") is not None else []
    for r in _known(siris, wanted):
        own = _TOLD.match(str(r["content"]))
        if own is None or kept._stems(own.group("n")) - _SMALL != wanted:  # noqa: SLF001
            continue
        out.append(("delete_memory", {"memory_id": r["id"]}))
        out += [("cancel_reminder", {"reminder_id": p["id"]}) for p in pending if str(p["message"]).lower() == kept._said(r).lower()]  # noqa: SLF001
    return out[:6]


_DONE = _rx(r"(?:i|we)(?:'ve| have)?(?: just)? (?:renewed|paid(?: for)?|sorted(?: out)?) (?P<n>(?:my|the|our|[a-z]+'s) [\w' \-]{2,40}?)(?: today| this morning| yesterday)?"
            r"|(?P<n2>(?:my|the|our|[a-z]+'s) [\w' \-]{2,40}?)(?:'s| is| has| was)?(?: just)?(?: been)? (?:renewed|paid|sorted)(?: now| today| yesterday)?")


def _renewed(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"I've renewed my rego": a yearly one is offered for the same day next year. Only for something it was told about."""
    from app.cortex import kept
    from app.cortex.mine import _asks
    from app.cortex.quick import QuickPlan

    name = (m.group("n") or m.group("n2")).strip()
    today, wanted = _now(siris).date(), kept._stems(name) - _SMALL  # noqa: SLF001
    known = _known(siris, wanted) if wanted and _asks(siris, "recall", "remember", "delete_memory") else []
    own = _TOLD.match(str(known[0]["content"])) if known else None
    if own is None:
        return None
    was = _dated(str(known[0]["content"]), today)
    yours = re.sub(r"^my\b", "your", name, flags=re.I)
    if was is None or not _YEARLY.search(name) or not -60 <= (was - today).days <= 90:
        return Instant([], lambda: f"Good. When is it next due? Say \"{name} is due on\" and the date, and I'll remember that instead.")
    year = was.year + 1
    day = was.replace(year=year, day=min(was.day, 28) if was.month == 2 else was.day)
    by_month = re.search(r"\bon (?:the )?\d", str(known[0]["content"])) is None
    written = f"in {day:%B %Y}" if by_month else f"on {day.day} {day:%B %Y}"
    content = f"{own.group('n')[0].upper()}{own.group('n')[1:]} {own.group('how')} {written}"

    def offer() -> tuple[list[Any], str]:
        steps = [QuickPlan("remember", {"content": content}, f"Okay, I'll remember: {yours} {own.group('how')} {written}.")]
        steps += [QuickPlan(tool, arguments, " ") for tool, arguments in _replaced(siris, name)]
        if siris.tools.get("set_reminder") is not None:
            before = datetime.combine(day - timedelta(days=7), datetime.min.time()).replace(hour=9)
            steps.append(QuickPlan("set_reminder", {"message": f"{yours[0].upper()}{yours[1:]} {own.group('how')} {written}", "at": before.strftime("%Y-%m-%dT%H:%M")}, "I'll remind you a week before."))
            return steps, f"Shall I put {yours} down as due again {written}, and remind you a week before?"
        return steps, f"Shall I put {yours} down as due again {written}?"

    return Instant([], lambda: "Good.", offer=offer)


_ALL_DUE = _rx(r"what(?:(?: things)? (?:have i got|do i have))?(?:'s| is| are)? (?:due|expiring|coming up for renewal)(?: (?:for renewal|to be renewed))? (?:this year|next year|in the next (?:few|couple of|\d+) months|in the coming months)"
               r"|what(?:'s| is| are)?(?: things)? expir(?:es|ing)(?: soon| next| this year)?|what (?:needs|do i need to|will i need to) renew(?:ing)?(?: soon| next| this year)?|what renewals (?:have i got|do i have|are)(?: coming up| next| this year)*|(?:list|show(?: me)?|what are) my (?:due dates|renewals|expiry dates)")


def _all_due(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """Everything it's been told is due or expires, the soonest first (NEXT_VERSION)."""
    from app.cortex import kept
    from app.cortex.instant import _join
    from app.cortex.mine import _asks

    if not _asks(siris, "recall"):
        return None
    today = _now(siris).date()
    said_ = m.group(0).lower()
    reach = 190 if "months" in said_ else 366 if "this year" in said_ else 100000
    rows = []
    for r in kept._every(siris):  # noqa: SLF001
        own = _TOLD.match(str(r["content"]))
        if own is not None and (on := _dated(str(r["content"]), today)) is not None and -60 <= (on - today).days <= reach:
            rows.append((on, re.sub(r"^my\b", "your", own.group("n"), flags=re.I), re.search(r"\bon (?:the )?\d", str(r["content"])) is None))
    rows.sort()
    seen: dict[str, date] = {}
    for on, name, by_month in rows:
        said = f"{name[0].lower() if name.lower().startswith(('your', 'the', 'our')) else name[0]}{name[1:]} {'was due ' if on < today else ''}{'in ' + format(on, '%B %Y') if by_month else f'on {on.day} {on:%B %Y}'} ({_away(on, today, by_month)})"
        seen.setdefault(said, on)

    def say(bills: Any) -> str:
        soon = [b for b in bills if isinstance(b, dict) and b.get("due_date") and b.get("kind") == "renewal"] if isinstance(bills, list) else []
        for b in soon[:4]:
            d = date.fromisoformat(str(b["due_date"])[:10])
            seen.setdefault(f"{b.get('service') or b.get('label')} on {d.day} {d:%B} ({_away(d, today)})", d)
        both = sorted(seen, key=lambda s: seen[s])[:10]
        if not both:
            return "Nothing that I've been told about. Say something like \"my rego is due on 3 March\" and I'll keep track of it."
        text = _join(both)
        return f"{text[0].upper()}{text[1:]}."

    return Instant([("bills_upcoming", {})], say, optional=True)


SHAPES = [("told due", _TOLD, _tell), ("all due", _ALL_DUE, _all_due), ("when due", _WHEN, _when), ("renewed", _DONE, _renewed)]
