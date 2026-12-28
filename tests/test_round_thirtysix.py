"""NEXT_VERSION: the things SirisAI learns by itself, against a Home Assistant that answers like the real one."""

import asyncio
import random
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.anticipation import habits
from app.core import daily_jobs, scheduler
from app.core.config import Settings
from app.core.siris import SirisAI
from app.cortex import instant, learned, quick
from app.health import insights, rested_learning
from app.household import device_costs, energy, energy_days
from app.learning import learners, observe
from app.plugins.base import ConfirmationRequired
from tests.real_ha import RealHA, state

ZONE = ZoneInfo("Australia/Melbourne")
NOW = datetime(2026, 11, 30, 8, 0, tzinfo=ZONE).astimezone(UTC)   # a Monday
TODAY = date(2026, 11, 30)


def _at(back: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, 30, hour, minute, tzinfo=ZONE) - timedelta(days=back)


def _siris(ha: RealHA | None, **settings: Any) -> SirisAI:
    siris = SirisAI(settings=Settings(timezone="Australia/Melbourne", home_assistant_base_url="http://ha", home_assistant_token="t", **settings))
    siris._home_assistant_client = ha.client() if ha else None
    if ha is not None:
        siris.tools.get("home_assistant_create_automation")._client = siris._home_assistant_client  # type: ignore[union-attr]
    return siris


@pytest.fixture(autouse=True)
def _reset(client: Any) -> Any:
    def clear() -> None:
        store = SirisAI(settings=Settings()).state
        for key in (habits.STATE_KEY, habits.LOOKED_KEY, habits.SEEN_KEY, energy_days.KEY, scheduler.LAST_RAN_KEY, learners.SINCE_KEY, learned.LISTED_KEY, f"{insights.HOUSE_KEY}:default", insights.INSIGHTS_KEY):
            store.delete(key)
    clear()
    yield
    clear()


# ---- what Home Assistant is asked for ----

def test_everything_since_is_asked_for_not_one_day() -> None:
    ha = RealHA(NOW, [state("light.hall")])
    for back in range(1, 10):
        ha.add("light.hall", _at(back, 18), "on")
    client = ha.client()
    since = NOW - timedelta(days=9, hours=23)
    assert len(client.get_logbook(since=since)) == 9 and len(client.get_history_many(["light.hall"], since)["light.hall"]) == 9
    client.get_history("light.hall", hours=100)
    assert all("end_time" in r.url.params for r in ha.asked)


# ---- habits ----

def _house() -> RealHA:
    ha = RealHA(NOW, [state("light.kitchen"), state("light.lounge", name="Lounge Lamp"), state("light.hall"), state("switch.kettle"), state("light.bed"),
                      state("light.porch"), state("light.toilet"), state("light.all", entity_id=["light.kitchen", "light.lounge"])], keep_days=10)
    rng = random.Random(3)
    for back in range(1, 15):
        day = _at(back, 0)
        wobble = rng.randint(-8, 8)
        for i, lamp in enumerate(("light.kitchen", "light.lounge")):   # off together at half past ten
            ha.add(lamp, _at(back, 18, 5 * (back % 7)), "on")
            ha.add(lamp, _at(back, 22, 30 + wobble + i), "off")
        if day.weekday() < 5:
            ha.add("switch.kettle", _at(back, 6, 40 + wobble), "on", context_user_id="u")
        ha.add("light.porch", _at(back, 20), "on", context_event_type="automation_triggered", context_domain="automation")
        ha.add("light.porch", _at(back, 20, 5), "on")   # and by hand as well, now and then: it's automated already
        for _ in range(25):   # all day long
            ha.add("light.toilet", _at(back, rng.randint(6, 22), rng.randint(0, 59)), rng.choice(["on", "off"]))
        ha.add("light.hall", _at(back, 9), "on")
        ha.add("light.hall", _at(back, 3, 10), "unavailable")   # drops off the network each night, and comes back as it was
        ha.add("light.hall", _at(back, 3, 12), "on")
    return ha


