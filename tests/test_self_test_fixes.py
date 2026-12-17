"""4.48.3: the two self-tests that failed every night (17 Dec 2026)."""

from types import SimpleNamespace

from app.plugins.builtin.memory import RecallTool
from app.upkeep import self_test


class _Memory:
    def recall(self, query=None):
        return [{"id": 17, "content": "The user works at CMP Consulting Group."}]


class _Brain:
    def __init__(self, fail=False):
        self.fail = fail
        self.asked = []

    def search(self, query, limit=10):
        self.asked.append((query, limit))
        if self.fail:
            raise RuntimeError("vault down")
        return [{"title": "Getting a Puppy", "path": "01-Projects/Getting a Puppy.md",
                 "excerpts": ["We're hoping to get a puppy around March 2027, from Glenbrook Kennels.", "b", "c"]}]


def test_recall_also_looks_in_the_notes():
    brain = _Brain()
    out = RecallTool(_Memory(), brain=brain).run(query="kennel where puppy is coming from")
    assert out["memories"][0]["id"] == 17
    assert out["from_your_notes"] == [{"title": "Getting a Puppy", "excerpts": [
        "We're hoping to get a puppy around March 2027, from Glenbrook Kennels.", "b"]}]
    assert brain.asked == [("kennel where puppy is coming from", 3)]


def test_recall_without_notes_or_query_is_unchanged():
    assert RecallTool(_Memory()).run(query="x") == _Memory().recall()
    brain = _Brain()
    assert RecallTool(_Memory(), brain=brain).run() == _Memory().recall() and brain.asked == []
    assert RecallTool(_Memory(), brain=_Brain(fail=True)).run(query="x") == _Memory().recall()


class _History:
    """Brad watched Iron Flame 7th-most-recently; Kate watched Bluey."""
    mine = ["Iron Man", "MobLand - A Different Corner", "MobLand - Birdland", "Whalefall", "Severance - Hello",
            "Andor - One", "Iron Flame - Rebecca Soler"]

    def run(self, user=None, length=10):
        rows = [{"title": t, "user": "brad"} for t in self.mine][:length]
        if user == "me":
            return {"user": "Brad", "history": rows}
        return (rows + [{"title": "Bluey - Keepy Uppy", "user": "kate"}])[:length]


def _judge():
    siris = SimpleNamespace(tools={"tautulli_recent_history": _History()})
    return self_test._plex_check(siris, None)["judge"]


def test_plex_answer_reaching_further_back_is_still_right():
    right, truth = _judge()('You\'ve recently watched "Iron Man", "Whalefall", and "Iron Flame - Rebecca Soler", sir.')
    assert right, truth


def test_plex_answer_with_someone_elses_show_is_wrong():
    right, truth = _judge()("You watched Iron Man and Bluey.")
    assert not right and "bluey was someone else" in truth
