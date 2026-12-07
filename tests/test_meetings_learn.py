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


class FakeState(dict):
    def set(self, k, v):
        self[k] = v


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
    siris = SimpleNamespace(llm=llm, second_brain=brain, state=FakeState())
    transcript = "\n".join(f"Sam: line {i} " + "x" * 200 for i in range(60))  # two sections
    out = asyncio.run(meetings.learn(siris, "Design review", "2026-12-04", "Riverside", "# minutes", transcript))
    filed = out["filed"]
    assert [f["note"] for f in filed] == ["Sewer Rising Mains", "Asbestos Cement Water Mains"]   # an invented title isn't trusted
    assert filed[0]["action"] == "updated" and "Specify them by name" in filed[0]["learning"]     # the repeat was merged
    assert brain.learned[0]["tags"] == ["meeting-learning", "engineering"] and "Design review" in brain.learned[0]["content"]
    assert all(kw.get("format") == "json" for _, kw in llm.asked)


def test_nothing_technical_files_nothing() -> None:
    siris = SimpleNamespace(llm=FakeLLM([{"learnings": []}]), second_brain=FakeBrain(), state=FakeState())
    assert asyncio.run(meetings.learn(siris, "Catch-up", "", "", "", "Sam: how was the weekend")) == {"filed": [], "skipped": 0}


# -- 4.43: the first real meeting filed its learning in notes it had nothing to do with --------------------------------

class VaultBrain(FakeBrain):
    """What Siris's search really offered for a generator learning on 7 Dec 2026."""

    def search(self, query, limit=10):
        return [{"title": "GVW Dashboard – History", "path": "04-Archive/History/GVW Dashboard – History.md", "tags": ["history"], "type": "resource"},
                {"title": "Digital Presence & Downtime Protocol", "path": "Notes/Digital Presence & Downtime Protocol.md", "tags": ["habits"], "type": "note"},
                {"title": "Stormwater and Hydrology", "path": "Work/Topics/Stormwater and Hydrology.md", "tags": ["topic-page"], "type": "resource"},
                {"title": "GVW Timesheet Tool", "path": "01-Projects/GVW Timesheet Tool.md", "tags": ["work"], "type": "project"},
                {"title": "Diving Works", "path": "Work/Engineering Design/Diving Works.md", "tags": ["work"], "type": "note"},
                {"title": "Standby Generators", "path": "Work/Engineering Design/Standby Generators.md", "tags": ["work"], "type": "note"}]


def test_only_a_note_about_the_same_subject_is_offered() -> None:
    llm = FakeLLM([
        {"learnings": [{"topic": "Generator switchover time", "learning": "A diesel standby generator typically takes 30 to 60 seconds to start and switch over after mains power is lost."},
                       {"topic": "Generator backup standards", "learning": "Investigate WA Water Corp backup standards to ensure compliance."},
                       {"topic": "Hydraulic check", "learning": "Conduct a hydraulic check to assist with the risk assessment for site location options."},
                       {"topic": "Generator sizing", "learning": "Update the basis of design to include a permanent standby generator."}]},
        {"placements": [{"n": 1, "note": "GVW Dashboard – History"}]},   # the model picking an unrelated note anyway
    ])
    brain = VaultBrain()
    siris = SimpleNamespace(llm=llm, second_brain=brain, state=FakeState())
    out = asyncio.run(meetings.learn(siris, "Basis of Design Workshop 2", "2026-12-04", "", "# minutes", "Paul: about 30 seconds"))
    assert [(f["topic"], f["note"]) for f in out["filed"]] == [("Generator switchover time", "Generator switchover time")]   # actions dropped
    offered = llm.asked[1][0][1]["content"]
    assert "candidates: Standby Generators" in offered and "History" not in offered and "Diving" not in offered


def test_the_same_meeting_minuted_twice_files_once() -> None:
    reply = {"learnings": [{"topic": "Generator switchover time", "learning": "A diesel standby generator typically takes 30 to 60 seconds to switch over."}]}
    llm = FakeLLM([reply, {"placements": [{"n": 1, "note": "Standby Generators"}]}, reply])
    brain = VaultBrain()
    siris = SimpleNamespace(llm=llm, second_brain=brain, state=FakeState())
    first = asyncio.run(meetings.learn(siris, "Basis of Design Workshop 2", "2026-12-04", "", "", "Paul: 30 seconds"))
    again = asyncio.run(meetings.learn(siris, "Basis of Design Workshop 2", "2026-12-04", "", "", "Paul: 30 seconds"))
    assert [f["note"] for f in first["filed"]] == ["Standby Generators"] and again == {"filed": [], "skipped": 1}
    assert len(brain.learned) == 1
