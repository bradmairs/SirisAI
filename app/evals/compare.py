"""Which model suits you best? (4.66): the installed chat models, on the eval cases and your own questions.

llama3.1:8b picks the right tool about 88% of the time, and a wrong tool is most of what feels like SirisAI getting it
wrong. This tries each installed model that can use tools and reports, for each:

- **right tool**: on the eval cases, which include every "that was wrong" you've tapped;
- **your questions**: recent questions of yours that one tool answered without complaint, and how often this model picks
  the same tool. The model in use answered them first, so it has a head start here: shown, but not what's recommended on;
- **details**: when the tool was right, whether the room, person or time in it was too (4.67);
- **speed**: seconds for a typical choice, after the model has loaded.

It also runs the model in use with and without the shorter tool list (SIRISAI_TOOL_SELECTION_NARROW), to show whether
fewer tools helps here.

Started from the checks page (/checks), the chat ("compare the models") or POST /siris/upkeep/models/compare. It takes a
few minutes and the graphics card swaps models meanwhile, so replies are slower while it runs. The result is a card; the
switch is yours to press.

Since NEXT_VERSION a newly pulled model is compared by itself, overnight and once (`nightly`). When there's only one model there's
nothing to compare, so a card offers to download one to try; nothing is downloaded without that tap.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import httpx
from sqlalchemy import select

from app.db.models import Message
from app.evals import tool_choice
from app.hub.attention import action, register_action

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

KEY = "models:comparison"
TRIED_KEY = "models:compared"   # {"model in use": [models it has been compared with]}
# To offer when there's only one: tool-calling models of about the same size (5 GB) as the usual llama3.1:8b.
WORTH_A_TRY = ("qwen3:8b", "llama3.1:8b")
MAX_MODELS = 5
MAX_OWN = 40
BETTER_BY = 3.0   # points: less than this over ~100 cases is luck
_lock = threading.Lock()


def own_questions(siris: "SirisAI", days: int = 60, limit: int = MAX_OWN, now: datetime | None = None) -> list[dict[str, Any]]:
    """Your recent questions that one tool answered: [{prompt, expect: [tool]}], newest first, each once."""
    since = ((now or datetime.now(UTC)) - timedelta(days=days)).replace(tzinfo=None)
    with siris.conversation._session_factory() as session:
        rows = session.execute(
            select(Message.conversation_id, Message.role, Message.content, Message.tool_name)
            .where(Message.created_at >= since).order_by(Message.conversation_id, Message.created_at, Message.id)).all()
    from app.learning.thumbs import FEEDBACK_KEY

    wrong = {" ".join(str(f.get("request") or "").lower().split()) for f in siris.state.get(FEEDBACK_KEY) or []}
    turns: list[tuple[str, list[str], bool]] = []
    last = None
    for conversation, role, content, tool in rows:
        if str(conversation).startswith(("eval-", "self-test")):
            continue
        if role == "user":
            # A follow-up ("and tomorrow?") can't be judged on its own, so only the first question of a chat counts.
            turns.append((str(content or ""), [], conversation != last))
            last = conversation
        elif turns and conversation == last:
            if role == "tool" and tool:
                turns[-1][1].append("" if str(content or "").lstrip().startswith('{"error"') else tool)
    out: dict[str, dict[str, Any]] = {}
    for prompt, tools, first in reversed(turns):
        text = " ".join(prompt.split())
        if not first or len(tools) != 1 or not tools[0] or not 3 <= len(text.split()) <= 30 or "[[image" in text:
            continue
        if text.lower() in wrong or siris.tools.get(tools[0]) is None:
            continue
        out.setdefault(text.lower(), {"prompt": text, "expect": [tools[0]]})
    return list(out.values())[:limit]


def installed(siris: "SirisAI", client: httpx.Client | None = None) -> list[str]:
    """The model in use first, then every other model on the Ollama machine that can call tools."""
    from app.upkeep.models import current_model

    in_use = current_model(siris)
    c = client or httpx.Client(timeout=15.0)
    base = siris.settings.ollama_base_url.rstrip("/")
    try:
        answer = c.get(f"{base}/api/tags")
        answer.raise_for_status()
        names = [str(m.get("name") or "") for m in answer.json().get("models") or []]
        able = []
        for name in names:
            if not name or name == in_use:
                continue
            shown = c.post(f"{base}/api/show", json={"model": name})
            if shown.status_code == 200 and "tools" in (shown.json().get("capabilities") or []):
                able.append(name)
    finally:
        if client is None:
            c.close()
    return [in_use, *able][:MAX_MODELS]


def _median(values: list[float]) -> float | None:
    return round(sorted(values)[len(values) // 2], 2) if values else None


async def _try(siris: "SirisAI", llm: Any, cases: list[dict[str, Any]], own: list[dict[str, Any]], tick: Any, narrow: bool | None = None) -> dict[str, Any]:
    from app.plugins.selector import NARROW

    NARROW.set(narrow)   # this task's own context: chat carries on as set
    try:   # loads the model, so its first choice isn't timed with it
        await llm.generate([{"role": "user", "content": "Say OK."}])
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"[:200]}
    results: dict[str, list[tuple[dict[str, Any], str | None, bool]]] = {"cases": [], "own": []}
    took: list[float] = []
    detail: list[tuple[dict[str, Any], str | None, bool]] = []
    errors = 0
    for kind, questions in (("cases", cases), ("own", own)):
        for q in questions:
            began = time.perf_counter()
            try:
                chosen, arguments = await tool_choice._choose_call(siris, q["prompt"], llm)
            except Exception as exc:  # noqa: BLE001
                chosen, arguments, errors = f"error: {type(exc).__name__}", {}, errors + 1
            took.append(time.perf_counter() - began)
            results[kind].append((q, chosen, tool_choice._ok(q, chosen)))
            wrong = tool_choice.details(q, chosen, arguments)   # 4.67
            if wrong is not None:
                detail.append((q, chosen, not wrong))
            tick()
    total = len(cases) + len(own)
    if total and errors * 2 >= total:
        return {"error": "It didn't answer most of the questions."}

    def share(rows: list[Any]) -> float | None:
        return round(100 * sum(ok for *_, ok in rows) / len(rows), 1) if rows else None

    return {"accuracy": share(results["cases"]), "own": share(results["own"]), "details": share(detail), "seconds": _median(took), "errors": errors,
            "wrong": [{"prompt": q["prompt"], "chosen": c, "expect": q.get("expect") or []} for q, c, ok in results["cases"] if not ok][:15],
            "picked": {q["prompt"]: c for q, c, _ in results["own"]}}


def _best(models: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The model to switch to, or None to stay: clearly more accurate, or as accurate and much quicker."""
    good = [m for m in models if not m.get("error") and m.get("accuracy") is not None]
    if not good or not good[0].get("in_use"):
        return None
    now, rest = good[0], good[1:]
    better = [m for m in rest if m["accuracy"] >= now["accuracy"] + BETTER_BY]
    if better:
        top = max(m["accuracy"] for m in better)
        return min((m for m in better if m["accuracy"] >= top - BETTER_BY), key=lambda m: m["seconds"] or 99)
    quicker = [m for m in rest if m["accuracy"] >= now["accuracy"] and (m["seconds"] or 99) <= 0.7 * (now["seconds"] or 0)]
    return min(quicker, key=lambda m: m["seconds"]) if quicker else None


