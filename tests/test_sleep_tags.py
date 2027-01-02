"""4.63: yesterday's tags (ticked from Apple Health where it knows, yours win) and what SirisAI learns from How rested."""

from datetime import date, timedelta

import pytest

from fastapi.testclient import TestClient

from app.core.siris import get_siris
from app.core.user_context import set_current_user_id
from app.health import auto_export, overview, rested_learning, sleep_factors, sleep_tags

H = {"X-Siris-User": "tags-user"}


def test_tags_are_ticked_from_apple_health_and_yours_win(client: TestClient) -> None:
    siris = get_siris()
    day = date.today() - timedelta(days=1)
    set_current_user_id("tags-user")
    try:
        siris.health.record({"caffeine_late_mg": 95.0, "water_ml": 2400.0, "alcohol_drinks": 0.0, "dietary_kcal_late": 120.0},
                            day.isoformat(), source="sirisos")
    finally:
        set_current_user_id("default")
    got = client.get(f"/siris/hub/v1/health/tags?date={day.isoformat()}", headers=H).json()
    tags = {t["key"]: t for t in got["tags"]}
    assert tags["late_caffeine"] == {"key": "late_caffeine", "label": "Late caffeine", "on": True, "source": "apple_health", "front": True, "auto": True, "night": False}
    assert tags["enough_water"]["on"] and not tags["alcohol"]["on"] and tags["alcohol"]["source"] == "apple_health"
    assert not tags["late_meal"]["on"] and tags["late_screen"]["source"] is None
    put = client.put("/siris/hub/v1/health/tags", json={"date": day.isoformat(), "tags": {"late_caffeine": False, "late_screen": True}}, headers=H).json()
    tags = {t["key"]: t for t in put["tags"]}
    assert tags["late_caffeine"] == {"key": "late_caffeine", "label": "Late caffeine", "on": False, "source": "you", "front": True, "auto": True, "night": False}
    assert tags["late_screen"]["on"] and tags["late_screen"]["source"] == "you"
    assert client.put("/siris/hub/v1/health/tags", json={"tags": {"nonsense": True}}, headers=H).status_code == 422


def test_a_tag_is_yours_then_apple_healths_for_sleep_factors() -> None:
    assert sleep_tags.value("late_caffeine", {"caffeine_late_mg": 80.0}, False) is True
    assert sleep_tags.value("late_caffeine", {"caffeine_late_mg": 80.0, "tag_late_caffeine": 0.0}, False) is False
    assert sleep_tags.value("late_workout", {}, True) is True and sleep_tags.value("late_workout", {}, False) is None
    assert sleep_tags.value("stressed", {}, False) is None


def test_it_learns_how_the_scores_line_up_with_how_rested_you_feel() -> None:
    on = date(2026, 12, 21)
    days, ready = {}, {}
    for i in range(20):
        d = (on - timedelta(days=i)).isoformat()
        rested = 5 if i % 4 == 0 else 4 if i % 4 == 1 else 2 if i % 4 == 2 else 1
        days[d] = {"rested": float(rested), "sleep_hours": 7.8 if rested >= 4 else 6.4}
        ready[d] = 80.0 if rested >= 4 else 60.0 + (i % 3)
    out = rested_learning.learn(days, ready, 7.5)
    assert out["mornings"] == 20 and out["rested_sleep_h"] == 7.8 and out["tired_sleep_h"] == 6.4
    assert out["rested_readiness"] == 80 and out["tired_readiness"] in (60, 61)
    assert out["readiness_match"] > 0.8 and out["sleep_match"] > 0.8
    assert out["suggested_target_h"] == 7.75
    assert "You felt rested after about 7 h 48 of sleep, and tired after 6 h 24." in out["text"]
    assert "7.75 h looks closer to what you need" in out["text"]
    few = rested_learning.learn({k: v for k, v in list(days.items())[:3]}, ready, 7.5)
    assert few["text"].endswith("5 more mornings to go.")


# -- 4.72: a list that looks after itself ---------------------------------------------------------------------------


@pytest.fixture
def siris(client: TestClient, request: pytest.FixtureRequest):
    s = get_siris()
    set_current_user_id(f"tags-{request.node.name}"[:60])
    s.state.delete(sleep_tags._key())
    yield s
    set_current_user_id("default")


def _days(siris, n: int, metrics: dict[str, float], start: int = 1) -> None:
    today = overview.today(siris)
    siris.health.record_days({(today - timedelta(days=i)).isoformat(): dict(metrics) for i in range(start, start + n)}, source="sirisos")


