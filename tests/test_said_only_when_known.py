"""4.89.1: a check that couldn't be made is never "all clear", and one odd email doesn't hide the rest."""

import email
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.cortex import instant
from app.email.client import EmailClient, _header, _searchable, attachments, body_text, html_body
from app.household import watch
from app.plugins.builtin.home_assistant import HomeAssistantListEntitiesTool
from app.skills.builtin.bedtime import BedtimeCheckSkill
from app.skills.builtin.house_status import HouseStatusSkill
from tests.test_spoken import _home


def _house(**states: str) -> tuple[Any, Any]:
    """A quiet house, with a front door sensor and a doorbell."""
    siris, ha = _home()
    ha.rows += [{"entity_id": e, "state": "off", "attributes": {"friendly_name": n, "device_class": c}} for e, n, c in (
        ("binary_sensor.front_door_contact", "Front Door Sensor", "door"), ("binary_sensor.doorbell_motion", "Doorbell Motion", "motion"), ("binary_sensor.laundry_window", "Laundry Window", "window"))]
    for r in ha.rows:
        kind = r["entity_id"].split(".")[0]
        r["state"] = {"light": "off", "media_player": "idle", "cover": "closed"}.get(kind, r["state"])
        r["state"] = states.get(r["entity_id"].replace(".", "__"), r["state"])
    siris.tools._tools.pop("home_assistant_list_entities", None)  # noqa: SLF001
    siris.tools.register(HomeAssistantListEntitiesTool(ha))
    return siris, ha


def test_names_and_kinds(client: TestClient) -> None:
    siris, _ = _house(binary_sensor__laundry_window="on", binary_sensor__doorbell_motion="on")
    found = HouseStatusSkill().run(siris)
    assert found["open_openings"] == ["Laundry Window"] and found["warnings"] == ["Open: Laundry Window"]   # the doorbell saw someone; no door is open
    night = BedtimeCheckSkill().run(siris)
    assert "Open: Laundry Window." in instant._night(siris).say(night)  # type: ignore[union-attr]  # noqa: SLF001


def test_a_lock_that_is_not_answering_is_not_locked(client: TestClient) -> None:
    siris, _ = _house(lock__front="unavailable")
    found = HouseStatusSkill().run(siris)
    assert found["all_secure"] is False and found["cant_tell"] == ["Front Door"]
    assert instant.match(siris, "is the house locked up").say(found) == "I can't tell about Front Door: it isn't answering. The rest is shut and locked."  # type: ignore[union-attr]
    night = BedtimeCheckSkill().run(siris)
    assert night["all_clear"] is False and "Not answering: Front Door." in instant._night(siris).say(night)  # type: ignore[union-attr]  # noqa: SLF001