def _line(m: dict[str, Any]) -> str:
    if m.get("error"):
        return f"{m['model']}: couldn't be tried ({m['error']})"
    own = f", {m['own']}% on your own questions" if m.get("own") is not None else ""
    own += f", details {m['details']}%" if m.get("details") is not None else ""
    return f"{m['model']}{' (in use)' if m.get('in_use') else ''}: right tool {m['accuracy']}%{own}, {m['seconds']} s a choice"


def run(siris: "SirisAI", models: list[str] | None = None, now: datetime | None = None) -> dict[str, Any]:
    """The whole comparison, start to finish (minutes). Its progress is kept as it goes."""
    from app.core.scheduler import run_on_main_loop
    from app.upkeep import models as trials

    if siris.settings.llm_provider != "ollama":
        raise ValueError("Comparing models needs SIRISAI_LLM_PROVIDER=ollama.")
    if not _lock.acquire(blocking=False):
        raise ValueError("A comparison is already running.")
    state: dict[str, Any] = {}
    try:
        in_use = trials.current_model(siris)
        names = [in_use, *[m for m in dict.fromkeys(models) if m != in_use]][:MAX_MODELS] if models else installed(siris)
        cases, _ = tool_choice.applicable(siris, tool_choice.all_cases(siris))
        own = own_questions(siris, now=now)
        rounds = [(n, None) for n in names] + [(in_use, not siris.settings.tool_selection_narrow)]
        state = {"running": True, "started": (now or datetime.now(UTC)).isoformat(), "models": [], "cases": len(cases), "own": len(own),
                 "done": 0, "of": len(rounds) * (len(cases) + len(own)), "now": in_use}
        siris.state.set(KEY, state)
        found: list[dict[str, Any]] = []
        lists: dict[str, Any] | None = None

        def tick() -> None:
            state["done"] += 1
            if state["done"] % 10 == 0:
                siris.state.set(KEY, state)

        for i, (name, narrow) in enumerate(rounds):
            state["now"] = name if narrow is None else f"{name}, with the {'shorter' if narrow else 'longer'} tool list"
            state["done"] = i * (len(cases) + len(own))
            siris.state.set(KEY, state)
            llm = trials.build(siris, name)
            try:
                result = run_on_main_loop(_try(siris, llm, cases, own, tick, narrow), timeout=3600)
            finally:
                try:
                    run_on_main_loop(llm.aclose())
                except Exception:  # noqa: BLE001 - closing a scratch client is best-effort
                    pass
            if narrow is None:
                found.append({"model": name, "in_use": name == in_use, **result})
            elif not result.get("error") and not found[0].get("error"):
                usual, other = found[0], result
                short, long = (usual, other) if siris.settings.tool_selection_narrow else (other, usual)
                lists = {"shorter": {k: short[k] for k in ("accuracy", "seconds")}, "longer": {k: long[k] for k in ("accuracy", "seconds")}}
        differ = []
        for q in own:
            picks = {m["model"]: (m.get("picked") or {}).get(q["prompt"]) for m in found if not m.get("error")}
            if len(set(picks.values())) > 1:
                differ.append({"prompt": q["prompt"], "used": q["expect"][0], "picks": picks})
        for m in found:
            m.pop("picked", None)
        best = _best(found)
        state = {**state, "running": False, "finished": datetime.now(UTC).isoformat(), "models": found, "tool_list": lists,
                 "differ": differ[:12], "recommend": best["model"] if best else None}
        state.pop("now", None)
        siris.state.set(KEY, state)
        _remember(siris, in_use, [m["model"] for m in found[1:]])
        _card(siris, state)
        return state
    except Exception as exc:
        logger.exception("Comparing the models failed")
        siris.state.set(KEY, {**state, "running": False, "error": str(exc)[:200]})
        raise
    finally:
        _lock.release()