def test_habits_are_found_from_ten_days_of_a_real_house() -> None:
    ha = _house()
    siris = _siris(ha)
    found = habits.refresh(siris, NOW, most=None)
    said = {h["description"] for h in found}
    looked = siris.state.get(habits.LOOKED_KEY)
    assert looked["days"] == 9 and looked["changes"] > 100   # ten days back from the morning is nine whole ones
    assert any(s.startswith("You turn off Kitchen and Lounge Lamp around 22:") and s.endswith("every day (9 of 9).") for s in said), said
    assert any(s.startswith("You turn on Kettle around 06:") and s.endswith("on weekdays (5 of 5).") for s in said), said
    assert not any("Toilet" in s or "Porch" in s or "around 03:" in s for s in said), said
    off = next(h for h in found if h["state"] == "off")
    assert off["automation"]["action"] == [{"service": "light.turn_off", "target": {"entity_id": ["light.kitchen", "light.lounge"]}}] and off["automation"]["condition"] == []
    assert habits.refresh(siris, NOW, most=None) == []


def test_four_weeks_are_kept_so_a_miss_or_two_is_fine() -> None:
    ha = RealHA(NOW, [state("light.desk")])
    for back in range(1, 29):
        ha.add("light.desk", _at(back, 12), "off")
        if back % 5:   # not every day
            ha.add("light.desk", _at(back, 7, 10), "on")
    siris = _siris(ha)
    for back in (21, 14, 7, 0):
        ha.now = NOW - timedelta(days=back)
        habits.refresh(siris, ha.now, most=None)
    assert siris.state.get(habits.LOOKED_KEY)["days"] == 27
    siris.state.delete(habits.STATE_KEY)
    assert "You turn on Desk around 07:10 every day (22 of 27)." in {h["description"] for h in habits.refresh(siris, NOW, most=None)}


def test_a_few_at_a_time_and_the_rest_next_week() -> None:
    siris = _siris(_house())
    first = habits.refresh(siris, NOW)
    assert len(first) == habits.MOST_AT_ONCE
    habits.set_status(siris, first[0]["id"], "dismissed")
    then = habits.refresh(siris, NOW)
    assert then and not {h["id"] for h in then} & {h["id"] for h in first}


def test_what_sirisai_did_unasked_isnt_a_habit_of_yours() -> None:
    ha = RealHA(NOW, [state("light.hall")])
    for back in range(1, 10):
        ha.add("light.hall", _at(back, 18), "on", context_user_id="siris")
    own = [({"light.hall"}, _at(back, 18).astimezone(UTC)) for back in range(1, 10)]
    rows = ha.client().get_logbook(since=NOW - timedelta(days=14))
    assert habits.mine(rows, NOW, "Australia/Melbourne", 14, 5) and habits.mine(rows, NOW, "Australia/Melbourne", 14, 5, own) == []


def test_chance_isnt_a_habit() -> None:
    """Things switched at any old time, a few times a day, for 300 pretend houses' worth of lamps."""
    rng, found = random.Random(8), 0
    rows = []
    for n in range(300):
        for back in range(1, 14):
            for _ in range(rng.choice([1, 2, 4, 8])):
                rows.append({"when": _at(back, 7, 0).astimezone(UTC).isoformat(), "entity_id": f"light.l{n}", "state": "on", "name": f"L{n}"})
                rows[-1]["when"] = (_at(back, 7) + timedelta(minutes=rng.randint(0, 899))).isoformat()
    found = habits.mine(rows, NOW, "Australia/Melbourne", 13, 5)
    assert len(found) <= 6   # 2 in a hundred


# ---- a job that's days apart ----

def test_a_weekly_job_comes_round_on_a_server_that_restarts_every_night() -> None:
    siris = _siris(None)
    job = scheduler.Job("weekly-thing", lambda s: None, lambda s: 7 * 86400.0, at_boot=False)
    start = datetime(2026, 11, 1, 4, 0, tzinfo=UTC)
    assert scheduler._since_last(siris, job, start) == 0
    assert scheduler._since_last(siris, job, start + timedelta(days=3)) == 3 * 86400
    assert scheduler._since_last(siris, job, start + timedelta(days=30)) == 7 * 86400 - scheduler.SETTLE_SECONDS   # overdue: soon, not in the rush of starting
    assert scheduler._since_last(siris, job, start - timedelta(days=30)) == 0   # a clock put back
    quick_one = scheduler.Job("often", lambda s: None, lambda s: 60.0, at_boot=False)
    scheduler._since_last(siris, quick_one, start)
    assert set(siris.state.get(scheduler.LAST_RAN_KEY)) == {"weekly-thing"}