def test_the_list_starts_with_what_apple_health_fills_in_and_shows_ten(siris) -> None:
    today = overview.today(siris)
    _days(siris, 10, {"daylight_minutes": 5.0, "active_energy_kcal": 600.0, "nap_hours": 0.0})
    page = sleep_tags.page(siris, today - timedelta(days=1))
    keys = [t["key"] for t in page["tags"]]
    assert set(sleep_tags.START) <= set(keys) and {"little_daylight", "hard_day"} <= set(keys)
    assert "mindful" not in keys and "low_mood" not in keys  # nothing sent for them, so they'd only be in the way
    evening = [t for t in page["tags"] if not t["night"] and t["key"] not in sleep_tags.ASKED]
    assert sum(t["front"] for t in evening) == 10 and len(evening) == 12
    assert [t["key"] for t in page["tags"] if t["night"] and t["front"] and t["key"] not in sleep_tags.ASKED] == sleep_tags.NIGHT_START  # last night's show as well
    assert keys[0] in ("little_daylight", "hard_day")  # ticked most
    assert next(t for t in page["tags"] if t["key"] == "little_daylight") == {
        "key": "little_daylight", "label": "Little daylight", "on": True, "source": "apple_health", "front": True, "auto": True, "night": False}
    assert page["suggest"] is None and page["removed"] == []


def test_what_you_never_tap_goes_and_one_is_offered_instead(siris) -> None:
    today = overview.today(siris)
    _days(siris, 30, {"rested": 4.0, "steps": 11000.0, "caffeine_late_mg": 90.0})
    siris.health.record({"tag_stressed": 1.0}, (today - timedelta(days=3)).isoformat(), source="sirisos")
    first = sleep_tags.the_list(siris)
    assert first["active"] and not first["removed"]  # nothing goes on the first look: each gets its 21 mornings
    siris.state.set(sleep_tags._key(), {**first, "reviewed": (today - timedelta(days=8)).isoformat(),
                                        "since": {k: (today - timedelta(days=29)).isoformat() for k in first["active"]}})
    page = sleep_tags.page(siris, today - timedelta(days=1))
    keys = [t["key"] for t in page["tags"]]
    assert {"stressed", "late_caffeine"} <= set(keys)  # tapped, and ticked by Apple Health
    assert "travel" not in keys and "travel" in {r["key"] for r in page["removed"]}
    assert len(keys) == sleep_tags.KEEP_AT_LEAST
    assert page["suggest"] == {"key": "steps_10k", "label": "10,000 steps", "auto": True}  # it fills itself in
    # Turned down: never offered again. The next one takes its place.
    sleep_tags.change_list(siris, "steps_10k", "decline")
    assert sleep_tags.page(siris, today)["suggest"]["key"] == "wind_down"
    # One that went can come back, with its 21 mornings again.
    sleep_tags.change_list(siris, "travel", "add")
    page = sleep_tags.page(siris, today)
    assert page["tags"][0]["key"] == "travel" and "travel" not in {r["key"] for r in page["removed"]}
    assert sleep_tags.the_list(siris)["since"]["travel"] == today.isoformat()
    with pytest.raises(ValueError):
        sleep_tags.change_list(siris, "nonsense", "add")


def test_weeks_away_do_not_count_against_a_tag(siris) -> None:
    today = overview.today(siris)
    _days(siris, 10, {"rested": 4.0})  # 10 mornings used, in 60 days
    first = sleep_tags.the_list(siris)
    siris.state.set(sleep_tags._key(), {**first, "reviewed": (today - timedelta(days=8)).isoformat(),
                                        "since": {k: (today - timedelta(days=60)).isoformat() for k in first["active"]}})
    assert not sleep_tags.the_list(siris)["removed"]


def test_the_list_over_the_hub(client: TestClient) -> None:
    h = {"X-Siris-User": "tags-hub-list"}
    got = client.put("/siris/hub/v1/health/tags/list", json={"key": "worked_late", "action": "add"}, headers=h).json()
    assert got["tags"][0]["key"] == "worked_late" and got["tags"][0]["front"]
    assert client.put("/siris/hub/v1/health/tags/list", json={"key": "nonsense", "action": "add"}, headers=h).status_code == 422
    assert client.put("/siris/hub/v1/health/tags/list", json={"key": "nap", "action": "eat"}, headers=h).status_code == 422
    # Someone else's list is their own.
    assert "worked_late" not in {t["key"] for t in client.get("/siris/hub/v1/health/tags", headers={"X-Siris-User": "tags-hub-other"}).json()["tags"]}


