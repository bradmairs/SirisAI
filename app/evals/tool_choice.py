"""Tool-choice evals: does SirisAI offer, and then pick, the right tool for
everyday requests? Cases live in evals/tool_choice.jsonl -- a prompt and the
tool(s) that would be a correct first call.

Two levels:
- **Selection** (no model, deterministic, runs in CI): is a correct tool among
  the ones the tool selector offers for that prompt? A tool that isn't
  offered can't be called, so this is the floor under everything else.
- **Choice** (the real model): offered those tools, does the model's first
  tool call land on a correct one? Run on demand (POST /siris/evals/run,
  `python -m app.evals`) and weekly by the scheduler; results are kept, and a
  drop of 10+ points from the previous run is pushed as a regression.

Cases learned from real corrections (app/learning/reflection.py) join the
checked-in ones in every run.
"""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

CASES_PATH = Path(__file__).resolve().parents[2] / "evals" / "tool_choice.jsonl"
HISTORY_KEY = "tool_choice_eval_history"
REGRESSION_POINTS = 10.0


def load_cases(path: Path = CASES_PATH) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def all_cases(siris: "SirisAI") -> list[dict[str, Any]]:
    """The checked-in cases plus the ones the nightly reflection learned
    from real corrections (app/learning/reflection.py)."""
    from app.learning.reflection import learned_cases

    cases = load_cases()
    known = {c["prompt"].strip().lower() for c in cases}
    return cases + [c for c in learned_cases(siris) if c["prompt"].strip().lower() not in known]