def test_an_overdue_job_runs_and_its_time_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    siris = _siris(None)
    monkeypatch.setattr(scheduler, "JOB_STATUS", {})
    monkeypatch.setattr(scheduler, "SETTLE_SECONDS", 0.0)
    was = datetime.now(UTC) - timedelta(days=9)
    siris.state.set(scheduler.LAST_RAN_KEY, {"weekly-thing": was.isoformat()})
    ran: list[int] = []

    async def go() -> None:
        task = asyncio.create_task(scheduler._job_loop(siris, scheduler.Job("weekly-thing", lambda s: ran.append(1), lambda s: 7 * 86400.0, at_boot=False), 0.01))
        for _ in range(200):
            await asyncio.sleep(0.02)
            if ran:
                break
        await asyncio.sleep(0.1)
        task.cancel()

    asyncio.run(go())
    assert ran == [1] and datetime.fromisoformat(siris.state.get(scheduler.LAST_RAN_KEY)["weekly-thing"]) > was + timedelta(days=8)


# ---- power ----

def _meters(per_day: dict[str, float], now: datetime = NOW, days: int = 40) -> RealHA:
    ha = RealHA(now, [state(e, "0", device_class="energy", unit_of_measurement="kWh", state_class="total_increasing") for e in per_day])
    for entity, kwh in per_day.items():
        start = now - timedelta(days=days)
        for h in range(days * 24 + 1):
            ha.add(entity, start + timedelta(hours=h), f"{h * kwh / 24:.4f}")
    return ha


def test_a_week_isnt_compared_with_three_days() -> None:
    siris = _siris(_meters({"sensor.pump": 6.0, "sensor.server": 2.0}), energy_flat_rate=0.3)
    r = energy.report(siris, 7, NOW)
    assert r["kwh"] == pytest.approx(56, abs=0.5) and r["kwh_before"] is None and r["change_percent"] is None and r["from"] is None
    assert "%" not in r["text"] and all(d["kwh_before"] is None for d in r["biggest"])


def test_each_day_is_kept_so_a_month_can_be_told() -> None:
    first = NOW - timedelta(days=30)
    assert not energy_days.kept_days(_siris(None))
    for back in range(30, -1, -1):   # a night at a time, with a week the server was off
        if 12 <= back < 19:
            continue
        now = NOW - timedelta(days=back)
        ha = _meters({"sensor.pump": 6.0, "sensor.server": 2.0}, NOW)
        ha.now = now
        energy_days.keep(_siris(ha, energy_flat_rate=0.3), now)
    siris = _siris(_meters({"sensor.pump": 6.0, "sensor.server": 2.0}), energy_flat_rate=0.3)
    days = energy_days.kept_days(siris)
    assert len(days) == (TODAY - date.fromisoformat(days[0])).days and date.fromisoformat(days[0]) <= first.date()   # none missing
    r = energy.report(siris, 7, NOW)
    assert r["kwh_before"] == pytest.approx(56, abs=0.5) and r["change_percent"] == 0
    month = energy.over(siris, "this month", NOW)
    assert month["from"] is None and month["kwh"] == pytest.approx(29.33 * 8, abs=1) and month["cost"] == pytest.approx(29.33 * 8 * 0.3, abs=0.5)
    costs = device_costs.report(siris, 30, NOW)
    assert costs["days"] == 30 and costs["devices"][0]["kwh_month"] == pytest.approx(180, abs=1) and "Over the last 30 days" in costs["text"]


def test_ten_days_arent_called_thirty() -> None:
    costs = device_costs.report(_siris(_meters({"sensor.pump": 6.0}), energy_flat_rate=0.3), 30, NOW)
    assert costs["days"] == 10 and costs["devices"][0]["kwh"] == pytest.approx(60, abs=1) and costs["devices"][0]["kwh_month"] == pytest.approx(180, abs=2)
    assert "Over the last 10 days" in costs["text"]
    month = energy.over(_siris(_meters({"sensor.pump": 6.0})), "this month", NOW)
    assert "counted from 20 November, as far back as the readings go" in month["text"]