def _sleep(*spans: tuple[str, str]) -> dict[str, dict]:
    data = [{"startDate": f"{a}:00 +1100", "endDate": f"{b}:00 +1100", "value": "Asleep"} for a, b in spans]
    return auto_export.parse({"data": {"metrics": [{"name": "sleep_analysis", "units": "hr", "data": data}]}})["metrics"]


def test_a_nap_comes_from_apple_health_and_is_not_added_to_the_night() -> None:
    night = ("2026-12-01 23:00", "2026-12-02 06:00")
    with_nap = _sleep(night, ("2026-12-02 14:00", "2026-12-02 14:30"))["2026-12-02"]
    assert with_nap["nap_hours"] == 0.5 and with_nap["sleep_hours"] == 7.0
    assert sleep_tags.value("nap", with_nap, False) is True
    without = _sleep(night)["2026-12-02"]
    assert without["nap_hours"] == 0 and sleep_tags.value("nap", without, False) is False
    # Back to sleep at 5am, or five minutes on the couch, isn't a nap.
    assert _sleep(("2026-12-01 21:30", "2026-12-02 02:30"), ("2026-12-02 05:00", "2026-12-02 06:30"))["2026-12-02"]["nap_hours"] == 0
    assert _sleep(night, ("2026-12-02 14:00", "2026-12-02 14:05"))["2026-12-02"]["nap_hours"] == 0
    # Summarised a sleep at a time, as Health Auto Export can send it.
    data = [{"date": "2026-12-02 00:00:00 +1100", "sleepStart": "2026-12-01 23:00:00 +1100", "sleepEnd": "2026-12-02 06:00:00 +1100", "totalSleep": 6.8},
            {"date": "2026-12-02 00:00:00 +1100", "sleepStart": "2026-12-02 13:00:00 +1100", "sleepEnd": "2026-12-02 14:00:00 +1100", "totalSleep": 0.8}]
    m = auto_export.parse({"data": {"metrics": [{"name": "sleep_analysis", "units": "hr", "data": data}]}})["metrics"]["2026-12-02"]
    assert m["nap_hours"] == 0.8 and m["sleep_hours"] == 6.8


def test_evenings_without_a_late_workout_are_known_so_late_workouts_are_weighed(siris) -> None:
    """Since 4.63 an evening with no workout counted as not known, so there was nothing to compare late workouts with."""
    today = overview.today(siris)
    _days(siris, 24, {"active_energy_kcal": 500.0, "sleep_hours": 7.5}, start=0)
    late = {(today - timedelta(days=i)).isoformat() for i in range(2, 12)}
    siris.health.record_workouts({d: [{"start": f"{d}T19:30:00", "name": "Run", "minutes": 30}] for d in late}, source="sirisos")
    found = sleep_factors.find(siris, today)
    assert "a late workout" in {f["factor"] for f in [*found["factors"], *found["unclear"]]}


# -- 4.82.0: last night's tags ---------------------------------------------------------------------------------


def _stages(*spans: tuple[str, str, str]) -> dict[str, float]:
    data = [{"startDate": f"2026-12-{a}:00 +1100", "endDate": f"2026-12-{b}:00 +1100", "value": v} for a, b, v in spans]
    return auto_export.parse({"data": {"metrics": [{"name": "sleep_analysis", "units": "hr", "data": data}]}})["metrics"]["2026-12-02"]


def test_wake_ups_the_longest_and_falling_asleep_are_read_from_the_stages() -> None:
    m = _stages(("01 22:20", "02 06:30", "In Bed"), ("01 23:00", "02 01:00", "Core"), ("02 01:00", "02 01:03", "Awake"), ("02 01:03", "02 02:00", "Deep"),
                ("02 02:00", "02 03:15", "Awake"), ("02 03:15", "02 05:00", "REM"), ("02 05:00", "02 05:10", "Awake"), ("02 05:10", "02 06:30", "Core"))
    assert m["sleep_wakeups"] == 2  # three minutes isn't a wake-up
    assert m["sleep_awake_longest_h"] == 1.25 and m["sleep_latency_min"] == 40
    slept = _stages(("01 23:00", "02 06:00", "Core"))
    assert slept["sleep_wakeups"] == 0 and slept["sleep_awake_longest_h"] == 0 and "sleep_latency_min" not in slept
    # The iPhone alone, one plain "Asleep": there's no telling, so it isn't called a night slept through.
    assert "sleep_wakeups" not in _stages(("01 23:00", "02 06:00", "Asleep"))


