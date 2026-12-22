"""The version (app/__init__.py), its bump script and the changelog the
release workflow reads (see CLAUDE.md)."""

import importlib.util
import re
import shutil
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__

ROOT = Path(__file__).resolve().parents[1]


def _load_bump(tmp: Path):
    (tmp / "app").mkdir()
    (tmp / "scripts").mkdir()
    shutil.copy(ROOT / "app" / "__init__.py", tmp / "app" / "__init__.py")
    shutil.copy(ROOT / "CHANGELOG.md", tmp / "CHANGELOG.md")
    shutil.copy(ROOT / "scripts" / "bump_version.py", tmp / "scripts" / "bump_version.py")
    spec = importlib.util.spec_from_file_location("bump_version", tmp / "scripts" / "bump_version.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def test_version_is_section_feature_fix() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", __version__)  # e.g. 4.24.1 (CLAUDE.md, since 2026-11-22)


def test_the_changelog_has_a_section_for_the_current_version() -> None:
    """The release workflow fails without one, so a bump must come with notes."""
    assert re.search(rf"^## {re.escape(__version__)} — \d{{4}}-\d{{2}}-\d{{2}}$", (ROOT / "CHANGELOG.md").read_text(), re.M)


def _notes(bv, *notes: tuple[str, str]) -> None:
    (bv.ROOT / "README.md").write_text("1. **Done** -- First.\n7. **Done** -- Seventh.\n")
    for i, (name, text) in enumerate(notes):
        bv.CHANGES.mkdir(exist_ok=True)
        (bv.CHANGES / name).write_text(text)


def test_waiting_notes_get_the_next_numbers(tmp_path: Path) -> None:
    bv = _load_bump(tmp_path)
    s, f, x = bv.current()
    _notes(bv, ("a.md", "kind: fix\n\n- Fixed a thing\n"), ("b.md", "kind: feature\n\n- Added a thing\n- And more\n\n## Milestone\nA thing (1.2).\n"), ("c.md", "kind: section\n\n- A whole new area\n"))
    assert [bv.number(date(2026, 10, d)) for d in (12, 13, 14)] == [f"{s}.{f}.{x + 1}", f"{s}.{f + 1}.0", f"{s + 1}.0.0"]
    assert bv.number() is None and not list(bv.CHANGES.glob("*.md"))
    log = (tmp_path / "CHANGELOG.md").read_text()
    assert log.index(f"## {s + 1}.0.0 — 2026-10-14") < log.index(f"## {s}.{f + 1}.0 — 2026-10-13\n\n- Added a thing\n- And more\n\n") < log.index(f"## {s}.{f}.{x + 1} — 2026-10-12") < log.index(f"## {__version__} —")
    assert "Milestone" not in log[: log.index(f"## {__version__} —")]
    assert (tmp_path / "README.md").read_text().endswith("8. **Done** -- A thing (1.2).\n")
    assert f'__version__ = "{s + 1}.0.0"' in (tmp_path / "app" / "__init__.py").read_text()


def test_the_token_becomes_the_number_but_not_in_other_waiting_notes(tmp_path: Path) -> None:
    import subprocess

    bv = _load_bump(tmp_path)
    s, f, _ = bv.current()
    _notes(bv, ("a.md", "kind: feature\n\n- New in NEXT_VERSION\n\n## Milestone\nNew (NEXT_VERSION).\n"), ("b.md", "kind: fix\n\n- Fixed in NEXT_VERSION\n"))
    (tmp_path / "app" / "thing.py").write_text("# since NEXT_VERSION\n")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    new = bv.number()
    assert new == f"{s}.{f + 1}.0"
    assert (tmp_path / "app" / "thing.py").read_text() == f"# since {new}\n"
    assert f"New ({new})." in (tmp_path / "README.md").read_text()
    assert "NEXT_VERSION" in (bv.CHANGES / "b.md").read_text()


def _commit_all(root: Path, message: str) -> None:
    import subprocess

    if not (root / ".git").exists():
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", "commit", "-qm", message], cwd=root, check=True)


def test_two_changes_waiting_each_write_their_own_number(tmp_path: Path) -> None:
    """The first number used to be written over the second change's lines too."""
    bv = _load_bump(tmp_path)
    s, f, _ = bv.current()
    thing = tmp_path / "app" / "thing.py"
    _notes(bv, ("a.md", "kind: feature\n\n- One\n"))
    thing.write_text("# NEXT_VERSION one\n")
    _commit_all(tmp_path, "one")
    _notes(bv, ("b.md", "kind: feature\n\n- Two\n"))
    thing.write_text("# NEXT_VERSION one\n# NEXT_VERSION two\n")
    _commit_all(tmp_path, "two")
    assert bv.number() == f"{s}.{f + 1}.0"
    assert thing.read_text() == f"# {s}.{f + 1}.0 one\n# NEXT_VERSION two\n"
    _commit_all(tmp_path, "numbered")
    assert bv.number() == f"{s}.{f + 2}.0"
    assert thing.read_text() == f"# {s}.{f + 1}.0 one\n# {s}.{f + 2}.0 two\n"


def test_a_workflow_file_is_left_alone(tmp_path: Path) -> None:
    """GitHub refuses the release job's push when it changes a workflow file."""
    bv = _load_bump(tmp_path)
    ci = tmp_path / ".github" / "workflows" / "ci.yml"
    ci.parent.mkdir(parents=True)
    ci.write_text("# NEXT_VERSION\n")
    _notes(bv, ("a.md", "kind: fix\n\n- One\n"))
    _commit_all(tmp_path, "one")
    assert bv.number() and ci.read_text() == "# NEXT_VERSION\n"


def test_a_change_brings_a_note_not_a_number(tmp_path: Path) -> None:
    import pytest

    bv = _load_bump(tmp_path)
    before = bv.fmt(bv.current())
    with pytest.raises(SystemExit):
        bv.check(before)  # neither a note nor a number
    path = bv.note("significant", "A new card on Home, at last!")
    assert path.name == "a-new-card-on-home-at-last.md" and bv.read(path)[0] == "feature"
    assert bv.fmt(bv.current()) == before
    assert "1 note" in bv.check(before)
    path.write_text("- no kind\n")
    with pytest.raises(SystemExit):
        bv.check(before)


def test_parts_never_roll_over(tmp_path: Path) -> None:
    bv = _load_bump(tmp_path)
    assert bv.step((4, 9, 9), "fix") == (4, 9, 10)
    assert bv.step((4, 9, 9), "feature") == (4, 10, 0)
    assert bv.fmt((4, 10, 0)) == "4.10.0"


def test_a_bump_needs_a_known_kind_and_a_summary(tmp_path: Path) -> None:
    import pytest

    bv = _load_bump(tmp_path)
    with pytest.raises(SystemExit):
        bv.note("huge", "x")
    with pytest.raises(SystemExit):
        bv.note("fix", "  ")


def test_status_and_openapi_report_the_version(client: TestClient) -> None:
    assert client.get("/siris/status").json()["version"] == __version__
    assert client.get("/openapi.json").json()["info"]["version"] == __version__
