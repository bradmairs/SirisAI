"""4.64: Siris checks itself nightly, the digest shows who said it, photos arrive smaller, and clashing notes are raised."""
import asyncio
import io
import json
import os
from datetime import date

import pytest
from PIL import Image

from app.core.images import shrink
from app.documents import service
from app.second_brain import disagree, jobs
from app.second_brain.client import SecondBrainError
from app.skills.builtin.briefing_extras import briefing_lines
from tests.test_second_brain_jobs import DAY, FakeBrain, FakeLLM, _siris

pytestmark = pytest.mark.usefixtures("client")  # creates the shared test database's tables

GHOST = {"check": "ghost", "what": "1 link goes nowhere", "count": 1, "items": ["Plex"], "fixable": False}
TWICE = {"check": "repeated-section", "what": "1 note has the same section twice", "count": 1, "items": ["Dom"], "fixable": False}


def _photo(kind: str = "JPEG", size: tuple[int, int] = (4000, 3000), orientation: int = 0) -> bytes:
    img = Image.frombytes("RGB", (size[0] // 8, size[1] // 8), os.urandom(size[0] // 8 * (size[1] // 8) * 3)).resize(size)
    out, exif = io.BytesIO(), Image.Exif()
    if orientation:
        exif[0x0112] = orientation
    img.save(out, kind, **({"quality": 98, "exif": exif} if kind == "JPEG" else {}))
    return out.getvalue()


def test_a_big_photo_is_made_smaller_the_right_way_up() -> None:
    big = _photo(orientation=6)
    small = shrink(big)
    img = Image.open(io.BytesIO(small))
    assert len(small) < len(big) / 2 and img.format == "JPEG" and img.size == (1800, 2400) and not img.getexif()
    png = Image.open(io.BytesIO(shrink(_photo("PNG"))))
    assert png.format == "PNG" and max(png.size) == 2400


def test_an_iphone_photo_with_a_second_picture_inside_is_shrunk_too() -> None:
    first, second = (Image.open(io.BytesIO(_photo())) for _ in range(2))
    out = io.BytesIO()
    first.save(out, "MPO", save_all=True, append_images=[second], quality=98)
    img = Image.open(io.BytesIO(shrink(out.getvalue())))
    assert img.format == "JPEG" and img.size == (2400, 1800)


def test_small_pictures_and_other_files_are_left_alone() -> None:
    for data in (_photo(size=(400, 300)), b"%PDF-1.7" + b"x" * 900_000, _photo()[:450_000]):   # the last is cut short
        assert shrink(data) is data


def test_a_bill_keeps_its_file_without_putting_it_in_siris(monkeypatch) -> None:
    siris, saved = _siris(), []
    brain = siris.second_brain = FakeBrain()
    brain.save_attachment = lambda name, data: saved.append(name) or f"Attachments/{name}"

    async def bill(*a):
        return {"title": "Power bill", "sender": "AGL", "kind": "bill", "summary": "Power.", "due": [], "date": None, "items": []}

    monkeypatch.setattr(service, "understand", bill)
    asyncio.run(service.ingest(siris, "bill.txt", "text/plain", b"Power bill $90"))
    assert saved == []
    kept = [p for p in service.files_dir(siris).rglob("bill.txt")]
    assert kept and kept[-1].read_bytes() == b"Power bill $90"


def test_the_nightly_check_says_new_things_once_and_the_brief_repeats_problems() -> None:
    siris = _siris()
    brain = siris.second_brain = FakeBrain()
    brain.doctor = lambda: {"notes": 3, "problems": [GHOST], "tidy": [TWICE], "fixed": {"empty": 2}}
    first = {"health": asyncio.run(jobs.brain_health(siris))}
    assert "1 link goes nowhere (Plex)" in jobs._upkeep_alert(first)
    assert "Put right 2 leftovers" in jobs._upkeep_message(first) and "same section twice (Dom)" in jobs._upkeep_message(first)
    assert "Siris needs a look: 1 link goes nowhere (Plex)." in briefing_lines(siris)
    brain.doctor = lambda: {"notes": 3, "problems": [GHOST], "tidy": [TWICE], "fixed": {}}
    second = {"health": asyncio.run(jobs.brain_health(siris))}
    assert jobs._upkeep_alert(second) is None and jobs._upkeep_message(second) is None
    brain.doctor = lambda: {"notes": 3, "problems": [], "tidy": [], "fixed": {}}
    asyncio.run(jobs.brain_health(siris))
    assert not [x for x in briefing_lines(siris) if "needs a look" in x]


def test_an_engine_without_the_check_is_not_a_failure() -> None:
    siris = _siris()
    brain = siris.second_brain = FakeBrain()

    def old():
        raise SecondBrainError("argument cmd: invalid choice: 'doctor'")

    brain.doctor = old
    assert "skipped" in asyncio.run(jobs.brain_health(siris))


def test_the_digest_needs_brads_own_words(monkeypatch) -> None:
    siris = _siris()
    brain = siris.second_brain = FakeBrain({"Home Server": "i5", "APD Dashboard": "Projects."})
    monkeypatch.setattr(jobs, "day_material", lambda s, d: "User: I’ve moved the backups to the NAS.")
    siris.llm = FakeLLM(json.dumps({"notes": [
        {"title": "Home Server", "content": "Three exited containers."},
        {"title": "Home Server", "content": "It has 64 GB.", "quote": "the server has 64 GB"},
        {"title": "APD Dashboard", "content": "Backups now go to the NAS.", "quote": "I've moved the backups"}]}))
    asyncio.run(jobs.dream(siris, DAY))
    assert [n["title"] for n in brain.learned] == [jobs.MEMORY_INBOX_TITLE]   # not about the dashboard: filed later
    assert "I've moved the backups" in brain.learned[0]["content"] and jobs.MEMORY_TAG in brain.learned[0]["tags"]


LEASE = "## Updates\n\n### 2026-05-01\nThe lease renews in mid November 2026.\n\n### 2026-12-01\nThe lease renews in mid November 2027.\n"


def _clashing(pairs: list[dict]):
    siris = _siris()
    brain = siris.second_brain = FakeBrain({"Example Walk": "The lease on Example Walk renews in mid November 2027.",
                                            "Renting": "The Example Walk lease renews in March 2027 each year."})
    brain.activity_entries = [{"date": "2026-10-06", "line": "🧠 Updated [[Example Walk]]"}]
    brain.search_results = [{"title": "Example Walk"}, {"title": "Renting"}]
    siris.llm = FakeLLM(json.dumps({"pairs": pairs}))
    return siris, brain


PAIR = {"a": "The lease on Example Walk renews in mid November 2027.", "b": "The Example Walk lease renews in March 2027",
        "why": "different renewal dates"}


def test_two_notes_that_clash_become_a_card_and_the_answer_goes_on_the_wrong_one() -> None:
    siris, brain = _clashing([PAIR, {"a": "Something nobody ever wrote down", "b": PAIR["b"]}])
    assert asyncio.run(disagree.check(siris)) == {"read": 1, "raised": ["Example Walk"]}
    cards = [i for i in siris.attention.list() if i["source"] == disagree.SOURCE]
    assert len(cards) == 1 and cards[0]["title"] == "Two notes disagree: different renewal dates"
    _, said = disagree._first(siris, cards[0], disagree.clashes({"pairs": [PAIR]}, "Example Walk", brain.notes)[0], "app")
    assert said == "Noted on Renting" and brain.learned[-1]["title"] == "Renting"
    assert "March 2027" in brain.learned[-1]["content"] and brain.notes["Renting"].startswith("The Example Walk lease")


def test_an_answered_pair_is_not_raised_again() -> None:
    siris, _ = _clashing([PAIR])
    asyncio.run(disagree.check(siris))
    card = next(i for i in siris.attention.list() if i["source"] == disagree.SOURCE)
    siris.attention.close(card["id"], "dismissed")
    assert asyncio.run(disagree.check(siris))["raised"] == []


def test_a_notes_own_history_is_not_a_clash() -> None:
    pair = {"a": "The lease renews in mid November 2026.", "b": "The lease renews in mid November 2027."}
    assert disagree.clashes({"pairs": [pair]}, "Example Walk", {"Example Walk": LEASE}) == []
    assert disagree.clashes({"pairs": "nonsense"}, "Example Walk", {"Example Walk": LEASE}) == []


def test_reviews_read_both_lessons_pages() -> None:
    brain = FakeBrain({"Lessons Learned": "- Test early ([[A]], 2026-10-02)", "App Lessons": "- Pin versions ([[B]], 2026-10-03)"})
    assert jobs._lessons(brain, date(2026, 10, 3), date(2026, 10, 31)) == ["Pin versions ([[B]])"]
    brain.lessons = lambda start, end: [{"date": start, "note": "C", "group": "Work", "text": "Ask first"}]
    assert jobs._lessons(brain, date(2026, 10, 1), date(2026, 10, 31)) == ["Ask first ([[C]])"]