def verdict(state: dict[str, Any]) -> str:
    models = state.get("models") or []
    tried = [m for m in models if not m.get("error")]
    if state.get("recommend"):
        return f"{state['recommend']} suits you better than {models[0]['model']}."
    if len(models) < 2:
        return "Only one model on the Ollama machine can use tools, so there was nothing to compare it with. Pull another and run this again."
    if not tried or tried[0] is not models[0]:
        return "The model in use couldn't be tried, so there's nothing to compare with."
    return f"Stay with {models[0]['model']}: nothing else installed did clearly better."


def _card(siris: "SirisAI", state: dict[str, Any]) -> None:
    lines = [verdict(state), *[_line(m) for m in state["models"]]]
    lists = state.get("tool_list")
    if lists:
        lines.append(f"Shorter tool list: {lists['shorter']['accuracy']}% in {lists['shorter']['seconds']} s; longer: "
                     f"{lists['longer']['accuracy']}% in {lists['longer']['seconds']} s.")
        if lists["longer"]["accuracy"] >= lists["shorter"]["accuracy"] + BETTER_BY:
            lines.append("The longer list did better here: set SIRISAI_TOOL_SELECTION_NARROW=false.")
    best = state.get("recommend")
    actions = [action("switch", f"Switch to {best}", "primary"), action("dismiss", "Stay as it is")] if best else []
    siris.attention.raise_item("models:comparison", "suggestion" if best else "notice", "Model comparison finished", source="models",
                               severity="info", body="\n".join(lines), **({"actions": actions, "payload": {"model": best}} if best else {}))


def _remember(siris: "SirisAI", in_use: str, others: list[str]) -> None:
    tried = dict(siris.state.get(TRIED_KEY) or {})
    tried[in_use] = sorted({*tried.get(in_use, []), *others})
    siris.state.set(TRIED_KEY, tried)


