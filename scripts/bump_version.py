"""SirisAI's versions: Section.Feature.Fix (e.g. 4.24.1), Brad's rule since 2026-11-22, given on main.

A pull request doesn't pick its own number, so two sessions can't claim the same one. It brings a note instead:

    python scripts/bump_version.py fix "What changed, in a line"       a fix or minor change     4.24.1 -> 4.24.2
    python scripts/bump_version.py feature "What changed, in a line"   a new feature or upgrade  4.24.1 -> 4.25.0
    python scripts/bump_version.py section "What changed, in a line"   a significant new area,   4.24.1 -> 5.0.0
                                                                       like Health

That starts changes/<name>.md: `kind: feature`, then the changelog bullets, then (for a feature) the README milestone
under `## Milestone`, without its number. Write NEXT_VERSION wherever the change mentions its own version.

Once it's merged, .github/workflows/release.yml runs `number` on main: the oldest note gets the next version, its
bullets become the top section of CHANGELOG.md, its milestone gets the next number at the end of README.md, and the
version is tagged and released. (`small` and `significant` still work, as fix and feature.) Each part counts on its
own and never rolls over into the next, so a whole-number change always means a new section.

    python scripts/bump_version.py number          (main) number the oldest waiting note; prints the version, or nothing
    python scripts/bump_version.py check 4.24.1    (CI) the notes are readable, and the version isn't behind main's
    python scripts/bump_version.py rebase 4.25.0   only for a branch from before this that still carries its own number
"""

from __future__ import annotations

import re
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION_FILE = ROOT / "app" / "__init__.py"
CHANGELOG = ROOT / "CHANGELOG.md"
README = ROOT / "README.md"
CHANGES = ROOT / "changes"
TOKEN = "NEXT_VERSION"
WORKFLOWS = ".github/workflows/"  # GitHub never lets the workflow's own token change these, so the number can't go there
# These explain the token, so it stays in them.
KEEP = {"scripts/bump_version.py", "CLAUDE.md", "tests/test_version.py"}
KINDS = {"fix": "fix", "small": "fix", "feature": "feature", "significant": "feature", "section": "section"}
_VERSION_RE = re.compile(r'^__version__ = "(\d+\.\d+\.\d+)"$', re.M)

Version = tuple[int, int, int]


def parse(text: str) -> Version:
    parts = text.strip().lstrip("v").split(".")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        raise SystemExit(f"A version is Section.Feature.Fix, like 4.24.1, not {text!r}")
    return int(parts[0]), int(parts[1]), int(parts[2])


def fmt(v: Version) -> str:
    return f"{v[0]}.{v[1]}.{v[2]}"


def step(v: Version, kind: str) -> Version:
    kind = KINDS.get(kind, "")
    if kind == "fix":
        return v[0], v[1], v[2] + 1
    if kind == "feature":
        return v[0], v[1] + 1, 0
    if kind == "section":
        return v[0] + 1, 0, 0
    raise SystemExit("Kind must be one of: fix, feature, section")


def size(newer: Version, older: Version) -> str:
    """What kind of change took `older` to `newer`."""
    return "section" if newer[0] != older[0] else "feature" if newer[1] != older[1] else "fix"


def current() -> Version:
    match = _VERSION_RE.search(VERSION_FILE.read_text())
    if not match:
        raise SystemExit(f"No Section.Feature.Fix __version__ in {VERSION_FILE}")
    return parse(match.group(1))


def note(kind: str, summary: str) -> Path:
    """Start the note for this change."""
    if kind not in KINDS:
        raise SystemExit("Kind must be one of: fix, feature, section")
    if not summary.strip():
        raise SystemExit("Give a one-line summary of the change.")
    name = "-".join(re.findall(r"[a-z0-9]+", summary.lower())[:7]) or "change"
    path = CHANGES / f"{name}.md"
    if path.exists():
        raise SystemExit(f"{path} is already there")
    CHANGES.mkdir(exist_ok=True)
    path.write_text(f"kind: {KINDS[kind]}\n\n- {summary.strip()}\n")
    return path


def read(path: Path) -> tuple[str, str, str]:
    """A note's kind, changelog bullets and README milestone (maybe empty)."""
    first, _, body = path.read_text().lstrip().partition("\n")
    m = re.fullmatch(r"kind:\s*(\w+)\s*", first)
    if not m or m.group(1) not in KINDS:
        raise SystemExit(f"{path.name}: the first line should be 'kind: fix', 'kind: feature' or 'kind: section'")
    bullets, _, milestone = body.partition("\n## Milestone\n")
    if not re.search(r"^- \S", bullets, re.M):
        raise SystemExit(f"{path.name}: say what changed, as '- ' lines")
    return KINDS[m.group(1)], bullets.strip(), re.sub(r"^\*\*Done\*\* -- ", "", " ".join(milestone.split()))


