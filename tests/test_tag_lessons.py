"""NEXT_VERSION: what your sleep tags have taught, only what's clear of chance, and asked about in plain words."""

import random
from datetime import date, timedelta
from typing import Any

import pytest

from app.health import overview, sleep_factors, sleep_tags, tag_lessons
from tests.test_round_thirtytwo import _Model, chat as chat, home as home  # noqa: F401
from tests.test_sleep_tags import siris as siris  # noqa: F401


def _nights(siris: Any, tag: str, effect_h: float, nights: int = 40, seed: int = 3, sd: float = 0.5) -> date:  # noqa: F811
    """Every third evening tapped, the rest left alone, as SirisOS keeps them."""
    today, rng = overview.today(siris), random.Random(seed)
    for i in range(1, nights + 1):
        on = i % 3 == 0
        if on:
            siris.health.record({f"tag_{tag}": 1.0}, (today - timedelta(days=i)).isoformat())
        siris.health.record({"sleep_hours": round(7.5 - (effect_h if on else 0) + rng.gauss(0, sd), 2), "rested": 3.0}, (today - timedelta(days=i - 1)).isoformat())
    kept = sleep_tags.the_list(siris)
    siris.state.set(sleep_tags._key(), {**kept, "active": list(dict.fromkeys([*kept["active"], tag])), "since": {k: (today - timedelta(days=60)).isoformat() for k in [*kept["since"], tag]}})  # noqa: SLF001
    return today


def test_a_tag_only_you_tap_is_weighed_against_the_nights_you_left_it(siris: Any) -> None:  # noqa: F811
    _nights(siris, "stressed", 1.2)
    found = sleep_factors.find(siris)
    f = next(f for f in found["factors"] if f["tag"] == "stressed")
    assert f["evenings"] == 13 and f["others"] == 27 and f["by"] == "sleep" and f["costs"] and found["clearest"][0]["tag"] == "stressed"
    one = tag_lessons.one(siris, "stressed")
    assert one["text"].startswith("After a stressful day you slept ") and one["text"].endswith("That's a pattern in your nights, not proof.")


def test_ups_and_downs_arent_called_a_cause(siris: Any) -> None:  # noqa: F811
    _nights(siris, "busy_mind", 0.0)
    _nights(siris, "late_screen", 0.0)
    found = sleep_factors.find(siris)
    assert found["factors"] == [] and {"late_screen"} <= {f["tag"] for f in found["unclear"]} and found["text"].startswith("Nothing stands clear of your usual ups and downs")
    assert tag_lessons.one(siris, "late_screen")["text"].startswith("No clear difference. After late screen time you slept")


def test_chance_alone_is_rarely_taken_for_a_cause() -> None:
    rng, wrong, right = random.Random(7), 0, 0
    for _ in range(600):
        a, b, worse = ([rng.gauss(m, 0.9) for _ in range(n)] for m, n in ((7, 12), (7, 30), (5.75, 12)))
        wrong += sleep_factors.clear_of_chance(a, b)
        right += sleep_factors.clear_of_chance(worse, b)
    assert wrong / 600 < 0.04 and right / 600 > 0.8
    assert not sleep_factors.clear_of_chance([7.0] * 4, [7.0] * 4) and not sleep_factors.clear_of_chance([5.0] * 3, [8.0] * 9)


def test_too_few_nights_says_how_many(siris: Any) -> None:  # noqa: F811
    today = _nights(siris, "stressed", 1.0, nights=8)
    assert tag_lessons.one(siris, "stressed")["text"] == "Not enough to go on yet: 2 nights tagged Stressed, and I need 4."
    assert next(w for w in sleep_factors.find(siris)["waiting"] if w["tag"] == "stressed")["evenings"] == 2
    assert sleep_factors.find(siris)["text"].endswith("Still counting nights: Stressed (2 more).")
    kept = sleep_tags.the_list(siris)
    siris.state.set(sleep_tags._key(), {**kept, "active": [k for k in kept["active"] if k != "travel"], "removed": {"travel": today.isoformat()}})  # noqa: SLF001
    assert "add it back first" in tag_lessons.one(siris, "travel")["text"]