def test_a_day_home_assistant_has_only_part_of_isnt_kept() -> None:
    ha = _meters({"sensor.pump": 6.0}, days=3)
    got = energy_days.keep(_siris(ha), NOW)
    assert got["added"] == ["2026-11-28", "2026-11-29"]
    assert energy_days.keep(_siris(ha), NOW)["added"] == []
    assert energy_days.kept_days(_siris(None, energy_meter_entity_id="sensor.house")) == []   # another meter's days don't compare
    assert any(j.name == "energy_days" for j in daily_jobs.JOBS)


# ---- sleep ----

def _nights(siris: SirisAI, ha: RealHA, warm: set[int], late: set[int], cost: float, nights: int = 40) -> None:
    rng = random.Random(5)
    for back in range(1, nights + 1):   # the evening `back` days ago
        ha.add("sensor.bedroom_temperature", _at(back, 21), "24.5" if back in warm else "19")
        ha.add("sensor.bedroom_temperature", _at(back, 23), "24.1" if back in warm else "18.6")
        ha.add("media_player.tv", _at(back, 18), "on")
        ha.add("media_player.tv", _at(back, 23 if back in late else 21, 10), "off")
        siris.health.record({"sleep_hours": 7.5 + rng.uniform(-0.2, 0.2) - (cost if back in warm else 0)}, (TODAY - timedelta(days=back - 1)).isoformat())


