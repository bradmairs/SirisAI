"""Sudo that needs a password: ask the person for it, use it once, forget it.

SirisAI tries `sudo -n` first, so a server whose account has a passwordless
rule never asks. When the rule is missing, the command is refused with
SudoRequired (403, detail starting 'sudo_required'), the app shows a password
box and sends the same request again with `sudo_password`, the way the
approval PIN works (app/core/approvals.py).

What happens to the password:

- It's a request field, never a tool argument, so it isn't in the audit log,
  the conversation, the attention feed, or anything the model reads.
- It goes to `sudo -S` on ssh's stdin, never into a command line, where other
  accounts on either machine could see it (`ps`) or a shell could log it.
- It lives in a ContextVar for that one request, is only given to the first
  server that asks, and is never stored. The command itself gets /dev/null as
  its stdin, so it can't read the password either.
- If a server ever prints it back, it's cut from the output.

Five wrong ones in a row for a server stop it being tried for 10 minutes.
Nothing autonomous can use this: with no person there's no password, so a
routine or a scheduled reboot still needs the passwordless rule.
"""

import re
import shlex
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from typing import Any

from app.ssh.client import _SHELL_OPERATORS, NEEDS_SUDO_EXIT, SshClient, SshHost

MAX_LENGTH = 256
LOCK_AFTER = 5
LOCK_SECONDS = 600.0
_IN = "@@sirisai-sudo-ok"   # printed once sudo has let us in, so a wrong password isn't mistaken for the command failing
_WANTS_PASSWORD = re.compile(r"(password|authentication) (is )?required|terminal is required", re.IGNORECASE)
_NOT_ALLOWED = re.compile(r"not in the sudoers|not allowed to (execute|run)|may not run|I'm sorry", re.IGNORECASE)
_PLAIN_SUDO = re.compile(r"sudo\s+(?:-n\s+)?(?!-)(\S.*)", re.DOTALL)


class SudoRequired(PermissionError):
    """403 with detail starting 'sudo_required' -- clients ask for the password and send again.
    A second line, when there is one, says how never to be asked."""

    def __init__(self, server: str, user: str, what: str, rule: str | None = None) -> None:
        self.server = server
        hint = f"\nTo not be asked, run `sudo visudo -f /etc/sudoers.d/sirisai` on {server} and add: {rule}" if rule else ""
        super().__init__(f"sudo_required: {server} needs {user or 'the account'}'s password to {what}.{hint}")


class SudoRejected(PermissionError):
    """403 with detail starting 'sudo_rejected' (wrong) or 'sudo_locked' (too many wrong ones)."""


class _Given:
    def __init__(self, password: str) -> None:
        self._password = password
        self._server: str | None = None

    def __repr__(self) -> str:
        return "<a sudo password>"

    def for_server(self, server: str) -> str | None:
        if self._server is None:
            self._server = server
        return self._password if self._server == server else None


_given: ContextVar[_Given | None] = ContextVar("sudo_password", default=None)
_lock = threading.Lock()
_wrong: dict[str, tuple[int, float]] = {}   # server: (how many in a row, locked until)


@contextmanager
def given(password: Any) -> Iterator[None]:
    """The password that came with this request (a str or SecretStr; None does nothing)."""
    text = password.get_secret_value() if hasattr(password, "get_secret_value") else password
    if not text:
        yield
        return
    if len(text) > MAX_LENGTH or any(c in text for c in "\r\n\0"):
        raise SudoRejected("sudo_rejected: That isn't a password sudo can take.")
    token = _given.set(_Given(text))
    try:
        yield
    finally:
        _given.reset(token)


def was_given() -> bool:
    return _given.get() is not None


def forget() -> None:
    """For tests: no wrong passwords counted."""
    with _lock:
        _wrong.clear()


def wants_password(output: str) -> bool:
    return bool(_WANTS_PASSWORD.search(output or ""))


def plain(message: str) -> str:
    """The message without the word the apps look for."""
    return re.sub(r"^sudo_(required|rejected|locked): ", "", message)


def simple_command(command: str) -> str | None:
    """`sudo X` without the sudo, when X is one command (nothing chained, piped
    or redirected, and no sudo options): only then is running X as root the
    same thing that was approved."""
    if _SHELL_OPERATORS.search(command):
        return None
    found = _PLAIN_SUDO.fullmatch(command.strip())
    return found.group(1) if found else None


def as_root(send: Callable[[str, str], dict[str, Any]], server: str, user: str, command: str, what: str,
            rule: str | None = None, feed: str | None = None) -> dict[str, Any]:
    """Run `command` as root with this request's password. `send(remote command, stdin)` returns exit_code, stdout and
    stderr. `feed` is for the command's own stdin; when sudo didn't need the password, its line comes first there, so the
    command must skip to a marker of its own (app/servers/power_cut.py). Raises SudoRequired when there's no password, SudoRejected when it's wrong."""
    holder = _given.get()
    password = holder.for_server(server) if holder else None
    if password is None:
        raise SudoRequired(server, user, what, rule)
    now = time.monotonic()
    with _lock:
        count, until = _wrong.get(server, (0, 0.0))
    if until > now:
        raise SudoRejected(f"sudo_locked: Too many wrong passwords for {server}. Try again in {int((until - now) // 60) + 1} minutes.")
    out = send(f"sudo -S -p '' sh -c {shlex.quote(("exec </dev/null; " if feed is None else "") + f"echo {_IN}; {command}")}", password + "\n" + (feed or ""))
    stdout, stderr = (str(out.get(k) or "").replace(password, "***") for k in ("stdout", "stderr"))
    if _IN in stdout:
        with _lock:
            _wrong.pop(server, None)
        return {**out, "stdout": stdout.replace(_IN + "\n", "", 1).replace(_IN, "", 1), "stderr": stderr}
    if _NOT_ALLOWED.search(stderr):
        raise PermissionError(f"{user} isn't allowed to {what} on {server}, even with a password.")
    if out.get("exit_code") == 127:
        raise PermissionError(f"There's no sudo on {server}.")
    if until and until <= now:
        count = 0   # the last lock ran out
    count += 1
    locked = count >= LOCK_AFTER
    with _lock:
        _wrong[server] = (count, now + LOCK_SECONDS if locked else 0.0)
    if locked:
        raise SudoRejected(f"sudo_locked: Too many wrong passwords for {server}. Try again in {int(LOCK_SECONDS // 60)} minutes.")
    raise SudoRejected(f"sudo_rejected: {server} didn't accept that password for {user}.")


def run(client: SshClient, host: SshHost, build: Callable[[SshHost], str], what: str, timeout: float | None = None,
        rule: str | None = None, feed: str | None = None) -> dict[str, Any]:
    """Run `build(host)`, a command that exits 77 without passwordless sudo (client.sudo_check). When it does, run the
    same thing as root with the password from this request, or raise SudoRequired."""
    result = client.run(host.name, build(host), timeout=timeout, **({} if feed is None else {"stdin": feed}))
    # The check can't read every sudoers rule: when it let the command through and sudo then wanted a password, sudo
    # didn't run it, so it's the same question.
    refused = result["exit_code"] != 0 and host.user != "root" and wants_password(result["stderr"])
    if result["exit_code"] != NEEDS_SUDO_EXIT and not refused:
        return result
    return as_root(lambda remote, stdin: client.run(host.name, remote, timeout=timeout, stdin=stdin),
                   host.name, host.user, build(replace(host, user="root")), what, rule, feed)