def test_the_evenings_it_was_tagged(siris: Any) -> None:  # noqa: F811
    today = _nights(siris, "stressed", 0.0)
    got = tag_lessons.evenings(siris, "stressed")
    assert len(got["evenings"]) == 10 and got["last"] == (today - timedelta(days=3)).isoformat()
    assert tag_lessons.evenings(siris, "travel")["last"] is None


def test_last_night_says_what_is_known(siris: Any) -> None:  # noqa: F811
    today = _nights(siris, "stressed", 1.5, sd=0.2)
    assert tag_lessons.last_night(siris)["text"].startswith("By the numbers it wasn't a bad night.")
    siris.health.record({"tag_stressed": 1.0, "tag_nap": 1.0}, (today - timedelta(days=1)).isoformat())
    siris.health.record({"sleep_hours": 5.5}, today.isoformat())
    got = tag_lessons.last_night(siris)
    assert got["bad"] and got["text"].startswith("You slept 5 h 30 min, against 7 h") and "After a stressful day you slept" in got["text"] and got["text"].endswith("Also tagged for that night: Nap.")


def test_no_sleep_yet(siris: Any) -> None:  # noqa: F811
    assert tag_lessons.last_night(siris)["text"] == "There's no sleep from last night to go on yet."


def test_something_new_is_told_once(siris: Any) -> None:  # noqa: F811
    from app.health import insights

    _nights(siris, "stressed", 1.2)
    learned = insights.weekly(siris)["learned"]
    assert learned["tag"] == "stressed" and learned["way"] == "worse"
    item = next(i for i in siris.attention.list() if i["key"] == "health:tag:stressed")
    assert item["title"].startswith("Learned from your sleep tags: After a stressful day you slept") and item["severity"] == "info"
    assert tag_lessons.news(siris) is None


@pytest.mark.parametrize(("said", "arguments"), [
    ("what affects my sleep?", {}), ("what's hurting my sleep", {}), ("what helps me sleep better", {}), ("what have my tags shown", {}),
    ("does alcohol affect my sleep?", {"tag": "alcohol"}), ("what does stress do to my sleep", {"tag": "stressed"}), ("is late screen time bad for my sleep", {"tag": "late_screen"}),
    ("do I sleep better with my Sleepbuds?", {"tag": "no_sleepbuds"}), ("do I sleep worse without my sleepbuds", {"tag": "no_sleepbuds"}), ("do I sleep worse after drinking", {"tag": "alcohol"}),
    ("how often do I have a busy mind?", {"tag": "busy_mind", "about": "how_often"}), ("how many nights did I work late this month", {"tag": "worked_late", "about": "how_often"}),
    ("when did I last wake with a headache?", {"tag": "woke_headache", "about": "how_often"}), ("why did I sleep so badly last night?", {"about": "last_night"}), ("why am I so tired today", {"about": "last_night"}),
])
def test_asked_in_plain_words(chat: Any, monkeypatch: pytest.MonkeyPatch, said: str, arguments: dict[str, Any]) -> None:  # noqa: F811
    from app.cortex import tagged

    monkeypatch.setattr(tagged, "_asks", lambda s, *n: True)
    found = next(i for _, shape, build in tagged.SHAPES if (m := shape.match(said.lower().rstrip("?"))) and (i := build(chat.siris, m)))
    assert found.calls == [("health_sleep_factors", arguments)]


@pytest.mark.parametrize("said", ["does the weather affect my sleep", "how often do I water the plants", "when did I last change the sheets", "is the noise ruining my sleep", "how often do I go to the gym"])
def test_what_isnt_a_tag_goes_on(chat: Any, monkeypatch: pytest.MonkeyPatch, said: str) -> None:  # noqa: F811
    from app.cortex import tagged

    monkeypatch.setattr(tagged, "_asks", lambda s, *n: True)
    assert not [1 for _, shape, build in tagged.SHAPES if (m := shape.match(said)) and build(chat.siris, m)]
