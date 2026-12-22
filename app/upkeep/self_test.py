"""Nightly self-test (6.0): ask SirisAI real questions and check the answers against the source.

The weekly tool-choice eval checks that the model picks the right tool; nothing checked that the
answer Brad hears is right. Each night (SIRISAI_SELF_TEST_HOUR_LOCAL, default 4) this asks the
whole pipeline -- quick commands, tool choice, the tool, the model's wording -- a few questions
it should get right, and checks each answer against the service itself:

- **weather**: "what's the temperature outside?" against the weather service (within 2 °C);
- **home**: whether a light is on or off, against Home Assistant (a different light each night);
- **date**: what day it is, against the clock;
- **plex** (7.17): what you've watched, against your own Tautulli history (and not someone else's).

A wrong answer goes into the attention feed with the question, the answer and what the source
says; a later right answer closes it. The questions run as a "self_test" turn, which may only
use READ tools (app/core/siris.py), so a test can never switch anything at 4 am, and they go in
their own conversation (self-test-<date>), not Brad's.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from app.core import clock

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

FEED_PREFIX = "self_test:"
RESULTS_KEY = "self_test_last"
WRONG_KEY = "self_test_wrong_nights"  # 4.30.0: {question name: nights wrong in a row}
WRONG_CARD_AFTER = 3
WRONG_DAYS_KEY = "self_test_wrong_days"   # 4.57: {question name: the last local date it was counted}
RETRY_KEY = "self_test_ask_again"         # 4.57: vault questions answered wrong last time, asked again
_OLD_NAMES = ("brain1", "brain2", "brain3")
HISTORY_KEY = "self_test_history"
TEMPERATURE_TOLERANCE_C = 2.0
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
_ON_OFF = re.compile(r"\b(on|off)\b", re.I)
PLEX_MINE_DEPTH = 50
_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _weather_check(siris: "SirisAI", now: datetime) -> dict[str, Any] | None:
    client = getattr(siris, "_weather_client", None)
    if client is None:
        return None
    actual = client.current().get("temperature_c")
    if actual is None:
        return None

    def judge(answer: str) -> tuple[bool, str]:
        numbers = [float(n) for n in _NUMBER.findall(answer)]
        right = any(abs(n - float(actual)) <= TEMPERATURE_TOLERANCE_C for n in numbers)
        return right, f"the weather service says {actual} °C"

    return {"name": "weather", "question": "What's the temperature outside right now?", "judge": judge}


def _home_check(siris: "SirisAI", now: datetime) -> dict[str, Any] | None:
    client = getattr(siris, "_home_assistant_client", None)
    if client is None:
        return None
    lights = sorted(
        (s for s in client.list_states("light")
         if s.get("state") in ("on", "off") and (s.get("attributes") or {}).get("friendly_name")),
        key=lambda s: s["entity_id"],
    )
    if not lights:
        return None
    light = lights[now.toordinal() % len(lights)]   # a different one each night
    name = light["attributes"]["friendly_name"]

    def judge(answer: str) -> tuple[bool, str]:
        # Read the state again: someone may have switched it while the question ran.
        actual = (client.get_state_or_none(light["entity_id"]) or light).get("state")
        said = [w.lower() for w in _ON_OFF.findall(answer)]
        return bool(said) and said[0] == actual, f"Home Assistant says {light['entity_id']} is {actual}"

    return {"name": "home", "question": f"Is the {name} on or off right now?", "judge": judge}


def _date_check(siris: "SirisAI", now: datetime) -> dict[str, Any]:
    today = _DAYS[now.astimezone(clock.get_zone(siris.settings.timezone)).weekday()]

    def judge(answer: str) -> tuple[bool, str]:
        said = [d for d in _DAYS if re.search(rf"\b{d}\b", answer, re.I)]
        return said[:1] == [today], f"today is {today.title()}"

    return {"name": "date", "question": "What day of the week is it today?", "judge": judge}


def _plex_check(siris: "SirisAI", now: datetime) -> dict[str, Any] | None:
    """7.17: "what have I watched?" must name something you watched, not someone else's viewing."""
    tool = siris.tools.get("tautulli_recent_history")
    if tool is None:
        return None
    # 4.48.3: "mine" was only the last 5, so a right answer that went further back (the model asks for 10) named
    # something "someone else" watched -- Iron Flame, 3 nights running, though it was in Brad's own history. Anything
    # in the last MINE_DEPTH of yours counts as yours; only what nobody but others watched counts against.
    mine = tool.run(user="me", length=PLEX_MINE_DEPTH)
    rows = (mine.get("history") or []) if isinstance(mine, dict) else mine
    titles = [str(r.get("title") or "") for r in rows if r.get("title")]
    if not titles:
        return None
    shows = {t.split(" - ")[0].strip().lower() for t in titles} | {t.lower() for t in titles}
    everyone = tool.run(length=PLEX_MINE_DEPTH)
    others = {
        str(r.get("title") or "").split(" - ")[0].strip().lower()
        for r in (everyone if isinstance(everyone, list) else [])
        if r.get("title")
    } - shows

    def judge(answer: str) -> tuple[bool, str]:
        said = answer.lower()
        right = any(s and s in said for s in shows)
        wrong = [o for o in others if o and len(o) > 3 and o in said]
        return right and not wrong, f"Tautulli says you watched {', '.join(titles[:3])}" + (f"; {wrong[0]} was someone else" if wrong else "")

    return {"name": "plex", "question": "What have I watched on Plex recently?", "judge": judge}


