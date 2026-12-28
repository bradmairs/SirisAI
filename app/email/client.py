"""Email over plain IMAP + SMTP (stdlib imaplib/smtplib) -- works with
Gmail/Fastmail/iCloud app passwords, a self-hosted Dovecot, anything.

Triage, not a mail client: list unread mail with a cheap importance call,
read one message as text, save a reply as a draft (always safe -- nothing
leaves), or send a reply (needs confirmation; see app/plugins/builtin/email.py).

"Important" is deliberately simple and explainable: a message is low
priority when it looks automated -- a List-Unsubscribe or "Precedence:
bulk/list" header, or a no-reply sender -- and otherwise important, more so
when it's addressed to you directly rather than CC'd.
"""

import email
import email.policy
import email.utils
import imaplib
import logging
import re
import smtplib
import time
from collections.abc import Callable
from email.header import decode_header, make_header
from email.headerregistry import Address
from email.message import EmailMessage, Message
from html.parser import HTMLParser
from typing import Any

from app.core import patience

logger = logging.getLogger(__name__)

# 4.90.1: a header longer than a line is folded at a space, and a message id has none: over 78 characters (Outlook's
# are) it was written in code, so the reply no longer belonged to its thread. Email allows 998.
_REPLY_POLICY = email.policy.default.clone(max_line_length=900)
_NOT_A_NAME = {"a", "an", "the", "to", "from", "by", "about", "re", "my", "unread", "new", "latest", "last", "email", "emails", "mail", "message", "reply", "uid", "s"}
_FIND_DAYS = 60
_SMALL = {"a", "an", "the", "my", "our", "of", "for", "to", "in", "on", "and", "about", "from"}

# An email somewhere other than the inbox (4.92.0): "all-123" is in everything (Gmail's All Mail), "sent-45" was sent.
_ID = re.compile(r"(?:(all|sent)-)?(\d+)")
_ADDRESS = re.compile(r"[^\s\"<>(),;:]+@[^\s\"<>(),;:]+\.[^\s\"<>(),;:]+")
_THREAD_FIELDS = "FROM TO CC SUBJECT DATE MESSAGE-ID IN-REPLY-TO REFERENCES LIST-UNSUBSCRIBE LIST-ID PRECEDENCE AUTO-SUBMITTED"

_NOREPLY_RE = re.compile(r"no[-_.]?reply|do[-_.]?not[-_.]?reply|notifications?@|mailer-daemon", re.IGNORECASE)


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in ("br", "p", "div", "li", "tr"):
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def _html_to_text(html: str) -> str:
    parser = _TextExtractor()
    parser.feed(html)
    return re.sub(r"\n\s*\n+", "\n\n", "".join(parser.parts)).strip()


def _header(message: Message, name: str) -> str:
    value = message.get(name)
    if value is None:
        return ""
    try:
        text = str(make_header(decode_header(value)))
    except (ValueError, LookupError):
        text = str(value)
    return re.sub(r"\s*[\r\n]+\s*", " ", text).strip()   # 4.89.1: a long header comes folded over several lines


def _attached(part: Message) -> bool:
    # A header with raw 8-bit letters in it isn't a str (4.89.1).
    return str(part.get("Content-Disposition") or "").strip().lower().startswith("attachment")


def _decoded(payload: bytes, charset: str | None) -> str:
    """Whatever character set it claims: one nobody has heard of must not stop every other email being read (4.89.1)."""
    try:
        return payload.decode(charset or "utf-8", errors="replace")
    except LookupError:
        return payload.decode("utf-8", errors="replace")


def _searchable(phrase: str) -> str:
    """What an IMAP search can carry: plain ASCII. "Café Luna" is looked up as "Luna" (4.89.1: it was an error)."""
    clean = re.sub(r'["\\\r\n]', " ", phrase).strip()
    if clean.isascii():
        return clean
    return max((run.strip() for run in re.split(r"\S*[^\x00-\x7f]\S*", clean)), key=len, default="")


def body_text(message: Message) -> str:
    plain, html = None, None
    for part in message.walk() if message.is_multipart() else [message]:
        if part.get_content_maintype() == "multipart" or _attached(part):
            continue
        payload = part.get_payload(decode=True)
        if payload is None:
            continue
        text = _decoded(payload, part.get_content_charset())
        if part.get_content_type() == "text/plain" and plain is None:
            plain = text
        elif part.get_content_type() == "text/html" and html is None:
            html = text
    return (plain if plain is not None else _html_to_text(html or "")).strip()


