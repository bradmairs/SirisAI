"""Email tools (app/email/client.py). Reading and drafting are safe -- a
draft never leaves the mailbox; sending a reply needs confirmation. Message
content is external text, so the injection guard (app/core/taint.py) treats
it as untrusted: an email can't instruct SirisAI to save or send anything."""

from typing import Any

from app.email.client import EmailClient, addresses_in, is_id
from app.plugins.base import Tool, ToolPermission

# 4.90.1: "draft a reply to Sam" came with "from Sam" as the uid, and failed.
_WHICH = {"type": "string", "description": "The email's uid from email_list_unread or email_search, or the sender's name. Never make up a number."}


class EmailListUnreadTool(Tool):
    name = "email_list_unread"
    description = (
        "List unread emails from the last few days, newest first, each marked important or not (newsletters, "
        "automated and no-reply senders are not). Doesn't mark anything as read."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "important_only": {"type": "boolean", "description": "Only the important ones."},
            "since_days": {"type": "integer", "description": "How far back to look. Defaults to 3."},
        },
        "required": [],
    }

    def __init__(self, client: EmailClient) -> None:
        self._client = client

    def run(self, important_only: bool = False, since_days: int = 3, **kwargs: Any) -> Any:
        messages = self._client.list_unread(since_days=since_days)
        return [m for m in messages if m["important"]] if important_only else messages


class EmailReadTool(Tool):
    name = "email_read"
    description = "Read one email as plain text (uid from email_list_unread or email_search, or who it's from)."
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {"uid": _WHICH}, "required": ["uid"]}

    def __init__(self, client: EmailClient) -> None:
        self._client = client

    def run(self, uid: str = "", **kwargs: Any) -> Any:
        return self._client.read(self._client.find(uid))


class EmailDraftReplyTool(Tool):
    name = "email_draft_reply"
    description = "Save a reply to an email as a draft in the mailbox (nothing is sent) -- for the user to review and send."
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {"uid": _WHICH, "body": {"type": "string", "description": "The reply text."}},
        "required": ["uid", "body"],
    }

    def __init__(self, client: EmailClient) -> None:
        self._client = client

    def run(self, uid: str = "", body: str = "", **kwargs: Any) -> Any:
        return self._client.save_draft(self._client.find(uid), body)


class EmailSendReplyTool(Tool):
    name = "email_send_reply"
    description = "Send a reply to an email right away. Prefer email_draft_reply unless the user clearly wants it sent."
    permission = ToolPermission.CONFIRM_REQUIRED
    parameters = {
        "type": "object",
        "properties": {"uid": {"type": "string", "description": "The email's uid, from email_list_unread or email_search."}, "body": {"type": "string", "description": "The reply text."}},
        "required": ["uid", "body"],
    }

    def __init__(self, client: EmailClient) -> None:
        self._client = client

    def run(self, uid: str = "", body: str = "", **kwargs: Any) -> Any:
        if not is_id(uid):   # what's sent goes to the one you approved, not to whoever a name finds
            raise ValueError("Say which email first: look at the unread ones, then reply to one of them.")
        return self._client.send_reply(str(uid).strip(), body)


class EmailSearchTool(Tool):
    """NEXT_VERSION: only the unread ones from the last few days could be looked at before."""

    name = "email_search"
    description = (
        "Find emails sent or received, read or not, newest first: by person (who), by words in them (words), or both. For 'did Sam "
        "email me about the quote', 'find the email with the booking number', 'what did I send Jo'. Then email_read with its uid for the whole text."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "who": {"type": "string", "description": "A person's name or address, whoever sent it."},
            "words": {"type": "string", "description": "A few words that must be in it, e.g. 'fence quote'. Not a sentence."},
            "sent": {"type": "boolean", "description": "true: only what the user sent; false: only what they were sent. Leave out for both."},
            "since_days": {"type": "integer", "description": "How far back. Defaults to 365."},
        },
        "required": [],
    }

    def __init__(self, client: EmailClient) -> None:
        self._client = client

    def run(self, who: str = "", words: str = "", sent: bool | None = None, since_days: int = 365, **kwargs: Any) -> Any:
        return self._client.search(who, words, since_days=since_days, sent=sent)


class EmailWaitingTool(Tool):
    name = "email_waiting"
    description = (
        "Emails that asked something and were never answered, over the last three weeks: waiting_on (the user asked and got no reply) and "
        "to_answer (someone asked the user, who hasn't replied). For 'who hasn't replied to me', 'who do I need to get back to'."
    )
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def __init__(self, siris: Any) -> None:
        self._siris = siris

    def run(self, **kwargs: Any) -> Any:
        from app.email import waiting

        return waiting.look(self._siris)


_NEW = {
    "type": "object",
    "properties": {
        "to": {"type": "string", "description": "Who to: an email address, or several with commas. A name works when they've emailed before."},
        "subject": {"type": "string", "description": "A short subject."},
        "body": {"type": "string", "description": "The whole message, signed with the user's name."},
    },
    "required": ["to", "subject", "body"],
}


class EmailWriteDraftTool(Tool):
    name = "email_write_draft"
    description = "Write a new email (not a reply) and save it in the mailbox's Drafts for the user to check and send. Nothing is sent."
    permission = ToolPermission.SAFE_ACTION
    parameters = _NEW

    def __init__(self, client: EmailClient) -> None:
        self._client = client

    def run(self, to: str = "", subject: str = "", body: str = "", **kwargs: Any) -> Any:
        return self._client.draft_new(addresses_in(to) or [self._client.address_of(to)], subject, body)


class EmailSendTool(Tool):
    name = "email_send"
    description = "Send a new email (not a reply) right away, after the user OKs it. Use email_write_draft unless they clearly want it sent now."
    permission = ToolPermission.CONFIRM_REQUIRED
    parameters = _NEW

    def __init__(self, client: EmailClient) -> None:
        self._client = client

    def needs_confirmation(self, arguments: dict[str, Any]) -> bool:
        """Always, for anything that could be sent. A name isn't: run() only looks up whose address it is and stops, so the
        OK that's asked for shows the address it will really go to."""
        return bool(addresses_in(str(arguments.get("to") or "")))

    def run(self, to: str = "", subject: str = "", body: str = "", **kwargs: Any) -> Any:
        people = addresses_in(to)
        if not people:
            address = self._client.address_of(to)
            raise ValueError(f"Not sent yet: {to}'s address is {address}. Call email_send again with that as 'to'.")
        return self._client.send_new(people, subject, body)