def waiting() -> list[Path]:
    """Oldest first, by when each reached main."""

    def added(path: Path) -> int:
        out = subprocess.run(["git", "log", "-1", "--format=%ct", "--diff-filter=A", "--", f"changes/{path.name}"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
        return int(out) if out else sys.maxsize

    return sorted((p for p in CHANGES.glob("*.md") if p.name != "README.md"), key=lambda p: (added(p), p.name))


def _commit(root: Path, rel: str) -> str:
    return subprocess.run(["git", "log", "-1", "--format=%H", "--diff-filter=A", "--", rel], cwd=root, capture_output=True, text=True).stdout.strip()


def _fill(root: Path, rel: str, version: str, not_ours: set[str]) -> None:
    """Write the number over the token, except on lines that came with a change still waiting for its own number."""
    path = root / rel
    blame = subprocess.run(["git", "blame", "--line-porcelain", "HEAD", "--", rel], cwd=root, capture_output=True, text=True).stdout
    commits = re.findall(r"^([0-9a-f]{40}) \d+ \d+", blame, re.M) if not_ours else []
    lines = path.read_text().splitlines(keepends=True)
    known = len(commits) == len(lines)
    path.write_text("".join(line if known and commits[i] in not_ours else line.replace(TOKEN, version) for i, line in enumerate(lines)))


def number(today: date | None = None) -> str | None:
    """Give the oldest waiting note the next version."""
    notes = waiting()
    if not notes:
        return None
    kind = read(notes[0])[0]
    new = fmt(step(current(), kind))
    others = {f"changes/{p.name}" for p in notes[1:]}  # still waiting for their own number
    found = subprocess.run(["git", "grep", "-lIz", TOKEN], cwd=ROOT, capture_output=True, text=True).stdout
    not_ours = {_commit(ROOT, r) for r in others} - {_commit(ROOT, f"changes/{notes[0].name}"), ""}
    for rel in (f for f in found.split("\0") if f and f not in KEEP | others and not f.startswith(WORKFLOWS)):
        _fill(ROOT, rel, new, not_ours)
    _, bullets, milestone = read(notes[0])
    VERSION_FILE.write_text(_VERSION_RE.sub(f'__version__ = "{new}"', VERSION_FILE.read_text(), count=1))
    log = CHANGELOG.read_text()
    entry = f"## {new} — {(today or date.today()).isoformat()}\n\n{bullets}\n\n"
    first = log.find("\n## ")
    CHANGELOG.write_text(log[: first + 1] + entry + log[first + 1 :] if first >= 0 else log.rstrip() + "\n\n" + entry)
    if milestone:
        text = README.read_text()
        last = max((int(n) for n in re.findall(r"^(\d+)\. \*\*Done\*\* -- ", text, re.M)), default=0)
        README.write_text(f"{text.rstrip()}\n{last + 1}. **Done** -- {milestone}\n")
    notes[0].unlink()
    return new


def check(base: str) -> str:
    """CI's guard against two branches claiming the same version."""
    if re.fullmatch(r"\d+\.\d+", base.strip()):  # main still on the old decimal numbers: this is the switch-over
        return f"{fmt(current())} is the first Section.Feature.Fix version (main was {base.strip()})"
    mine, theirs = current(), parse(base)
    notes = waiting()
    for path in notes:
        read(path)
    stuck = subprocess.run(["git", "grep", "-lI", TOKEN, "--", WORKFLOWS], cwd=ROOT, capture_output=True, text=True).stdout.split()
    if stuck:
        raise SystemExit(f"{', '.join(stuck)}: GitHub won't let the number be written in a workflow file, so leave {TOKEN} out of it")
    if mine == theirs and notes:
        return f"{len(notes)} note(s) waiting for a number on main"
    if mine <= theirs:
        raise SystemExit(
            f"This branch is version {fmt(mine)}, but main is already {fmt(theirs)}. "
            "Bring a note instead of a number: python scripts/bump_version.py fix|feature|section \"<one line>\" "
            f"(or renumber one that has its own: python scripts/bump_version.py rebase {fmt(theirs)})"
        )
    return f"{fmt(mine)} follows main's {fmt(theirs)}"


def rebase(base: str, readme: Path | None = None) -> str:
    """Renumber this branch's newest entry to follow `base` (main's version), keeping its size."""
    old = current()
    log = CHANGELOG.read_text()
    headings = re.findall(r"^## (\d+\.\d+\.\d+) — ", log, re.M)
    if not headings or parse(headings[0]) != old:
        raise SystemExit("The newest CHANGELOG section doesn't match app/__init__.py.")
    kind = size(old, parse(headings[1])) if len(headings) > 1 else "fix"
    new_v = step(parse(base), kind)
    new = fmt(new_v)
    if new_v == old:
        return new
    VERSION_FILE.write_text(_VERSION_RE.sub(f'__version__ = "{new}"', VERSION_FILE.read_text(), count=1))
    CHANGELOG.write_text(log.replace(f"## {fmt(old)} — ", f"## {new} — ", 1))
    readme = readme or ROOT / "README.md"
    if readme.exists():
        text = readme.read_text()
        last = list(re.finditer(r"^\d+\. \*\*Done\*\* -- .*$", text, re.M))
        if last and f"({fmt(old)})" in last[-1].group(0):
            line = last[-1].group(0).replace(f"({fmt(old)})", f"({new})", 1)
            text = text[: last[-1].start()] + line + text[last[-1].end() :]
            readme.write_text(text)
    return new


if __name__ == "__main__":
    if sys.argv[1:] == ["number"]:
        print(number() or "", end="")
    elif len(sys.argv) != 3:
        raise SystemExit(__doc__)
    elif sys.argv[1] == "check":
        print(check(sys.argv[2]))
    elif sys.argv[1] == "rebase":
        print(rebase(sys.argv[2]))
    else:
        print(f"Fill in {note(sys.argv[1], sys.argv[2]).relative_to(ROOT)}. It gets its number when it's merged.")