def applicable(siris: "SirisAI", cases: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Cases this configuration can serve at all -- a case whose tools aren't
    registered (e.g. email isn't set up here) is skipped, not failed."""
    usable = [c for c in cases if any(siris.tools.get(name) is not None for name in c.get("expect") or c.get("avoid") or [])]
    return usable, len(cases) - len(usable)


def selection_report(siris: "SirisAI", cases: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    cases, skipped = applicable(siris, cases if cases is not None else all_cases(siris))
    failures = []
    for case in cases:
        offered = {s["function"]["name"] for s in siris.available_tool_specs(case["prompt"])}
        if case.get("expect") and not offered & set(case["expect"]):
            failures.append({"prompt": case["prompt"], "expect": case["expect"]})
    passed = len(cases) - len(failures)
    return {"cases": len(cases), "skipped": skipped, "passed": passed, "accuracy": round(100 * passed / max(len(cases), 1), 1), "failures": failures}


async def _choose(siris: "SirisAI", prompt: str, llm: Any = None) -> str | None:
    llm = llm or siris.llm
    assert llm is not None
    # In a thread: this runs on the app's loop, and matching by meaning waits for the embedding model (4.66).
    tools = await asyncio.to_thread(siris.available_tool_specs, prompt)
    messages = [
        {"role": "system", "content": "You are SirisAI, a home assistant. Use a tool when one fits the request."},
        {"role": "user", "content": prompt},
    ]
    response = await llm.generate(messages, tools=tools)
    if response.tool_calls:
        return response.tool_calls[0].name
    # 7.17: a call written out as text is run too (app/llm/streaming.py), so it counts.
    from app.llm.streaming import written_call

    found = written_call(response.text or "")
    return found[1].name if found else None


def _ok(case: dict[str, Any], chosen: str | None) -> bool:
    """`expect`: one of these is right. `avoid` (7.17, from a "that was wrong"): anything but these."""
    if case.get("expect"):
        return chosen in case["expect"]
    return chosen not in (case.get("avoid") or [])


def choice_report(siris: "SirisAI", cases: list[dict[str, Any]] | None = None, llm: Any = None) -> dict[str, Any]:
    """`llm` tries a different model (app/upkeep/models.py) without touching siris.llm."""
    cases, skipped = applicable(siris, cases if cases is not None else all_cases(siris))

    async def run_all() -> list[dict[str, Any]]:
        results = []
        for case in cases:
            try:
                chosen = await _choose(siris, case["prompt"], llm)
            except Exception as exc:  # a backend error counts as a miss, with why
                chosen = f"error: {type(exc).__name__}"
            results.append({**case, "chosen": chosen, "ok": _ok(case, chosen)})
        return results

    from app.core.scheduler import run_on_main_loop

    results = run_on_main_loop(run_all(), timeout=3600)
    passed = sum(r["ok"] for r in results)
    return {
        "errors": sum(1 for r in results if str(r["chosen"]).startswith("error:")),  # 4.37.0: the model didn't answer
        "cases": len(results),
        "skipped": skipped,
        "passed": passed,
        "accuracy": round(100 * passed / max(len(results), 1), 1),
        "failures": [{"prompt": r["prompt"], "expect": r.get("expect") or [], "avoid": r.get("avoid") or [], "chosen": r["chosen"]} for r in results if not r["ok"]],
    }


def model_id(siris: "SirisAI") -> str:
    """Which model answers chat, so a change of model can trigger a run (7.17)."""
    settings = siris.settings
    return f"{settings.llm_provider}:{getattr(settings, 'ollama_model', '')}"


def due_for_new_model(siris: "SirisAI") -> bool:
    """True when the chat model changed since the last run: test it before you notice."""
    history = siris.state.get(HISTORY_KEY) or []
    if not history or siris.settings.llm_provider == "none":
        return False
    last = history[-1].get("model")
    return last is not None and last != model_id(siris)


def _model_down(siris: "SirisAI", choice: dict[str, Any], previous: dict[str, Any] | None, notify: bool) -> dict[str, Any]:
    errors = sorted({str(f["chosen"]).removeprefix("error: ") for f in choice["failures"] if str(f["chosen"]).startswith("error:")})
    where = siris.settings.ollama_base_url if siris.settings.llm_provider == "ollama" else siris.settings.llm_provider
    provider = "Ollama" if siris.settings.llm_provider == "ollama" else siris.settings.llm_provider
    if notify:
        from app.upkeep.alerts import raise_alert

        raise_alert(siris, "evals:model-down", "SirisAI's chat model isn't answering",
                    f"The nightly tool-choice check couldn't reach the chat model ({provider} at {where}): "
                    f"{choice['errors']} of {choice['cases']} questions failed with {', '.join(errors) or 'an error'}. "
                    "That's an outage, not worse tool choices, so it isn't counted as a score.", severity="attention")
    return {"at": datetime.now(UTC).isoformat(), "model": model_id(siris), "model_down": True, "errors": choice["errors"],
            "choice_accuracy": None, "regressed": False, "previous": previous}


def run_and_record(siris: "SirisAI", notify: bool = True) -> dict[str, Any]:
    """Both levels, stored in history; pushes a regression if accuracy fell."""
    selection = selection_report(siris)
    choice = choice_report(siris)
    history: list[dict[str, Any]] = siris.state.get(HISTORY_KEY) or []
    previous = history[-1] if history else None
    if choice["cases"] and choice.get("errors", 0) * 2 >= choice["cases"]:
        # 4.37.0: most answers were errors (ConnectError): the chat model wasn't answering, which says nothing about how
        # it chooses tools. Read as "accuracy fell from 88.8% to 0.0%" on 4 Dec. Not recorded as a score; said as an outage,
        # which offers Fix it.
        return _model_down(siris, choice, previous, notify)
    entry = {
        "at": datetime.now(UTC).isoformat(),
        "model": model_id(siris),
        "selection_accuracy": selection["accuracy"],
        "choice_accuracy": choice["accuracy"],
        "choice_failures": choice["failures"][:20],
        "selection_failures": selection["failures"][:20],
    }
    history = [*history, entry][-26:]
    siris.state.set(HISTORY_KEY, history)
    try:  # 4.37.0: it answered, so an earlier "isn't answering" card is over
        siris.attention.resolve_key("evals:model-down", "The chat model answers again")
    except Exception:  # noqa: BLE001 - a stand-in SirisAI without a feed
        pass
    regressed = previous is not None and previous["choice_accuracy"] - choice["accuracy"] >= REGRESSION_POINTS
    if regressed and notify and siris.tools.get("notify") is not None:
        misses = "; ".join(f"'{f['prompt']}' -> {f['chosen']}" for f in choice["failures"][:3])
        siris.run_tool(
            "notify",
            {
                "title": "SirisAI: tool choice got worse",
                "message": f"Tool-choice accuracy fell from {previous['choice_accuracy']}% to {choice['accuracy']}%. e.g. {misses}",
            },
            trigger="tool-choice eval: automated schedule",
        )
    return {**entry, "regressed": regressed, "previous": previous}