def test_a_warm_bedroom_is_learned_and_forgotten_nights_arent_cool_ones(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.user_context import set_current_user_id

    set_current_user_id("round36")
    ha = RealHA(NOW, [state("sensor.bedroom_temperature", "19", device_class="temperature", unit_of_measurement="°C"), state("media_player.tv", device_class="tv")])
    siris = _siris(ha)
    siris.state.delete(f"{insights.HOUSE_KEY}:round36")
    try:
        _nights(siris, ha, warm=set(range(1, 41, 2)), late=set(range(1, 41, 3)), cost=1.0)
        first = insights._nightly(siris, TODAY, 40)  # noqa: SLF001
        known = [d for d, n in first.items() if "warm_bedroom" not in n["unknown"]]
        assert 9 <= len(known) <= 10 and all("late_screen" in first[d]["unknown"] for d in first if d not in known)
        for back in (21, 14, 7, 0):   # looked at each week, as the weekly job does
            ha.now = NOW - timedelta(days=back)
            insights.compute(siris, ha.now, 60)
        found = {f["factor"]: f for f in insights.compute(siris, NOW, 60)}
        assert found["warm_bedroom"]["minutes"] == pytest.approx(-60, abs=8) and found["warm_bedroom"]["nights_with"] + found["warm_bedroom"]["nights_without"] >= 28
        assert "late_screen" not in found   # it made no difference
        assert "how warm the bedroom was" in learners.report(siris, NOW)["text"]
        ha.down = True
        assert "warm_bedroom" in {f["factor"] for f in insights.compute(siris, NOW, 60)}   # kept, so it doesn't need asking
    finally:
        siris.state.delete(f"{insights.HOUSE_KEY}:round36")
        siris.health.delete_range("2026-10-01", "2026-12-01") if hasattr(siris.health, "delete_range") else None
        set_current_user_id("default")


def test_a_target_isnt_changed_on_three_good_nights() -> None:
    on = date(2026, 12, 21)
    days = {(on - timedelta(days=i)).isoformat(): {"rested": 5.0 if i < 3 else 2.0, "sleep_hours": 8.2 if i < 3 else 8.0} for i in range(10)}
    out = rested_learning.learn(days, {}, 7.5)
    assert out["rested_sleep_h"] == 8.2 and out["suggested_target_h"] is None and out["better_guide"] is None


# ---- put back by hand ----

def test_a_light_put_back_at_the_switch_counts() -> None:
    now = datetime.now(UTC)
    ha = RealHA(now + timedelta(hours=1), [state("light.r36_a"), state("light.r36_b"), state("light.r36_c")])
    siris = _siris(ha)
    for lamp in ("a", "b", "c"):
        siris.audit.record("home_assistant_call_service", {"domain": "light", "service": "turn_on", "entity_id": f"light.r36_{lamp}"}, result={}, trigger="presence_check: someone came home")
        ha.add(f"light.r36_{lamp}", now, "on")
    ha.add("light.r36_a", now + timedelta(minutes=2), "off")
    ha.add("light.r36_b", now + timedelta(minutes=3), "off", context_event_type="automation_triggered", context_domain="automation")
    later = now + timedelta(minutes=20)
    ha.down = True
    assert not [f for f in observe.undos(siris, later) if "r36" in f["key"]]   # it can't tell yet, so it doesn't say "kept"
    ha.down = False
    assert {f["key"][-1]: f["signal"] for f in observe.undos(siris, later) if "r36" in f["key"]} == {"a": "undone", "b": "kept", "c": "kept"}


# ---- asking ----

def _ask(siris: SirisAI, text: str) -> str:
    found = instant.match(siris, text)
    assert found is not None, text
    return str(found.say(*[siris.run_tool(name, args) for name, args in found.calls]))


def test_what_habits_have_you_noticed(monkeypatch: pytest.MonkeyPatch) -> None:
    siris = _siris(_house())
    monkeypatch.setattr(habits, "datetime", type("D", (datetime,), {"now": classmethod(lambda cls, tz=None: NOW)}))
    said = _ask(siris, "what habits have you noticed?")
    assert said.startswith("1. You ") and "2. You " in said and said.endswith('Say "automate the first one", or "forget the second one".')
    found = quick.plan(siris, "automate the first one")
    assert isinstance(found, quick.QuickPlan) and found.tool == "accept_habit_suggestion"
    with pytest.raises(ConfirmationRequired):
        siris.run_tool(found.tool, found.arguments)
    from app.voice import confirmations

    assert confirmations.describe_call(found.tool, found.arguments).startswith('add the automation "')
    assert siris.run_tool(found.tool, found.arguments, confirmed=True)["automation"]["automation_id"]
    dont = quick.plan(siris, "forget the second one")
    assert isinstance(dont, quick.QuickPlan) and dont.tool == "dismiss_habit_suggestion"
    siris.run_tool(dont.tool, dont.arguments)
    assert len(habits.suggestions(siris)) == len(habits.suggestions(siris, None)) - 2


@pytest.mark.parametrize("text", ["what have you learned about me?", "what are you learning?", "have you learned anything new?", "what have you noticed about the house"])
def test_what_have_you_learned(text: str) -> None:
    assert "haven't yet" in _ask(_siris(_house()), text)


def test_other_things_arent_taken_for_it() -> None:
    siris = _siris(_house())
    for text in ("automate the first one", "forget the first one", "what habits should I start", "what have you learned about France", "create the first draft"):
        got = quick.plan(siris, text)
        assert not (isinstance(got, quick.QuickPlan) and "habit" in got.tool), text
        assert learned._HABITS.match(text) is None and learned._LEARNED.match(text) is None, text  # noqa: SLF001


def test_a_guest_isnt_told() -> None:
    from app.core import guest

    assert {"habit_suggestions", "learning_status"} <= guest._PERSONAL_TOOLS  # noqa: SLF001


def test_learning_that_has_nothing_to_go_by_says_so() -> None:
    siris = _siris(RealHA(NOW, [state("light.hall")]))
    assert learners.stuck(siris, NOW) == []   # it's only just started
    assert learners.stuck(siris, NOW + timedelta(days=20)) == ["It hasn't looked for your habits yet, and should each week."]
    habits.refresh(siris, NOW)
    assert "logbook" in learners.stuck(siris, NOW)[0]
    siris = _siris(_house())
    habits.refresh(siris, NOW)
    assert learners.stuck(siris, NOW) == [] and "habits I could automate" in learners.report(siris, NOW)["text"]
    assert "over two weeks" in learners.stuck(siris, NOW + timedelta(days=17))[0]