def test_hours_up_in_the_middle_count_though_the_night_is_split_and_a_nap_does_not() -> None:
    # Up 2:30 to 5:00: the night's hours stay the longer part, as My SETSTRA has them.
    m = _stages(("01 21:30", "02 02:30", "Core"), ("02 05:00", "02 06:30", "Core"))
    assert m["sleep_awake_longest_h"] == 2.5 and m["sleep_wakeups"] == 1 and m["sleep_hours"] == 5.0
    # The longer part second, begun after midnight: still up in the night, and not a slow start or a late bedtime.
    m = _stages(("01 22:00", "01 23:50", "Core"), ("01 22:00", "02 07:00", "In Bed"), ("02 02:30", "02 07:00", "Core"))
    assert m["sleep_awake_longest_h"] == 2.67 and "sleep_latency_min" not in m
    m = _stages(("01 23:00", "02 08:00", "Core"), ("02 11:00", "02 11:40", "Core"))
    assert m["sleep_awake_longest_h"] == 0 and m["nap_hours"] == 0.67


def _night(**kw) -> dict[str, object]:
    m, day = kw.pop("m", {}), sleep_tags.Night(**kw)
    night = sleep_tags.Night(m, day.late_min, day.early_min, day.often, day.usual)
    return {k: sleep_tags.value(k, {}, False, None, night) for k in sleep_tags.NIGHT_KEYS if sleep_tags._BY_KEY[k][3]}  # noqa: SLF001


def test_each_night_tag_says_yes_no_or_not_known() -> None:
    assert set(_night().values()) == {None}
    bad = _night(m={"sleep_awake_h": 1.1, "sleep_awake_longest_h": 0.4, "sleep_wakeups": 4.0, "sleep_latency_min": 30.0, "sleep_hours": 6.0,
                    "sleep_core_h": 4.5, "sleep_deep_h": 0.5, "sleep_rem_h": 0.8, "wrist_temperature": 35.6, "breathing_disturbances": 4.0},
                 late_min=75.0, early_min=60.0, usual={"wrist_temperature": 35.0, "breathing_disturbances": 2.0})
    assert set(bad.values()) == {True}
    good = _night(m={"sleep_awake_h": 0.3, "sleep_awake_longest_h": 0.2, "sleep_wakeups": 2.0, "sleep_latency_min": 10.0, "sleep_hours": 7.5,
                     "sleep_core_h": 4.5, "sleep_deep_h": 1.2, "sleep_rem_h": 1.6, "wrist_temperature": 35.1, "breathing_disturbances": 2.0},
                  late_min=-20.0, early_min=10.0, usual={"wrist_temperature": 35.0, "breathing_disturbances": 2.0})
    assert set(good.values()) == {False}
    assert _night(m={"sleep_awake_h": 1.2})["awake_long"] is True  # older nights have only the total
    assert _night(m={"sleep_awake_h": 0.1, "sleep_awake_longest_h": 2.5})["awake_long"] is True
    assert _night(m={"sleep_hours": 7.0})["little_deep"] is None
    yours = sleep_tags.value("awake_long", {"tag_awake_long": 0.0}, False, None, sleep_tags.Night({"sleep_awake_h": 2.0}))
    assert yours is False


def test_late_and_early_are_against_your_usual_times() -> None:
    times = {f"2026-12-{d:02d}": {"start": f"2026-12-{d - 1:02d} 23:{d:02d}:00 +1100", "end": f"2026-12-{d:02d} 06:30:00 +1100"} for d in range(2, 12)}
    times["2026-12-12"] = {"start": "2026-12-12 00:40:00 +1100", "end": "2026-12-12 05:15:00 +1100"}
    night = sleep_tags.nights({}, times)("2026-12-11")
    assert night.late_min > 60 and night.early_min == 75
    assert sleep_tags.nights({}, times)("2026-12-03").late_min is None  # too few nights to have a usual
    split = sleep_tags.nights({"2026-12-12": {"sleep_awake_longest_h": 2.5}}, times)("2026-12-11")
    assert split.late_min is None and split.early_min is None


def test_how_many_wake_ups_are_a_lot_is_learned_from_how_rested_you_felt() -> None:
    def data(limit: int) -> dict[str, dict[str, float]]:
        return {str(i): {"sleep_wakeups": float(i % 7), "rested": 2.0 if i % 7 >= limit else 4.0} for i in range(42)}

    assert sleep_tags.often(data(5)) == 5 and sleep_tags.often(data(2)) == 2
    assert sleep_tags.often({k: {**m, "rested": 3.0} for k, m in data(5).items()}) == sleep_tags.OFTEN  # nothing clear
    assert sleep_tags.often(dict(list(data(5).items())[:6])) == sleep_tags.OFTEN  # too few
    assert sleep_tags.label("woke_often", 5) == "Woke 5+ times"


