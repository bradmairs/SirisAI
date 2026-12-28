"""Bills and where the money goes, without the model (4.109.0).

"How much was the last power bill?", "when is the power bill due?", "how much do I owe in bills?" from the bills found in
email; "what's my biggest expense this month?", "am I spending more than last month?" from SirisOS's bank transactions.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _count, _day, _join, _Miss, _now, _rx, _some
from app.cortex.mine import _asks, _money

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.clarify import Question
    from app.cortex.quick import QuickPlan

_B = r"(?:the |my |our )?(?:(?:last|latest|next|current) )?(?P<{0}>[\w'&+ \-]+?)"
_ONE = _rx(rf"how much (?:is|was) {_B.format('n')} (?:bill|invoice|renewal)(?: this (?:month|time|quarter))?|when(?:'s| is| was| did) {_B.format('n2')} (?:bill|invoice|renewal) (?:due|come|arrive|renew)|(?:has|did) {_B.format('n3')} (?:bill|invoice) (?:come|arrived?)(?: in| yet)*"
           rf"|when(?:'s| is) {_B.format('n4')} bill")
_OWE = _rx(r"how much (?:do (?:i|we) owe|(?:is|are) (?:due|coming (?:up|out)))(?: (?:in|on|for) (?:the |my |our )?bills)?(?: (?P<when>this week|this month|soon))?|what do (?:i|we) owe(?: (?:in|on) bills)?|how much are (?:my|our|the) bills(?: (?P<when2>this week|this month))?|what(?:'s| is) (?:my|our) total (?:in )?bills")
_TOP = _rx(r"what(?:'s| is| was|'ve| have) (?:my |our |the )?(?:biggest|largest|top|main) (?:expenses?|spend(?:ing)?|costs?|purchases?)(?: (?P<when>this month|last month|this week|last week|this year))?|(?:what|where) (?:do|did|have|am) (?:i|we) (?:spend|spent|spending) (?:the )?most(?: (?:money|on|of my money))*(?: (?P<when2>this month|last month|this week|last week|this year))?"
           r"|where(?:'s| is| does| did) (?:all )?(?:my|our) money (?:go(?:ing|ne)?|went)(?: (?P<when3>this month|last month|this week|last week|this year))?")
_THAN = _rx(r"(?:am i|are we|have i|have we) (?:spending|spent) (?P<way>more|less) (?:this month )?than last month|how does my spending(?: this month)? compare (?:to|with) last month"
            r"|(?:did|have) (?:i|we) (?:spend|spent) (?P<way2>more|less) (?:this month )?than last month|how much (?:did|have) (?:i|we) (?:spend|spent) (?:this month (?:compared )?(?:to|with|against) last month|last month (?:compared )?(?:to|with|against) this month)"
            r"|compare (?:my |our )?spending(?: this month)? (?:to|with|and|against) last month|compare what (?:i|we)(?:'ve)? spent this month (?:to|with|and|against) last month")
_SAME = ({"power", "electricity", "energy", "electric"}, {"gas"}, {"phone", "mobile"}, {"internet", "nbn", "broadband", "wifi"}, {"water"}, {"council", "rates"}, {"car", "rego", "registration"})
_PLAIN = frozenset({"next", "last", "latest", "a", "that", "this", "any", ""})


def _words(name: str) -> list[set[str]]:
    said = {w for w in re.findall(r"[a-z0-9&+]+", name.lower().replace("wi-fi", "wifi")) if w not in ("the", "my", "our", "next", "last", "latest")}
    return [next((g for g in _SAME if w in g), {w}) for w in said]


def _fits(bill: dict[str, Any], wanted: list[set[str]]) -> bool:
    text = set(re.findall(r"[a-z0-9&+]+", f"{bill.get('service') or ''} {bill.get('subject') or ''}".lower()))
    return bool(wanted) and all(g & text for g in wanted)


def _cost(b: dict[str, Any]) -> str:
    return f"{b.get('currency') or '$'}{float(b['amount']):,.2f}"


def _one(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    name = next((m.group(g) for g in ("n", "n2", "n3", "n4") if m.group(g)), "").strip()
    if name.lower() in _PLAIN or not _asks(siris, "bills_upcoming"):
        return None
    asks_when = re.match(r"when|has|did", m.group(0), re.I) is not None
    past = re.search(r"\b(?:last|was|come|arrive|has|did)\b", m.group(0), re.I) is not None

    def say(_found: Any) -> str:
        from app.bills import service

        today = _now(siris).date()
        rows = [b for b in service.upcoming(siris, include_closed=True) if b["kind"] != "price_rise" and _fits(b, _words(name))]
        if not rows:
            return f"I haven't seen {'an' if name[:1].lower() in 'aeiou' else 'a'} {name} bill in your email."
        coming = [b for b in rows if (b["due_date"] or "") >= today.isoformat()]
        gone = [b for b in rows if (b["due_date"] or "") < today.isoformat()]
        b = coming[0] if coming else gone[-1]
        due = ""
        if b["due_date"]:
            on = date.fromisoformat(b["due_date"][:10])
            late = (today - on).days
            due = f"{'due' if late <= 0 else 'was due'} {_day(on, today) if abs(late) < 7 else f'on {on:%-d %B}'}"
        cost = f"{_cost(b)}" if b.get("amount") else "I can't see the amount"
        state = " You've marked it done." if b.get("status") == "done" else ""
        who = b["service"] or name
        text = f"{who}: {cost}{f', {due}' if due else ''}." if not asks_when else f"{who}'s {due or 'here, without a date I can read'}{f', for {_cost(b)}' if b.get('amount') else ''}."
        earlier = next((x for x in reversed(gone) if x is not b and x.get("amount") and x["kind"] == b["kind"]), None)
        if past and earlier is not None and b.get("amount"):
            gap = float(b["amount"]) - float(earlier["amount"])
            text += f" The one before was {_cost(earlier)}." if abs(gap) >= 0.01 else " The one before was the same."
        return text + state

    return Instant([("bills_upcoming", {})], say)


def _owe(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "bills_upcoming"):
        return None
    when = (m.group("when") or m.group("when2") or "").lower()

    def say(_found: Any) -> str:
        from app.bills import service

        today = _now(siris).date()
        after = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
        last = after - timedelta(days=1) if when == "this month" else today + timedelta(days=6 if when == "this week" else 30)
        rows = [b for b in service.upcoming(siris) if b["kind"] in ("bill_due", "renewal", "trial_ending") and today.isoformat() <= (b["due_date"] or "") <= last.isoformat()]
        said = when if when.startswith("this") else "in the next 30 days"
        if not rows:
            return f"Nothing {said}, by the bills in your email."
        known = [b for b in rows if b.get("amount")]
        total: dict[str, float] = {}
        for b in known:
            total[b.get("currency") or "$"] = total.get(b.get("currency") or "$", 0) + float(b["amount"])
        lead = f"{_join([f'{c}{v:,.2f}' for c, v in total.items()])} {said}" if known else f"{_count(len(rows), 'bill')} {said}, with no amounts I can read"
        blind = f" {_count(len(rows) - len(known), 'more')} without an amount I can read." if known and len(known) < len(rows) else ""
        return f"{lead}: {_some([f'{b["service"] or "one"}{f" {_cost(b)}" if b.get("amount") else ""} {_day(date.fromisoformat(b["due_date"][:10]), today)}' for b in rows], 6)}.{blind.replace('mores', 'more')}"

    return Instant([("bills_upcoming", {})], say)


def _top(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "sirisos_facts"):
        return None
    when = (m.group("when") or m.group("when2") or m.group("when3") or "this month").lower()

    def say(found: Any) -> str:
        if not isinstance(found, dict) or found.get("spent") is None:
            raise _Miss
        if not found.get("count"):
            return f"SirisOS can't see any spending {when}."
        lines, shops = ([r for r in found.get(k) or [] if r.get("name")] for k in ("by_line", "by_shop"))
        sorted_ = [r for r in lines if r["name"] != "Not sorted"]
        parts = [f"{_join([f'{r["name"]} {_money(r["spent"])}' for r in sorted_[:3]])}" if sorted_ else "", f"By shop: {_join([f'{r["name"]} {_money(r["spent"])}' for r in shops[:3]])}" if shops else ""]
        text = ". ".join(p for p in parts if p)
        return f"{text}. That's of {_money(found['spent'])} {when}." if text else f"{_money(found['spent'])} {when}."

    return Instant([("sirisos_facts", {"topic": "spending", "period": when.replace(" ", "-")})], say)


def _than(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """Against the same days of last month, not all of it."""
    if not _asks(siris, "sirisos_facts"):
        return None
    today = _now(siris).date()
    first = today.replace(day=1)
    end = first - timedelta(days=1)
    same = end.replace(day=min(today.day, end.day))

    def say(now: Any, then: Any) -> str:
        if any(not isinstance(f, dict) or f.get("spent") is None for f in (now, then)):
            raise _Miss
        if not then.get("count"):
            return "SirisOS has nothing for last month to compare with."
        until = str(now.get("data_until") or "")[:10]
        a, b = float(now["spent"]), float(then["spent"])
        note = f" The bank file only goes to {date.fromisoformat(until):%-d %B}, so this month may be higher." if until and until < (today - timedelta(days=2)).isoformat() else ""
        both = f"{_money(a)} so far this month, against {_money(b)} by the {same.day}{'th' if 10 < same.day < 14 else {1: 'st', 2: 'nd', 3: 'rd'}.get(same.day % 10, 'th')} last month"
        if abs(a - b) < max(10, b * 0.03):
            return f"About the same: {both}.{note}"
        way = (m.group("way") or m.group("way2") or "").lower()
        lead = "" if not way else "Yes: " if (a > b) == (way == "more") else "No: "
        gap = f"{_money(abs(a - b))} {'more' if a > b else 'less'}"
        return f"{lead}{gap if lead else gap[0].upper() + gap[1:]}. {both}.{note}"

    return Instant([("sirisos_facts", {"topic": "spending", "period": "this-month"}), ("sirisos_facts", {"topic": "spending", "start": end.replace(day=1).isoformat(), "end": same.isoformat()})], say)


# ---- 4.111.0: paid ----

_BILL = r"(?:the |my |our )?(?:(?:last|latest) )?(?P<{0}>(?!it\b|that\b|this\b|them\b)[\w'&+ \-]+?) (?:bill|invoice)"
_PAID = re.compile(rf"^(?:i(?:'ve| have)?|we(?:'ve| have)?) (?:just |already )?paid {_BILL.format('n')}$|^{_BILL.format('n2')} (?:is|has been|'s been|was) (?:now |already )?paid$|^mark {_BILL.format('n3')} (?:as )?(?:paid|done)$", re.I)
_NOT_PAID = re.compile(rf"^(?:i|we) (?:haven't|have not|didn't) (?:actually )?(?:paid|pay) {_BILL.format('n')}(?: yet)?$|^{_BILL.format('n2')} (?:isn't|is not|hasn't been|wasn't) (?:actually )?paid(?: yet)?$|^mark {_BILL.format('n3')} (?:as )?(?:unpaid|not paid)$", re.I)
_DID = _rx(rf"(?:did|have) (?:i|we) (?:pay|paid) {_BILL.format('n')}(?: yet| already)?|(?:is|has|was) {_BILL.format('n2')} (?:been )?paid(?: yet)?")
_PAY = _rx(rf"pay {_BILL.format('n')}(?: for me)?")
_UNPAID = _rx(r"(?:which|what) bills (?:are|do i have|have i got|haven't i paid|are still)(?: still)?(?: (?:unpaid|to pay|outstanding|not paid|owing))?|(?:do i have |are there )?any (?:unpaid|outstanding) bills|what do i (?:still )?(?:have|need) to pay")
_WERE_PAID = _rx(r"(?:which|what) bills (?:have (?:i|we) paid|did (?:i|we) pay|are paid)")


def named(siris: "SirisAI", name: str, closed: bool = False) -> list[dict[str, Any]]:
    """The bill those words mean: of several from one place, the open one due first, or the paid one due last."""
    from app.bills import service

    rows = [b for b in service.upcoming(siris, include_closed=True) if b["kind"] in ("bill_due", "renewal", "trial_ending") and (b["status"] == "done") == closed and b["status"] != "ignored" and _fits(b, _words(name))]
    by: dict[str, list[dict[str, Any]]] = {}
    for b in rows:
        by.setdefault(str(b["service"]).lower(), []).append(b)
    today = _now(siris).date()
    recent = (today - timedelta(days=45)).isoformat()
    return [r[-1] if closed else next((b for b in r if (b["due_date"] or "9999") >= recent), r[-1]) for r in by.values()]


def _name(m: re.Match[str]) -> str:
    return next((v for v in m.groupdict().values() if v), "").strip()


def command(siris: "SirisAI", text: str) -> "QuickPlan | Question | None":
    from app.cortex.clarify import MOST, Option, Question
    from app.cortex.quick import QuickPlan

    m, paid = (_PAID.match(text), True) if _PAID.match(text) else (_NOT_PAID.match(text), False)
    if m is None or siris.tools.get("bill_paid") is None:
        return None
    rows = named(siris, _name(m), closed=not paid)

    def step(b: dict[str, Any]) -> QuickPlan:
        cost = f", {_cost(b)}" if b.get("amount") else ""
        return QuickPlan("bill_paid", {"bill_id": b["id"], "paid": paid}, f"Okay, {b['service']}{cost} is marked as paid." if paid else f"Okay, {b['service']}{cost} is back on the list.")

    if len(rows) == 1:
        return step(rows[0])
    if 2 <= len(rows) <= MOST:
        return Question([Option(str(b["service"]), p.tool, p.arguments, p.reply) for b in rows for p in [step(b)]])
    return None


def _due(b: dict[str, Any], today: date) -> str:
    if not b.get("due_date"):
        return ""
    on = date.fromisoformat(b["due_date"][:10])
    gone = on < today
    return f"{'was due' if gone else 'due'} {_day(on, today) if abs((on - today).days) < 7 else f'on {on:%-d %B}'}"


def _did(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    name = _name(m)
    if name.lower() in _PLAIN or not _asks(siris, "bills_upcoming"):
        return None

    def say(_found: Any) -> str:
        today = _now(siris).date()
        still, done = named(siris, name), named(siris, name, closed=True)
        if not still and not done:
            return f"I haven't seen {'an' if name[:1].lower() in 'aeiou' else 'a'} {name} bill in your email, so I can't tell."
        if still:
            b = still[0]
            due = _due(b, today)
            return f"Not that you've told me: {b['service']}{f', {_cost(b)}' if b.get('amount') else ''}{f', {due}' if due else ''}. Say \"I paid the {name} bill\" when it's done."
        b = done[0]
        return f"Yes, you've marked {b['service']}{f', {_cost(b)}' if b.get('amount') else ''}, as paid."

    return Instant([("bills_upcoming", {})], say)


def _cant_pay(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "bills_upcoming") or not (rows := named(siris, _name(m))):
        return None
    b = rows[0]
    due = _due(b, _now(siris).date())
    return Instant([("bills_upcoming", {})], lambda _f: f"I can't pay bills. {b['service']} is {_cost(b) if b.get('amount') else 'without an amount I can read'}{f', {due}' if due else ''}. Tell me once you've paid it and I'll take it off the list.")


def _unpaid(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "bills_upcoming"):
        return None

    def say(_found: Any) -> str:
        from app.bills import service

        today = _now(siris).date()
        recent = (today - timedelta(days=45)).isoformat()
        rows = [b for b in service.upcoming(siris, include_closed=True) if b["status"] == "open" and b["kind"] == "bill_due" and (b["due_date"] or "9999") >= recent]
        if not rows:
            return "None that I know of, by your email."
        return f"{_some([' '.join(x for x in (str(b['service']), _cost(b) if b.get('amount') else '', _due(b, today)) if x) for b in rows], 6)}. That's by your email, and what you've told me you've paid."

    return Instant([("bills_upcoming", {})], say)


def _were_paid(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "bills_upcoming"):
        return None

    def say(_found: Any) -> str:
        from app.bills import service

        rows = [b for b in service.upcoming(siris, include_closed=True) if b["status"] == "done"][-6:]
        return f"{_some([f'{b["service"]}{f" {_cost(b)}" if b.get("amount") else ""}' for b in reversed(rows)], 6)}." if rows else "None that you've told me about."

    return Instant([("bills_upcoming", {})], say)


SHAPES = [("were paid", _WERE_PAID, _were_paid), ("unpaid", _UNPAID, _unpaid), ("bill paid", _DID, _did), ("pay bill", _PAY, _cant_pay), ("owe", _OWE, _owe), ("one bill", _ONE, _one), ("top spending", _TOP, _top), ("than last month", _THAN, _than)]

__all__ = ["SHAPES", "command", "named"]
