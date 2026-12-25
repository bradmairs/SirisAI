"""What woke you up: wake-ups against the bedroom's temperature, noise and movement in Home Assistant."""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.core.siris import get_siris
from app.core.user_context import set_current_user_id
from app.health import auto_export, woke

SENSORS = {"temperature": ["sensor.t"], "noise": ["sensor.n"], "movement": ["binary_sensor.m"]}


def _night(day: date, wakes: list[tuple[int, int]]) -> dict:
    """Asleep 11pm to 7am; `wakes` are (minutes after 11pm, minutes awake)."""
    start = datetime(day.year, day.month, day.day, 23, tzinfo=UTC) - timedelta(days=1)
    return {"start": start.isoformat(), "end": (start + timedelta(hours=8)).isoformat(), "read": None,
            "wakes": [{"at": (start + timedelta(minutes=m)).isoformat(), "minutes": n} for m, n in wakes]}


def _history(day: date, temp: float, noises: list[int], moves: list[int]) -> dict:
    start = datetime(day.year, day.month, day.day, 23, tzinfo=UTC) - timedelta(days=1)
    at = lambda m: start + timedelta(minutes=m)  # noqa: E731
    return {"sensor.t": [(at(-5), str(temp)), (at(60), "unavailable")],
            "sensor.n": sorted([(at(m), "30") for m in range(0, 480, 10)] + [(at(m), "55") for m in noises]),
            "binary_sensor.m": [(at(-5), "off")] + [p for m in moves for p in ((at(m), "on"), (at(m + 1), "off"))]}


def test_a_night_is_read_against_its_wake_ups() -> None:
    day = date(2026, 12, 20)
    night = _night(day, [(120, 10), (300, 30)])
    # A noise 2 minutes before the first; for the second the movement is after waking, so it's you.
    got = woke.read_night(night, SENSORS, _history(day, 23.4, [118], [302]))
    assert got["temperature"] == {"mean": 23.4, "at": [23.4, 23.4]}
    assert got["noise"]["before"] == [True, False] and got["noise"]["busy"] == 0 and got["noise"]["asleep"] > 60
    assert got["movement"]["before"] == [False, False]
    assert woke.read_night(night, SENSORS, {}) is None
    assert "movement" not in woke.read_night(night, SENSORS, {"sensor.t": [(datetime(2026, 12, 19, 22, tzinfo=UTC), "20")], "binary_sensor.m": [(datetime(2026, 12, 19, 22, tzinfo=UTC), "unavailable")]})


def _nights(broken: int, whole: int, hot_broken: int, hot_whole: int, noise: bool = False, busy: int = 0) -> dict:
    out = {}
    for i in range(broken + whole):
        day = date(2026, 12, 24) - timedelta(days=i)
        is_broken = i < broken
        n = _night(day, [(200, 10)] if is_broken else [])
        temp = 24.0 if (i < hot_broken if is_broken else i - broken < hot_whole) else 19.0
        n["read"] = {"temperature": {"mean": temp, "at": [temp] if is_broken else []}, "noise": {"before": [noise] if is_broken else [], "asleep": 80, "busy": busy}}
        out[day.isoformat()] = n
    return out


def test_it_compares_with_unbroken_nights_and_the_rest_of_the_night() -> None:
    today = date(2026, 12, 25)
    hot = woke.summary({"nights": _nights(7, 6, 5, 1)}, today)
    first = hot["causes"][0]
    assert first["likely"] and first["title"] == "Too warm"
    assert first["text"] == "On 5 of your last 7 broken nights, the room was over 22° when you woke. On unbroken nights it was 1 of 6."
    assert hot["text"] == "Most likely: too warm." and hot["recent"][0]["wakes"][0]["temperature"] == 24.0
    # Just as warm on the nights you slept through: not the cause.
    assert not woke.summary({"nights": _nights(7, 6, 5, 5)}, today)["causes"][0]["likely"]
    loud = {c["kind"]: c for c in woke.summary({"nights": _nights(5, 5, 0, 0, noise=True, busy=8)}, today)["causes"]}
    assert loud["noise"]["likely"] and "It happens in 1 in 10 five-minute stretches" in loud["noise"]["text"]
    # Always noisy: a noise before each wake-up says nothing.
    assert not {c["kind"]: c for c in woke.summary({"nights": _nights(5, 5, 0, 0, noise=True, busy=70)}, today)["causes"]}["noise"]["likely"]
    assert woke.summary({"nights": _nights(2, 1, 2, 0)}, today)["text"].startswith("Still learning")
    assert woke.summary({"nights": {}}, today)["causes"] == []


class Home:
    def __init__(self) -> None:
        self.asked: list[list[str]] = []

    def list_states(self, domain: str | None = None) -> list[dict]:
        def s(eid: str, name: str, **attrs: str) -> dict:
            return {"entity_id": eid, "state": "1", "attributes": {"friendly_name": name, **attrs}}
        return [s("sensor.lounge_temp", "Lounge", device_class="temperature"), s("sensor.guest_bedroom_temp", "Guest bedroom", device_class="temperature"),
                s("sensor.bedroom_plug_temp", "Bedroom plug", device_class="temperature"), s("sensor.bedroom_temp", "Bedroom", device_class="temperature"),
                s("sensor.bedroom_sound", "Bedroom sound", unit_of_measurement="dBA"), s("sensor.bedroom_wifi", "Bedroom wifi", unit_of_measurement="dBm"),
                s("binary_sensor.bedroom_motion", "Bedroom motion", device_class="motion"), s("light.bedroom", "Bedroom light")]

    def get_history_many(self, ids: list[str], start: datetime, end: datetime | None = None) -> dict:
        self.asked.append(ids)
        return {"sensor.bedroom_temp": [(start, "23.0")]}


