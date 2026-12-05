"""4.40: the technical learning in a meeting, filed in Siris."""

import asyncio
import json
from types import SimpleNamespace

from app.hub import meetings


class FakeLLM:
    def __init__(self, replies):
        self.replies, self.asked = list(replies), []

    async def generate(self, messages, tools=None, **kwargs):
        self.asked.append((messages, kwargs))
        return SimpleNamespace(text=json.dumps(self.replies.pop(0)))


class FakeBrain:
    def __init__(self):
        self.learned = []

    def search(self, query, limit=10):
        return [{"title": "Sewer Rising Mains"}, {"title": "Pump Stations"}] if "air valve" in query.lower() else []

    def learn(self, items):
        self.learned += items
        return [{"title": i["title"], "action": "updated" if i["title"] == "Sewer Rising Mains" else "created", "path": f"x/{i['title']}.md"} for i in items]


def test_learning_is_found_merged_and_filed_where_it_belongs() -> None:
    llm = FakeLLM([
        {"learnings": [{"topic": "Sewage air valves", "learning": "Sewage rising mains need sewage-type long-body air valves; clean water ones foul within months."},
                       {"topic": "AC main tie-ins", "learning": "Cutting into an AC main needs a shutdown plan and a licensed asbestos removalist."},
                       {"topic": "x", "learning": "too short"}]},
        {"learnings": [{"topic": "Sewage Air Valves", "learning": "Specify them by name on the drawings."}]},
        {"placements": [{"n": 1, "note": "Sewer Rising Mains"}, {"n": 2, "note": "Made Up Note", "new_title": "Asbestos Cement Water Mains"}]},
    ])
    brain = FakeBrain()
    siris = SimpleNamespace(llm=llm, second_brain=brain)
    transcript = "\n".join(f"Sam: line {i} " + "x" * 200 for i in range(60))  # two sections
    out = asyncio.run(meetings.learn(siris, "Design review", "2026-12-04", "Riverside", "# minutes", transcript))
    filed = out["filed"]
    assert [f["note"] for f in filed] == ["Sewer Rising Mains", "Asbestos Cement Water Mains"]   # an invented title isn't trusted
    assert filed[0]["action"] == "updated" and "Specify them by name" in filed[0]["learning"]     # the repeat was merged
    assert brain.learned[0]["tags"] == ["meeting-learning", "engineering"] and "Design review" in brain.learned[0]["content"]
    assert all(kw.get("format") == "json" for _, kw in llm.asked)


def test_nothing_technical_files_nothing() -> None:
    siris = SimpleNamespace(llm=FakeLLM([{"learnings": []}]), second_brain=FakeBrain())
    assert asyncio.run(meetings.learn(siris, "Catch-up", "", "", "", "Sam: how was the weekend")) == {"filed": [], "skipped": 0}