def _brain_questions(siris: "SirisAI") -> list[dict[str, Any]]:
    """Questions about Brad with a known answer, from the vault's search check (tools/eval_questions.json,
    entries with an "answer": words a right answer contains)."""
    import json
    from pathlib import Path

    brain = getattr(siris, "second_brain", None)
    if brain is None:
        return []
    path = Path(str(brain.path)) / "tools" / "eval_questions.json"
    try:
        cases = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [c for c in cases if isinstance(c, dict) and c.get("q") and c.get("answer")]


def _brain_check_for(slot: int):
    """4.27.0: three questions about Brad's own world each night, rotating, checked against the answer the
    vault records, so a wrong answer from his notes shows up the next morning (the search check only
    asks whether the right note is found)."""
    def build(siris: "SirisAI", now: datetime) -> dict[str, Any] | None:
        cases = _brain_questions(siris)
        if len(cases) <= slot:
            return None
        case = cases[(now.toordinal() * BRAIN_QUESTIONS_PER_NIGHT + slot) % len(cases)]
        # 4.57: one answered wrong last time comes first, so "wrong 3 nights running" is the same question each night.
        again = [c for c in cases if c["q"] in (siris.state.get(RETRY_KEY) or [])]
        if slot < len(again):
            case = again[slot]
        elif again:   # the rest of tonight's, without asking one of those twice
            rest = [c for c in cases if c not in again]
            case = rest[(now.toordinal() * BRAIN_QUESTIONS_PER_NIGHT + slot) % len(rest)] if rest else case
        expected = [str(a) for a in case["answer"]] if isinstance(case["answer"], list) else [str(case["answer"])]

        def judge(answer: str) -> tuple[bool, str]:
            return any(e.lower() in answer.lower() for e in expected), f"your notes say {' / '.join(expected)}"

        # 4.57: named by the question, not its place in the night's three. "brain1" was a different question every
        # night, so four nights of different ones read as "answered a brain1 question wrong 4 nights running".
        return {"name": "notes:" + re.sub(r"[^a-z0-9]+", "-", case["q"].lower()).strip("-")[:60], "q": case["q"],
                "question": case["q"][:1].upper() + case["q"][1:], "judge": judge}

    build.__name__ = f"_brain{slot + 1}_check"
    return build