@pytest.fixture
def home(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    siris, ha = get_siris(), Home()
    monkeypatch.setattr(siris, "_home_assistant_client", ha, raising=False)
    monkeypatch.setattr(siris.settings, "timezone", "Australia/Melbourne")
    set_current_user_id("woke-user")
    siris.state.delete(woke._key())
    yield siris, ha
    siris.state.delete(woke._key())
    set_current_user_id("default")


def _sent(day: date, offset: str = "") -> dict:
    """A night a stage at a time, as the iPhone app sends it: awake 2:00 to 2:20."""
    before = day - timedelta(days=1)
    offset = offset or datetime(day.year, day.month, day.day, 2, tzinfo=ZoneInfo("Australia/Melbourne")).strftime("%z")
    rows = [(f"{before} 23:00:00", f"{day} 02:00:00", "Core"), (f"{day} 02:00:00", f"{day} 02:20:00", "Awake"), (f"{day} 02:20:00", f"{day} 06:30:00", "Deep")]
    return {"data": {"metrics": [{"name": "sleep_analysis", "units": "hr", "data": [
        {"startDate": f"{a} {offset}", "endDate": f"{b} {offset}", "value": v} for a, b, v in rows]}]}}


def test_the_whole_way_from_the_phone_to_the_card(client: TestClient, home) -> None:
    siris, ha = home
    h = {"X-Siris-User": "woke-user"}
    day = datetime.now(UTC).date() - timedelta(days=1)
    wakes = auto_export.parse(_sent(day))["wakes"][day.isoformat()]["wakes"]
    assert [w["minutes"] for w in wakes] == [20] and wakes[0]["at"].startswith(f"{day}T02:00")
    assert client.post("/siris/health/metrics", json=_sent(day), headers={**h, "X-Health-Source": "sirisos"}).status_code == 200
    got = client.get("/siris/hub/v1/health/woke", headers=h).json()
    assert got["available"] and not got["chosen"]
    assert got["sensors"] == {"temperature": ["sensor.bedroom_temp"], "noise": ["sensor.bedroom_sound"], "movement": ["binary_sensor.bedroom_motion"]}
    assert got["read"] == 1 and got["recent"][0]["wakes"][0]["temperature"] == 23.0 and got["recent"][0]["wakes"][0]["noise"] is None
    # Read once: opening it again, or the same night sent again, doesn't ask Home Assistant for it.
    client.get("/siris/hub/v1/health/woke", headers=h)
    client.post("/siris/health/metrics", json=_sent(day), headers={**h, "X-Health-Source": "sirisos"})
    client.get("/siris/hub/v1/health/woke", headers=h)
    assert len(ha.asked) == 1
    put = client.put("/siris/hub/v1/health/woke/sensors", json={"temperature": ["sensor.lounge_temp"]}, headers=h).json()
    assert put["chosen"] and put["sensors"] == {"temperature": ["sensor.lounge_temp"], "noise": [], "movement": []} and len(ha.asked) == 2
    assert client.put("/siris/hub/v1/health/woke/sensors", json={"noise": ["light.bedroom"]}, headers=h).status_code == 422


def test_without_home_assistant_it_says_so(client: TestClient, home, monkeypatch: pytest.MonkeyPatch) -> None:
    siris, _ = home
    monkeypatch.setattr(siris, "_home_assistant_client", None)
    got = client.get("/siris/hub/v1/health/woke", headers={"X-Siris-User": "woke-user"}).json()
    assert not got["available"] and got["choices"] is None and got["text"].startswith("Nothing read yet")
    assert woke.morning(siris) == {"nights": 0}


def test_an_old_night_is_kept_without_asking(home) -> None:
    siris, ha = home
    day = datetime.now(UTC).date() - timedelta(days=30)
    night = {k: v for k, v in _night(day, [(100, 10)]).items() if k != "read"}
    home = ZoneInfo("Australia/Melbourne")
    night["start"] = datetime.fromisoformat(night["start"]).astimezone(home).isoformat()
    assert woke.keep(siris, {day.isoformat(): night}) == 1 and woke.keep(siris, {day.isoformat(): night}) == 0
    assert woke.refresh(siris) == 0 and ha.asked == []


def test_a_night_in_another_time_zone_isnt_this_bedroom(home) -> None:
    siris, _ = home
    day = datetime.now(UTC).date() - timedelta(days=1)
    assert woke.keep(siris, auto_export.parse(_sent(day, "+0900"))["wakes"]) == 0
    assert woke.keep(siris, auto_export.parse(_sent(day))["wakes"]) == 1


def test_a_rare_thing_is_weighed_over_the_year(home) -> None:
    from app.health import overview, sleep_factors

    siris, _ = home
    today = overview.today(siris)
    days = {(today - timedelta(days=i)).isoformat(): {"sleep_hours": 7.5, "alcohol_drinks": 0.0} for i in range(200)}
    for i in (60, 90, 120, 150):  # a drink, then a short night
        days[(today - timedelta(days=i)).isoformat()]["alcohol_drinks"] = 3.0
        days[(today - timedelta(days=i - 1)).isoformat()]["sleep_hours"] = 6.0
    siris.health.record_days(days, source="sirisos")
    got = sleep_factors.find(siris, today)
    drink = next(f for f in got["factors"] if f["tag"] == "alcohol")
    assert drink["days"] == 365 and drink["text"].endswith("over 4 evenings in the last year") and "last year, not proof" in got["text"]
