"""Your own numbers, without the model (4.100.0).

"What did I spend on fuel last month?", "what's left in groceries?", "how are my goals going?", "what did I do last
Saturday?", "when did I last go to Bunnings?" come from SirisOS; water, coffee and weight from Health; jobs around the
house from what you've told SirisAI. A model reading a page of figures sometimes adds them up wrongly. Here the figure
said is the figure kept.

Logging works the same way: "I had two coffees", "500 ml of water", "I weigh 82.5", "I changed the water filter". What
was logged is said back with the day's total. Money and health are kept out of what a hosted model could see later.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _count, _join, _Miss, _now, _rows, _rx, _some

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan

PRIVATE = frozenset({"sirisos_facts", "health_log"})   # kept here, as health and bills are
_DAY = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
_MONTH = r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
_PERIOD = rf"(?:(?:so far )?(?:this|last) (?:week|month|year)|(?:in )?the last (?:30 days|month)|in {_MONTH}|today|yesterday|(?:on |last ){_DAY}|this (?:morning|weekend)|last weekend)"


_FUEL = frozenset({"fuel", "petrol"})   # the budget may call it either


def _asks(siris: "SirisAI", *names: str) -> bool:
    return all(siris.tools.get(n) is not None for n in names)


def _money(value: Any) -> str:
    amount = float(value)
    return f"{'-' if amount < 0 else ''}${abs(amount):,.0f}" if amount == round(amount) else f"{'-' if amount < 0 else ''}${abs(amount):,.2f}"


def _on(iso: str, today: date) -> str:
    from app.household.done_log import ago

    return ago(date.fromisoformat(iso[:10]), today)


def _when(siris: "SirisAI", said: str | None) -> tuple[dict[str, str], str]:
    """(what to ask SirisOS for, how to say it)."""
    today = _now(siris).date()
    said = re.sub(r"^(?:so far|in(?= the)|on) ", "", (said or "this month").lower().strip())
    named = {"this week": "this-week", "last week": "last-week", "this month": "this-month", "last month": "last-month", "this year": "this-year", "the last 30 days": "last-30-days", "the last month": "last-30-days"}
    if said in named:
        return {"period": named[said]}, {"the last month": "in the last 30 days", "the last 30 days": "in the last 30 days"}.get(said, said)

    def span(a: date, b: date) -> dict[str, str]:
        return {"start": a.isoformat(), "end": min(b, today).isoformat()}

    if said == "last year":
        return span(date(today.year - 1, 1, 1), date(today.year - 1, 12, 31)), said
    if said in ("today", "this morning"):
        return span(today, today), said
    if said == "yesterday":
        return span(today - timedelta(days=1), today - timedelta(days=1)), said
    if said in ("this weekend", "last weekend"):
        saturday = today - timedelta(days=(today.weekday() - 5) % 7)
        if said == "last weekend" and today.weekday() >= 5:
            saturday -= timedelta(days=7)
        return span(saturday, saturday + timedelta(days=1)), said
    if m := re.fullmatch(rf"in ({_MONTH})", said):
        month = [x.lower() for x in ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")].index(m.group(1)) + 1
        year = today.year if month <= today.month else today.year - 1
        after = date(year + month // 12, month % 12 + 1, 1)
        return span(date(year, month, 1), after - timedelta(days=1)), f"in {m.group(1).title()}{'' if year == today.year else f' {year}'}"
    if m := re.fullmatch(rf"(?:last )?({_DAY})", said):
        wanted = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday").index(m.group(1))
        on = today - timedelta(days=(today.weekday() - wanted) % 7 or 7)
        return span(on, on), f"on {m.group(1).title()}"
    raise _Miss


# ---- money ----

_SPENT = _rx(rf"(?:how much|what) (?:did|have|has) (?:i|we)(?: already)? (?:spend|spent)(?: (?:on|at|in|for) (?:the |my )?(?P<q>(?!the last)[\w' &-]+?))?(?: (?P<when>{_PERIOD}))?|(?:what(?:'s| is|'ve)|how much is) my (?P<q2>[\w' &-]+?) spend(?:ing)?(?: (?P<when2>{_PERIOD}))?")
_LEFT = _rx(r"(?:what(?:'s| is)|how much(?: money)?(?: is| do (?:i|we) have)?) left (?:in|for|on) (?:the |my |our )?(?P<line>[\w' &-]+?)(?: budget)?(?: this month)?|how much (?:can|could) (?:i|we) (?:still )?spend on (?P<line2>[\w' &-]+?)(?: this month)?")
_BUDGET = _rx(r"how(?:'s| is) (?:the|my|our) budget(?: (?:going|looking|doing|this month))*|(?:am i|are we) (?:over|under|on|within)(?: the| my| our)? budget(?: this month)?|(?:what(?:'s| is)|how much is) left in (?:the|my|our) budget(?: this month)?")
_SUBS = _rx(r"(?:what|which) subscriptions (?:do (?:i|we) (?:have|pay for)|am i paying for)|(?:how much|what) (?:do|are) my subscriptions (?:cost(?:ing)?(?: me)?|come to)(?: (?:a|per|each|every) month)?|(?:list|show me) my subscriptions|what am i subscribed to")


def _spent(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "sirisos_facts"):
        return None
    on = (m.group("q") or m.group("q2") or "").strip()
    try:
        ask, said = _when(siris, m.group("when") or m.group("when2"))
    except _Miss:
        return None
    if re.fullmatch(r"(?:it|that|this|them|everything|total|average|money)", on, re.I):
        return None

    words = [on[:-1] if len(on) > 4 and on.endswith("s") and not on.endswith("ss") else on]   # "coffees" is "coffee" on a statement
    if on.lower() in _FUEL:
        words = [on, *(_FUEL - {on.lower()})]

    def say(*all_found: Any) -> str:
        found = max((f for f in all_found if isinstance(f, dict) and f.get("spent") is not None), key=lambda f: f.get("count") or 0, default=None)
        if found is None:
            raise _Miss
        until, today = found.get("data_until"), _now(siris).date()
        end = min(date.fromisoformat(str(found.get("to") or today)[:10]), today)
        if not until:
            return "SirisOS has no bank transactions yet, so I can't say."
        stale = date.fromisoformat(str(until)[:10]) < end - timedelta(days=1)
        where = f" on {on}" if on else ""
        note = f" The bank file only goes to {date.fromisoformat(until[:10]):%A %-d %B}, so there may be more." if stale else ""
        if not found.get("count"):
            return f"Nothing{where} {said} that SirisOS can see.{note}"
        shops = [f"{s['name']} {_money(s['spent'])}" for s in (found.get("by_shop") if on else found.get("by_line")) or [] if s.get("name")]
        most = f" {'Mostly' if len(shops) > 1 else 'At'} {_join(shops[:3])}." if len(shops) > 1 else ""
        return f"{_money(found['spent'])}{where} {said}, over {_count(int(found['count']), 'payment')}.{most}{note}"

    return Instant([("sirisos_facts", {"topic": "spending", **({"q": w} if w else {}), **ask}) for w in words], say)


def _left(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    wanted = (m.group("line") or m.group("line2") or "").lower().strip()
    if not _asks(siris, "sirisos_facts") or wanted in ("budget", ""):
        return None

    def say(found: Any) -> str:
        lines = [r for r in (found.get("lines") if isinstance(found, dict) else None) or [] if r.get("name")]
        fits = [r for r in lines if r["name"].lower() == wanted] or [r for r in lines if {w.rstrip("s") for w in wanted.split()} <= {w.rstrip("s") for w in re.findall(r"\w+", r["name"].lower())}]
        if len(fits) != 1:
            raise _Miss
        r = fits[0]
        if r["left"] < 0:
            return f"{r['name']} is {_money(-r['left'])} over: {_money(r['spent'])} spent of {_money(r['plan'])}."
        return f"{_money(r['left'])} left for {r['name']}: {_money(r['spent'])} spent of {_money(r['plan'])}."

    return Instant([("sirisos_facts", {"topic": "budget"})], say)


def _budget(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "sirisos_facts"):
        return None

    def say(found: Any) -> str:
        lines = [r for r in (found.get("lines") if isinstance(found, dict) else None) or [] if r.get("plan")]
        if not lines:
            raise _Miss
        over = [f"{r['name']} by {_money(r['spent'] - r['plan'])}" for r in lines if r["spent"] > r["plan"]]
        total, plan = float(found.get("spent") or 0), sum(r["plan"] for r in lines)
        text = f"{_money(total)} spent of {_money(plan)} planned this month."
        return f"{text} Over on {_some(over, 3)}." if over else f"{text} Nothing's over."

    return Instant([("sirisos_facts", {"topic": "budget"})], say)


def _subs(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "sirisos_facts"):
        return None

    def say(found: Any) -> str:
        if not isinstance(found, dict) or not isinstance(found.get("items"), list):
            raise _Miss
        items = sorted((r for r in found["items"] if r.get("subscription") and r.get("amount") and r.get("status") not in ("ignore", "cancelling")), key=lambda r: -float(r["amount"]))
        if not items:
            return "SirisOS hasn't found any in your bank transactions."
        up = [f"{r['name']} went up from {_money(r['was'])}" for r in items if r.get("was") and float(r["was"]) < float(r["amount"])]
        return (f"{_count(len(items), 'subscription')}, about {_money(round(float(found['subscriptions_per_month'])))} a month: {_some([r['name'] + ' ' + _money(r['amount']) for r in items], 6)}."
                + (f" {_join(up[:2])}." if up else ""))

    return Instant([("sirisos_facts", {"topic": "subscriptions"})], say)


# ---- what you've done and what's planned ----

_GOALS = _rx(r"how(?:'re| are| is|'s) (?:my|the) (?:yearly |year's )?goals?(?: (?:going|looking|doing|coming along|tracking))*|(?:what(?:'s| is) )?my goals? progress|am i on (?:track|pace) (?:with|for) my goals|what are my goals(?: this year)?|which goals am i behind on")
_PLAN = _rx(r"what(?:'s| is) (?:my plan(?: (?:for )?today)?|the plan (?:for )?today)|what should i (?:do|be doing|work on|focus on|do first) (?:next|now|today)|what(?:'s| is) (?:the |my )?(?:most important|main|top|number one) (?:thing|task|job|priority)(?: (?:for |to do )?today)?|what's next on my plan")
_DID = _rx(rf"what did (?:i|we) (?:do|get up to|get done)(?: on)? (?P<when>today|yesterday|(?:on |last )?{_DAY}|this week|last week|last weekend|this weekend)")
_WALKED = _rx(rf"how (?:far|much) (?:have|did) i walk(?:ed)?(?: (?P<when>{_PERIOD}))|how many (?:walks|hikes) (?:have i (?:done|been on)|did i do)(?: (?P<when2>{_PERIOD}))")
_LAST = _rx(r"(?:when(?:'s| is| was) the last time (?:i|we)|when did (?:i|we) last|how long (?:ago did (?:i|we)(?: last)?|since (?:i|we)(?: last)?|has it been since (?:i|we)(?: last)?)) (?P<what>[\w' &-]{3,60}?)")
_OFTEN = _rx(r"how often do (?:i|we) (?P<what>[\w' &-]{3,60}?)")
_DUE = _rx(r"what (?:am i|are we) (?:due|overdue) (?:to do|for)(?: around the house)?|what (?:jobs|chores) (?:are|am i) (?:due|overdue|behind on)(?: around the house)?|what have i been putting off")
_SEEN = re.compile(r"^(?:see|saw|seen|catch up with|caught up with|visit|visited|talk(?:ed)? to|sp(?:eak|oke) (?:to|with)|have (?:lunch|dinner|coffee) with) (?P<who>[a-z][\w' -]+)$", re.I)
_NOT_JOBS = re.compile(r"^(?:drink|have a (?:drink|coffee|shower)|sleep|slept|eat|ate|wake|woke|poo|weigh|email|e-mail|reply|hear|watch|say|said|ask|tell|talk to you|update you)\b", re.I)


def _goals(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "sirisos_facts"):
        return None

    def say(found: Any) -> str:
        goals = found.get("goals") if isinstance(found, dict) else None
        if not isinstance(goals, list):
            raise _Miss
        if not goals:
            return "No goals are set for this year in SirisOS."
        behind = [g for g in goals if g.get("state") == "behind"]
        done, on = sum(g.get("state") == "done" for g in goals), sum(g.get("state") == "on_track" for g in goals)

        def one(g: dict[str, Any]) -> str:
            far = f" ({g['value']:g} of {g['target']:g}{' ' + g['unit'] if g.get('unit') else ''})" if isinstance(g.get("value"), (int, float)) and g.get("target") else ""
            return f"{g['title']}{far}"

        parts = [f"{done} done" if done else "", f"{on} on track" if on else "", f"{len(behind)} behind" if behind else ""]
        text = f"{_count(len(goals), 'goal')}: {_join(parts)}." if any(parts) else f"{_count(len(goals), 'goal')}, none started."
        if behind:
            text += f" Behind: {_some([one(g) for g in behind], 3)}."
            step = next((g["step"]["text"] for g in behind if (g.get("step") or {}).get("text")), None)
            text += f" {step}" if step else ""
        return text

    return Instant([("sirisos_facts", {"topic": "goals"})], say)


def _hour(hm: str) -> str:
    h, _, mins = hm.partition(":")
    return f"{(int(h) % 24 - 1) % 12 + 1}{'' if mins == '00' else ':' + mins} {'am' if int(h) % 24 < 12 else 'pm'}"


def _plan(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "sirisos_facts"):
        return None

    def say(found: Any) -> str:
        blocks = found.get("blocks") if isinstance(found, dict) else None
        if not isinstance(blocks, list):
            raise _Miss
        left = found.get("left") or []
        if not blocks:
            return f"Nothing's planned for the rest of today{f', but {_count(len(left), "task")} would not fit' if left else ''}."
        now = f"{_now(siris):%H:%M}"
        coming = [b for b in blocks if str(b.get("end") or "") > now] or blocks
        text = _join([f"{b['title']} at {_hour(b['start'])}" for b in coming[:5]], "then")
        return f"{text}." + (f" And {len(coming) - 5} more." if len(coming) > 5 else "") + (f" {_count(len(left), 'task')} won't fit today." if left else "")

    return Instant([("sirisos_facts", {"topic": "plan"})], say)


def _did(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "sirisos_facts"):
        return None
    try:
        ask, said = _when(siris, m.group("when"))
    except _Miss:
        return None

    def say(found: Any) -> str:
        events = found.get("events") if isinstance(found, dict) else None
        if not isinstance(events, list):
            raise _Miss
        if not events:
            return f"SirisOS has nothing kept {'for today yet' if said == 'today' else said}."
        by: dict[str, list[str]] = {}
        for e in events:
            by.setdefault(str(e.get("kind") or ""), []).append(str(e.get("title") or "").strip())
        titles = [t for kind, ts in by.items() for t in (list(dict.fromkeys(t for t in ts if t))[:3] + ([f"{len(set(ts)) - 3} more like that"] if len(set(ts)) > 3 else []))]
        return f"{said[0].upper()}{said[1:]}: {_some(titles, 8)}."

    return Instant([("sirisos_facts", {"topic": "day", **ask})], say)


def _walked(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "sirisos_facts"):
        return None
    try:
        ask, said = _when(siris, m.group("when") or m.group("when2"))
    except _Miss:
        return None

    def say(found: Any) -> str:
        if not isinstance(found, dict) or found.get("count") is None:
            raise _Miss
        if not found["count"]:
            return f"No walks {said} in SirisTrails."
        return f"{found.get('km') or 0:g} km over {_count(found['count'], 'walk')} {said}" + (f", climbing {found['ascent_m']:,} m" if found.get("ascent_m") else "") + "."

    return Instant([("sirisos_facts", {"topic": "walks", **ask})], say)


def _last(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """What you've told SirisAI first; then SirisOS's year; people from the calendar."""
    from app.household import done_log

    what, today = m.group("what").strip(), _now(siris).date()
    if (known := done_log.last(siris, what)) is not None and _asks(siris, "when_last"):
        return Instant([("when_last", {"what": what})], lambda found: found.get("text") or known["text"])
    if (who := _SEEN.match(what)) and _asks(siris, "people_last_seen"):
        def seen(found: Any) -> str:
            if not isinstance(found, dict) or not found.get("last"):
                raise _Miss
            return f"{_on(found['last'], today)[0].upper()}{_on(found['last'], today)[1:]}: {found.get('what') or 'you caught up'}."
        return Instant([("people_last_seen", {"name": who.group("who")})], seen)
    if (rang := re.match(r"^(?:call(?:ed)?|r[aiu]ng|phoned?) (?P<who>(?:my )?[\w' -]+)$", what, re.I)) and _asks(siris, "when_last", "did_it"):
        whom = re.sub(r"^my ", "your ", rang.group("who"), flags=re.I)
        return Instant([], lambda: f"You haven't told me of a call to {whom}. Say \"I called {rang.group('who')}\" when you do, and I'll keep track.")
    if not _asks(siris, "sirisos_facts") or _NOT_JOBS.match(what):
        return None
    q = re.sub(r"^(?:go(?:ne)? to|been to|(?:go(?:ne)?|been|went) (?:for|on)|went to|do(?:ne)?|did|have|had|eat|cook(?:ed)?|make|made|train(?:ed)?|walk(?:ed)?(?: (?:to|up|around|at|in))?|hike[d]?(?: (?:to|up))?|shop(?:ped)? at|buy(?: from| at)?|bought(?: from| at)?|play(?:ed)?|visit(?:ed)?|climb(?:ed)?)\s+", "", what, flags=re.I)
    q = re.sub(r"^(?:the|my|our|a|an|some) ", "", q, flags=re.I)
    if q == what or len(q) < 3 or len(q.split()) > 4:   # a job it wasn't told about: the model may find it in your notes
        return None

    def say(found: Any) -> str:
        # SirisOS looks for the letters anywhere ("run" is in "prune"): only whole words count here.
        word = re.compile(rf"\b{re.escape(q)}(?:s|es|ning|ing)?\b", re.I)
        hits = [e for e in (found.get("events") if isinstance(found, dict) else None) or []
                if e.get("day") and word.search(" ".join(str(x) for x in (e.get("title"), e.get("detail"), *(e.get("shops") or []))))]
        if not hits:
            raise _Miss
        first, more = hits[0], (found.get("count") or 0) > len(found["events"])
        when, days = _on(first["day"], today), len({e["day"] for e in hits})
        times = f" That's {'at least ' if more else ''}{days} days in the last year." if days > 1 else ""
        return f"{when[0].upper()}{when[1:]}: {str(first.get('title') or q).strip().rstrip('.')}.{times}"

    return Instant([("sirisos_facts", {"topic": "search", "q": q})], say)


def _often(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.household import done_log

    known = done_log.last(siris, m.group("what"))
    if known is None or not _asks(siris, "when_last"):
        return None
    if known["usual_days"] is None:
        return Instant([("when_last", {"what": m.group("what")})], lambda f: f"I've only been told of {_count(known['times'], 'time')}, so I can't say yet. {known['text']}")
    return Instant([("when_last", {"what": m.group("what")})], lambda f: f"About every {done_log.span(known['usual_days'])}, from {known['times']} times. {known['text'].split(' It')[0]}")


def _due(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.household import done_log

    if not _asks(siris, "when_last"):
        return None
    if not done_log.every(siris):
        return Instant([], lambda: "Nothing I know of: you haven't told me about any jobs yet. Say \"I changed the water filter\" when you do one, and I'll keep track.")

    def say(found: Any) -> str:
        rows = found.get("overdue") or []
        return f"{_count(len(rows), 'thing')} overdue: {'; '.join(r['text'] for r in rows[:4])}." if rows else "Nothing you've told me about has gone longer than usual."

    return Instant([("when_last", {})], say)


# ---- health ----

_HAD = _rx(r"how much (?P<what>water|caffeine|coffee|alcohol) (?:have i (?:had|drunk)|did i (?:have|drink))(?: (?:so far|today))*|how many (?P<what2>coffees|drinks|calories) (?:have i (?:had|eaten|burn(?:ed|t))|did i (?:have|eat|burn))(?: (?:so far|today))*")
_WEIGHT = _rx(r"(?:what(?:'s| is) my (?:current )?weight|(?:what|how much) do i weigh)(?: (?:now|today))?|what did i (?:last )?weigh(?: last)?|(?:how(?:'s| is) my weight(?: (?:going|looking|changing|trending))?|(?:have|am) i (?:lost|losing|gained|gaining) weight)(?: this month)?")
_BEAT = _rx(r"(?:what(?:'s| is)|how(?:'s| is)) my (?:resting )?(?:heart rate|pulse)(?: (?:today|now|lately))?")


def _latest(siris: "SirisAI", metric: str, days: int) -> list[tuple[str, float]]:
    return siris.health.series(metric, (_now(siris).date() - timedelta(days=days)).isoformat())


def _had(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    what = (m.group("what") or m.group("what2")).lower()
    if not _asks(siris, "health_history"):
        return None
    burnt = bool(re.search(r"\bburn", m.group(0), re.I))
    metric = {"water": "water_ml", "alcohol": "alcohol_drinks", "drinks": "alcohol_drinks", "calories": "active_energy_kcal" if burnt else "meal_kcal_estimate"}.get(what, "caffeine_mg")
    today = _now(siris).date().isoformat()

    def say(found: Any) -> str:
        got = ((found.get("metrics") if isinstance(found, dict) else None) or {}).get(metric)
        n = float(got["average"]) if got else 0.0
        if not n:
            return {"water_ml": "No water logged today.", "caffeine_mg": "No caffeine logged today.", "alcohol_drinks": "No drinks logged today."}.get(metric, "No meals logged today." if not burnt else "Nothing's come through from your Watch yet today.")
        if metric == "water_ml":
            return f"{_litres(n)} of water so far today."
        if metric == "caffeine_mg":
            return f"{n:,.0f} mg of caffeine so far today, about {_count(max(1, round(n / 80)), 'coffee')}."
        return f"{n:g} {'drink' if n == 1 else 'drinks'} logged today." if metric == "alcohol_drinks" else f"{n:,.0f} active calories burned so far today." if burnt else f"About {n:,.0f} calories, from the meals you've logged today."

    return Instant([("health_history", {"start": today, "metrics": metric})], say)


def _litres(ml: float) -> str:
    return f"{ml / 1000:.2f}".rstrip("0").rstrip(".") + (" litre" if ml == 1000 else " litres") if ml >= 1000 else f"{ml:g} ml"


def _weight(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "health_history"):
        return None
    today = _now(siris).date()

    def say(_found: Any) -> str:
        rows = _latest(siris, "weight_kg", 90)
        if not rows:
            raise _Miss
        day, kg = rows[-1]
        text = f"{kg:.1f}".removesuffix(".0") + f" kg, {_on(day, today)}."
        month = [r for r in rows if r[0] <= (date.fromisoformat(day) - timedelta(days=25)).isoformat()]
        asked = re.search(r"\b(?P<way>los|gain)(?:t|ing|ed) weight", m.group(0), re.I)
        if asked:   # 4.108.0: a yes or no, against the earliest reading in the month when there's no older one
            before = month[-1:] or [r for r in rows if r[0] <= (date.fromisoformat(day) - timedelta(days=5)).isoformat()][:1]
            if not before:
                return f"I can't say yet: {text} I need an earlier weight to compare it with."
            gap = kg - before[0][1]
            since = f"on {date.fromisoformat(before[0][0]):%-d %B}"
            if abs(gap) < 0.3:
                return f"No, you're steady: {text[:-1].split(',')[0]}, about the same as {since}."
            return f"{'Yes' if (gap < 0) == (asked.group('way').lower() == 'los') else 'No, the other way'}: {abs(gap):.1f} kg {'lost' if gap < 0 else 'gained'} since {date.fromisoformat(before[0][0]):%-d %B}. You're {text[:-1].split(',')[0]} now."
        if month:
            gap = kg - month[-1][1]
            text += f" That's {abs(gap):.1f} kg {'more' if gap > 0 else 'less'} than on {date.fromisoformat(month[-1][0]):%-d %B}." if abs(gap) >= 0.1 else f" The same as on {date.fromisoformat(month[-1][0]):%-d %B}."
        return text

    return Instant([("health_history", {"start": (today - timedelta(days=90)).isoformat(), "end": today.isoformat(), "metrics": "weight_kg"})], say)


def _beat(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "health_history"):
        return None
    today = _now(siris).date()

    def say(_found: Any) -> str:
        rows = _latest(siris, "resting_heart_rate", 30)
        if not rows:
            raise _Miss
        day, bpm = rows[-1]
        usual = [v for _, v in rows[:-1]]
        mean = sum(usual) / len(usual) if len(usual) >= 5 else None
        return f"Your resting heart rate was {bpm:.0f} {_on(day, today)}" + (f", against {mean:.0f} usually." if mean else ".")

    return Instant([("health_history", {"start": (today - timedelta(days=30)).isoformat(), "end": today.isoformat(), "metrics": "resting_heart_rate"})], say)


# ---- things you own, parcels, news ----

_WARRANTY = _rx(r"is (?:the|my|our) (?P<what>[\w' -]+?) (?:still )?(?:under|in) warranty(?: still)?|when does (?:the|my|our) (?P<what2>[\w' -]+?)(?:'s)? warranty (?:end|run out|expire)|when did (?:i|we) (?:buy|get) (?:the|my|our) (?P<bought>[\w' -]+?)|how (?:old is|long have (?:i|we) had) (?:the|my|our) (?P<bought2>[\w' -]+?)")
_NEWS = _rx(r"what(?:'s| is)(?: in| on)? the (?:latest )?(?:news|headlines)(?: today)?|(?:read me|give me|tell me) (?:the |today's )?(?:news|headlines)|any news(?: today)?|what(?:'s| is) happening in the (?:news|world)")
_AUTO = _rx(r"what (?:did|have) you (?:do|done)(?: (?:today|by yourself|on your own|for me|overnight|last night|lately))+")
_ON_PLEX = _rx(r"(?:is|are|do (?:i|we) have|have (?:i|we) got) (?P<t>[\w' :&!-]{2,60}?) on plex|does plex have (?P<t2>[\w' :&!-]{2,60}?)")


def _warranty(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    bought = m.group("bought") or m.group("bought2")
    what = bought or m.group("what") or m.group("what2")
    if not _asks(siris, "things_find") or len(what.split()) > 5:
        return None

    def say(found: Any) -> str:
        rows, today = _rows(found), _now(siris).date()
        if len(rows) != 1:
            if rows and not bought:
                return " ".join(_covered(r, today) for r in rows[:3])
            raise _Miss
        r = rows[0]
        if not bought:
            return _covered(r, today)
        if not r.get("bought"):
            raise _Miss
        extra = [f"from {r['shop']}" if r.get("shop") else "", f"for {_money(r['price'])}" if r.get("price") else ""]
        return f"You bought the {r['name']} {_on(r['bought'], today)}{''.join(' ' + e for e in extra if e)}."

    return Instant([("things_find", {"query": what})], say)


def _covered(r: dict[str, Any], today: date) -> str:
    if not r.get("warranty_until"):
        return f"I don't have a warranty down for the {r['name']}."
    end = date.fromisoformat(str(r["warranty_until"])[:10])
    from app.household.done_log import span

    said = f"{end.day} {end:%B %Y}"
    return f"Yes, the {r['name']} is covered until {said}, another {span((end - today).days)}." if end >= today else f"No, the {r['name']}'s warranty ended {said}. Consumer law may still cover a fault."


def _news(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "news_brief"):
        return None

    def say(found: Any) -> str:
        stories = [str(s["title"]).strip().rstrip(".") for s in (found.get("stories") if isinstance(found, dict) else None) or [] if s.get("title")]
        if not stories:
            raise _Miss
        return "The headlines:\n" + "\n".join(f"- {t}" for t in stories[:6])

    return Instant([("news_brief", {})], say)


def _auto(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    def say(found: Any) -> str:
        if not isinstance(found, dict) or not found.get("summary"):
            raise _Miss
        return str(found["summary"])

    return Instant([("what_did_you_do", {"hours": 24})], say) if _asks(siris, "what_did_you_do") else None


def _on_plex(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    title = (m.group("t") or m.group("t2")).strip()
    if not _asks(siris, "plex_search") or re.match(r"^(?:any(?:one|body|thing)|who|what|it|that|there)\b", title, re.I):
        return None

    def say(found: Any) -> str:
        wanted = re.sub(r"\W+", " ", re.sub(r"^the ", "", title.lower())).strip()
        rows = [r for r in _rows(found) if r.get("type") in ("movie", "show") and r.get("title")]
        hits = [r for r in rows if re.sub(r"\W+", " ", re.sub(r"^the ", "", str(r["title"]).lower())).strip() == wanted] or [r for r in rows if wanted in re.sub(r"\W+", " ", str(r["title"]).lower())]
        if not hits:
            return f"No, I can't find {title} on Plex."
        return f"Yes: {_some(list(dict.fromkeys(str(r['title']) + (f' ({r["year"]})' if r.get('year') else '') for r in hits)), 4)}."

    return Instant([("plex_search", {"query": title})], say)


SHAPES = [("spent", _SPENT, _spent), ("budget", _BUDGET, _budget), ("left in", _LEFT, _left), ("subscriptions", _SUBS, _subs), ("goals", _GOALS, _goals), ("plan today", _PLAN, _plan),
          ("did", _DID, _did), ("walked", _WALKED, _walked), ("bought", _WARRANTY, _warranty), ("last did", _LAST, _last), ("how often", _OFTEN, _often), ("due jobs", _DUE, _due), ("had", _HAD, _had),
          ("weight", _WEIGHT, _weight), ("heart", _BEAT, _beat), ("news", _NEWS, _news), ("by itself", _AUTO, _auto), ("on plex", _ON_PLEX, _on_plex)]


# ---- telling it ----

_N = r"(?P<n>\d+(?:\.\d+)?|a|an|one|two|three|four|five|six|half a|another|a couple of)"
_LOG = r"(?:(?:log|add|record|track|note)(?: that)?(?: i(?:'ve)? (?:just )?(?:had|drank|drunk))? |i(?:'ve)? (?:just )?(?:had|drank|drunk|have had|have drunk) |i have (?:just )?(?:had|drunk) )"
_WATER = re.compile(rf"^(?:{_LOG})(?:another )?{_N} ?(?P<unit>ml|mls|millilit(?:re|er)s?|l|lit(?:re|er)s?|glass(?:es)?|cups?)(?: of)?(?: water)$", re.I)
_CAFFEINE = re.compile(rf"^(?!add )(?:{_LOG})(?:my )?{_N} (?:more )?(?P<what>coffees?|flat whites?|lattes?|cappuccinos?|long blacks?|espressos?|short blacks?|(?:cups? of )?(?:coffee|tea)|teas?|green teas?|energy drinks?|red bulls?)(?: today| this morning)?$", re.I)
_DRINKS = re.compile(rf"^(?!add )(?:{_LOG})(?:my )?{_N} (?:more )?(?:(?:glass(?:es)?|pints?|cans?|bottles?) of )?(?P<what>beers?|wines?|red wine|white wine|ciders?|gins?(?: and tonics?)?|whisk(?:e?y|ies)|cocktails?|(?:alcoholic )?drinks|standard drinks?)(?: tonight| today)?$", re.I)
_RATE = re.compile(r"^(?:(?:log|record|set) )?(?:my )?(?P<kind>mood|energy)(?: level)?(?: today)? (?:is |as |at |to )?(?:a )?(?P<n>[1-5])(?: (?:out of|/) ?5|/5)?$", re.I)
_WEIGHED = re.compile(r"^(?:i (?:weigh|weighed(?: in at)?|weighed myself at)|(?:log|record|add) (?:my )?weight(?: (?:as|at|of))?|my weight(?: today)? is|(?:log|record) (?:me at )?)(?: just)? (?P<n>\d{2,3}(?:\.\d{1,2})?) ?(?P<unit>kg|kgs|kilos?|kilograms?)?(?: (?:today|this morning))?$|^(?:i'm|i am|log|record) (?P<n2>\d{2,3}(?:\.\d{1,2})?) ?(?:kg|kgs|kilos?|kilograms?)(?: (?:today|this morning))?$", re.I)
_TOOK = re.compile(r"^(?:(?:log|note|record) that )?i(?:'ve)? (?:just )?(?:took|had|have taken|taken) (?:my |some |a |two |an )?(?P<what>vitamins?|(?:vitamin|fish|cod liver|omega)[\w ]{1,15}|magnesium|creatine|protein powder|supplements?|(?P<med>panadols?|panadeine|paracetamol|nurofen|ibuprofen|aspirin|antihistamines?|voltaren|medication|meds|medicine|antibiotics?))(?: (?:today|this morning|tonight|for [\w' ]+))?$", re.I)
_SYMPTOM = re.compile(r"^(?:log|note|record)(?: that i have| i have| i've got)? (?:a |an |my )?(?P<what>(?:bad |slight |mild )?(?:headache|migraine|cold|cough|sore throat|fever|sore [\w ]{3,20}|back pain|stomach ache|hay ?fever|nausea|blocked nose|runny nose))(?: today)?$", re.I)
_CHORE = (r"(?:changed|watered|replaced|cleaned|descaled|serviced|mowed|vacuumed|mopped|swept|fertili[sz]ed|flushed|emptied|washed|defrosted|deep cleaned|pumped up|topped up|refilled|rotated|oiled|sharpened|trimmed|"
          r"pruned|weeded|dusted|wormed|treated|bathed|scrubbed|wiped down|backed up|sprayed|drained|polished|sealed|repainted|unblocked|tidied|steamed|flipped|turned over|calibrated)")
_CHORED = re.compile(rf"^(?:i|we)(?:'ve| have)? (?:just )?(?P<what>{_CHORE} (?:the |my |our |all |some )?[\w' -]{{3,50}}|(?:took|put) (?:the |our )?(?:bins?|rubbish|recycling|garbage|trash) out|(?:took|put) out (?:the |our )?(?:bins?|rubbish|recycling|garbage|trash)"
                      r"|vacuumed|mopped|mowed|dusted|(?:called|rang|phoned|visited) (?!it\b|in\b|off\b|out\b|back\b|you\b|them\b|him\b|her\b|the\b|an?\b|for\b|about\b)(?:my )?[a-z][\w'-]+(?: [a-z][\w'-]+)?(?: (?:today|yesterday|last night|this morning|on \w+day|\d+ days ago))?)$", re.I)   # 4.105.0: the bins, and a job that needs no object
_NOT_CHORES = re.compile(r"\b(?:my mind|(?:my|the|his|her|their) (?:\w+ )?(?:hands?|face|hair|teeth|clothes|shirt|shoes|subject|lights?|settings?|password|time|channel|plans?|words?|topic|song|music)|myself|word|but|because|if|so|and then)\b", re.I)
_TELL = re.compile(r"^(?:log|note(?: down)?|record|keep track)(?: that)? (?:i|we)(?:'ve| have)? (?:just )?(?P<what>[a-z]+(?:ed|t|ew|an|ook|id|ut|ade|ave|ent) .{3,60})$", re.I)
_AGO = re.compile(rf"^(?P<what>.+?),? (?P<when>today|yesterday|this morning|last night|just now|(?:on |last ){_DAY}|(?P<n>\d{{1,3}}|a|two|three) (?P<unit>day|week|month)s? ago|(?:on )?the (?P<d>\d{{1,2}})(?:st|nd|rd|th))$", re.I)
_CARD = {"a": 1, "an": 1, "one": 1, "another": 1, "two": 2, "a couple of": 2, "three": 3, "four": 4, "five": 5, "six": 6, "half a": 0.5}
_ARRIVED = re.compile(r"^(?:my |the )(?P<what>[\w' -]+?) (?:has |have |just |has just )?(?:arrived|(?:been |was |were )?delivered|turned up|came|(?:is|are) here)(?: today)?$", re.I)
_TRACK = re.compile(r"^(?:track|add|follow) (?:my |a |the |this )?(?:parcel|package|delivery|order) (?P<no>(?=\w*\d)[A-Z0-9]{8,40})(?: (?:for|with|it's|which is|called|from) (?:the |my )?(?P<label>[\w' -]{2,40}))?$", re.I)


def _amount(said: str) -> float:
    return _CARD[said.lower()] if said.lower() in _CARD else float(said)


def _split_day(siris: "SirisAI", text: str) -> tuple[str, str]:
    """("changed the filter", "2026-12-26"), from "changed the filter yesterday"."""
    m, today = _AGO.match(text), _now(siris).date()
    if m is None:
        return text, ""
    said = m.group("when").lower()
    if m.group("d"):
        try:
            on = today.replace(day=int(m.group("d")))
        except ValueError:
            return text, ""
        if on > today:
            on = (today.replace(day=1) - timedelta(days=1)).replace(day=min(int(m.group("d")), 28))
        return m.group("what"), on.isoformat()
    if m.group("unit"):
        n = int(_amount(m.group("n")))
        return m.group("what"), (today - timedelta(days=n * {"day": 1, "week": 7, "month": 30}[m.group("unit").lower()])).isoformat()
    if said in ("yesterday", "last night"):
        return m.group("what"), (today - timedelta(days=1)).isoformat()
    if said.startswith(("on ", "last ")):
        ask, _ = _when(siris, said)
        return m.group("what"), ask["start"]
    return m.group("what"), ""


def _logged(siris: "SirisAI", text: str) -> "QuickPlan | None":
    from app.cortex.quick import QuickPlan

    if not _asks(siris, "health_log"):
        return None
    if m := _WATER.match(text):
        unit = m.group("unit").lower()
        ml = _amount(m.group("n")) * (1 if unit.startswith("m") else 1000 if unit.startswith("l") else 250)
        return QuickPlan("health_log", {"kind": "water", "amount": round(ml)}, None) if 20 <= ml <= 4000 else None
    if m := _CAFFEINE.match(text):
        what = m.group("what").lower()
        n = _amount(m.group("n"))
        return QuickPlan("health_log", {"kind": "caffeine", "amount": round(n * (30 if "green" in what else 45 if "tea" in what else 80))}, None) if 0 < n <= 8 else None
    if m := _DRINKS.match(text):
        n = _amount(m.group("n"))
        return QuickPlan("health_log", {"kind": "alcohol", "amount": n}, None) if 0 < n <= 15 else None
    if m := _RATE.match(text):
        return QuickPlan("health_log", {"kind": m.group("kind").lower(), "amount": int(m.group("n"))}, None)
    if m := _WEIGHED.match(text):
        return QuickPlan("health_log", {"kind": "weight", "amount": float(m.group("n") or m.group("n2"))}, None)
    if m := _TOOK.match(text):
        return QuickPlan("health_log", {"kind": "medication" if m.group("med") else "supplement", "text": m.group("what").lower()}, None)
    if m := _SYMPTOM.match(text):
        return QuickPlan("health_log", {"kind": "symptom", "text": m.group("what").lower()}, None)
    return None


def _asked_you(siris: "SirisAI", conversation_id: str | None) -> bool:
    """SirisAI just asked you something: "I replaced the battery" is your answer, not a thing to note."""
    if conversation_id is None:
        return False
    said = [m for m in siris.conversation.get_messages(conversation_id) if m.get("role") == "assistant"]
    return bool(said) and str(said[-1].get("content") or "").rstrip().endswith("?")


def command(siris: "SirisAI", text: str, conversation_id: str | None = None) -> "QuickPlan | None":
    """`text` as app/cortex/spoken.py's `tidy` leaves it."""
    from app.cortex.quick import QuickPlan
    from app.household import done_log

    if found := _logged(siris, text):
        return found
    if _asks(siris, "parcel_done") and (m := _ARRIVED.match(text)):
        rows = siris.parcels.active()
        named = m.group("what").lower()
        hits = rows if re.fullmatch(r"parcel|package|delivery|order", named) else [r for r in rows if done_log.words(named) <= done_log.words(str(r.get("label") or ""))]
        if len(hits) == 1:
            return QuickPlan("parcel_done", {"parcel_id": hits[0]["id"]}, f"Good, I've stopped tracking {hits[0].get('label') or 'it'}.")
        return None
    if _asks(siris, "parcel_add") and (m := _TRACK.match(text)):
        label = m.group("label") or "parcel"
        return QuickPlan("parcel_add", {"tracking_number": m.group("no").upper(), "label": label}, f"Okay, I'm tracking {'it' if label == 'parcel' else 'the ' + label}.")
    m = _CHORED.match(text) or _TELL.match(text)
    if m is None or not _asks(siris, "did_it") or (_CHORED.match(text) and _NOT_CHORES.search(text)):
        return None
    if _CHORED.match(text) and _asked_you(siris, conversation_id):
        return None
    what, on = _split_day(siris, m.group("what"))
    return QuickPlan("did_it", {"what": what, **({"on": on} if on else {})}, None)


__all__ = ["PRIVATE", "SHAPES", "command"]
