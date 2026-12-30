"""Drafts for the work register: what's noticed, what a draft may hold, and never the same thing twice."""

import asyncio
import json
import uuid
from datetime import UTC, date, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core import guest
from app.core.config import Settings
from app.core.siris import SirisAI, get_siris
from app.learning import from_chat
from app.main import app
from app.register import drafts, notice
from app.second_brain import jobs
from tests.test_learn_from_chats import LLM

pytestmark = pytest.mark.usefixtures("client")
PROJECT = "Example Creek Crossing"


class Brain:
    def __init__(self) -> None:
        self.decisions: list[str] = []

    def list_notes(self) -> list[dict]:
        return [{"title": PROJECT, "path": f"Work/GVW/Projects/{PROJECT}.md"}, {"title": "Sample Hill Sewer", "path": "Work/GVW/Projects/Sample Hill Sewer.md"},
                {"title": "Kitchen", "path": "01-Projects/Kitchen.md"}]

    def get_note(self, title: str) -> dict:
        return {"title": title}

    def learn(self, items: list[dict]) -> list[dict]:
        return [{"title": i["title"], "action": "updated"} for i in items]

    def decide(self, text: str, why: str = "", project: str = "", source: str = "") -> dict:
        self.decisions.append(text)
        return {"title": "Decision Log"}


def entry(kind: str, text: str, quote: str, **details: str) -> dict[str, str]:
    return {"kind": kind, "text": text, "quote": quote, **dict.fromkeys(notice._DETAILS, ""), **details}


@pytest.fixture
def siris(monkeypatch: pytest.MonkeyPatch) -> Any:
    s = SirisAI(settings=Settings(timezone="UTC"))
    s.second_brain = Brain()  # type: ignore[assignment]
    for key in (drafts.KEY, notice.READ_KEY, notice.LATER_KEY, guest.STATE_KEY):
        s.state.delete(key)
    monkeypatch.setattr(from_chat, "RETRY_SECONDS", ())
    yield s
    for key in (drafts.KEY, notice.READ_KEY, notice.LATER_KEY, guest.STATE_KEY):
        s.state.delete(key)


def chat(siris: SirisAI, monkeypatch: pytest.MonkeyPatch, *said: str, found: list[dict] | None = None, tool: dict | None = None) -> tuple[str, LLM]:
    llm = LLM(json.dumps({"entries": found or []}))
    monkeypatch.setattr(from_chat.local, "client", lambda _: llm)
    cid = f"chat-{uuid.uuid4().hex}"
    for line in said:
        siris.conversation.add_message(cid, "user", line)
        if tool:
            siris.conversation.add_message(cid, "tool", '{"title": "Decision Log"}', tool_name="brain_record_decision", tool_arguments=tool)
        siris.conversation.add_message(cid, "assistant", "Noted. Should it be 600 in ductile iron, says Pat?")
    asyncio.run(notice.read_quiet(siris, [cid]))
    return cid, llm


SAID = "We're going with twin 450 culverts at Example Creek because of the cover."


def test_a_decision_in_a_chat(siris, monkeypatch) -> None:
    cid, _ = chat(siris, monkeypatch, SAID, found=[entry("decision", "Going with twin 450 culverts at Example Creek.", "going with twin 450 culverts", project="Example Creek",
                                                         action="Update the drawings")])
    [d] = drafts.listing(siris)
    today = datetime.now(UTC).date().isoformat()
    assert d["kind"] == "decision" and d["quote"] == SAID and d["source"] == {"type": "chat", "label": "A chat with SirisAI", "date": today, "ref": cid}
    assert d["fields"] == {"description": "Going with twin 450 culverts at Example Creek.", "project": PROJECT, "date": today}   # nobody said the action
    assert d["missing"] == ["action"] and "reviewed_by" in d["optional"] and "noticed_as" not in d
    assert not [i for i in siris.attention.list() if "culvert" in str(i)]   # SirisOS does the asking


@pytest.mark.parametrize("text", ["Going with twin 600 culverts at Example Creek.", "Going with twin 450 culverts at Example Creek, as Pat asked.",
                                  "We're not going with twin 450 culverts at Example Creek."])
def test_wording_that_adds_or_flips_anything_is_put_back_to_what_was_said(siris, monkeypatch, text) -> None:
    chat(siris, monkeypatch, SAID, found=[entry("decision", text, "going with twin 450 culverts")])
    assert drafts.listing(siris)[0]["fields"]["description"] == SAID


def test_a_review(siris, monkeypatch) -> None:
    said = "Pat reviewed the Example Creek culvert drawings yesterday and wants more cover."
    chat(siris, monkeypatch, said, found=[entry("review", "The Example Creek culvert drawings", said, reviewer="Pat", outcome="wants more cover", client="Sample Council")])
    [d] = drafts.listing(siris)
    assert d["fields"] == {"topic": "The Example Creek culvert drawings", "reviewer": "Pat", "outcome": "wants more cover", "project": PROJECT}   # no client was named
    assert d["missing"] == ["date"]   # it was yesterday