def test_a_list_you_already_have_gets_last_nights_tags_and_says_why(siris) -> None:
    today = overview.today(siris)
    yesterday = today - timedelta(days=1)
    siris.state.set(sleep_tags._key(), {"active": ["alcohol"], "since": {"alcohol": yesterday.isoformat()}, "removed": {"little_deep": yesterday.isoformat()},
                                        "declined": [], "known": [], "size": 1, "reviewed": today.isoformat()})
    siris.health.record({"sleep_hours": 6.0, "sleep_core_h": 5.5, "sleep_deep_h": 0.2, "sleep_awake_h": 1.4, "sleep_wakeups": 4.0,
                         "sleep_awake_longest_h": 0.75}, today.isoformat(), source="sirisos")
    page = sleep_tags.page(siris, yesterday)
    tags = {t["key"]: t for t in page["tags"]}
    assert set(tags) == {"alcohol", "awake_long", "woke_often", *sleep_tags.ASKED}  # the one taken off stays off
    assert tags["awake_long"]["on"] and tags["woke_often"]["on"] and tags["woke_often"]["label"] == "Woke 3+ times"
    assert page["night"] == "Woke 4 times for 5 minutes or more, the longest 45 min. Awake for 1 h 24 min in all."
    sleep_tags.save(siris, yesterday, {"awake_long": False})
    mine = next(t for t in sleep_tags.for_day(siris, yesterday) if t["key"] == "awake_long")
    assert mine["on"] is False and mine["source"] == "you"
    assert sleep_tags.night_text(siris, today - timedelta(days=5)) is None


def test_broken_nights_are_weighed_by_how_rested_you_felt(siris) -> None:
    today = overview.today(siris)
    for i in range(30):
        broken = i % 3 == 0
        siris.health.record({"sleep_hours": 7.0, "sleep_awake_h": 1.5 if broken else 0.2, "sleep_wakeups": 5.0 if broken else 1.0,
                             "sleep_awake_longest_h": 1.0 if broken else 0.1, "rested": 2.0 if broken else 4.0},
                            (today - timedelta(days=i)).isoformat(), source="sirisos")
    found = sleep_factors.find(siris, today)
    long = next(f for f in found["factors"] if f["tag"] == "awake_long")
    assert long["night"] and long["costs"] and long["rested_diff"] == -40
    assert long["text"].startswith("On nights you were awake for over an hour, you felt 40% less rested") and long["text"].endswith("over 10 nights")
    assert "slept" not in long["text"]  # the same hours either way
    assert sum(f["night"] for f in found["clearest"]) == 1


# -- 4.93.0: the ten asked for by name -----------------------------------------------------------------------------

def test_the_ten_asked_for_show_at_once_and_get_their_mornings(siris) -> None:
    today = overview.today(siris)
    kept = {"active": sleep_tags.START, "since": {k: (today - timedelta(days=90)).isoformat() for k in sleep_tags.START}, "removed": {}, "declined": [], "known": [],
            "size": 10, "often": 3, "reviewed": today.isoformat()}   # looked over today: they don't wait a week
    siris.state.set(sleep_tags._key(), kept)
    shown = {t["key"]: t for t in sleep_tags.page(siris, today - timedelta(days=1))["tags"]}
    assert len(sleep_tags.ASKED) == 12 and all(shown[k]["front"] for k in sleep_tags.ASKED)
    assert {k for k in sleep_tags.ASKED if shown[k]["night"]} == {"little_rem", "running_warm", "disturbed_breathing", "busy_mind", "blocked_nose", "disturbed", "woke_headache"}

    def later(days: int) -> set[str]:   # each morning rated, and only busy mind ever tapped
        on = today + timedelta(days=days)
        data = {(on - timedelta(days=i)).isoformat(): {"rested": 3.0, "tag_busy_mind": 1.0} for i in range(days + 1)}
        return set(sleep_tags._review(sleep_tags.the_list(siris, today), data, set(), on)["active"]) & set(sleep_tags.ASKED)

    assert later(20) == set(sleep_tags.ASKED) and later(22) == {"busy_mind"}
    # One you take off, or that goes, doesn't come back by itself.
    kept = sleep_tags.the_list(siris, today)
    gone = sleep_tags._review({**kept, "active": ["busy_mind"], "removed": {k: today.isoformat() for k in sleep_tags.ASKED[:5]}, "declined": sleep_tags.ASKED[6:]}, {}, set(), today)
    assert set(gone["active"]) & set(sleep_tags.ASKED) == {"busy_mind"}


