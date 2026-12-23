"""NEXT_VERSION: "dig deeper" splits a hard question up, looks each part up in the notes, and names the notes it used."""

import asyncio
import uuid
from typing import Any

import pytest

from app.core.config import Settings
from app.core.siris import SirisAI
from app.cortex import why
from app.cortex.orchestrator import Cortex
from app.llm.base import LLMResponse
from app.second_brain import dig

pytestmark = pytest.mark.usefixtures("client")

Q = "Why did the culvert design change and what did it cost?"
NOTES = {
    "Culvert design": "The culvert went from a pipe to a box because the pipe blocked in the March flood.",
    "Site budget": "The box culvert added $18,500 to the job, paid from contingency.",
}


class Brain:
    def __init__(self, down: bool = False) -> None:
        self.searched, self.down = [], down

    def search(self, query: str, limit: int = 10) -> list[dict]:
        self.searched.append(query)
        if self.down:
            raise RuntimeError("no vault")
        q = query.lower()
        titles = [t for t, words in (("Culvert design", ("why",)), ("Site budget", ("cost",))) if any(w in q for w in words)]
        return [{"title": t, "score": 5, "excerpts": [NOTES[t][:30]]} for t in titles][:limit]

    def get_note(self, title: str) -> dict:
        return {"title": title, "body": NOTES[title]}


class LLM:
    """Answers by what it's asked to do, not by turn."""

    def __init__(self, split: str = "Why did the culvert design change?\nWhat did the culvert change cost?\nWho approved the culvert?", **say: str) -> None:
        self.split, self.asked = split, []
        self.reason = say.get("reason", "[1] The culvert became a box because the pipe blocked in the March flood.")
        self.cost = say.get("cost", "[1] The box culvert added $18,500 to the job.")
        self.answer = say.get("answer", "The pipe blocked in the March flood, so it became a box, which added $18,500.")

    async def generate(self, messages: Any, tools: Any = None, **_: Any) -> LLMResponse:
        self.asked.append(messages)
        rules, said = messages[0]["content"], messages[-1]["content"]
        if rules.startswith("Split"):
            return LLMResponse(text=self.split)
        if rules.startswith("Write down"):
            return LLMResponse(text=self.cost if "Site budget" in said else self.reason)
        if rules.startswith("Answer the user's question in full"):
            return LLMResponse(text=self.answer)
        return LLMResponse(text="OK")

    async def aclose(self) -> None:
        pass


def _siris(llm: LLM, brain: Brain | None) -> SirisAI:
    siris = SirisAI(settings=Settings(timezone="UTC", llm_provider="ollama", auto_memory_extraction_enabled=True))
    siris.llm, siris.second_brain = llm, brain
    return siris


def _ask(siris: SirisAI, prompt: str, *before: str, events: list | None = None) -> Any:
    cid = f"dig-{uuid.uuid4().hex[:8]}"
    for i, text in enumerate(before):
        siris.conversation.add_message(cid, role="assistant" if i % 2 else "user", content=text)

    async def on(event: dict) -> None:
        if events is not None:
            events.append(event)

    return cid, asyncio.run(Cortex(on_event=on).process(siris, cid, prompt))


@pytest.mark.parametrize(("said", "about"), [
    ("Dig deeper", Q), ("dig a bit deeper please", Q), ("Okay, can you dig deeper into that?", Q), ("look deeper in my notes", Q),
    ("Dig deeper: why did we pick the box?", "why did we pick the box?"), ("dig deeper into the culvert costs", "the culvert costs"),
    ("Dig deeper why did it change", "why did it change"), ("Why did we pick the box? Dig deeper.", "Why did we pick the box?"),
])
def test_asked(said: str, about: str) -> None:
    assert dig.asked(said, [{"role": "user", "content": Q}, {"role": "assistant", "content": "x"}, {"role": "user", "content": said}]) == about


@pytest.mark.parametrize("said", ["How deep should I dig the post holes?", "Dig out my old notes", "I need to dig deeper holes for the fence",
                                  "What does dig deeper do?", "The water got deeper", "turn off the lights"])
def test_not_asked(said: str) -> None:
    assert dig.asked(said, [{"role": "user", "content": Q}]) is None


def test_twice_in_a_row_is_still_about_the_question() -> None:
    said = [{"role": "user", "content": t} for t in (Q, "dig deeper", "Dig deeper please")]
    assert dig.asked("Dig deeper please", said) == Q


def test_each_part_is_looked_up_and_the_notes_are_named() -> None:
    llm, brain, events = LLM(), Brain(), []
    cid, result = _ask(siris := _siris(llm, brain), "Dig deeper", Q, "I'm not sure.", events=events)
    assert brain.searched == ["Why did the culvert design change?", "What did the culvert change cost?", "Who approved the culvert?"]
    assert result.response.startswith("The pipe blocked in the March flood")
    assert "From your notes: Culvert design, Site budget." in result.response
    assert "Nothing in your notes on: Who approved the culvert." in result.response
    composed = llm.asked[3][-1]["content"]
    assert "$18,500" in composed and 'from "Site budget"' in composed
    assert [e["message"] for e in events if e["type"] == "status"][0] == "Splitting the question up"
    assert siris.conversation.get_messages(cid)[-1]["content"] == result.response
    assert len(llm.asked) == 4   # split, two readings, one answer: nothing after it, and nothing for the part with no notes
    assert why.last(siris, cid)["notes"] == ["Culvert design", "Site budget"]


def test_a_fact_with_a_made_up_figure_or_note_is_left_out() -> None:
    llm = LLM(reason="[7] The council asked for a box.\nNo number on this line at all.\n[1] The change cost $99,000 in total.")
    _, result = _ask(_siris(llm, Brain()), f"Dig deeper: {Q}")
    composed = next(m[-1]["content"] for m in llm.asked if m[0]["content"].startswith("Answer the user's"))
    assert "99,000" not in composed and "council" not in composed
    assert "From your notes: Site budget." in result.response


def test_nothing_found_says_so_and_isnt_made_up() -> None:
    llm = LLM(split="Who approved the culvert?\nWho signed the culvert drawings?")
    _, result = _ask(_siris(llm, Brain()), "Dig deeper: who approved and signed the culvert?")
    assert result.response == "I looked in your notes and found nothing that answers that. I looked for: Who approved the culvert; Who signed the culvert drawings."
    assert len(llm.asked) == 1


def test_a_bad_split_still_looks_up_the_question_itself() -> None:
    brain = Brain()
    _ask(_siris(LLM(split="Sure!"), brain), f"Dig deeper: {Q}")
    assert brain.searched == [Q]


def test_the_notes_being_down_is_said_plainly() -> None:
    _, result = _ask(_siris(LLM(), Brain(down=True)), f"Dig deeper: {Q}")
    assert result.response.startswith("I couldn't search your notes just now")


def test_it_stops_starting_parts_when_time_is_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dig, "DEADLINE_SECONDS", -1.0)
    _, result = _ask(_siris(LLM(), Brain()), f"Dig deeper: {Q}")
    assert "ran out of time" in result.response


def test_with_nothing_before_it_asks_what_about() -> None:
    llm = LLM()
    _, result = _ask(_siris(llm, Brain()), "Dig deeper")
    assert result.response.startswith("Dig deeper into what?") and llm.asked == []


def test_not_for_a_guest(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core import guest

    brain = Brain()
    siris = _siris(LLM(), brain)
    monkeypatch.setattr(guest, "is_on", lambda *_: True)
    assert asyncio.run(Cortex()._dig(siris, "none", f"Dig deeper: {Q}")) is None
    assert brain.searched == []