LESSON = "I learned that the culvert survey should have come first at Example Creek."


def test_advice_goes_to_the_register_and_a_learning_to_the_notes(siris, monkeypatch) -> None:
    advice, home = "Sam from the council told me the outfall needs a flap valve.", "I learned that the kitchen tap needs a new washer every year."
    chat(siris, monkeypatch, LESSON, advice, found=[entry("learning", LESSON, LESSON), entry("advice", "The outfall needs a flap valve.", advice, person="Sam", company="council", role="Engineer")])
    [d] = drafts.listing(siris)
    assert d["kind"] == "advice" and d["fields"]["person"] == "Sam" and d["fields"]["company"] == "council" and "role" in d["optional"] and d["missing"] == ["area", "topic"]
    filed: list[dict] = []
    monkeypatch.setattr(siris.second_brain, "learn", lambda items: filed.extend(items) or [{"title": i["title"], "action": "updated"} for i in items])
    facts = [{"about": a, "text": t, "quote": t} for a, t in ((PROJECT, LESSON), ("Kitchen", home))]
    found = from_chat._clean({"facts": facts}, {PROJECT.lower(): PROJECT, "kitchen": "Kitchen"}, [{"role": "user", "content": t} for t in (LESSON, home)])
    from_chat.keep(siris, found, "a chat")
    assert [(i["title"], i.get("folder"), i.get("inbox_if_new")) for i in filed] == [(PROJECT, "Work", None), ("Kitchen", None, True)]
    assert filed[0]["content"] == f"**Lesson:** {LESSON}"


def test_a_learning_4_138_0_drafted_is_left_out(siris) -> None:
    siris.state.set(drafts.KEY, [{"id": "reg_old", "kind": "learning", "status": "waiting", "fields": {"learning": LESSON}, "quote": LESSON}])
    assert drafts.listing(siris, "all") == [] and drafts.answer(siris, "reg_old", "declined") is None
    assert drafts.add(siris, "decision", {"description": SAID}, SAID, {"type": "chat", "label": "x", "date": "", "ref": ""})


@pytest.mark.parametrize("said,found", [
    ("Should we go with twin 450 culverts?", entry("decision", "Twin 450 culverts.", "go with twin 450 culverts")),
    ("We're going with oak for the kitchen bench.", entry("decision", "Oak for the kitchen bench.", "going with oak for the kitchen bench")),
    ("The culvert drawings are in the client folder now.", entry("decision", "Drawings are in the folder.", "drawings are in the client folder")),
    ("The client called. We decided to keep SirisOS public.", entry("decision", "Keep SirisOS public.", "decided to keep SirisOS public")),
    (SAID, entry("decision", "Use 600 ductile iron.", "Should it be 600 in ductile iron")),   # SirisAI's words, not his
    (SAID, entry("task", "x", "going with twin 450 culverts")),
])
def test_what_isnt_for_the_register(siris, monkeypatch, said, found) -> None:
    chat(siris, monkeypatch, said, found=[found])
    assert drafts.listing(siris) == []


def test_a_chat_with_nothing_to_do_with_work_isnt_read(siris, monkeypatch) -> None:
    _, llm = chat(siris, monkeypatch, "We're going with oak for the kitchen bench.")
    assert llm.asked == []


def test_a_decision_it_recorded_in_the_log_is_one_draft_even_without_a_model(siris, monkeypatch) -> None:
    tool = {"decision": "Twin 450 culverts at Example Creek", "project": PROJECT}
    chat(siris, monkeypatch, SAID, tool=tool, found=[entry("decision", "Going with twin 450 culverts at Example Creek.", "going with twin 450 culverts")])
    assert len(drafts.listing(siris)) == 1
    siris.state.delete(drafts.KEY)
    monkeypatch.setattr(from_chat.local, "client", lambda _: None)
    cid = f"chat-{uuid.uuid4().hex}"
    siris.conversation.add_message(cid, "user", "What did we decide about the culverts at Example Creek?")   # a question once filed a made-up one
    siris.conversation.add_message(cid, "tool", "{}", tool_name="brain_record_decision", tool_arguments=tool)
    asyncio.run(notice.read_quiet(siris, [cid]))
    assert drafts.listing(siris) == []
    siris.conversation.add_message(cid, "user", SAID)
    siris.conversation.add_message(cid, "tool", "{}", tool_name="brain_record_decision", tool_arguments=tool)
    asyncio.run(notice.read_quiet(siris, [cid]))
    assert [d["fields"]["project"] for d in drafts.listing(siris)] == [PROJECT]