def test_than_usual_is_against_your_own_days(siris) -> None:
    today = overview.today(siris)
    yesterday = today - timedelta(days=1)
    _days(siris, 20, {"steps": 8000.0, "wrist_temperature": 35.0, "breathing_disturbances": 2.0, "sleep_hours": 7.0, "sleep_core_h": 4.5, "sleep_rem_h": 1.5}, start=2)
    siris.health.record({"steps": 3500.0, "noise_evening_db": 74.0}, yesterday.isoformat(), source="sirisos")
    siris.health.record({"wrist_temperature": 35.5, "breathing_disturbances": 3.0, "sleep_hours": 7.0, "sleep_core_h": 5.8, "sleep_rem_h": 0.7}, today.isoformat(), source="sirisos")
    ticked = lambda: {t["key"] for t in sleep_tags.for_day(siris, yesterday) if t["on"]} & set(sleep_tags.ASKED)  # noqa: E731
    assert ticked() == {"barely_moved", "noisy_evening", "running_warm", "disturbed_breathing", "little_rem"}
    siris.health.record({"steps": 4500.0, "noise_evening_db": 60.0}, yesterday.isoformat(), source="sirisos")
    siris.health.record({"wrist_temperature": 35.3, "breathing_disturbances": 2.8, "sleep_rem_h": 1.4}, today.isoformat(), source="sirisos")
    assert ticked() == set()


def test_the_evenings_noise_and_which_night_a_reading_is_for() -> None:
    def at(*rows: tuple[str, float]) -> list[dict[str, object]]:
        return [{"date": f"2026-12-{when}:00 +1100", "qty": v} for when, v in rows]

    got = auto_export.parse({"data": {"metrics": [
        {"name": "environmental_audio_exposure", "units": "dBASPL", "data": at(("01 13:00", 95), ("01 21:10", 60), ("01 22:00", 70), ("01 22:30", 80), ("02 03:00", 35))},
        # One night, sent under the hours it covers: it was mixed into the morning before's.
        {"name": "apple_sleeping_wrist_temperature", "units": "degC", "data": at(("01 03:00", 34.0), ("01 22:00", 36.0), ("02 02:00", 36.0))},
        {"name": "sleeping_breathing_disturbances", "units": "count", "data": at(("01 03:00", 1.0), ("01 23:00", 5.0), ("02 04:00", 5.0))}]}})
    first, second = got["metrics"]["2026-12-01"], got["metrics"]["2026-12-02"]
    assert first["noise_evening_db"] == 77.4 and "noise_evening_db" not in second   # by energy, not (70 + 80) / 2
    assert (first["wrist_temperature"], second["wrist_temperature"]) == (34.0, 36.0) and (first["breathing_disturbances"], second["breathing_disturbances"]) == (1.0, 5.0)
    assert "environmental_audio_exposure" not in got["ignored"]
    by_day = auto_export.parse({"data": {"metrics": [{"name": n, "units": "", "data": at(("01 00:00", 60), ("02 00:00", 62))} for n in ("environmental_audio_exposure", "apple_sleeping_wrist_temperature")]}})
    assert "noise_evening_db" not in by_day["metrics"]["2026-12-01"] and by_day["metrics"]["2026-12-01"]["wrist_temperature"] == 60


# -- 4.105.1: Sleepbuds, and waking with a headache --------------------------------------------------------------------

def test_the_two_new_tags_join_a_list_looked_over_this_week(siris) -> None:
    from app.health import overview

    kept = sleep_tags.the_list(siris)
    new = {"no_sleepbuds", "woke_headache"}
    siris.state.set(sleep_tags._key(), {**kept, "active": [k for k in kept["active"] if k not in new]})  # noqa: SLF001 - a list from 4.105.0
    shown = {t["key"]: t for t in sleep_tags.for_day(siris, overview.today(siris) - timedelta(days=1))}
    assert [(shown[k]["label"], shown[k]["front"], shown[k]["night"], shown[k]["on"]) for k in ("no_sleepbuds", "woke_headache")] == [
        ("No sleepbuds", True, False, False), ("Woke with headache", True, True, False)]


@pytest.mark.parametrize(("said", "key"), [
    ("I woke up with a headache", "woke_headache"), ("I woke with a headache this morning", "woke_headache"), ("tag last night as woke with headache", "woke_headache"),
    ("I had a headache yesterday", None), ("I woke up with a great idea", None)])
def test_they_can_be_said(siris, said: str, key: str | None) -> None:
    from app.cortex import quick

    plan = quick.plan(siris, said)
    assert (plan.arguments["tag"] if plan is not None and plan.tool == "health_sleep_tag" else None) == key