BRAIN_QUESTIONS_PER_NIGHT = 3
CHECKS = (_weather_check, _home_check, _date_check, _plex_check,
          *(_brain_check_for(i) for i in range(BRAIN_QUESTIONS_PER_NIGHT)))


async def _ask(siris: "SirisAI", conversation_id: str, question: str) -> str:
    from app.core.user_context import set_turn_role
    from app.cortex.orchestrator import Cortex

    set_turn_role("self_test")
    result = await Cortex().process(siris, conversation_id, question, use_planner=siris.settings.default_use_planner)
    _last_roles.append(result.model_role or "")
    if result.error:
        raise RuntimeError(result.error)
    return result.response or ""


def _audit_ids(siris: "SirisAI", conversation_id: str) -> set[int]:
    try:
        return {e["id"] for e in siris.audit.list_recent(limit=200) if e.get("conversation_id") == conversation_id}
    except Exception:  # noqa: BLE001
        return set()


def _calls_since(siris: "SirisAI", conversation_id: str, before: set[int]) -> list[str]:
    """4.42: the tools a question used and what each gave back, in a line each, for the card when it's answered wrong
    ("home_assistant_get_state(entity_id='bat_symbol') -> no such entity"), so nobody has to dig the conversation out."""
    try:
        rows = [e for e in siris.audit.list_recent(limit=200) if e.get("conversation_id") == conversation_id and e["id"] not in before]
    except Exception:  # noqa: BLE001
        return []
    out = []
    for e in sorted(rows, key=lambda e: e["id"]):
        args = ", ".join(f"{k}={v!r}" for k, v in (e.get("arguments") or {}).items())[:120]
        res = e.get("error") or e.get("result")
        if isinstance(res, dict):
            res = res.get("error") or res.get("note") or res.get("state") or ", ".join(list(res)[:4])
        out.append(f"{e['tool_name']}({args}) -> {str(res)[:120]}")
    return out[:6]


async def _ask_all(siris: "SirisAI", conversation_id: str, questions: list[str]) -> list[str]:
    """One after another, in one task: the role stays "self_test" throughout and
    a failed turn becomes that question's answer. 4.42: the tools each one used are kept in `_last_calls`."""
    answers = []
    _last_calls.clear()
    _last_roles.clear()
    for question in questions:
        before = _audit_ids(siris, conversation_id)
        try:
            answers.append(await _ask(siris, conversation_id, question))
        except Exception as exc:  # noqa: BLE001 - a failed turn is a wrong answer too
            answers.append(f"(no answer: {exc})")
        _last_calls.append(_calls_since(siris, conversation_id, before))
    return answers


_last_calls: list[list[str]] = []
_last_roles: list[str] = []   # which model answered each, or "instant" for none (4.67)


def answered_by() -> str:
    """Who answered the last question asked: "instant" when it was read straight from its tool."""
    return _last_roles[-1] if _last_roles else ""


async def ask_with_calls(siris: "SirisAI", conversation_id: str, questions: list[str]) -> tuple[list[str], list[list[str]]]:
    """The answers and the tools each one used, for the top 20 and the replays (4.67, app/evals)."""
    answers = await _ask_all(siris, conversation_id, questions)
    return answers, [list(c) for c in _last_calls]


def _judge(check: dict[str, Any], answer: str) -> tuple[bool, str]:
    try:
        return check["judge"](answer)
    except Exception as exc:  # noqa: BLE001
        return False, f"the check itself failed ({exc})"


def _label(check: dict[str, Any]) -> str:
    return check["question"] if check.get("q") else check["name"]


