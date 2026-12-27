"""A draft reply on a real Gmail: it joins its thread, lands in the drafts folder and answers the right email."""

import email
from typing import Any

import pytest

from app.email.client import EmailClient
from app.plugins.builtin.email import EmailDraftReplyTool, EmailSendReplyTool

LONG = "<" + "a1b2c3d4e5" * 13 + "@mail.example.com>"   # Outlook's ids are this long
SAM = f"From: Sam Tester <sam@example.com>\r\nSubject: Site visit\r\nMessage-ID: {LONG}\r\nReferences: <1@x>\r\n {LONG[:-5]}.au>\r\n\r\nFriday?".encode()
JO = b"From: Jo Tester <jo@example.com>\r\nSubject: Lunch\r\nMessage-ID: <2@x>\r\n\r\nhi"
GMAIL = [b'(\\HasNoChildren) "/" "Drafts"', b'(\\HasNoChildren) "/" "INBOX"', b'(\\Drafts \\HasNoChildren) "/" "[Gmail]/Drafts"', b'(\\HasNoChildren \\Trash) "/" "[Gmail]/Trash"']


class _Box:
    def __init__(self, folders: list[Any], *messages: bytes) -> None:
        self.folders, self.messages, self.saved, self.asked = folders, dict(enumerate(messages, 1)), [], []

    def select(self, *a: Any, **k: Any) -> Any:
        return "OK", [b"1"]

    def logout(self) -> None:
        pass

    def list(self) -> Any:
        return "OK", self.folders

    def append(self, folder: str, flags: str, date: str, raw: bytes) -> Any:
        self.saved.append((folder, raw))
        return "OK", [b""]

    def uid(self, command: str, *args: Any) -> Any:
        self.asked.append((command, *args))
        if command != "search":
            raw = self.messages.get(int(args[0]))
            return ("OK", [(b"1 (BODY[] {3}", raw), b")"]) if raw else ("OK", [None])
        field, words = args[3], [str(w).strip('"').lower() for w in args[4::2]]
        name = {"FROM": "From", "SUBJECT": "Subject"}[field]
        return "OK", [b" ".join(str(n).encode() for n, m in self.messages.items() if all(w in str(email.message_from_bytes(m)[name]).lower() for w in words))]


def _mail(folders: list[Any], *messages: bytes, drafts: str = "Drafts") -> tuple[EmailClient, _Box]:
    client, box = EmailClient("imap.example.com", "me@example.com", "x", drafts_folder=drafts), _Box(folders, *messages)
    client._imap = lambda: box  # type: ignore[assignment, return-value, method-assign]
    return client, box


def test_a_long_message_id_is_saved_as_it_is() -> None:
    client, box = _mail(GMAIL, SAM)
    client.save_draft("1", "Yes, Friday.\n" + "a long line " * 100)
    saved = email.message_from_bytes(box.saved[0][1])
    assert saved["In-Reply-To"] == LONG and str(saved["References"]).split() == ["<1@x>", f"{LONG[:-5]}.au>", LONG]
    assert b"=?" not in box.saved[0][1].split(b"\n\n")[0] and max(map(len, box.saved[0][1].splitlines())) < 998


def test_a_draft_goes_where_the_mailbox_keeps_its_drafts() -> None:
    for folders, chosen, expected in ((GMAIL, "Drafts", "[Gmail]/Drafts"), (GMAIL, "Siris", "Siris"), ([b'(\\HasNoChildren) "." Drafts'], "Drafts", "Drafts"),
                                      ([None], "Drafts", "Drafts"), ([b'(\\Drafts) "/" "My Drafts"'], "Drafts", "My Drafts")):
        client, box = _mail(folders, SAM, drafts=chosen)
        assert client.save_draft("1", "ok")["saved_to"] == expected and box.saved[0][0] == f'"{expected}"'


def test_a_reply_to_someone_by_name() -> None:
    client, box = _mail(GMAIL, SAM, JO, SAM)
    assert client.find("2") == "2" and box.asked == []
    assert client.find("from Sam Tester") == "3"   # the newest of theirs
    assert client.find("the email about lunch") == "2"
    for said, why in (("Tester", "2 people"), ("Nobody", "No email"), ("the email", "Which email"), ("", "Which email"), ('" OR ALL "', "No email")):
        with pytest.raises(ValueError, match=why):
            client.find(said)
    EmailDraftReplyTool(client).run(uid="from Sam Tester", body="Yes")
    assert email.message_from_bytes(box.saved[0][1])["To"] == "Sam Tester <sam@example.com>"
    with pytest.raises(ValueError, match="which email"):   # sending only goes to the one that was looked at
        EmailSendReplyTool(client).run(uid="Sam", body="Yes")