# -- 4.121.1: "No sleepbuds", for the nights without them --------------------------------------------------------

@pytest.mark.parametrize(("said", "on", "today"), [
    ("I didn't wear my Sleepbuds last night", True, False), ("I did not use my sleep buds last night", True, False), ("I forgot my sleepbuds last night", True, False),
    ("I forgot to put in my sleepbuds", True, False), ("no sleepbuds last night", True, False), ("I slept without my Sleepbuds last night", True, False),
    ("I didn't have my sleepbuds in last night", True, False), ("tag last night as no sleepbuds", True, False), ("tag last night as without sleepbuds", True, False), ("I'm not wearing my sleepbuds tonight", True, True), ("I'm going to bed without my sleepbuds tonight", True, True), ("I'm wearing my sleepbuds tonight", False, True),
    ("I wore my Sleepbuds last night", False, False), ("I used sleep buds last night", False, False), ("I slept with my Sleepbuds in last night", False, False), ("tag last night with sleepbuds", False, False)])
def test_with_and_without_sleepbuds_said(siris, said: str, on: bool, today: bool) -> None:
    from app.cortex import quick

    plan = quick.plan(siris, said)
    assert plan is not None and plan.tool == "health_sleep_tag" and plan.arguments["tag"] == "no_sleepbuds", plan
    assert plan.arguments.get("on", True) is on and plan.arguments.get("today", False) is today
    assert ("no sleepbuds" in plan.reply.lower()) is on


@pytest.mark.parametrize("said", ["where are my sleepbuds", "remind me to charge my sleepbuds", "did I wear my sleepbuds last night", "should I use my sleepbuds tonight"])
def test_sleepbuds_in_passing_tag_nothing(siris, said: str) -> None:
    from app.cortex import quick

    assert getattr(quick.plan(siris, said), "tool", None) != "health_sleep_tag"


def test_the_tool_takes_either_way_of_saying_it(siris) -> None:
    from app.health import overview

    evening = (overview.today(siris) - timedelta(days=1)).isoformat()
    for tag, on, kept in (("Sleepbuds", True, 0.0), ("sleepbuds", False, 1.0), ("No sleepbuds", True, 1.0), ("no sleepbuds", False, 0.0)):
        siris.tools.get("health_sleep_tag").run(tag=tag, on=on)
        assert siris.health.days(evening, evening)[evening]["tag_no_sleepbuds"] == kept


def test_nights_tagged_before_the_change_read_the_other_way(siris) -> None:
    from app.health import overview

    today = overview.today(siris)
    wore, without = today - timedelta(days=2), today - timedelta(days=3)
    siris.health.record({"tag_sleepbuds": 1.0}, wore.isoformat())
    siris.health.record({"tag_sleepbuds": 0.0}, without.isoformat())
    kept = sleep_tags.the_list(siris)
    siris.state.set(sleep_tags._key(), {**kept, "active": ["sleepbuds" if k == "no_sleepbuds" else k for k in kept["active"]],  # noqa: SLF001 - a list from 4.121.0
                                        "since": {**{k: d for k, d in kept["since"].items() if k != "no_sleepbuds"}, "sleepbuds": "2026-01-01"}})
    after = sleep_tags.the_list(siris)
    assert "sleepbuds" not in after["active"] and after["active"].count("no_sleepbuds") == 1 and after["since"]["no_sleepbuds"] == today.isoformat() and after["size"] == kept["size"]
    shown = [next(t for t in sleep_tags.for_day(siris, d) if t["key"] == "no_sleepbuds") for d in (wore, without)]
    assert [(t["on"], t["source"]) for t in shown] == [(False, "you"), (True, "you")]
    assert siris.health.days(wore.isoformat(), wore.isoformat())[wore.isoformat()] == {"tag_sleepbuds": 1.0}   # nothing rewritten
    sleep_tags.save(siris, wore, {"sleepbuds": True})   # a page still open from before
    assert sleep_tags.yours("no_sleepbuds", siris.health.days(wore.isoformat(), wore.isoformat())[wore.isoformat()]) == 0.0