def classify(message: Message, my_address: str) -> tuple[bool, list[str]]:
    reasons = []
    sender = _header(message, "From")
    if message.get("List-Unsubscribe") or message.get("List-Id"):
        reasons.append("mailing list / newsletter")
    if str(message.get("Precedence", "")).lower() in ("bulk", "list", "junk"):
        reasons.append("bulk mail")
    if _NOREPLY_RE.search(sender):
        reasons.append("automated sender")
    if reasons:
        return False, reasons
    to = " ".join(addr for _, addr in email.utils.getaddresses([_header(message, "To")])).lower()
    return True, ["sent to you directly"] if my_address and my_address.lower() in to else ["from a person"]


def html_body(message: Message) -> str:
    for part in message.walk() if message.is_multipart() else [message]:
        if part.get_content_type() == "text/html" and not _attached(part):
            payload = part.get_payload(decode=True)
            if payload:
                return _decoded(payload, part.get_content_charset())
    return ""


KEPT_TYPES = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png", "image/heic": ".heic", "image/gif": ".gif", "image/webp": ".webp"}
_BY_SUFFIX = {suffix: kind for kind, suffix in KEPT_TYPES.items()} | {".jpeg": "image/jpeg"}


def filename(part: Message) -> str:
    """An attachment's name as you'd read it: "=?utf-8?b?...?=" names decoded (5.41)."""
    name = part.get_filename() or ""
    if "=?" in name:
        try:
            name = str(make_header(decode_header(name)))
        except (UnicodeDecodeError, LookupError, ValueError):
            pass
    return name.strip()


def _kind(part: Message, name: str) -> str | None:
    """PDF or picture, whatever the sender labelled it: an invoice often comes as application/octet-stream."""
    kind = part.get_content_type()
    if kind in KEPT_TYPES:
        return kind
    suffix = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
    return _BY_SUFFIX.get(suffix)


def attachments(message: Message) -> list[dict[str, Any]]:
    """PDFs and pictures sent as attachments, up to 10 MB each. A picture shown inside the email (with a Content-ID)
    is left to inline_images, since most of those are logos."""
    out = []
    for part in message.walk():
        if part.get_content_maintype() == "multipart":
            continue
        name = filename(part)
        kind = _kind(part, name)
        if kind is None or (kind != "application/pdf" and part.get("Content-ID") and not _attached(part)):
            continue
        if kind != "application/pdf" and not (part.get("Content-Disposition") or name):
            continue
        data = part.get_payload(decode=True)
        if data and len(data) < 10_000_000:
            out.append({"filename": name or f"attachment{KEPT_TYPES[kind]}", "data": data, "type": kind})
    return out[:8]


def invitations(message: Message) -> list[bytes]:
    """Calendar files in the message: a text/calendar part or an attached .ics, each once."""
    out: list[bytes] = []
    for part in message.walk():
        if part.get_content_type() in ("text/calendar", "application/ics") or filename(part).lower().endswith(".ics"):
            data = part.get_payload(decode=True)
            if data and len(data) < 500_000 and data not in out:
                out.append(data)
    return out[:3]


def inline_images(message: Message) -> list[dict[str, Any]]:
    """Pictures inside the email, by Content-ID: logos mostly, but some shops send the whole receipt as one."""
    out = []
    for part in message.walk():
        cid = str(part.get("Content-ID") or "").strip().strip("<>")
        name = filename(part)
        kind = _kind(part, name)
        if not cid or kind is None or kind == "application/pdf":
            continue
        data = part.get_payload(decode=True)
        if data and len(data) < 5_000_000:
            out.append({"cid": cid, "filename": name or f"{cid.split('@')[0]}{KEPT_TYPES[kind]}", "data": data, "type": kind})
    return out[:30]


def is_id(said: str) -> bool:
    return bool(_ID.fullmatch(str(said).strip())) and str(said).isascii()


def addresses_in(to: str) -> list[str]:
    """The addresses in "sam@example.com, Jo <jo@example.com>"; [] when any part of it isn't one."""
    out = []
    for part in [p.strip() for p in re.split(r"[,;]", str(to)) if p.strip()]:
        address = email.utils.parseaddr(part)[1]
        if not _ADDRESS.fullmatch(address) or not address.isascii() or ("<" not in part and part != address):
            return []
        out.append(address)
    return list(dict.fromkeys(out))


