"""Writes contracts/hub-v1/examples/ from real responses of a faked SirisAI.

    HUB_WRITE_EXAMPLES=1 pytest tests/test_hub_examples.py

Without the variable it checks instead that every committed example still
matches what the endpoints produce in shape (same keys at every level), so
an example can't quietly go stale when a composer changes. SirisOS's tests
parse these same files."""

import json
import os
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.siris import SirisAI, get_siris
from app.db.models import AttentionItem
from app.db.session import SessionLocal
from app.hub import compose
from app.hub import contract as c
from app.main import app
from app.notify.confirmation import notify_confirmation_needed
from app.plugins.base import ToolPermission
from tests.test_attention import Recorder
from tests.test_hub import EXAMPLES, FakeCalendar, FakeHA, FakeLLM, _fake, _wire_ha, full_siris

WRITE = os.environ.get("HUB_WRITE_EXAMPLES") == "1"


class ExampleBrain:
    def insights(self, days: int = 30) -> dict[str, Any]:
        return {
            "summary": {"inbox": 2},
            "overdue_tasks": [{"task": "Send Werribee levels to Dana", "note": "Werribee Drainage", "days_late": 2}],
            "deadlines": [{"title": "Werribee Drainage", "days_left": 3}],
            "auto_linked": [{"a": "Hazen-Williams", "b": "Water Mains"}],
            "pending_auto_links": 1,
            "suggested_links": [{"a": "Detention Basins", "b": "Rational Method"}],
            "highlights": ["You added 6 notes this week, most about stormwater."],
            "topics": [{"tag": "stormwater", "count": 6}, {"tag": "ai", "count": 3}],
        }

    def search(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        return [{"title": "Hazen-Williams", "path": "Concepts/Hazen-Williams.md", "type": "concept", "tags": ["hydraulics"],
                 "excerpts": ["Friction headloss for water mains; C of 140 for new PVC."]}]


def _shape(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _shape(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [_shape(value[0])] if value else []
    return type(value).__name__ if value is not None else None


def _keys(value: Any) -> Any:
    """Every key path present, ignoring values -- what 'same shape' means."""
    out: set[str] = set()

    def walk(v: Any, prefix: str) -> None:
        if isinstance(v, dict):
            for k, child in v.items():
                out.add(f"{prefix}.{k}")
                walk(child, f"{prefix}.{k}")
        elif isinstance(v, list):
            for child in v:
                walk(child, f"{prefix}[]")

    walk(value, "")
    return out


@pytest.fixture
def produced(client: TestClient) -> dict[str, Any]:
    with SessionLocal() as session:
        session.query(AttentionItem).delete()
        session.commit()

    ha = FakeHA()
    siris = full_siris(home_assistant_base_url="http://ha", home_assistant_token="t")
    _wire_ha(siris, ha)
    siris.llm = FakeLLM()
    siris.second_brain = ExampleBrain()  # type: ignore[assignment]
    siris.attention._last_brain_sync = None
    parcel = siris.parcels.add("LX123456789AU", "New drill")
    siris.parcels.update(parcel["id"], status="InTransit", eta="2026-10-10")
    _fake(siris, "frigate_look_at_camera", {"camera": "front_door", "question": "Who's at the door?", "description": "A courier is holding a brown parcel."})
    switch = Recorder("home_assistant_call_service_fake", ToolPermission.CONFIRM_REQUIRED)
    siris.tools._tools[switch.name] = switch
    # The timeline reads the shared audit log: make sure it has an entry, so
    # the example's shape doesn't depend on what other tests ran first.
    siris.audit.record("docker_restart_container", {"container": "plex"}, result={"restarted": True}, duration_ms=1,
                       trigger="self-healing: watched container 'plex' is down", verified=True)
    app.dependency_overrides[get_siris] = lambda: siris
    try:
        out: dict[str, Any] = {}
        h = {"X-Siris-User": "brad", "X-Siris-Client": "SirisOS"}
        out["info"] = client.get("/siris/hub/v1", headers=h).json()
        out["widgets"] = client.get("/siris/hub/v1/widgets", headers=h).json()
        out["protocol_preview"] = client.get("/siris/hub/v1/protocols/lockdown", headers=h).json()
        out["protocol_run_request"] = {"confirmed": True}
        from app.register import drafts as register

        siris.state.delete(register.KEY)
        register.add(siris, "decision", {"description": "We're going with twin 450 culverts at the Example Creek crossing.", "project": "Example Creek Crossing"},
                     "We're going with twin 450 culverts at the Example Creek crossing.",
                     {"type": "chat", "label": "A chat with SirisAI", "date": "2026-12-30", "ref": "chat-1"})
        out["register_drafts"] = client.get("/siris/hub/v1/register/drafts", headers=h).json()
        out["register_answer_request"] = {"outcome": "completed", "entry_id": "entry-1", "fields": {
            "date": "2026-12-30", "project": "Example Creek Crossing", "description": "Twin 450 culverts at the crossing", "action": "Update the drawings"}}
        out["register_answer"] = client.post(f"/siris/hub/v1/register/drafts/{out['register_drafts']['drafts'][0]['id']}",
                                             json=out["register_answer_request"], headers=h).json()
        siris.state.delete(register.KEY)
        for saved in siris.protocols.list():   # only the built-ins, whatever other tests saved
            siris.protocols.delete(saved["name"])
        out["protocols"] = client.get("/siris/hub/v1/protocols", headers=h).json()
        out["protocol_save"] = {"description": "Film time", "steps": [
            {"tool": "home_assistant_call_service", "label": "Dim the lights", "when": "night",
             "arguments": {"domain": "light", "service": "turn_on", "entity_id": "all", "service_data": {"brightness_pct": 20}}}]}
        out["protocol_saved"] = client.put("/siris/hub/v1/protocols/movie_night", json=out["protocol_save"], headers=h).json()
        out["protocol_deleted"] = client.delete("/siris/hub/v1/protocols/movie_night", headers=h).json()
        out["protocol_run"] = client.post("/siris/hub/v1/protocols/lockdown/run", json={"confirmed": True}, headers=h).json()
        if not any(x["name"] == "Wind down" for x in siris.scenes.list_scenes()):
            siris.scenes.create_scene("Wind down", [{"domain": "light", "service": "turn_off", "entity_id": "light.kitchen"}])
        from tests.test_unifi import _mock_client, _traffic_handler

        siris._unifi_client = _mock_client(_traffic_handler)
        out["network"] = client.get("/siris/hub/v1/network", headers=h).json()
        out["network"]["checked_at"] = "2026-10-24T10:00:00+00:00"
        out["network_block_request"] = {"blocked": True}
        out["lists"] = c.HomeLists(guest_mode=False, can_restore="Camping checklist", own=[c.OwnList(id="l1a2b3c", name="Packing list", touched_at="2026-11-19T08:00:00+11:00", items=[
            c.OwnListItem(text="Passport", done=True), c.OwnListItem(text="Phone charger")])], lists=[c.HomeList(entity_id="todo.shopping_list", name="Shopping List", items=[
            c.ListItem(summary="Milk"), c.ListItem(summary="Bread"), c.ListItem(summary="Eggs", status="completed")])]).model_dump(mode="json")
        # 7.3
        out["forecast_hourly"] = c.HourlyForecast(latitude=-37.81, longitude=144.96, past_rain_mm=1.2,
            hours=[c.HourlyWeather(time="2026-11-21T07:00", temperature_c=15.2, rain_chance_percent=10, rain_mm=0, conditions="mainly clear", uv_index=2.1, wind_kmh=9)],
            sun=[c.SunTimes(date="2026-11-21", sunrise="2026-11-21T05:57", sunset="2026-11-21T20:22")]).model_dump(mode="json")
        out["watch"] = c.Watch(on_deck=[c.WatchItem(title="Slow Horses: S04E03", type="episode", show="Slow Horses", genres=["Drama"])],
            new_unwatched=[c.WatchItem(title="Dune: Part Two", type="movie", year=2024, genres=["Sci-Fi"], rating=8.5)],
            episodes=[c.UpcomingEpisode(series="Severance", episode="Hello", season=2, number=3, air_date="2026-11-24")],
            movies=[c.UpcomingMovie(title="A Film", release="2026-11-25", kind="digital")]).model_dump(mode="json")
        out["containers"] = c.ContainerUpdates(available=True, checked_at="2026-11-21T05:00:00+00:00", up_to_date=["plex"],
            skipped={"sirisai": "SirisAI itself"}, updates=[c.ContainerUpdate(container="sonarr", image="lscr.io/linuxserver/sonarr:latest",
            current="sha256:aaaaaaaaaaaa", available="sha256:bbbbbbbbbbbb", notes="Bug fixes")]).model_dump(mode="json")
        out["containers_update"] = c.ContainerUpdateStarted(started=1, order=["sonarr"], message="Updating 1 in the background").model_dump(mode="json")
        out["internet"] = c.Internet(days=30, speeds=[c.SpeedSample(at="2026-11-20T06:00:00+00:00", down=95.2, up=19.8, ping=12)],
            outages=[c.Outage(start="2026-11-19T02:00:00+00:00", end="2026-11-19T02:03:00+00:00", seconds=180)], average_down_mbps=95.2,
            average_up_mbps=19.8, minutes_down=3.0, text="Internet over the last 30 days: 1 drop, 3 minutes in total.").model_dump(mode="json")
        out["sensors"] = c.SensorStates(sensors=[c.SensorState(entity_id="sensor.bedroom_temperature", name="Bedroom temperature", state="24.5",
            unit="°C", device_class="temperature", updated="2026-11-21T21:00:00+00:00")]).model_dump(mode="json")
        out["network_block"] = c.NetworkBlockResult(id="aa:bb:cc:dd:ee:01", blocked=True).model_dump(mode="json")
        out["network_name"] = c.NetworkNameResult(id="aa:bb:cc:dd:ee:01", name="Lounge TV").model_dump(mode="json")
        from tests.test_hub_energy_usage import FakeHA as EnergyHA

        energy_siris = full_siris(energy_grid_entity_id="sensor.house_power")
        energy_siris._home_assistant_client = EnergyHA()
        out["energy_usage"] = compose.energy_usage(energy_siris).model_dump(mode="json")
        out["controls"] = client.get("/siris/hub/v1/controls", headers=h).json()
        out["control_request"] = {"action": "turn_off"}
        out["control"] = client.post("/siris/hub/v1/controls/light.kitchen", json=out["control_request"], headers=h).json()
        out["camera_look_request"] = {"question": "Who's at the door?"}
        out["camera_look"] = client.post("/siris/hub/v1/cameras/front_door/look", json=out["camera_look_request"], headers=h).json()
        out["llm_complete_request"] = {"task": "sirishydro", "system": "Answer only from the evidence.", "prompt": "Question: minimum grade for a 225 mm sewer?\n[1] AS/NZS 3500.2 ..."}
        out["llm_complete"] = client.post("/siris/hub/v1/llm/complete", json=out["llm_complete_request"], headers=h).json()

        siris.memory.remember("Brad's drainage reports use Hazen-Williams for water mains", user_id="brad")
        out["search"] = client.get("/siris/hub/v1/search", params={"q": "Hazen-Williams"}, headers=h).json()
        siris.calendar = FakeCalendar()  # type: ignore[assignment]
        out["calendar"] = client.get("/siris/hub/v1/calendar", params={"start": "2026-10-12", "end": "2026-10-19"}, headers=h).json()
        out["forecast"] = client.get("/siris/hub/v1/forecast", params={"days": 2}, headers=h).json()

        from datetime import UTC, datetime, timedelta

        from tests.test_hub_day import FakeEmailClient

        siris.events.log_event("presence_changed", entity_name="presence", data={"home": True})
        out["presence"] = client.get("/siris/hub/v1/presence", headers=h).json()
        reminder = siris.reminders.create("Put the bins out", datetime.now(UTC) + timedelta(hours=3))
        out["reminders"] = client.get("/siris/hub/v1/reminders", headers=h).json()
        out["reminders"]["reminders"] = [r for r in out["reminders"]["reminders"] if r["id"] == reminder["id"]]
        out["reminder_done"] = client.post(f"/siris/hub/v1/reminders/{reminder['id']}/done", headers=h).json()
        out["planned"] = c.PlannedList(planned=[
            c.Planned(id="once:3", kind="once", what="Turn the Hallway Heater off", when="at 10:30 pm", at="2026-12-27T11:30:00+00:00"),
            c.Planned(id="when:4", kind="when", what="Turn the Kitchen Light on", when="when Sam gets home", until="2027-01-03T08:00:00+00:00"),
            c.Planned(id="every:1766800000000", kind="every", what="Turn the Lounge Lamp off every day at 11:00 pm", last_ran="2026-12-26T12:00:00+00:00")]).model_dump(mode="json")
        out["planned_change_request"] = {"on": False}
        _fake(siris, "email_read", {})._client = FakeEmailClient()  # type: ignore[attr-defined]
        out["email_with"] = client.get("/siris/hub/v1/email/with", params={"address": "dana.lee@example.com"}, headers=h).json()
        out["upkeep"] = client.get("/siris/hub/v1/upkeep", headers=h).json()
        siris.health.record({"steps": 9120, "running_km": 5.2, "sleep_hours": 7.1}, datetime.now(UTC).date().isoformat(), user_id="brad")
        out["health_days"] = client.get("/siris/hub/v1/health/days", params={"days": 2}, headers=h).json()
        # Its own person with every section filled, so the example's shape
        # doesn't depend on what other tests left behind.
        hx = {**h, "X-Siris-User": "example-health"}
        from app.health import insights as health_insights
        from app.health import overview as health_overview

        siris.state.set(health_overview.IMPORTS_KEY, {"health_auto_export": {"at": "2026-10-30T06:00:00+00:00", "days": 1, "readings": 12, "workouts": 1}})
        siris.state.set(health_insights.INSIGHTS_KEY, {"at": "2026-10-26T09:00:00+00:00", "insights": [
            {"factor": "late_meeting", "minutes": -38, "nights_with": 6, "nights_without": 31,
             "text": "After a meeting past 8pm you sleep 38 minutes less (6 nights vs 31)."}]})
        today = datetime.now(UTC).date()
        for i in range(21):
            d = (today - timedelta(days=i)).isoformat()
            siris.health.record({"sleep_hours": 7.2, "sleep_deep_h": 1.2, "sleep_rem_h": 1.6, "heart_rate_variability": 58 + i % 3,
                                 "resting_heart_rate": 54, "respiratory_rate": 14, "wrist_temperature": 0.1, "blood_oxygen": 97,
                                 "weight_kg": 80 - i * 0.05, "exercise_minutes": 30, "steps": 9000, "water_ml": 1500},
                                d, user_id="example-health", source="health_auto_export")
        siris.health.record_sleep({today.isoformat(): {"start": f"{(today - timedelta(days=1)).isoformat()} 22:45:00 +1100",
                                                       "end": f"{today.isoformat()} 06:30:00 +1100"}}, user_id="example-health")
        siris.health.record_workouts({today.isoformat(): [{"name": "Outdoor Run", "start": f"{today.isoformat()} 06:40:00 +1100",
                                                            "minutes": 32, "km": 6.1, "kcal": 410, "avg_hr": 148, "max_hr": 171}]},
                                     user_id="example-health")
        siris.health.add_note("supplement", "Vitamin D", today.isoformat(), user_id="example-health")
        # Midday, so the example has the same shape whenever it runs: readiness
        # kept for the day, and energy since waking (3.62).
        from unittest import mock

        from app.core import clock as core_clock

        from app.health import sleep_debt, sleep_plan

        siris.state.delete(sleep_plan.PLAN_KEY)  # 4.49: the plan from scratch, whatever other tests left
        siris.state.delete(sleep_debt.KEY)  # 4.60: the sleep debt settings too
        siris.state.delete("health_readiness_app:example-health")  # 4.63: and My SETSTRA's mornings
        siris.state.delete("health_charge_app:example-health")
        siris.state.delete("health_tags_list:example-health")  # 4.72: and which tags are on the list
        noon = datetime.combine(today, datetime.min.time()).replace(hour=12, tzinfo=UTC)
        with mock.patch.object(core_clock, "now_local", lambda tz=None: noon):
            out["health_overview"] = client.get("/siris/hub/v1/health/overview", headers=hx).json()
            out["health_sleep_plan"] = client.put("/siris/hub/v1/health/sleep-plan", json={"target_h": 8, "wake": "06:15"}, headers=hx).json()
            out["health_sleep_debt"] = client.put("/siris/hub/v1/health/sleep-debt", json={"target_h": 7.5, "in_readiness": True, "updated_at": f"{today.isoformat()}T09:00:00Z"}, headers=hx).json()
            out["health_rested"] = client.post("/siris/hub/v1/health/rested", json={"rating": 4, "date": today.isoformat()}, headers=hx).json()
            # 4.63: My SETSTRA's kept mornings, used as they are
            app_morning = {"day": (today - timedelta(days=1)).isoformat(), "score": 82, "base": 81.6, "drop": 2.0, "band": "Primed", "advice": "A good day to push: a hard session will land well.",
                           "early": False, "summary": "Slept 7.6 h, your 7.5 h target met", "flags": [],
                           "parts": [{"key": "sleep_hours", "label": "Sleep", "unit": "h", "value": 7.6, "usual": 7.5, "score": 100, "text": "Slept 7.6 h, your 7.5 h target met"}]}
            out["health_readiness_app_request"] = {"days": [app_morning], "signature": "7.50:on", "rules": 7, "app_version": "0.99.0"}
            out["health_readiness_app"] = client.put("/siris/hub/v1/health/readiness/app", json=out["health_readiness_app_request"], headers=hx).json()
            siris.state.delete("health_readiness_app:example-health")
            # What you logged that counts in readiness, and taking a note back
            siris.health.record({"alcohol_drinks": 2.0}, (today - timedelta(days=1)).isoformat(), "example-logged", "manual")
            siris.health.record({"rested": 4.0}, today.isoformat(), "example-logged", "sirisos")
            note = siris.health.add_note("symptom", "Sore throat", today.isoformat(), "example-logged")
            logged_as = {**hx, "X-Siris-User": "example-logged"}
            out["health_readiness_logged"] = client.get("/siris/hub/v1/health/readiness/logged", headers=logged_as).json()
            out["health_note_removed"] = {**client.delete(f"/siris/hub/v1/health/notes/{note['id']}", headers=logged_as).json(), "removed": 1}
            # 4.71: My SETSTRA's charge, which energy then shows
            out["health_charge_app_request"] = {"day": today.isoformat(), "start": 82, "woke": f"{today.isoformat()}T06:30:00Z", "app_version": "0.86.0",
                                                "workouts": [{"label": "Push", "at": f"{today.isoformat()}T07:00:00Z", "points": 24}]}
            out["health_charge_app"] = client.put("/siris/hub/v1/health/charge/app", json=out["health_charge_app_request"], headers=hx).json()
            siris.state.delete("health_charge_app:example-health")
            out["health_tags_request"] = {"date": (today - timedelta(days=1)).isoformat(), "tags": {"late_screen": True, "alcohol": False}}
            out["health_tags"] = client.put("/siris/hub/v1/health/tags", json=out["health_tags_request"], headers=hx).json()
            out["health_tags_list_request"] = {"key": "worked_late", "action": "add"}
            out["health_woke"] = client.get("/siris/hub/v1/health/woke", headers=hx).json()
            out["health_woke_request"] = {"temperature": ["sensor.bedroom_temperature"], "noise": ["sensor.bedroom_sound"], "movement": []}
        out["health_workouts"] = client.get("/siris/hub/v1/health/workouts", params={"days": 7}, headers=hx).json()

        notify_confirmation_needed(siris, "routine 'morning heat'", switch.name, {"domain": "switch", "service": "turn_on", "entity_id": "switch.heater"})
        siris.attention.raise_item("push:example", "alert", "SirisAI: plex needs you", source="self-healing", severity="urgent", body="plex is down and a restart didn't fix it.")
        out["brief"] = client.get("/siris/hub/v1/brief", headers=h).json()
        out["attention"] = client.get("/siris/hub/v1/attention", headers=h).json()
        confirm = next(i for i in out["attention"]["items"] if i["kind"] == "confirm")
        out["attention_act_request"] = {"action": "approve"}
        out["attention_act"] = client.post(f"/siris/hub/v1/attention/{confirm['id']}/act", json={"action": "approve"}, headers=h).json()
        stream = client.get("/siris/hub/v1/attention/stream", params={"max_events": 1}, headers=h).text
        out["attention_event"] = json.loads(next(line[6:] for line in stream.splitlines() if line.startswith("data: ")))
        return out
    finally:
        app.dependency_overrides.pop(get_siris, None)
        siris.parcels.update(parcel["id"], active=False)


def test_examples_match_what_the_endpoints_produce(produced: dict[str, Any]) -> None:
    for name, payload in produced.items():
        c.ENDPOINTS[name].model_validate(payload)
    if WRITE:
        EXAMPLES.mkdir(parents=True, exist_ok=True)
        for name, payload in produced.items():
            (EXAMPLES / f"{name}.json").write_text(json.dumps(payload, indent=2) + "\n")
        return
    for name, payload in produced.items():
        committed = json.loads((EXAMPLES / f"{name}.json").read_text())
        assert _keys(committed) == _keys(payload), f"{name}.json is stale: HUB_WRITE_EXAMPLES=1 pytest tests/test_hub_examples.py"