def run(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any]:
    """Ask each question, judge each answer, and raise or close its feed item.
    Returns {"passed", "failed", "skipped", "results"}."""
    from app.upkeep.alerts import raise_alert

    now = now or datetime.now(UTC)
    conversation_id = f"self-test-{now.date().isoformat()}"
    results: list[dict[str, Any]] = []
    skipped: list[str] = []
    checks: list[dict[str, Any]] = []
    for build in CHECKS:
        name = build.__name__.strip("_").removesuffix("_check")
        try:
            check = build(siris, now)
        except Exception as exc:  # noqa: BLE001 - the source being down is the breakage watch's job
            logger.info("Self-test %s skipped: %s", name, exc)
            check = None
        if check is None:
            skipped.append(name)
        else:
            checks.append(check)
    from app.core.scheduler import run_on_main_loop

    answers = run_on_main_loop(_ask_all(siris, conversation_id, [c["question"] for c in checks])) if checks else []
    calls = list(_last_calls) if len(_last_calls) == len(answers) else [[] for _ in answers]
    judged = [_judge(check, answer) for check, answer in zip(checks, answers, strict=True)]
    # 4.57: a wrong answer is asked once more, in a conversation of its own. Wrong once and right the next time is the
    # model's luck, worth a line on Sunday; wrong twice is something to fix.
    missed = [i for i, (right, _) in enumerate(judged) if not right]
    second = run_on_main_loop(_ask_all(siris, conversation_id + "-again", [checks[i]["question"] for i in missed])) if missed else []
    again_calls = list(_last_calls) if len(_last_calls) == len(second) else [[] for _ in second]
    today = now.astimezone(clock.get_zone(siris.settings.timezone)).date().isoformat()
    from app.upkeep import week_review

    for n, i in enumerate(missed):
        first, (_, truth) = answers[i], judged[i]
        right, truth_now = _judge(checks[i], second[n])
        if right:
            week_review.log(siris, "wrong", f"{_label(checks[i])} (first {first[:80]!r}, right when asked again)", now)
        answers[i], calls[i], judged[i] = second[n], again_calls[n], (right, truth_now or truth)
    wrong_nights = dict(siris.state.get(WRONG_KEY) or {})
    counted = dict(siris.state.get(WRONG_DAYS_KEY) or {})
    for name in _OLD_NAMES:   # cards from before 4.57, named by slot
        if wrong_nights.pop(name, None) is not None:
            siris.attention.resolve_key(FEED_PREFIX + name, "Counted by question now")
    ask_again: list[str] = []
    for i, (check, answer, used) in enumerate(zip(checks, answers, calls, strict=True)):
        right, truth = judged[i]
        name = check["name"]
        results.append({"name": name, "question": check["question"], "answer": answer[:300], "right": right, "truth": truth,
                        "tools": used, **({"second_try": True} if i in missed else {})})
        key = FEED_PREFIX + name
        if right:
            siris.attention.resolve_key(key, "Answered right in the next self-test")
            wrong_nights.pop(name, None)
            counted.pop(name, None)
            continue
        if check.get("q"):
            ask_again.append(check["q"])
        # 4.30.0: one wrong answer is a line in Sunday's report, not a card on Home every morning (three of them
        # filled "Needs you" on 22-23 Nov). Wrong WRONG_CARD_AFTER nights running, it's a card; a real error
        # (the turn or a tool failing) is _escalate's, below, as before.
        week_review.log(siris, "wrong", f"{_label(check)} ({answer[:80]!r}, but {truth[:80]})", now)
        if counted.get(name) != today:   # 4.57: a night once, however many times the test ran that day (updates run it too)
            wrong_nights[name] = wrong_nights.get(name, 0) + 1
            counted[name] = today
        if wrong_nights[name] >= WRONG_CARD_AFTER:
            raise_alert(
                siris, key, f"SirisAI keeps getting this wrong: \"{check['question']}\"",
                f"Wrong {wrong_nights[name]} nights running, and twice each time.\nIt said: {answer[:300]}\nBut {truth}.\n"
                + ("Tools it used:\n" + "\n".join(f"- {c}" for c in used) + "\n" if used else "It used no tool, so it answered without looking.\n")
                + "(The conversation is " + conversation_id + "-again.)",
                severity="attention",
            )
    siris.state.set(WRONG_KEY, wrong_nights)
    siris.state.set(WRONG_DAYS_KEY, counted)
    siris.state.set(RETRY_KEY, ask_again)
    _escalate(siris, results, conversation_id, now)
    summary = {
        "at": now.isoformat(),
        "passed": sum(r["right"] for r in results),
        "failed": sum(not r["right"] for r in results),
        "skipped": skipped,
        "results": results,
    }
    siris.state.set(RESULTS_KEY, summary)
    history = list(siris.state.get(HISTORY_KEY) or [])  # 6.58: for the health page
    history.append({"at": summary["at"], "passed": summary["passed"], "failed": summary["failed"]})
    siris.state.set(HISTORY_KEY, history[-30:])
    if results and not summary["failed"]:
        _clear_release_alert(siris)
    return summary