def test_home_assistant_failing_is_not_all_clear(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    siris, ha = _house()
    assert BedtimeCheckSkill().run(siris)["all_clear"] is True
    whole = ha.list_states

    def part(domain: str | None = None) -> Any:
        if domain == "lock":
            raise RuntimeError("timed out")
        return whole(domain)

    monkeypatch.setattr(ha, "list_states", part)
    night = BedtimeCheckSkill().run(siris)
    text = instant._night(siris).say(night)  # type: ignore[union-attr]  # noqa: SLF001
    assert night["all_clear"] is False and "Home Assistant didn't answer about the locks and the doors and windows, so check yourself." in text and "locked up" not in text


def test_the_monthly_house_list_stays(client: TestClient) -> None:
    siris, ha = _house()
    siris._home_assistant_client, was = ha, siris._home_assistant_client  # noqa: SLF001
    try:
        now = datetime(2026, 11, 1, 9, tzinfo=UTC)
        watch.monthly(siris, now)
        watch.check(siris, now + timedelta(minutes=1))   # the sensors are looked at every minute, and this used to close it
        open_ = lambda: [i["key"] for i in siris.attention.list(limit=300) if i["key"].startswith("house:health")]  # noqa: E731
        assert open_() == ["house:health:2026-11"]
        watch.monthly(siris, now + timedelta(days=30))
        assert open_() == ["house:health:2026-12"]
    finally:
        siris._home_assistant_client = was  # noqa: SLF001


def test_a_leak_sensor_that_drops_out_has_not_dried(client: TestClient) -> None:
    siris, ha = _house()
    ha.rows.append({"entity_id": "binary_sensor.sink", "state": "on", "attributes": {"friendly_name": "Under The Sink", "device_class": "moisture"}})
    siris._home_assistant_client, was = ha, siris._home_assistant_client  # noqa: SLF001
    try:
        wet = lambda: [i["title"] for i in siris.attention.list(limit=300) if i["source"] == "house"]  # noqa: E731
        for state, there in (("on", True), ("unavailable", True), ("on", True), ("off", False)):
            ha.rows[-1]["state"] = state
            watch.check(siris)
            assert bool(wet()) is there, state
    finally:
        siris._home_assistant_client = was  # noqa: SLF001


# ---- email ----

GOOD = b"From: Jo <jo@example.com>\r\nTo: me@example.com\r\nSubject: Lunch\r\nMessage-ID: <1@x>\r\n\r\nFriday?"
ODD = b"From: Shop <shop@example.com>\r\nSubject: Sale\r\nContent-Type: text/html; charset=x-made-up\r\n\r\n<p>Half price</p>"
RAW = b"From: a@example.com\r\nSubject: x\r\nContent-Type: image/png\r\nContent-ID: <a>\r\nContent-Disposition: attachment; filename=\"caf\xe9.png\"\r\nContent-Transfer-Encoding: base64\r\n\r\naGVsbG8="
THREAD = (b"From: =?utf-8?Q?Smith=2C_Jo?=\r\n <jo@example.com>\r\nSubject: a long subject that came\r\n folded over two lines\r\nMessage-ID: <3@x>\r\n"
          b"References: <1@x>\r\n <2@x>\r\n\r\nhi")


class _Imap:
    def __init__(self, *messages: bytes) -> None:
        self.messages = dict(enumerate(messages, 1))
        self.asked: list[Any] = []

    def select(self, *a: Any, **k: Any) -> Any:
        return "OK", [b"1"]

    def logout(self) -> None:
        pass

    def uid(self, command: str, *args: Any) -> Any:
        self.asked.append((command, *args))
        if command == "search":
            for a in args:
                str(a or "").encode("ascii")   # imaplib does
            return "OK", [b" ".join(str(n).encode() for n in [*self.messages, 99])]   # 99 was deleted a moment ago
        raw = self.messages.get(int(args[0]))
        return ("OK", [b"unasked for", (b"1 (BODY[] {3}", raw), b")"]) if raw else ("OK", [None])


def _mail(*messages: bytes) -> tuple[EmailClient, _Imap]:
    client, box = EmailClient("imap.example.com", "me@example.com", "x"), _Imap(*messages)
    client._imap = lambda: box  # type: ignore[assignment, return-value, method-assign]
    return client, box


def test_one_odd_email_does_not_hide_the_others() -> None:
    client, _ = _mail(GOOD, ODD, RAW)
    assert [m["subject"] for m in client.list_unread()] == ["x", "Sale", "Lunch"]
    assert client.list_unread()[1]["snippet"] == "Half price" and client.list_unread()[2]["important"] is True
    assert [m["subject"] for m in client.recent_whole(set())] == ["Lunch", "Sale", "x"]
    assert {m["subject"] for m in client.recent_with(["jo@example.com"])} == {"Lunch", "Sale", "x"}
    assert html_body(email.message_from_bytes(ODD)) == "<p>Half price</p>"
    assert body_text(email.message_from_bytes(RAW)) == "" and len(attachments(email.message_from_bytes(RAW))) == 1


def test_a_reply_in_a_long_thread() -> None:
    client, _ = _mail(THREAD)
    reply = client._reply("1", "See you then")  # noqa: SLF001
    assert reply["References"] == "<1@x> <2@x> <3@x>" and reply["Subject"] == "Re: a long subject that came folded over two lines"
    assert [a.addr_spec for a in reply["To"].addresses] == ["jo@example.com"] and reply["To"].addresses[0].display_name == "Smith, Jo"
    assert b"jo@example.com" in reply.as_bytes()
    with pytest.raises(ValueError, match="no address"):
        _mail(b"Subject: x\r\n\r\nhi")[0]._reply("1", "hello")  # noqa: SLF001


def test_searching_for_a_name_with_an_accent() -> None:
    client, box = _mail(GOOD)
    assert client.recent_about(["Café Luna"]) and any('"Luna"' in map(str, a) for a in box.asked)
    assert _searchable("Résumé") == "" and client.find_everywhere(["Résumé", "Lunch"])
    assert _header(email.message_from_bytes(THREAD), "Subject") == "a long subject that came folded over two lines"


def test_leaving_with_a_lock_that_is_not_answering(client: TestClient) -> None:
    from app.skills.builtin.departure import DepartureCheckSkill

    siris, ha = _house(lock__front="unavailable")
    was = siris._home_assistant_client  # noqa: SLF001
    try:
        siris._home_assistant_client = ha  # noqa: SLF001
        assert "Front Door isn't answering, so check it" in DepartureCheckSkill().run(siris)["summary"]
        siris._home_assistant_client = None  # noqa: SLF001
        assert "closed up" not in DepartureCheckSkill().run(siris)["summary"]
    finally:
        siris._home_assistant_client = was  # noqa: SLF001


def test_a_house_with_no_locks_is_not_locked(client: TestClient) -> None:
    siris, ha = _house()
    def said() -> str:
        return instant.match(siris, "is the house locked up").say(HouseStatusSkill().run(siris))  # type: ignore[union-attr]

    assert said() == "Everything's shut and locked."
    everything = list(ha.rows)
    ha.rows[:] = [r for r in everything if not r["entity_id"].startswith("lock.")]
    assert said() == "The doors and windows with a sensor are shut. I can't tell if they're locked: Home Assistant has no locks."
    night = instant._night(siris).say(BedtimeCheckSkill().run(siris))  # type: ignore[union-attr]  # noqa: SLF001
    assert "Everything's off." in night and "locked" not in night
    ha.rows[:] = [r for r in everything if not r["entity_id"].startswith("binary_sensor.")]
    assert said() == "It's locked. I can't tell if anything's open: Home Assistant has no door or window sensors."
    ha.rows[:] = [r for r in everything if not r["entity_id"].startswith(("binary_sensor.", "lock."))]
    assert said() == "I can't tell: Home Assistant has no locks, and no door or window sensors."
