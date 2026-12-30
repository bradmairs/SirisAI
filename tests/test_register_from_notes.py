"""Decisions and advice found in the Siris notes, for the work register. The notes here are made up."""

import os
import time
from pathlib import Path
from typing import Any

import pytest

from app.core.config import Settings
from app.core.siris import SirisAI
from app.register import drafts, from_notes

pytestmark = pytest.mark.usefixtures("client")
PROJECT = "Example Creek Crossing"
NOTES = {
    f"Work/GVW/Projects/{PROJECT}.md": """---
created: 2026-10-01
---
<!-- siris:project-page -->
- Decided to use steel, quoted from another note.
<!-- /siris:project-page -->
## Updates
### 2026-11-20
- Decided: Go with twin 450 culverts because of the cover.
- Decisions need the client's approval if we change the grade.
""",
    "Work/Example Culverts.md": """---
created: 2026-10-12
---
Advice from Sample Pipes on 12/10/2026, confirmed that box culverts can sit under [[Roads|the road]] with no fill.
![[picture.png]]
It's recommended to keep joints clear of the wheel path.
I recommend increasing the slab to 200 mm.
He wouldn't recommend rubber rings on the larger sizes.

Some more advice from Pat Tester at Sample Water on 3 November 2026:

- Keep the **headwalls** clear of the services.
- Allow for a trash rack

Unrelated paragraph.

## No comments back: Sam's advice
Talking to Sam Sample:
- Ring them the week before the meeting.

```
Decided to paste some code here today
```
""",
    "People/Jo Example.md": "---\ncreated: 2026-10-02\n---\n- Advised that visitors to the site sign in at the pump station gate.\n- Suggested a film for Saturday night at home.\n",
    "03-Resources/Decision Log.md": """# Decision Log
- **2026-11-20** Go with twin 450 culverts at Example Creek because of the cover. *Why:* the cover is thin. *Source: [[Example Creek Crossing]]*
- **2026-11-22** Keep SirisOS public. *Why:* used everywhere. *Source: [[SirisOS]]*
- **2026-11-23** Stop buying PC games at full price. *Source: [[Games]]*
""",
    "Work/Topics/Culverts.md": "---\ntags: [topic-page, work]\n---\n- Advice from Topic Pipes on 1/10/2026, that culverts can be made of cheese.\n",
    "Work/Old Lessons.md": '---\nsource: "Decisions Register.xlsx"\n---\n- We agreed to use the old pump station layout.\n',
    "Notes/Kitchen.md": "- Decided to go with oak for the bench.\n",
}


class Vault:
    def __init__(self, path: Path) -> None:
        self.path = path
        for name, text in NOTES.items():
            self.write(name, text)

    def write(self, name: str, text: str, age: float = 7200) -> None:
        file = self.path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
        os.utime(file, (time.time() - age,) * 2)

    def list_notes(self) -> list[dict]:
        return [{"title": p.stem, "path": str(p.relative_to(self.path)), "aliases": []} for p in sorted(self.path.rglob("*.md"))]


@pytest.fixture
def siris(tmp_path: Path) -> Any:
    s = SirisAI(settings=Settings(timezone="UTC"))
    s.second_brain = Vault(tmp_path)  # type: ignore[assignment]
    for key in (drafts.KEY, from_notes.READ_KEY):
        s.state.delete(key)
    yield s
    for key in (drafts.KEY, from_notes.READ_KEY):
        s.state.delete(key)


def test_what_the_notes_say(siris) -> None:
    assert from_notes.read(siris) == 6
    rows = drafts.listing(siris)
    [decision] = [d for d in rows if d["kind"] == "decision"]   # the log and the project's note: one
    assert decision["fields"] == {"description": "Go with twin 450 culverts at Example Creek because of the cover.", "project": PROJECT, "date": "2026-11-20"}
    assert decision["source"] == {"type": "note", "label": "Your note, Decision Log", "date": "2026-11-20", "ref": "Decision Log"} and decision["missing"] == ["action"]
    advice = {d["fields"].get("person") or d["fields"].get("company", "?"): d["fields"] for d in rows if d["kind"] == "advice"}
    assert set(advice) == {"Sample Pipes", "Pat Tester", "Sam Sample", "Jo Example", "?"}
    assert advice["Sample Pipes"] == {"company": "Sample Pipes", "topic": "Example Culverts", "date": "2026-10-12",
                                      "advice": "Advice from Sample Pipes on 12/10/2026, confirmed that box culverts can sit under the road with no fill."}
    assert advice["Pat Tester"] == {"person": "Pat Tester", "company": "Sample Water", "topic": "Example Culverts", "date": "2026-11-03",
                                    "advice": "Keep the headwalls clear of the services. Allow for a trash rack"}
    assert "Ring them the week before" in advice["Sam Sample"]["advice"] and "sign in at the pump station" in advice["Jo Example"]["advice"]
    assert "rubber rings" in advice["?"]["advice"]   # who "he" is, SirisOS asks


def test_a_note_is_read_again_only_when_it_changes_and_has_settled(siris) -> None:
    from_notes.read(siris)
    assert from_notes.read(siris) == 0
    for d in drafts.listing(siris):
        drafts.answer(siris, d["id"], "declined")
    name = "Work/Example Culverts.md"
    more = NOTES[name] + "\n### 2026-12-01\nWe decided to move the outfall 20 m north.\n"
    siris.second_brain.write(name, more, age=60)
    assert from_notes.read(siris) == 0   # still being written
    siris.second_brain.write(name, more)
    assert from_notes.read(siris) == 1   # and nothing he turned down comes back
    assert drafts.listing(siris)[0]["fields"]["description"] == "We decided to move the outfall 20 m north."


def test_off_or_without_a_vault(siris) -> None:
    siris.settings.work_register = False
    assert from_notes.read(siris) == 0
    siris.settings.work_register, siris.second_brain = True, None
    assert from_notes.read(siris) == 0


@pytest.mark.parametrize("text,day", [("on 12/10/2026", "2026-10-12"), ("(17 September 2026)", "2026-09-17"), ("on 31/02/2026", ""),
                                      ("between 1/10/2026 and 3/10/2026", ""), ("for 2026/27", "")])
def test_dates_as_written(text, day) -> None:
    assert from_notes.written_day(text) == day
