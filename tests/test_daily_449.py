"""4.49: pushes worth getting, and secrets kept out of what SirisAI says, reads and keeps."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.core import secrets_guard
from app.core.config import Settings
from app.core.siris import SirisAI

pytestmark = pytest.mark.usefixtures("client")   # creates the test database's tables


# --- secrets ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "The Obsidian password is 'Ab3d!fG9x'",
    "password for obsidian is Hunter2!x",
    "OBSIDIAN_PASSWORD=Ab3d!fG9xyz",
    "API key: sk-abcdefghijklmnopqrstuvwx",
    "pin: 4821",
    "here: ghp_abcdefghijklmnopqrstuvwxyz0123456789",
])
def test_secrets_are_hidden(text: str) -> None:
    out = secrets_guard.redact(text)
    assert secrets_guard.HIDDEN in out
    assert not any(s in out for s in ("Ab3d", "Hunter2", "sk-abc", "4821", "ghp_abc"))


@pytest.mark.parametrize("text", [
    "the password is stored in the .env file",
    "Your token is expired",
    "Readiness is 75, primed",
    "You have 3 parcels; the next is due at 14:30.",
    "The Kilmore pump has 4 pins: 1234 rated",
])
def test_ordinary_words_are_left_alone(text: str) -> None:
    assert secrets_guard.redact(text) == text


def test_json_stays_valid() -> None:
    out = secrets_guard.redact(json.dumps({"user": "brad", "password": "Ab3d!fG9xyz"}, indent=2))
    assert json.loads(out)["password"] == secrets_guard.HIDDEN


def test_a_secret_is_not_kept_but_an_ordinary_fact_is() -> None:
    siris = SirisAI(settings=Settings())
    with pytest.raises(ValueError, match="doesn't store secrets"):
        siris.run_tool("remember_entity_fact", {"entity_name": "Obsidian", "fact": "The password is 'Ab3d!fG9x' for brad"})
    kept = siris.run_tool("remember_entity_fact", {"entity_name": "Dom", "fact": "Dom likes peppermint tea"})
    assert kept["fact"] == "Dom likes peppermint tea"


def test_a_secret_typed_into_the_chat_is_not_saved() -> None:
    siris = SirisAI(settings=Settings())
    cid = siris.conversation.create_conversation()
    siris.conversation.add_message(cid, role="user", content="my wifi password is Gr8!Wifi99")
    saved = siris.conversation.get_messages(cid)[-1]["content"]
    assert "Gr8" not in saved and secrets_guard.HIDDEN in saved


def test_the_model_never_reads_a_secret_in_a_tool_result() -> None:
    from app.cortex.guards import for_model

    assert "Ab3d" not in for_model({"stdout": "OBSIDIAN_USER=brad\nOBSIDIAN_PASSWORD=Ab3d!fG9xyz\n"})


# --- pushes -------------------------------------------------------------------------------------------------------

class _State:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    def get(self, key: str) -> Any:
        return self.data.get(key)

    def set(self, key: str, value: Any) -> None:
        self.data[key] = value


def _item(message: str) -> Any:
    from app.notify.manager import NotificationItem

    return NotificationItem(message=message, severity="critical", category="docker", confidence=1.0, action="urgent")


def test_an_urgent_push_goes_once_then_at_most_every_12_hours() -> None:
    from app.notify import proactive

    siris = type("S", (), {"state": _State(), "settings": Settings()})()
    down = _item("Container 'radarr' is exited")
    assert proactive._not_pushed_lately(siris, [down]) == [down]
    assert proactive._not_pushed_lately(siris, [down]) == []          # half an hour later: still down, not pushed again
    sent = siris.state.data[proactive.URGENT_SENT_KEY]
    sent[down.message] = (datetime.now(UTC) - timedelta(hours=13)).isoformat()
    assert proactive._not_pushed_lately(siris, [down]) == [down]      # still down 13 hours on: once more
    assert proactive._not_pushed_lately(siris, []) == []
    proactive._not_pushed_lately(siris, [_item("other")])             # radarr came back: forgotten
    assert down.message not in siris.state.data[proactive.URGENT_SENT_KEY]


def test_the_urgent_title_says_what_is_wrong() -> None:
    from app.notify.proactive import urgent_title

    assert urgent_title([_item("Container 'radarr' is exited (removed on purpose? say \"stop tracking radarr\")")]) == "SirisAI: radarr is exited"
    assert urgent_title([_item("Container 'radarr' is exited"), _item("Container 'x' is dead")]).endswith("(+1 more)")


def test_the_digest_keeps_one_of_each() -> None:
    siris = SirisAI(settings=Settings())
    siris.pending_notifications.clear()
    for _ in range(3):
        siris.pending_notifications.queue("Goal 'x' hasn't been updated", severity="warning", category="goals")
    assert len(siris.pending_notifications.list_pending()) == 1
    siris.pending_notifications.clear()


def test_a_compose_leftover_counts_as_running() -> None:
    from app.skills.builtin.server_health import ServerHealthSkill

    containers = [
        {"id": "a", "names": ["0c740a6eb2e3_radarr"], "state": "running"},
        {"id": "b", "names": ["sonarr"], "state": "exited"},
        {"id": "c", "names": ["a189d5808872_sonarr"], "state": "running"},
        {"id": "d", "names": ["plex"], "state": "exited"},
        {"id": "e", "names": ["1f2e3d4c5b6a_mealie"], "state": "exited"},
        {"id": "f", "names": ["mealie"], "state": "running"},
    ]

    class Fake:
        settings = Settings()
        state = None
        tools = type("T", (), {"get": staticmethod(lambda n: object() if n == "docker_list_containers" else None)})()
        metrics = type("M", (), {"record_sample": staticmethod(lambda *a, **k: None), "baseline": staticmethod(lambda *a, **k: None),
                                  "hourly_baseline": staticmethod(lambda *a, **k: None)})()

        def run_tool(self, name: str, args: dict[str, Any], **kw: Any) -> Any:
            if name == "system_info":
                return {"cpu_percent": 5, "memory": {"percent_used": 20}, "disk": {}}
            return containers

    skill = ServerHealthSkill()
    skill._check_metric = lambda *a, **k: None  # type: ignore[method-assign]
    warnings = skill.run(Fake())["warnings"]
    assert any("'radarr' is running as '0c740a6eb2e3_radarr'" in w for w in warnings)
    assert any("'sonarr' is running as 'a189d5808872_sonarr'" in w for w in warnings)
    assert any("'plex' is exited" in w for w in warnings)
    assert not any("mealie" in w for w in warnings)
    assert not any("exited" in w for w in warnings if "radarr" in w or "sonarr" in w)
