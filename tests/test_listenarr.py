"""Listenarr, against a pretend one with the addresses the real one has (tests/real_services.py)."""

from app.listenarr.client import ListenarrClient
from app.plugins.builtin.listenarr import ListenarrLibraryTool, ListenarrQueueTool, ListenarrSystemStatusTool
from tests.real_services import Listenarr


def _client(real: Listenarr) -> ListenarrClient:
    return ListenarrClient(base_url="http://listenarr.local:8787", api_key="test-key", transport=real.transport())


def test_the_status_queue_and_library() -> None:
    real = Listenarr(items=[{"title": "Dune", "author": "Frank Herbert", "status": "Downloading", "progress": 41.6}, {"title": "Emma", "status": "Failed", "errorMessage": "No seeds"}],
                     library=[{"title": "Dune", "authors": ["Frank Herbert"], "fileCount": 3, "added": "2026-12-01T00:00:00Z"}, {"title": "Emma", "authors": ["Jane Austen"], "fileCount": 0, "wanted": True, "added": "2026-12-20T00:00:00Z"}])
    client = _client(real)
    assert ListenarrSystemStatusTool(client).run()["version"] == "0.4.1"
    first, second = ListenarrQueueTool(client).run()
    assert first["title"] == "Dune" and first["progress_percent"] == 41.6 and not first["problem"] and second["problem"] == "No seeds"
    found = ListenarrLibraryTool(client).run()
    assert found["count"] == 2 and [(b["title"], b["here"]) for b in found["books"]] == [("Emma", False), ("Dune", True)]   # newest first
    assert ListenarrLibraryTool(client).run(search="herbert")["count"] == 1
    client.close()