def _clear_release_alert(siris: "SirisAI") -> None:
    """4.27.1: an "After updating to ..." alert stayed until tapped, days after it was fixed (22-26 Nov 2026). Once a
    self-test gets everything right and every integration answers, it's closed."""
    from app.upkeep import release_check

    tool = siris.tools.get("integration_health")
    try:
        down = list(tool.run().get("down") or []) if tool is not None else []
    except Exception:  # noqa: BLE001
        return
    if not down:
        siris.attention.resolve_key(release_check.FEED_KEY, "Everything answers and the self-test is right again")


STREAK_KEY = "self_test_streak"
PUSH_AFTER, ISSUE_AFTER = 2, 3


def _errors(siris: "SirisAI", conversation_id: str, result: dict[str, Any]) -> list[str]:
    """Actual errors behind a wrong answer: the turn failing, the check failing, or a tool erroring in that conversation."""
    found = []
    if result["answer"].startswith("(no answer"):
        found.append(result["answer"])
    if result["truth"].startswith("the check itself failed"):
        found.append(result["truth"])
    try:
        found += [f"{e['tool_name']}: {e['error']}" for e in siris.audit.list_recent(limit=200)
                  if e.get("conversation_id") in (conversation_id, conversation_id + "-again") and e.get("error")]
    except Exception:  # noqa: BLE001
        pass
    return list(dict.fromkeys(found))[:4]


def _escalate(siris: "SirisAI", results: list[dict[str, Any]], conversation_id: str, now: datetime) -> None:
    """4.29.0: the Plex question failed four nights in a row (22-25 Nov 2026) with only a feed card to show for it.
    The same question failing with a real error two nights running is pushed to the phone with the error; a third
    night it's proposed as a GitHub issue (filed straight away with SIRISAI_GITHUB_ISSUES_MODE=auto)."""
    from app.upkeep.alerts import raise_alert

    streak: dict[str, int] = dict(siris.state.get(STREAK_KEY) or {})
    days: dict[str, str] = dict(siris.state.get(STREAK_KEY + "_days") or {})
    today = now.astimezone(clock.get_zone(siris.settings.timezone)).date().isoformat()
    for r in results:
        errors = [] if r["right"] else _errors(siris, conversation_id, r)
        if not errors:
            days.pop(r["name"], None)
            if streak.pop(r["name"], None) and r["right"]:
                siris.attention.resolve_key(f"{FEED_PREFIX}{r['name']}:error", "Answered right again")
            continue
        if days.get(r["name"]) != today:   # 4.57: once a night, however many times the test runs that day
            streak[r["name"]] = streak.get(r["name"], 0) + 1
            days[r["name"]] = today
        nights = streak[r["name"]]
        if nights < PUSH_AFTER:
            continue
        raise_alert(
            siris, f"{FEED_PREFIX}{r['name']}:error",
            f"The {r['name']} self-test has failed {nights} nights running",
            f"Asked: {r['question']}\nError: {'; '.join(errors)[:600]}\n(conversation {conversation_id})",
            severity="urgent" if nights >= ISSUE_AFTER else "attention",
            push=True, issue=nights >= ISSUE_AFTER,
        )
    siris.state.set(STREAK_KEY, streak)
    siris.state.set(STREAK_KEY + "_days", days)