def when_sent(date: str) -> float:
    try:
        return email.utils.parsedate_to_datetime(date).timestamp()
    except (TypeError, ValueError, OverflowError):
        return 0.0


class EmailClient:
    def __init__(
        self,
        imap_host: str,
        username: str,
        password: str,
        imap_port: int = 993,
        smtp_host: str = "",
        smtp_port: int = 587,
        from_address: str = "",
        drafts_folder: str = "Drafts",
        use_ssl: bool = True,
        timeout: float = 20.0,
    ) -> None:
        self._imap_host, self._imap_port = imap_host, imap_port
        self._username, self._password = username, password
        self._smtp_host, self._smtp_port = smtp_host, smtp_port
        self.address = from_address or username
        self._drafts = drafts_folder
        self._ssl = use_ssl
        self._timeout = timeout

    def _imap(self) -> imaplib.IMAP4:
        if (why := patience.silent(self)) is not None:   # NEXT_VERSION: once in a turn is enough
            raise TimeoutError(why)
        try:
            conn = (imaplib.IMAP4_SSL if self._ssl else imaplib.IMAP4)(self._imap_host, self._imap_port, timeout=min(self._timeout, 10.0) if patience.waiting() else self._timeout)
            conn.login(self._username, self._password)
        except OSError as exc:
            patience.did_not_answer(self, str(exc) or type(exc).__name__, "your email")
            raise
        if patience.waiting() and getattr(conn, "sock", None) is not None:
            conn.sock.settimeout(self._timeout)   # it's there: a long search may take a while
        return conn

    @property
    def _gmail(self) -> bool:
        return "gmail" in self._imap_host or "googlemail" in self._imap_host

    def _open(self, conn: imaplib.IMAP4, uid: str) -> str:
        """Open the folder an id belongs to, read-only, and return its number there."""
        m = _ID.fullmatch(str(uid).strip())
        if m is None:
            raise ValueError(f"No email with the id {str(uid)[:40]}.")
        if m.group(1) == "all":
            self._select_everything(conn)
        elif m.group(1) == "sent":
            self._select_sent(conn)
        else:
            conn.select("INBOX", readonly=True)
        return m.group(2)

    def _select_sent(self, conn: imaplib.IMAP4) -> bool:
        return bool(conn.select(f'"{self._marked(conn, "sent", "Sent")}"', readonly=True)[0] == "OK")

    def _places(self, conn: imaplib.IMAP4) -> list[tuple[str, Callable[[], Any]]]:
        """Where to look for any email: all of a Gmail account at once; the inbox and what was sent anywhere else."""
        if self._gmail:
            return [("all-", lambda: self._select_everything(conn))]
        return [("", lambda: conn.select("INBOX", readonly=True)), ("sent-", lambda: self._select_sent(conn))]

    def _headers(self, conn: imaplib.IMAP4, uids: list[str], fields: str) -> list[tuple[str, Message]]:
        """Just the headers of many messages, a hundred at a time."""
        out: list[tuple[str, Message]] = []
        for i in range(0, len(uids), 100):
            status, data = conn.uid("fetch", ",".join(uids[i:i + 100]), f"(UID BODY.PEEK[HEADER.FIELDS ({fields})])")
            rows = list(data or []) if status == "OK" else []
            for n, row in enumerate(rows):
                if not isinstance(row, tuple):
                    continue
                after = rows[n + 1] if n + 1 < len(rows) and isinstance(rows[n + 1], bytes) else b""
                uid = re.search(rb"UID (\d+)", row[0]) or re.search(rb"UID (\d+)", after)   # some servers put it last
                if uid:
                    out.append((uid.group(1).decode(), email.message_from_bytes(row[1])))
        return out

    def _fetch(self, conn: imaplib.IMAP4, uid: str, peek: bool = True) -> Message:
        status, data = conn.uid("fetch", uid, "(BODY.PEEK[])" if peek else "(RFC822)")
        raw = next((d[1] for d in data or [] if isinstance(d, tuple)), None)
        if status != "OK" or raw is None:
            raise ValueError(f"No message with uid {uid}")
        return email.message_from_bytes(raw)

    def _each(self, conn: imaplib.IMAP4, uids: list[str], read: Callable[[str, Message], dict[str, Any]]) -> list[dict[str, Any]]:
        """`read` for each message; one that's gone or can't be read is left out, not the end of the rest (4.89.1)."""
        out = []
        for uid in uids:
            try:
                out.append(read(uid, self._fetch(conn, uid)))
            except (imaplib.IMAP4.abort, OSError):   # the connection itself
                raise
            except Exception:  # noqa: BLE001
                logger.warning("Email %s couldn't be read", uid, exc_info=True)
        return out

    def list_unread(self, limit: int = 20, since_days: int = 3) -> list[dict[str, Any]]:
        """Unread messages from the last few days, newest first, without
        marking them read."""
        conn = self._imap()
        try:
            conn.select("INBOX", readonly=True)
            since = time.strftime("%d-%b-%Y", time.gmtime(time.time() - since_days * 86400))
            status, data = conn.uid("search", None, "UNSEEN", "SINCE", since)
            uids = data[0].split()[-limit:] if status == "OK" and data and data[0] else []

            def brief(uid: str, message: Message) -> dict[str, Any]:
                important, reasons = classify(message, self.address)
                return {"uid": uid, "from": _header(message, "From"), "subject": _header(message, "Subject"), "date": _header(message, "Date"),
                        "snippet": re.sub(r"\s+", " ", body_text(message))[:200], "important": important, "why": reasons}

            return self._each(conn, [u.decode() for u in reversed(uids)], brief)
        finally:
            conn.logout()

    def recent_whole(self, skip: set[str], since_days: int = 2, limit: int = 25) -> list[dict[str, Any]]:
        """The inbox's messages since then, read or not, except the ones in `skip`, oldest first, with their text and any
        calendar invitations (4.85.0, app/calendar/from_email.py). Nothing is marked as read."""
        conn = self._imap()
        try:
            conn.select("INBOX", readonly=True)
            since = time.strftime("%d-%b-%Y", time.gmtime(time.time() - since_days * 86400))
            status, data = conn.uid("search", None, "SINCE", since)
            uids = [u.decode() for u in data[0].split()] if status == "OK" and data and data[0] else []
            return self._each(conn, [u for u in uids if u not in skip][:limit], lambda uid, message: {
                "uid": uid, "from": _header(message, "From"), "subject": _header(message, "Subject"), "date": _header(message, "Date"),
                "body": body_text(message), "invitations": invitations(message)})
        finally:
            conn.logout()

    def recent_with(self, addresses: list[str], limit: int = 5, since_days: int = 60) -> list[dict[str, Any]]:
        """The latest messages from any of `addresses` (read or not), newest
        first, without marking anything read: meeting prep in SirisOS."""
        good = [a for a in addresses[:8] if a.isascii() and re.fullmatch(r"[^\s\"()]+@[^\s\"()]+", a)]
        return self._recent([("FROM", a) for a in good], limit, since_days)

    def recent_about(self, words: list[str], limit: int = 5, since_days: int = 90) -> list[dict[str, Any]]:
        """The latest messages whose subject has any of `words` (a project's
        name and aliases), newest first, without marking anything read."""
        clean = [w for w in (_searchable(w) for w in words[:6]) if len(w) >= 3]
        return self._recent([("SUBJECT", w) for w in clean], limit, since_days)

    def _recent(self, criteria: list[tuple[str, str]], limit: int, since_days: int) -> list[dict[str, Any]]:
        if not criteria:
            return []
        conn = self._imap()
        try:
            conn.select("INBOX", readonly=True)
            since = time.strftime("%d-%b-%Y", time.gmtime(time.time() - since_days * 86400))
            found: dict[str, Message] = {}
            for key, value in criteria:
                status, data = conn.uid("search", None, key, f'"{value}"', "SINCE", since)
                for uid in (data[0].split()[-limit:] if status == "OK" and data and data[0] else []):
                    found.setdefault(uid.decode(), None)  # type: ignore[arg-type]
            newest = sorted(found, key=int)[-limit * 2:]
            out = self._each(conn, newest, lambda uid, message: {
                "uid": uid, "from": _header(message, "From"), "subject": _header(message, "Subject"), "date": _header(message, "Date"),
                "snippet": re.sub(r"\s+", " ", body_text(message))[:240]})
        finally:
            conn.logout()

        def when(m: dict[str, Any]) -> float:
            try:
                return email.utils.parsedate_to_datetime(m["date"]).timestamp()
            except (TypeError, ValueError):
                return 0.0

        return sorted(out, key=when, reverse=True)[:limit]

    def _select_everything(self, conn: imaplib.IMAP4) -> None:
        """All of a Gmail account, since receipts are often archived or skip the inbox; the inbox anywhere else. Read-only."""
        if self._gmail:
            for folder in ('"[Gmail]/All Mail"', '"[Google Mail]/All Mail"'):
                if conn.select(folder, readonly=True)[0] == "OK":
                    return
        conn.select("INBOX", readonly=True)

    def find_everywhere(self, phrases: list[str], limit: int = 300, since_days: int = 30, label: str = "") -> list[dict[str, Any]]:
        """Messages with any of `phrases` in the subject, newest first, and on Gmail everything with `label` whatever
        its subject or date (each marked "filed"). Headers only, so a long look back stays quick."""
        conn = self._imap()
        try:
            self._select_everything(conn)
            since = time.strftime("%d-%b-%Y", time.gmtime(time.time() - since_days * 86400))
            uids: set[int] = set()
            for phrase in phrases:
                clean = _searchable(phrase)
                if not clean:
                    continue
                status, data = conn.uid("search", None, "SUBJECT", f'"{clean}"', "SINCE", since)
                if status == "OK" and data and data[0]:
                    uids.update(int(u) for u in data[0].split())
            filed: set[int] = set()
            if label and self._gmail:
                clean = re.sub(r'["\\\r\n]', " ", label).strip().replace(" ", "-")
                status, data = conn.uid("search", None, "X-GM-RAW", f'"label:{clean}"')
                if status == "OK" and data and data[0]:
                    filed = {int(u) for u in data[0].split()}
            out = []
            for uid in sorted(filed, reverse=True)[:limit] + sorted(uids - filed, reverse=True)[:limit]:
                status, data = conn.uid("fetch", str(uid), "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
                raw = next((d[1] for d in data or [] if isinstance(d, tuple)), None)
                if status != "OK" or raw is None:
                    continue
                message = email.message_from_bytes(raw)
                out.append({"uid": str(uid), "from": _header(message, "From"), "subject": _header(message, "Subject"), "date": _header(message, "Date"), "filed": uid in filed})
            return out
        finally:
            conn.logout()

    def read_everywhere(self, uid: str) -> dict[str, Any]:
        """A message found by find_everywhere: its text, its HTML and its attachments (an invoice is often a PDF)."""
        conn = self._imap()
        try:
            self._select_everything(conn)
            message = self._fetch(conn, uid)
        finally:
            conn.logout()
        return {"uid": uid, "body": body_text(message), "html": html_body(message)[:3_000_000], "files": attachments(message), "inline": inline_images(message)}

    def read(self, uid: str) -> dict[str, Any]:
        conn = self._imap()
        try:
            message = self._fetch(conn, self._open(conn, uid))
        finally:
            conn.logout()
        return {
            "uid": uid,
            "from": _header(message, "From"),
            "to": _header(message, "To"),
            "subject": _header(message, "Subject"),
            "date": _header(message, "Date"),
            "body": body_text(message)[:8000],
        }

    def read_many(self, uids: list[str]) -> dict[str, str]:
        """4.105.2: what many emails say, on one connection. Signing in for each took minutes. One that can't be read is left out."""
        out: dict[str, str] = {}
        conn = self._imap()
        try:
            for place in dict.fromkeys(u.rpartition("-")[0] for u in uids):   # a folder at a time, ten emails at a time
                here = [u for u in uids if u.rpartition("-")[0] == place]
                self._open(conn, here[0])
                for i in range(0, len(here), 10):
                    numbers = {u.rpartition("-")[2]: u for u in here[i:i + 10]}
                    status, data = conn.uid("fetch", ",".join(numbers), "(UID BODY.PEEK[])")
                    rows = list(data or []) if status == "OK" else []
                    for n, row in enumerate(rows):
                        if not isinstance(row, tuple):
                            continue
                        after = rows[n + 1] if n + 1 < len(rows) and isinstance(rows[n + 1], bytes) else b""
                        found = re.search(rb"UID (\d+)", row[0]) or re.search(rb"UID (\d+)", after)   # some servers put it last
                        if found is None or found.group(1).decode() not in numbers:
                            continue
                        try:
                            out[numbers[found.group(1).decode()]] = body_text(email.message_from_bytes(row[1]))[:8000]
                        except Exception:  # noqa: BLE001
                            logger.info("Email %s couldn't be read", numbers[found.group(1).decode()], exc_info=True)
        finally:
            try:
                conn.logout()
            except (imaplib.IMAP4.error, OSError):   # it had gone already
                pass
        return out

    def newest(self) -> str | None:
        """4.105.2: the id of the last email to arrive in the inbox, read or not."""
        conn = self._imap()
        try:
            conn.select("INBOX", readonly=True)
            since = time.strftime("%d-%b-%Y", time.gmtime(time.time() - 60 * 86400))
            status, data = conn.uid("search", None, "SINCE", since)
            uids = data[0].split() if status == "OK" and data and data[0] else []
            return uids[-1].decode() if uids else None
        finally:
            conn.logout()

    def _reply(self, uid: str, body: str) -> EmailMessage:
        conn = self._imap()
        try:
            original = self._fetch(conn, self._open(conn, uid))
        finally:
            conn.logout()
        reply = EmailMessage(policy=_REPLY_POLICY)
        subject = _header(original, "Subject")
        reply["Subject"] = subject if subject.lower().startswith("re:") else f"Re: {subject}"
        reply["From"] = self.address
        # 4.89.1: read before decoding, so "Smith, Jo" in the name isn't taken for two people.
        raw = str(original.get("Reply-To") or original.get("From") or "")
        if self._mine(str(original.get("From") or "")):   # 4.92.0: following up on your own goes to who it was sent to
            raw = str(original.get("To") or "")
        people = []
        for name, address in email.utils.getaddresses([re.sub(r"[\r\n]+", " ", raw)]):
            if "@" in address:
                try:
                    shown = " ".join(str(make_header(decode_header(name))).split())
                except (ValueError, LookupError):
                    shown = ""
                people.append(Address(shown, addr_spec=address))
        if not people:
            raise ValueError("That email has no address to reply to.")
        reply["To"] = people
        reply["Date"] = email.utils.formatdate(localtime=True)
        message_id = original.get("Message-ID")
        if message_id:
            # 4.89.1: unfolded: in any longer thread References is several lines, and the reply was refused.
            reply["In-Reply-To"] = " ".join(str(message_id).split())
            reply["References"] = " ".join(f"{original.get('References') or ''} {message_id}".split())
        reply.set_content(body)
        return reply

    def _mine(self, sender: str) -> bool:
        address = email.utils.parseaddr(re.sub(r"[\r\n]+", " ", sender))[1].lower()
        return bool(address) and address in {self.address.lower(), email.utils.parseaddr(self.address)[1].lower(), self._username.lower()}

    def _drafts_in(self, conn: imaplib.IMAP4) -> str:
        """The folder the mailbox itself marks as its drafts, unless another was chosen in settings. Gmail's is
        "[Gmail]/Drafts": a plain "Drafts" there is a label, and a reply saved to it never showed among the drafts."""
        return self._drafts if self._drafts != "Drafts" else self._marked(conn, "drafts", self._drafts)

    def _marked(self, conn: imaplib.IMAP4, mark: str, otherwise: str) -> str:
        """The folder the mailbox marks as its drafts, or its sent mail."""
        try:
            status, found = conn.list()
        except imaplib.IMAP4.error:
            return otherwise
        for line in found or [] if status == "OK" else []:
            row = re.match(r'\((?P<marks>[^)]*)\) (?:"[^"]*"|NIL) "?(?P<name>.+?)"?$', line.decode("ascii", "replace")) if isinstance(line, bytes) else None
            if row and f"\\{mark}" in row["marks"].lower().split():
                return row["name"]
        return otherwise

    def find(self, said: str) -> str:
        """The uid of the newest email in the inbox from (or about) what was said: "Sam Tester". A uid is itself.
        Matching several people is an error, not a guess."""
        said = str(said).strip()
        if is_id(said):
            return said
        words = [w for w in re.findall(r"[A-Za-z0-9.@_-]+", said) if w.lower() not in _NOT_A_NAME and re.search(r"[A-Za-z0-9]", w)][:6]
        if not words:
            raise ValueError("Which email? Say who it's from.")
        since = time.strftime("%d-%b-%Y", time.gmtime(time.time() - _FIND_DAYS * 86400))
        conn = self._imap()
        try:
            conn.select("INBOX", readonly=True)
            for field in ("FROM", "SUBJECT"):
                status, data = conn.uid("search", None, "SINCE", since, *[part for w in words for part in (field, f'"{w}"')])
                uids = [u.decode() for u in data[0].split()[-10:]] if status == "OK" and data and data[0] else []
                if uids:
                    people = {email.utils.parseaddr(str(self._fetch(conn, u).get("From") or ""))[1].lower() for u in uids}
                    if len(people) > 1:
                        raise ValueError(f"Emails from {len(people)} people match that. Say which one, by their full name or address.")
                    return uids[-1]
        finally:
            conn.logout()
        raise ValueError("No email in the inbox matches that.")

    # ---- 4.92.0: looking back through email, new messages, and who hasn't answered (app/email/waiting.py) ----

    def search(self, who: str = "", words: str = "", since_days: int = 365, limit: int = 8, sent: bool | None = None) -> list[dict[str, Any]]:
        """Emails to or from `who`, with all of `words` anywhere in them, newest first, read or not, archived or not on
        Gmail. `sent`: True for only what you sent, False for only what you were sent. Nothing is marked as read."""
        def pieces(text: str) -> list[str]:
            return [w for w in re.findall(r"[\w.@+'-]+", str(text)) if re.search(r"\w", w) and w.lower() not in _SMALL][:8]

        names, about = pieces(who), pieces(words)
        if not names and not about:
            raise ValueError("Say who it's from or what it's about.")
        days = max(1, min(int(since_days or 365), 3650))
        since = time.strftime("%d-%b-%Y", time.gmtime(time.time() - days * 86400))
        found: list[tuple[str, str]] = []
        conn = self._imap()
        try:
            for prefix, select in self._places(conn):
                select()
                if self._gmail:
                    person = " ".join(n for n in names if n.isascii())
                    ways = {True: f"to:({person})", False: f"from:({person})", None: f"{{from:({person}) to:({person})}}"}
                    if not person and not any(w.isascii() for w in about):
                        continue
                    query = " ".join([*([ways[sent]] if person else []), *({True: ["in:sent"], False: ["-in:sent"], None: []}[sent]),
                                      *(w for w in about if w.isascii()), f"newer_than:{days}d", "-in:drafts"])
                    asked = [("X-GM-RAW", f'"{query}"')]
                else:
                    if sent is not None and sent != (prefix == "sent-"):
                        continue
                    side = "TO" if prefix else "FROM"
                    criteria = [part for n in names if (clean := _searchable(n)) for part in (side, f'"{clean}"')]
                    criteria += [part for w in about if (clean := _searchable(w)) for part in ("TEXT", f'"{clean}"')]
                    if not criteria:
                        continue
                    asked = [("SINCE", since, *criteria)]  # type: ignore[list-item]
                for criteria_ in asked:
                    status, data = conn.uid("search", None, *criteria_)  # type: ignore[arg-type]
                    if status == "OK" and data and data[0]:
                        found += [(prefix, u.decode()) for u in data[0].split()[-limit:]]
            out: list[dict[str, Any]] = []
            for prefix, select in self._places(conn):
                uids = [u for p, u in found if p == prefix]
                if not uids:
                    continue
                select()
                out += self._each(conn, uids, lambda uid, message, prefix=prefix: {  # type: ignore[misc]
                    "uid": f"{prefix}{uid}", "from": _header(message, "From"), "to": _header(message, "To"), "subject": _header(message, "Subject"),
                    "date": _header(message, "Date"), "snippet": re.sub(r"\s+", " ", body_text(message))[:240], "sent_by_you": self._mine(str(message.get("From") or ""))})
        finally:
            conn.logout()
        return sorted(out, key=lambda m: when_sent(m["date"]), reverse=True)[:limit]

    def headers_since(self, since_days: int, most: int = 1500) -> list[dict[str, Any]]:
        """Who, what and when for every email of the last few weeks, sent and received, without their text."""
        since = time.strftime("%d-%b-%Y", time.gmtime(time.time() - since_days * 86400))
        out: list[dict[str, Any]] = []
        conn = self._imap()
        try:
            for prefix, select in self._places(conn):
                select()
                # Gmail's All Mail has your drafts too: a reply you haven't sent isn't an answer.
                status, data = conn.uid("search", None, "UNDRAFT", *(("X-GM-RAW", '"-in:drafts"') if self._gmail else ()), "SINCE", since)
                uids = [u.decode() for u in data[0].split()[-most:]] if status == "OK" and data and data[0] else []
                for uid, message in self._headers(conn, uids, _THREAD_FIELDS):
                    important, _ = classify(message, self.address)
                    out.append({
                        "uid": f"{prefix}{uid}", "from": _header(message, "From"), "to": _header(message, "To"), "cc": _header(message, "Cc"),
                        "subject": _header(message, "Subject"), "at": when_sent(_header(message, "Date")), "mine": self._mine(str(message.get("From") or "")),
                        "id": " ".join(str(message.get("Message-ID") or "").split()),
                        "after": re.findall(r"<[^<>\s]+>", f"{message.get('References') or ''} {message.get('In-Reply-To') or ''}"),
                        "from_a_person": important and str(message.get("Auto-Submitted") or "no").strip().lower() == "no"})
        finally:
            conn.logout()
        return out

    def address_of(self, name: str) -> str:
        """The one address you've written to or heard from under that name. Several, or none, is an error that says so."""
        words = [w.lower() for w in re.findall(r"[\w.'-]+", str(name)) if w.lower() not in _NOT_A_NAME]
        if not words:
            raise ValueError("Who to? Give a name or an email address.")
        found: dict[str, str] = {}
        for m in self.search(who=" ".join(words), since_days=1095, limit=40):
            for shown, address in email.utils.getaddresses([m["from"], m["to"]]):
                whole = f"{shown} {address.split('@')[0]}".lower()
                if address and not self._mine(address) and not _NOREPLY_RE.search(address) and all(re.search(rf"(?<!\w){re.escape(w)}", whole) for w in words):
                    found.setdefault(address.lower(), shown or address)
        if not found:
            raise ValueError(f"I can't find an address for {name} in your email. What is it?")
        if len(found) > 1:
            raise ValueError(f"There's more than one {name}: " + ", ".join(f"{shown} ({a})" for a, shown in list(found.items())[:5]) + ". Which one?")
        return next(iter(found))

    def _new(self, to: list[str], subject: str, body: str) -> EmailMessage:
        message = EmailMessage(policy=_REPLY_POLICY)
        message["Subject"] = " ".join(str(subject).split())[:200] or "(no subject)"
        message["From"] = self.address
        message["To"] = [Address("", addr_spec=a) for a in to]
        message["Date"] = email.utils.formatdate(localtime=True)
        message["Message-ID"] = email.utils.make_msgid(domain=email.utils.parseaddr(self.address)[1].rpartition("@")[2] or None)
        message.set_content(body)
        return message

    def draft_new(self, to: list[str], subject: str, body: str) -> dict[str, Any]:
        return self._keep(self._new(to, subject, body))

    def send_new(self, to: list[str], subject: str, body: str) -> dict[str, Any]:
        return self._deliver(self._new(to, subject, body))

    def save_draft(self, uid: str, body: str) -> dict[str, Any]:
        return self._keep(self._reply(uid, body))

    def _keep(self, message: EmailMessage) -> dict[str, Any]:
        conn = self._imap()
        try:
            folder = self._drafts_in(conn)
            status, _ = conn.append(f'"{folder}"', "(\\Draft)", imaplib.Time2Internaldate(time.time()), message.as_bytes())
        finally:
            conn.logout()
        if status != "OK":
            raise RuntimeError(f"Saving the draft to '{folder}' failed")
        return {"saved_to": folder, "to": message["To"], "subject": message["Subject"]}

    def send_reply(self, uid: str, body: str) -> dict[str, Any]:
        if not self._smtp_host:
            raise RuntimeError("No SMTP server configured (SIRISAI_EMAIL_SMTP_HOST).")
        return self._deliver(self._reply(uid, body))

    def _deliver(self, message: EmailMessage) -> dict[str, Any]:
        if not self._smtp_host:
            raise RuntimeError("No SMTP server configured (SIRISAI_EMAIL_SMTP_HOST).")
        if self._smtp_port == 465:
            server: smtplib.SMTP = smtplib.SMTP_SSL(self._smtp_host, self._smtp_port, timeout=self._timeout)
        else:
            server = smtplib.SMTP(self._smtp_host, self._smtp_port, timeout=self._timeout)
            if self._ssl:
                server.starttls()
        try:
            server.ehlo()
            # Local relays (a homelab Postfix, a smarthost) often offer no AUTH
            # at all -- found live: logging in there fails even though sending
            # would work.
            if self._password and server.has_extn("auth"):
                server.login(self._username, self._password)
            server.send_message(message)
        finally:
            server.quit()
        return {"sent": True, "to": message["To"], "subject": message["Subject"]}

    def close(self) -> None:
        """Connections are opened per call; nothing to release."""