def test_a_night_left_alone_counts_as_with_them_only_since_the_change(siris) -> None:
    kept = {"active": ["no_sleepbuds", "nap"], "since": {"no_sleepbuds": "2026-12-28", "nap": "2026-12-01"}, "known": ["nap"]}
    assert sleep_tags.left_alone(kept, "no_sleepbuds", "2026-12-27", {"tag_nap": 1.0}, True) is None
    assert sleep_tags.left_alone(kept, "no_sleepbuds", "2026-12-28", {"tag_nap": 1.0}, False) is False
    assert sleep_tags.left_alone(kept, "no_sleepbuds", "2026-12-28", {}, True) is False
    assert sleep_tags.left_alone(kept, "no_sleepbuds", "2026-12-28", {}, False) is None   # a morning you didn't look
    assert sleep_tags.left_alone(kept, "nap", "2026-12-28", {}, True) is None   # Apple Health sends naps: nothing from it isn't "no"
    assert sleep_tags.left_alone({**kept, "known": []}, "nap", "2026-12-28", {}, True) is False


@pytest.mark.parametrize("since_days", [40, 0])
def test_nights_without_sleepbuds_are_weighed(siris, since_days: int) -> None:
    from app.health import overview, sleep_factors

    today = overview.today(siris)
    for i in range(1, 25):
        without = i % 4 == 0
        if without:
            siris.health.record({"tag_no_sleepbuds": 1.0}, (today - timedelta(days=i)).isoformat())
        siris.health.record({"sleep_hours": 7.0 if without else 8.0, "rested": 4.0}, (today - timedelta(days=i - 1)).isoformat())
    kept = sleep_tags.the_list(siris)
    siris.state.set(sleep_tags._key(), {**kept, "since": {**kept["since"], "no_sleepbuds": (today - timedelta(days=since_days)).isoformat()}})  # noqa: SLF001
    found = [f for f in sleep_factors.find(siris)["factors"] if f["tag"] == "no_sleepbuds"]
    if not since_days:
        assert found == []   # untagged nights from before say nothing
    else:
        assert found[0]["sleep_diff_h"] == -1.0 and found[0]["text"].startswith("After going to bed without Sleepbuds")


# -- NEXT_VERSION: meditation from Apple Health -------------------------------------------------------------------


def _mindful(siris, day: date) -> dict:
    return next(t for t in sleep_tags.page(siris, day)["tags"] if t["key"] == "mindful")


def test_a_short_meditation_ticks_the_tag_and_joins_a_list_already_kept(siris) -> None:
    today = overview.today(siris)
    yesterday = today - timedelta(days=1)
    assert "mindful" not in sleep_tags.the_list(siris)["active"]   # kept, and looked over today
    sent = auto_export.parse({"data": {"metrics": [{"name": "mindful_minutes", "units": "min", "data": [
        {"date": f"{yesterday.isoformat()} 20:00:00 +0000", "qty": 1.5}]}]}})["metrics"]
    assert sent == {yesterday.isoformat(): {"mindful_minutes": 1.5}}
    siris.health.record_days(sent, source="sirisos")
    tag = _mindful(siris, yesterday)
    assert tag["on"] and tag["source"] == "apple_health" and tag["front"]
    sleep_tags.save(siris, yesterday, {"mindful": False})
    assert (_mindful(siris, yesterday)["on"], _mindful(siris, yesterday)["source"]) == (False, "you")
    assert sleep_tags.value("mindful", {"mindful_minutes": 1.0}, False) is True
    assert sleep_tags.value("mindful", {"mindful_minutes": 0.5}, False) is False


def test_meditation_brings_back_a_tag_that_went_but_not_one_turned_down(siris) -> None:
    today = overview.today(siris)
    _days(siris, 3, {"mindful_minutes": 3.0})
    kept = sleep_tags.the_list(siris)
    off = {**kept, "active": [k for k in kept["active"] if k != "mindful"]}
    siris.state.set(sleep_tags._key(), {**off, "removed": {"mindful": today.isoformat()}})
    back = sleep_tags.the_list(siris)
    assert back["active"][0] == "mindful" and not back["removed"] and back["size"] == kept["size"]
    siris.state.set(sleep_tags._key(), {**off, "declined": ["mindful"]})
    assert "mindful" not in sleep_tags.the_list(siris)["active"]


def test_sleep_factors_compare_meditation_with_days_that_had_none(siris) -> None:
    today = overview.today(siris)
    siris.health.record_days({(today - timedelta(days=i)).isoformat(): {
        "active_energy_kcal": 500.0, "sleep_hours": 8.0 if i % 2 else 6.5 + i % 4 / 20, **({} if i % 2 else {"mindful_minutes": 2.0})} for i in range(0, 25)}, source="sirisos")
    found = sleep_factors.find(siris, today)
    [mine] = [f for f in [*found["factors"], *found["unclear"]] if f["tag"] == "mindful"]
    assert mine["evenings"] >= 10 and mine["others"] >= 10 and mine["sleep_diff_h"] > 1