def nightly(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any]:
    """Compare models that haven't been against the one in use, once each; offer one to try when there are none."""
    if siris.settings.llm_provider != "ollama" or _lock.locked():
        return {"skipped": True}
    names = installed(siris)
    in_use, others = names[0], names[1:]
    tried = siris.state.get(TRIED_KEY) or {}
    done = {*tried.get(in_use, []), *(m for m, against in tried.items() if in_use in against)}
    new = [m for m in others if m not in done]
    if new:
        siris.attention.resolve_key("models:try", "There's another model now")
        state = run(siris, new, now)
        return {"compared": new, "recommend": state.get("recommend")}
    if not others:
        family = in_use.split(":", 1)[0]
        pick = next((m for m in WORTH_A_TRY if m.split(":", 1)[0] != family), None)
        if pick:
            siris.attention.raise_item(
                "models:try", "suggestion", f"Try another model? {pick}", source="models", severity="info", reopen=False,
                body=f"{in_use} is the only model on the Ollama machine that can use tools, so there's nothing to compare it with. This downloads {pick} "
                     "(about 5 GB) and tries both on your own questions. You choose whether to switch.",
                actions=[action("try", "Download and compare", "primary", confirm=f"Download {pick} to the Ollama machine?"), action("dismiss", "No thanks")],
                payload={"model": pick})
    return {"compared": []}


def _try_one(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
    model = payload["model"]
    if model not in WORTH_A_TRY:
        raise ValueError("That isn't one SirisAI offers to download.")
    base = siris.settings.ollama_base_url.rstrip("/")

    def go() -> None:
        try:
            with httpx.Client(timeout=3600.0) as c:
                answer = c.post(f"{base}/api/pull", json={"model": model, "stream": False})
                answer.raise_for_status()
                if answer.json().get("error"):
                    raise RuntimeError(answer.json()["error"])
            run(siris, [model])
        except Exception as exc:  # noqa: BLE001
            logger.exception("Trying %s failed", model)
            siris.attention.raise_item("models:try-failed", "alert", f"{model} couldn't be tried", source="models", severity="info", body=str(exc)[:300])

    threading.Thread(target=go, name="model-try", daemon=True).start()
    return {"started": model}, f"Downloading {model}; a card says how it did"


register_action("models", "try", _try_one)


def text(state: dict[str, Any]) -> str:
    """The result as text to copy: which models, how they did, and what they got wrong on the built-in cases. None of
    your own questions are in it, only how many each got right."""
    lines = [verdict(state), f"{state.get('cases', 0)} built-in cases, {state.get('own', 0)} of your own questions.", *[f"- {_line(m)}" for m in state.get("models") or []]]
    lists = state.get("tool_list")
    if lists:
        lines.append(f"Shorter tool list {lists['shorter']['accuracy']}% in {lists['shorter']['seconds']} s; longer {lists['longer']['accuracy']}% in {lists['longer']['seconds']} s.")
    for m in state.get("models") or []:
        missed = [f"{w['chosen'] or 'no tool'} instead of {' or '.join(w['expect']) or 'no tool'}" for w in m.get("wrong") or []]
        if missed:
            lines.append(f"{m['model']} chose: {'; '.join(missed)}.")
    return "\n".join(lines)


def start(siris: "SirisAI", models: list[str] | None = None) -> dict[str, Any]:
    """Run it in the background."""
    if siris.settings.llm_provider != "ollama":
        raise ValueError("Comparing models needs SIRISAI_LLM_PROVIDER=ollama.")
    if _lock.locked():
        raise ValueError("A comparison is already running.")

    def go() -> None:
        try:
            run(siris, models)
        except Exception:  # noqa: BLE001 - logged and kept in the state
            pass

    threading.Thread(target=go, name="model-comparison", daemon=True).start()
    return {"started": True}


def status(siris: "SirisAI") -> dict[str, Any]:
    state = dict(siris.state.get(KEY) or {})
    if state.get("running") and not _lock.locked():   # SirisAI restarted half way through
        state = {**state, "running": False, "error": "It was cut off by a restart. Run it again."}
    if state.get("finished"):
        state["verdict"] = verdict(state)
        state["text"] = text(state)
    return state


__all__ = ["own_questions", "installed", "nightly", "run", "start", "status", "verdict"]
