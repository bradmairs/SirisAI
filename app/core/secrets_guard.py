"""Keep secrets out of what SirisAI says, reads and remembers (4.49).

Found in a full test of SirisAI (2026-12-17): asked for the Obsidian password, SirisAI read it out of a .env file
and said it in chat; told the password, it kept it as a fact about Obsidian and wrote it into Siris (a git repo).

Three places, so one slip doesn't undo the rest:

- **What's kept**: a tool that writes something down (remember, a fact, Siris, an event) refuses an argument that
  holds a password, passcode, API key, token or secret (`refuse_to_keep`, called from `SirisAI.run_tool`), and
  says to use a password manager instead.
- **What the model reads**: tool results have SirisAI's own configured secrets (app/core/secrets.py, 4.29, which
  already covered errors, the audit log and the feed) and anything shaped like a credential blanked out before the
  model sees them (`redact`, through app/cortex/guards.for_model), so it can't repeat what it never saw.
- **What's said and saved**: every message saved to a conversation, and the final answer, is passed through
  `redact` too, so a secret typed into the chat isn't kept in the database or read back.

A credential is a value after a word like "password", "passcode", "API key", "token" or "secret" ("the password
is x7#kQ..."), if the value looks like one (6+ characters with a digit or symbol, not an ordinary word), or one of
the well-known key shapes (sk-..., ghp_..., github_pat_..., xoxb-..., AKIA..., a JSON web token).
"""

from __future__ import annotations

import re
from typing import Any

HIDDEN = "[hidden]"

_LABEL = r"(?:pass(?:word|code|phrase)|pwd|pin|api[ _-]?key|access[ _-]?key|secret(?:[ _-]?key)?|client[ _-]?secret|(?:auth|api|access|bearer)?[ _-]?token)"
_LABELLED = re.compile(
    rf"(?i)(\b{_LABEL}\b[\"']?(?:\s+(?:for|of|to)\s+[\w .-]{{1,30}}?)?\s*(?:is|was|=|:|-)\s*)([`'\"]?)([^\s`'\"]{{6,}})\2"
)
_PIN = re.compile(r"(?i)(\b(?:pin|passcode)\b\s*(?:is|was|=|:)\s*)(\d{4,8})\b")
# KEY=value lines from an .env or a config file: OBSIDIAN_PASSWORD=..., "api_key": "...", token: ...
_ENV = re.compile(r"(?im)^(\s*[\"']?[A-Z0-9_.-]*(?:PASSWORD|PASSWD|PASS|PWD|TOKEN|SECRET|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY)[A-Z0-9_.-]*[\"']?\s*[=:]\s*)(\S.*?)\s*$")
_SHAPES = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{20,}|sk-ant-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}"
    r"|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})"
)


def _looks_secret(value: str) -> bool:
    """A value that reads like a credential: a digit or symbol in it, not a word, path, address or number."""
    v = value.strip(".,;)")
    if len(v) < 6 or v.startswith(("/", "~", "http", "$", "{")) or v.lower() in ("required", "missing", "invalid", "expired", "correct"):
        return False
    if re.fullmatch(r"[\d.,:]+", v):  # a number or a time
        return False
    return bool(re.search(r"[\d\W_]", v)) and bool(re.search(r"[A-Za-z]", v))


def _blank_value(value: str) -> str:
    """A config value blanked, keeping its quotes and a trailing comma so JSON and YAML stay well formed."""
    m = re.fullmatch(r"([\"']?)(.*?)(\1)(,?)", value)
    if not m or not m.group(2):
        return value
    return f"{m.group(1)}{HIDDEN}{m.group(3)}{m.group(4)}"


def redact(text: Any) -> Any:
    """`text` with secrets replaced by [hidden]. Anything that isn't a string comes back unchanged."""
    if not isinstance(text, str) or not text:
        return text
    from app.core import secrets

    out = _SHAPES.sub(HIDDEN, secrets.scrub(text))
    out = _ENV.sub(lambda m: m.group(1) + _blank_value(m.group(2)), out)
    out = _PIN.sub(lambda m: m.group(1) + HIDDEN, out)
    return _LABELLED.sub(lambda m: m.group(1) + m.group(2) + (HIDDEN if _looks_secret(m.group(3)) else m.group(3)) + m.group(2), out)


def redact_deep(value: Any) -> Any:
    """`redact` on every string inside a result (dicts and lists too), before it's turned into JSON: inside JSON a
    file's lines are one escaped string, so an `OBSIDIAN_PASSWORD=...` line wouldn't be seen as one."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: (HIDDEN if isinstance(v, str) and v and re.search(r"(?i)pass(word|code|phrase)|secret|token|api_?key", str(k))
                    else redact_deep(v)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_deep(v) for v in value]
    return value


def holds_secret(value: Any) -> bool:
    """Whether an argument (a string, or any string inside a dict or list) holds a credential."""
    if isinstance(value, str):
        return redact(value) != value
    if isinstance(value, dict):
        return any(holds_secret(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(holds_secret(v) for v in value)
    return False


# Tools that write text somewhere it stays, beyond the recording ones (app/cortex/guards.RECORDING_TOOLS).
KEEPING_TOOLS = frozenset({
    "obsidian_create_or_update_note", "brain_merge_notes", "calendar_create_event", "home_assistant_add_todo_item",
    "set_reminder", "task_add", "create_goal", "add_goal_objective", "engineering_calc_note", "meal_plan_save", "create_protocol",
    "create_routine", "create_state_reminder", "create_geofence_reminder",
})


def refuse_to_keep(name: str, arguments: dict[str, Any]) -> str | None:
    """Why a recording tool mustn't keep these arguments, or None if it may."""
    from app.cortex.guards import RECORDING_TOOLS

    if (name in RECORDING_TOOLS or name in KEEPING_TOOLS) and holds_secret(arguments):
        return ("Not kept: that has a password, key or other secret in it. SirisAI doesn't store secrets; keep it in a "
                "password manager. Tell the user that, and don't repeat the secret.")
    return None
