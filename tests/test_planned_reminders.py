""" "What's planned?" with only a reminder set said that nothing was."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.cortex import plans
from tests.test_voice_converse import _ScriptedLLM, _siris


def test_a_reminder_is_said(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    siris = _siris(_ScriptedLLM())
    now = datetime.now(UTC).replace(tzinfo=None)
    rows: list[dict[str, Any]] = []
    monkeypatch.setattr(plans, "everything", lambda s: [])
    monkeypatch.setattr(plans, "_made", lambda s: [])
    monkeypatch.setattr(siris.reminders, "list_pending", lambda: rows)
    assert plans.said_now(siris).startswith("Nothing's planned. You can say")
    for i, what in enumerate(["Call Sam", "Water the ferns", "Post the parcel", "Book the dentist"]):
        made = siris.reminders.create(what, (now + timedelta(days=1 + 8 * i)).replace(tzinfo=UTC))
        rows.append(made)
        siris.reminders.cancel(made["id"])
    said = plans.said_now(siris)
    assert said.startswith("Nothing's planned. You have 4 reminders, though: Call Sam tomorrow at ") and said.endswith(", and 1 more.")
    del rows[1:]
    assert plans.said_now(siris).startswith("Nothing's planned. You have a reminder, though: Call Sam tomorrow at ")
