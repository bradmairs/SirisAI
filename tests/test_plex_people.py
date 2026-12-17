"""4.48.1: Plex questions about people by the names Brad uses (Tautulli's display names), from his own user list."""

from typing import Any

import httpx

from app.plugins.builtin.tautulli import TautulliCurrentActivityTool, TautulliHomeStatsTool, TautulliRecentHistoryTool
from app.tautulli.client import TautulliClient

# Brad's Tautulli users (display names from his screen recording, 18 Dec 2026; usernames made up).
PEOPLE = ["Ryan", "rosiem433", "Brad", "Vikki & Darren", "Dom", "Kate", "Sam & Duffy", "Dad & Mum", "Gatsby & Vy",
          "Josh and Georgia", "Jono and Mariah", "Jen", "Matt", "Wikiwikiwiki", "williamdrummond636", "Claudia", "Chloe",
          "Terrie", "Mikael & Lavina", "Luke", "Tyson", "Local", "justint113", "tukbuk"]
USERS = [{"user_id": i + 1, "friendly_name": n, "username": f"plexuser{i + 1}" if n[0].isupper() else n, "is_admin": int(n == "Brad")}
         for i, n in enumerate(PEOPLE)]
WATCHED = {5: "Bluey - Sleepytime", 1: "The Bear - Fishes", 3: "Iron Man"}   # Dom, Ryan, Brad


def _client(seen: list[dict[str, str]] | None = None) -> TautulliClient:
    def handler(request: httpx.Request) -> httpx.Response:
        p = dict(request.url.params)
        (seen if seen is not None else []).append(p)
        if p["cmd"] == "get_users":
            return httpx.Response(200, json={"response": {"data": USERS}})
        if p["cmd"] == "get_history":
            uid = int(p.get("user_id", 0))
            rows = [{"full_title": WATCHED[uid], "user": USERS[uid - 1]["username"], "friendly_name": USERS[uid - 1]["friendly_name"], "date": 100}] if uid in WATCHED else []
            return httpx.Response(200, json={"response": {"data": {"data": rows}}})
        if p["cmd"] == "get_activity":
            return httpx.Response(200, json={"response": {"data": {"sessions": [
                {"session_id": "a", "full_title": "Bluey", "user": "plexuser5", "friendly_name": "Dom", "user_id": 5},
                {"session_id": "b", "full_title": "Iron Man 2", "user": "plexuser3", "friendly_name": "Brad", "user_id": 3}]}}})
        if p["cmd"] == "get_home_stats":
            return httpx.Response(200, json={"response": {"data": [{"stat_id": "top_tv", "stat_title": "Most Watched TV", "rows": [], "user_id": p.get("user_id")}]}})
        return httpx.Response(404)

    return TautulliClient(base_url="http://t", api_key="k", transport=httpx.MockTransport(handler))


def test_the_screenshot_questions() -> None:
    tool = TautulliRecentHistoryTool(_client())
    dom = tool.run(user="Dom")
    assert dom["user"] == "Dom" and dom["history"][0]["title"] == "Bluey - Sleepytime" and dom["history"][0]["name"] == "Dom"
    assert tool.run(user="me")["history"][0]["title"] == "Iron Man"
    assert tool.run(user="Ryan")["history"][0]["title"] == "The Bear - Fishes"


def test_every_kind_of_name_finds_the_right_person() -> None:
    client = _client()
    cases = {
        "dom": ["Dom"], "DOM": ["Dom"], "Rosie": ["rosiem433"], "Mum": ["Dad & Mum"], "Dad": ["Dad & Mum"],
        "Darren": ["Vikki & Darren"], "Vikki": ["Vikki & Darren"], "Duffy": ["Sam & Duffy"], "Georgia": ["Josh and Georgia"],
        "Mariah": ["Jono and Mariah"], "Jono": ["Jono and Mariah"], "Lavina": ["Mikael & Lavina"], "William": ["williamdrummond636"],
        "Justin": ["justint113"], "Wiki": ["Wikiwikiwiki"], "Vy": ["Gatsby & Vy"], "Gatsby and Vy": ["Gatsby & Vy"],
        "Mikhael": ["Mikael & Lavina"], "Jonno": ["Jono and Mariah"], "Claudea": ["Claudia"], "Terry": ["Terrie"],
    }
    for name, expected in cases.items():
        if expected is None:
            continue
        assert [p["name"] for p in client.find_people(name)] == expected, name


def test_a_name_nobody_has_says_so_with_who_is_on_plex() -> None:
    out = TautulliRecentHistoryTool(_client()).run(user="Zebedee")
    assert out["found"] is False and "Nobody on Plex is called 'Zebedee'" in out["error"] and "Dom" in out["people_on_plex"]


def test_someone_with_nothing_watched_is_told_plainly() -> None:
    out = TautulliRecentHistoryTool(_client()).run(user="Kate")
    assert out["user"] == "Kate" and out["history"] == [] and "hasn't watched anything" in out["note"]


def test_what_is_someone_watching_now_and_their_stats() -> None:
    seen: list[dict[str, str]] = []
    client = _client(seen)
    now = TautulliCurrentActivityTool(client).run(user="Dom")
    assert now["user"] == "Dom" and [s["title"] for s in now["streams"]] == ["Bluey"] and now["streams"][0]["name"] == "Dom"
    stats = TautulliHomeStatsTool(client).run(user="Dom")
    assert stats["user"] == "Dom" and seen[-1]["user_id"] == "5"
    assert len(TautulliCurrentActivityTool(client).run()) == 2


def test_close_spellings_dont_pick_the_wrong_person() -> None:
    client = _client()
    for name in ("Jon", "Mat", "Kat", "Bob", "Chris", "Sarah"):
        found = [p["name"] for p in client.find_people(name)]
        assert len(found) <= 1, (name, found)
    assert [p["name"] for p in client.find_people("Kat")] == ["Kate"]
    assert client.find_people("Sarah") == [] and client.find_people("Chris") == []