def test_a_busy_model_is_asked_again_and_a_chat_is_read_once(siris, monkeypatch) -> None:
    cid, llm = chat(siris, monkeypatch, SAID, found=[])
    asyncio.run(notice.read_quiet(siris, [cid]))
    assert len(llm.asked) == 1
    monkeypatch.setattr(from_chat.local, "client", lambda _: LLM("not json"))
    siris.conversation.add_message(cid, "user", SAID)
    asyncio.run(notice.read_quiet(siris, [cid]))
    assert siris.state.get(notice.LATER_KEY) == [cid]
    monkeypatch.setattr(from_chat.local, "client", lambda _: LLM(json.dumps({"entries": [entry("decision", SAID, SAID)]})))
    asyncio.run(notice.read_quiet(siris, []))
    assert len(drafts.listing(siris)) == 1 and siris.state.get(notice.LATER_KEY) == []


def test_the_debrief_adds_to_a_waiting_draft_and_doesnt_repeat_it(siris, monkeypatch) -> None:
    said = "We're going with ductile iron for the rising main."
    chat(siris, monkeypatch, said, found=[entry("decision", said, said)])
    assert "project" in drafts.listing(siris)[0]["missing"]
    jobs.file_debrief(siris, date(2026, 12, 18), "Sample Hill Sewer", decided="Go with ductile iron for the rising main", differently="Order the survey a month earlier")
    [decision] = drafts.listing(siris)   # what he'd do differently is a Lesson on the project's note
    assert decision["fields"]["project"] == "Sample Hill Sewer" and decision["source"]["type"] == "chat"
    assert siris.second_brain.decisions == ["Go with ductile iron for the rising main"]   # the Decision Log as before


def test_what_he_answered_isnt_suggested_again(siris) -> None:
    source = {"type": "chat", "label": "x", "date": "", "ref": ""}
    first = drafts.add(siris, "decision", {"description": SAID}, SAID, source)
    drafts.answer(siris, first["id"], "declined")
    assert drafts.add(siris, "decision", {"description": SAID}, SAID, source) is None and drafts.listing(siris) == []
    drafts.answer(siris, first["id"], "completed", "e1", {"description": "Box culverts chosen for the crossing after the cover check"})
    assert drafts.add(siris, "decision", {"description": "Box culverts chosen for the crossing"}, "Box culverts chosen for the crossing", source) is None   # his wording
    assert drafts.add(siris, "decision", {"description": SAID}, SAID, source) is None   # and the first
    other = SAID.replace("450", "600")
    assert drafts.add(siris, "decision", {"description": other}, other, source)   # changed his mind
    assert drafts.add(siris, "decision", {"description": "The password is hunter2secret"}, "password: hunter2secret", source) is None


def test_decisions_in_minutes_have_to_have_been_said(siris) -> None:
    minutes = "## 1. Pipes\n- Decision: The rising main will be ductile iron.\n- Decision: The pump station moves 40 m north.\n## Actions\n1. Update the drawings (Sam)"
    said = "Sam: morning all\nPat: so the rising main, are we happy with ductile iron?\nSam: yes, ductile iron for the rising main then"
    assert notice.meeting(siris, "Design review", "2026-12-17", "Sample Hill Sewer", minutes, said) == 1
    [d] = drafts.listing(siris)
    assert d["fields"] == {"description": "The rising main will be ductile iron.", "project": "Sample Hill Sewer", "date": "2026-12-17"}
    assert d["source"]["label"] == "Design review" and notice.meeting(siris, "Design review", "2026-12-17", "Sample Hill Sewer", minutes, said) == 0


def test_over_http(siris, client: TestClient) -> None:
    app.dependency_overrides[get_siris] = lambda: siris
    try:
        for text in (SAID, "Keep SirisOS public"):
            assert client.post("/siris/brain/capture", json={"text": text, "kind": "decision"}).json()["saved"]
        body = client.get("/siris/hub/v1/register/drafts").json()
        [d] = body["drafts"]
        assert body["on"] and d["source"]["type"] == "decision_log" and d["fields"]["project"] == PROJECT
        url = f"/siris/hub/v1/register/drafts/{d['id']}"
        assert client.post(url, json={"outcome": "maybe"}).status_code == 422
        assert client.post(url, json={"outcome": "completed", "entry_id": "e1", "fields": {"description": "Twin 450s", "anything": "new"}}).json()["entry_id"] == "e1"
        assert client.get("/siris/hub/v1/register/drafts").json()["drafts"] == []
        assert client.post(url, json={"outcome": "changed"}).json()["fields"]["anything"] == "new"
        assert len(client.get("/siris/hub/v1/register/drafts?status=changed").json()["drafts"]) == 1
        assert client.post("/siris/hub/v1/register/drafts/reg_none", json={"outcome": "declined"}).status_code == 404
        guest.set_mode(siris, True)
        assert client.get("/siris/hub/v1/register/drafts?status=all").json() == {"guest_mode": True, "on": True, "drafts": []}
        assert client.post(url, json={"outcome": "declined"}).status_code == 403
    finally:
        app.dependency_overrides.pop(get_siris, None)


def test_it_can_be_turned_off(siris) -> None:
    siris.settings.work_register = False
    assert notice.written(siris, SAID) == 0 and notice.meeting(siris, "m", "", "", "- Decision: a b c", "a b c") == 0 and drafts.listing(siris) == []
