"""Stand-ins for every service SirisAI talks to, on one port with a path prefix each (/ha, /plex, /unifi...), for the
weekly fault tests (sweep.py). POST /_mode/all/<mode> sets how they behave:

good | empty (nothing in any list) | e500 | e401 | html (a login page) | nulls (three in ten values missing) | hang

The people and places are made up. RND is seeded, so a failure can be run again."""

import json, random, re, sys, time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

MODE = {}
HITS = {}
RND = random.Random(0)
U = timezone.utc


def now():
    return datetime.now(U)


def iso(h=0):
    return (now() + timedelta(hours=h)).isoformat()


ENT = {}


def ent(e, s, **a):
    a.setdefault("friendly_name", e.split(".")[1].replace("_", " ").title())
    ENT[e] = {
        "entity_id": e,
        "state": str(s),
        "attributes": a,
        "last_changed": iso(-3),
        "last_updated": iso(-1),
        "context": {"id": "x", "parent_id": None, "user_id": None},
    }


for r in ["living_room", "kitchen", "bedroom", "office", "garage"]:
    ent(f"light.{r}", "on" if r != "garage" else "off", brightness=200, supported_color_modes=["brightness", "color_temp"])
    ent(f"sensor.{r}_temperature", 21.4, unit_of_measurement="°C", device_class="temperature")
    ent(f"binary_sensor.{r}_motion", "off", device_class="motion")
ent("switch.coffee_machine", "off")
ent("lock.front_door", "locked")
ent("cover.garage_door", "closed", device_class="garage")
ent("climate.living_room", "cool", current_temperature=22, temperature=21, hvac_modes=["off", "heat", "cool"])
ent("person.alex", "home", latitude=-37.81, longitude=144.96, gps_accuracy=10, user_id="u")
ent("person.jo", "not_home", latitude=-37.7, longitude=144.8)
ent("device_tracker.alexs_phone", "home", latitude=-37.81, longitude=144.96)
ent("zone.home", "1", latitude=-37.81, longitude=144.96, radius=100)
ent("zone.work", "0", latitude=-37.82, longitude=145.1, radius=100)
ent("sun.sun", "above_horizon", next_setting=iso(5), next_rising=iso(14), elevation=30)
ent("media_player.living_room", "playing", volume_level=0.3, media_title="Song", source_list=["TV", "Spotify"])
ent("media_player.kitchen", "idle")
ent("sensor.power_usage", 850, unit_of_measurement="W", device_class="power")
ent("sensor.energy_total", 12345.6, unit_of_measurement="kWh", device_class="energy", state_class="total_increasing")
ent("sensor.dead_battery", 7, unit_of_measurement="%", device_class="battery")
ent("sensor.broken", "unavailable", unit_of_measurement="W", device_class="power")
ent("light.ghost", "unavailable")
ent("automation.night", "on", id="1699", last_triggered=iso(-9))
ent("scene.movie", "scening")
ent("script.goodnight", "off")
ent("todo.shopping_list", "2")
ent("calendar.family", "off", message="x")
ent("vacuum.robo", "docked", battery_level=100)
ent("alarm_control_panel.home", "disarmed")
ent("weather.home", "sunny", temperature=20)
ent("update.core", "on", installed_version="1", latest_version="2")
ent("binary_sensor.front_door", "off", device_class="door")
ent("water_heater.tank", "eco")
ent("fan.bedroom", "off", percentage=0)
ent("input_boolean.guest", "off")
CN = ["sirisai", "sirisos", "plex", "sonarr", "radarr", "tautulli", "home-assistant", "frigate", "ollama", "pihole"]


def cont(i, n):
    return {
        "Id": f"{i:02d}" + "ab" * 31,
        "Names": ["/" + n],
        "Image": f"ghcr.io/x/{n}:latest",
        "ImageID": "sha256:aa",
        "State": "running" if n != "pihole" else "exited",
        "Status": "Up 3 days (healthy)" if n != "pihole" else "Exited (1) 2 hours ago",
        "Created": int(time.time()) - 99999,
        "Ports": [{"PrivatePort": 8000 + i, "PublicPort": 8000 + i, "Type": "tcp", "IP": "0.0.0.0"}],
        "Labels": {},
        "HostConfig": {"NetworkMode": "bridge"},
        "NetworkSettings": {"Networks": {"bridge": {"IPAddress": f"172.17.0.{i + 2}"}}},
        "Mounts": [],
    }


def inspect(n):
    return {
        "Id": "ab" * 32,
        "Name": "/" + n,
        "Created": iso(-900),
        "RestartCount": 0,
        "Image": "sha256:aa",
        "State": {"Status": "running", "Running": True, "ExitCode": 0, "StartedAt": iso(-80), "Health": {"Status": "healthy"}, "OOMKilled": False},
        "Config": {"Image": f"ghcr.io/x/{n}:latest", "Env": ["A=1"], "Labels": {}},
        "HostConfig": {"NetworkMode": "bridge", "Binds": ["/a:/b"], "RestartPolicy": {"Name": "unless-stopped"}, "Memory": 0},
        "NetworkSettings": {"Networks": {"bridge": {"IPAddress": "172.17.0.3"}}, "Ports": {}},
        "Mounts": [{"Source": "/a", "Destination": "/b", "Type": "bind"}],
    }


MOV = [
    {
        "id": i,
        "title": t,
        "year": y,
        "monitored": True,
        "hasFile": i % 2 == 0,
        "status": "released",
        "tmdbId": 100 + i,
        "overview": "o",
        "inCinemas": iso(-900),
        "physicalRelease": iso(20),
        "digitalRelease": iso(30),
    }
    for i, (t, y) in enumerate([("Iron Man", 2008), ("Dune", 2021), ("Heat", 1995)])
]
SER = [
    {
        "id": i,
        "title": t,
        "year": 2020,
        "monitored": True,
        "status": "continuing",
        "tvdbId": 200 + i,
        "overview": "o",
        "seasons": [
            {"seasonNumber": s, "monitored": True, "statistics": {"episodeFileCount": 8, "totalEpisodeCount": 10, "previousAiring": iso(-99)}}
            for s in (0, 1, 2)
        ],
    }
    for i, t in enumerate(["MobLand", "Severance", "Andor"])
]


def q(kind, n=14):
    return {
        "page": 1,
        "pageSize": 10,
        "totalRecords": n,
        "records": [
            {"id": i, "title": f"{kind}.item.{i}.1080p-GRP", "downloadId": f"D{min(i, 9)}", "trackedDownloadStatus": "warning" if i == 2 else "ok", "trackedDownloadState": "importPending" if i == 2 else "downloading",
             "statusMessages": [{"title": "x", "messages": ["No files found are eligible for import in /d/x"]}] if i == 2 else [],
             **({"movieId": i % 3, "movie": MOV[i % 3]} if kind == "radarr" else {"seriesId": 1, "series": {"title": "Severance"}, "seasonNumber": 2, "episode": {"episodeNumber": i + 1}}), "status": "downloading", "timeleft": "00:20:00", "size": 5e9, "sizeleft": 2e9} for i in range(n)
        ],
    }


PEOPLE = [("Alex", 1, 1), ("Sam", 2, 0), ("Jo", 3, 0), ("Mum & Dad", 4, 0)]


def tau(p):
    cmd = p.get("cmd", [""])[0]
    uid = p.get("user_id", [None])[0]
    if cmd == "get_users":
        return [{"user_id": i, "username": n.lower() + "99", "friendly_name": n, "email": n[0] + "@x.y", "is_admin": a} for n, i, a in PEOPLE]
    if cmd == "get_activity":
        return {
            "stream_count": "1",
            "sessions": [
                {
                    "session_id": "s1",
                    "full_title": "Dune",
                    "user": "sam99",
                    "friendly_name": "Sam",
                    "user_id": 2,
                    "state": "playing",
                    "progress_percent": "40",
                }
            ],
        }
    if cmd == "get_history":
        rows = [
            {
                "full_title": f"MobLand - Ep {i}",
                "title": f"Ep {i}",
                "percent_complete": 97,
                "user": n.lower() + "99",
                "friendly_name": n,
                "user_id": u,
                "date": int(time.time()) - i * 4000,
                "media_type": "episode",
                "grandparent_title": "MobLand",
                "parent_media_index": 2,
                "media_index": i,
                "duration": 3000,
                "watched_status": 1,
            }
            for i in range(6)
            for n, u, _ in PEOPLE
            if uid is None or str(u) in uid.split(",")
        ]
        return {"data": rows, "recordsFiltered": len(rows)}
    if cmd == "get_home_stats":
        return [{"stat_id": "top_movies", "stat_title": "Most Watched", "rows": [{"title": "Dune", "total_plays": 3, "friendly_name": "Sam"}]}]
    if cmd == "get_libraries":
        return [{"section_id": "1", "section_name": "Movies", "section_type": "movie", "count": "900"}]
    return {}


META = [
    {
        "title": "Iron Man",
        "type": "movie",
        "year": 2008,
        "Genre": [{"tag": "Action"}],
        "rating": 7.9,
        "viewCount": 1,
        "addedAt": int(time.time()) - 5000,
        "summary": "s",
        "ratingKey": "1",
        "duration": 7000000,
        "viewOffset": 100000,
        "User": {"title": "Alex", "id": "1"},
        "Player": {"state": "playing", "title": "TV"},
    },
    {
        "title": "Pilot",
        "type": "episode",
        "grandparentTitle": "Andor",
        "parentIndex": 1,
        "index": 1,
        "addedAt": int(time.time()) - 900,
        "summary": None,
        "ratingKey": "2",
        "duration": 3000000,
        "viewOffset": 5,
        "User": {"title": "Sam", "id": "2"},
        "Player": {"state": "paused"},
    },
]
STA = [
    {
        "mac": f"aa:bb:cc:00:00:{i:02x}",
        "name": f"Dev {i}" if i % 2 else None,
        "hostname": f"host{i}",
        "oui": "Apple",
        "ip": f"192.168.0.{i + 10}",
        "is_wired": i % 3 == 0,
        "essid": "Home",
        "network": "LAN",
        "first_seen": int(time.time()) - 9000,
        "ap_mac": "ff:00:00:00:00:02",
        "sw_mac": "ff:00:00:00:00:01",
        "rx_bytes-r": 1000,
        "tx_bytes-r": 500,
    }
    for i in range(12)
]


def unifi(path, m):
    if path.endswith("/integration/v1/sites"):
        return {"data": [{"id": "site1", "internalReference": "default", "name": "Default"}]}
    if path.endswith("/devices"):
        return {"data": [{"id": "d1", "name": "Gateway", "model": "UCG", "state": "ONLINE"}]}
    if "/actions" in path and "/clients/" in path:
        return (404, {"message": "Not found"})
    if path.endswith("/rest/user"):
        return {"data": [{**s, "blocked": i == 3} for i, s in enumerate(STA)]}
    if path.endswith("/clients"):
        return {
            "data": [
                {"id": f"c{i}", "macAddress": s["mac"].upper(), "name": s["name"] or s["hostname"], "ipAddress": s["ip"], "connectedAt": iso(-4)}
                for i, s in enumerate(STA)
            ]
        }
    if path.endswith("/stat/sta"):
        return {"data": STA}
    if path.endswith("/stat/device"):
        return {
            "data": [
                {"mac": "ff:00:00:00:00:00", "type": "udm", "model": "UCG", "name": "GW", "state": 1, "wan1": {"rx_bytes-r": 9e5, "tx_bytes-r": 1e5}},
                {"mac": "ff:00:00:00:00:01", "type": "usw", "model": "USW", "state": 1, "uplink": {"uplink_mac": "ff:00:00:00:00:00"}},
                {"mac": "ff:00:00:00:00:02", "type": "uap", "model": "U6", "name": "AP", "state": 1, "uplink": {"uplink_mac": "ff:00:00:00:00:01"}},
            ]
        }
    if path.endswith("/stat/health"):
        return {"data": [{"subsystem": "wan", "rx_bytes-r": 9e5, "tx_bytes-r": 1e5, "isp_name": "ISP"}]}
    if "ips" in path:
        return {"data": []}
    return {"data": []}


def weather(p):
    d0 = datetime.now()
    past = int(p.get("past_days", ["0"])[0])
    n = int(p.get("forecast_days", ["3"])[0])
    days = [(d0 + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(-past, n)]
    hrs = [f"{d}T{h:02d}:00" for d in days for h in range(24)]
    k = len(hrs)
    return {
        "current": {"temperature_2m": 18.2, "relative_humidity_2m": 60, "weather_code": 2, "wind_speed_10m": 12, "precipitation": 0},
        "daily": {
            "time": days,
            "weather_code": [61] * len(days),
            "temperature_2m_max": [25] * len(days),
            "temperature_2m_min": [12] * len(days),
            "precipitation_sum": [2] * len(days),
            "precipitation_probability_max": [70] * len(days),
            "uv_index_max": [9] * len(days),
            "sunrise": [d + "T05:55" for d in days],
            "sunset": [d + "T20:40" for d in days],
        },
        "hourly": {
            "time": hrs,
            "temperature_2m": [20] * k,
            "precipitation_probability": [30] * k,
            "precipitation": [0] * k,
            "weather_code": [1] * k,
            "uv_index": [5] * k,
            "wind_speed_10m": [9] * k,
        },
    }


RULES = [
    (r"light|lamp", "home_assistant_list_entities", {"domain": "light"}),
    (r"container|docker", "docker_list_containers", {}),
    (r"watch", "tautulli_recent_history", {"user": "Sam"}),
    (r"weather|rain", "weather_forecast", {"days": 3}),
    (r"remind", "create_reminder", {"message": "x", "when": "in 10 minutes"}),
]


def llm(body):
    msgs = body.get("messages", [])
    last = msgs[-1] if msgs else {}
    tools = {t["function"]["name"] for t in body.get("tools") or []}
    txt = str(last.get("content") or "")
    if last.get("role") == "user" and tools:
        for rx, n, a in RULES:
            if re.search(rx, txt, re.I) and n in tools:
                return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": n, "arguments": a}}]}
    if body.get("format"):
        return {"role": "assistant", "content": "{}"}
    return {"role": "assistant", "content": "Here is your answer, sir. It is all in order."}


def ollama(path, body):
    if path == "/api/tags":
        return {"models": [{"name": n, "model": n, "size": 5e9, "details": {}} for n in ("llama3.1:8b", "nomic-embed-text:latest", "qwen2.5vl:7b")]}
    if path == "/api/ps":
        return {
            "models": [{"name": "llama3.1:8b", "model": "llama3.1:8b", "size": 6e9, "size_vram": 6e9, "context_length": 8192, "expires_at": iso(1)}]
        }
    if path == "/api/embed":
        i = body.get("input")
        i = [i] if isinstance(i, str) else i or []
        out = []
        for t in i:
            r = random.Random(t)
            out.append([r.random() - 0.5 for _ in range(768)])
        return {"embeddings": out}
    if path == "/api/show":
        return {"model_info": {"llama.context_length": 131072}, "capabilities": ["tools"]}
    if path == "/api/version":
        return {"version": "0.12.0"}
    if path == "/api/generate":
        return {"response": "A photo of a room.", "done": True}
    return {}


def syn(p):
    """DSM: a wrong name is error 102 with a 200, and storage comes under its own name."""
    a, m = p.get("api"), p.get("method")
    d = {
        ("SYNO.API.Auth", "login"): {"sid": "z"},
        ("SYNO.API.Auth", "logout"): {},
        ("SYNO.DSM.Info", "getinfo"): {"model": "DS920+", "temperature": 44, "temperature_warn": False, "uptime": 360123, "version_string": "DSM 7.2.2-72806"},
        ("SYNO.Storage.CGI.Storage", "load_info"): {
            "volumes": [{"id": "volume_1", "status": "normal", "device_type": "raid_5", "size": {"total": "8000000000000", "used": "6000000000000"}}],
            "disks": [{"id": "sata1", "name": "Drive 1", "status": "normal", "smart_status": "normal", "temp": 38, "exceed_bad_sector_thr": False, "below_remain_life_thr": False}],
        },
        ("SYNO.Backup.Task", "list"): {"task_list": [{"task_id": 1, "name": "Nightly"}]},
        ("SYNO.Backup.Task", "status"): {"task_id": 1, "state": "backupable", "last_bkp_result": "done", "last_bkp_time": (now() - timedelta(hours=6)).strftime("%Y/%m/%d %H:%M"), "next_bkp_time": (now() + timedelta(hours=18)).strftime("%Y/%m/%d %H:%M")},
    }.get((a, m))
    return {"success": True, "data": d} if d is not None else {"success": False, "error": {"code": 102}}


def ha(path, m, p, body):
    if path == "/api/states":
        return list(ENT.values())
    if path.startswith("/api/states/"):
        return ENT.get(path.split("/")[-1]) or (404, {"message": "Entity not found."})
    if path == "/api/services/todo/get_items":
        return {
            "service_response": {
                body.get("entity_id"): {"items": [{"summary": "Milk", "status": "needs_action"}, {"summary": "Eggs", "status": "needs_action"}]}
            }
        }
    if path.startswith("/api/services/") and m == "POST":
        es = body.get("entity_id")
        es = [es] if isinstance(es, str) else es or []
        for e in es:
            if e in ENT and ("turn_on" in path or "turn_off" in path):
                ENT[e] = {**ENT[e], "state": "on" if "turn_on" in path else "off"}
        return [ENT[e] for e in es if e in ENT]
    if path == "/api/services":
        return [{"domain": "light", "services": {"turn_on": {}, "turn_off": {}}}, {"domain": "notify", "services": {"mobile_app_iphone": {}, "mobile_app_alexs_phone": {}, "mobile_app_jos_phone": {}}}]
    if path == "/api/calendars":
        return [{"entity_id": "calendar.family", "name": "Family"}]
    if path.startswith("/api/calendars/"):
        return [
            {"summary": "Dentist", "start": {"dateTime": iso(5)}, "end": {"dateTime": iso(6)}, "location": "Clinic"},
            {"summary": "Holiday", "start": {"date": now().strftime("%Y-%m-%d")}, "end": {"date": (now() + timedelta(days=1)).strftime("%Y-%m-%d")}},
        ]
    if path.startswith("/api/logbook"):
        return [
            {"when": iso(-1), "name": "Living Room", "entity_id": "light.living_room", "state": "on", "message": "turned on", "context_user_id": "u"}
        ]
    if path.startswith("/api/history"):
        out = []
        for e in (p.get("filter_entity_id", [""])[0]).split(","):
            st = ENT.get(e, {}).get("state", "1")
            out.append(
                [
                    {
                        "entity_id": e,
                        "state": (str(float(st) + i) if re.match(r"^[\d.]+$", st) else (st if i % 2 else "off")),
                        "last_changed": iso(-20 + i),
                    }
                    for i in range(18)
                ]
            )
        return out
    if path == "/api/template":
        return ("text", "21.4")
    if path == "/api/config":
        return {
            "version": "2026.12.1",
            "latitude": -37.81,
            "longitude": 144.96,
            "unit_system": {},
            "time_zone": "Australia/Melbourne",
            "components": [],
        }
    if "/config/automation" in path:
        return {"result": "ok"}
    return {"message": "API running."}


def docker(path, m):
    if path == "/containers/json":
        return [cont(i, n) for i, n in enumerate(CN)]
    if path.endswith("/logs"):
        return ("text", "2026-12-20T01:00:00Z ERROR db failed\n2026-12-20T01:00:01Z ok\n")
    if re.match(r"/containers/[^/]+/json", path):
        n = path.split("/")[2]
        return inspect(n) if n in CN or len(n) >= 12 else (404, {"message": "No such container: " + n})
    if path.endswith("/stats"):
        return {
            "cpu_stats": {"cpu_usage": {"total_usage": 200}, "system_cpu_usage": 2000, "online_cpus": 4},
            "precpu_stats": {"cpu_usage": {"total_usage": 100}, "system_cpu_usage": 1000},
            "memory_stats": {"usage": 1e8, "limit": 1e9},
        }
    if path.startswith("/distribution"):
        return {"Descriptor": {"digest": "sha256:bb"}}
    if path.startswith("/images") and path.endswith("/json"):
        return {"Id": "sha256:aa", "RepoDigests": ["ghcr.io/x/y@sha256:aa"], "Config": {"Labels": {}, "Env": ["A=1"]}, "Created": iso(-999)}
    if path == "/version":
        return {"Version": "27"}
    if path == "/info":
        return {"Containers": 10}
    return {}


def arr(which, path, m, p, body):
    L = MOV if which == "radarr" else SER
    if path.endswith("/lookup"):
        return L
    if path.endswith("/queue"):
        r = q(which)
        size, page = int(p.get("pageSize", ["10"])[0]), int(p.get("page", ["1"])[0])
        r["records"] = r["records"][(page - 1) * size: page * size]
        return r
    if path.endswith("/rootfolder"):
        return [{"id": 1, "path": "/data", "freeSpace": 9e11}]
    if path.endswith("/qualityprofile"):
        return [{"id": 1, "name": "HD"}]
    if path.endswith("/calendar"):
        return (
            MOV[:2]
            if which == "radarr"
            else [{"title": "Ep", "seasonNumber": 1, "episodeNumber": 2, "airDate": now().strftime("%Y-%m-%d"), "airDateUtc": iso(3), "hasFile": False, "series": {"title": "Andor"}}]
        )
    if re.search(r"/(movie|series)$", path):
        return L if m == "GET" else {**L[0]}
    if re.search(r"/(movie|series)/\d+$", path):
        return L[0]
    if "health" in path:
        return []
    return {"id": 1, "status": "queued"}


def route(svc, path, m, p, body):
    if svc == "ha":
        return ha(path, m, p, body)
    if svc == "docker":
        return docker(path, m)
    if svc == "plex":
        if "sections" in path and path.endswith("sections"):
            return {"MediaContainer": {"Directory": [{"key": "1", "title": "Movies", "type": "movie"}, {"key": "2", "title": "TV", "type": "show"}]}}
        if "hubs" in path:
            return {"MediaContainer": {"Hub": [{"title": "Movies", "Metadata": META[:1]}, {"title": "Empty"}]}}
        return {"MediaContainer": {"size": 2, "machineIdentifier": "m", "version": "1", "Metadata": META}}
    if svc == "unifi":
        return unifi(path, m)
    if svc == "tautulli":
        return {"response": {"result": "success", "message": None, "data": tau(p)}}
    if svc in ("radarr", "sonarr"):
        return arr(svc, path, m, p, body)
    if svc == "bazarr":
        if path == "/api/system/tasks":
            return {"data": [{"job_id": f"wanted_search_missing_subtitles_{k}", "name": k} for k in ("series", "movies")]} if m == "GET" else {}
        en = [{"name": "English", "code2": "en"}]
        return {"data": [{"title": "Heat", "missing_subtitles": en}] if "movies" in path else [{"seriesTitle": "Andor", "episodeTitle": "E", "episode_number": "2x5", "missing_subtitles": en}], "total": 1}
    if svc == "listenarr":
        return {"/api/v1/system/info": {"version": "0.4.1", "uptime": "3d"}, "/api/v1/download/queue": {"items": [{"id": "1", "title": "Dune", "author": "Frank Herbert", "status": "Downloading", "progress": 41.6}], "clients": []},
                "/api/v1/library": [{"id": 1, "title": "Dune", "authors": ["Frank Herbert"], "fileCount": 3, "added": iso(-99)}, {"id": 2, "title": "Emma", "authors": ["Jane Austen"], "fileCount": 0, "wanted": True, "added": iso(-9)}]}.get(path, (404, {}))
    if svc == "cleanuparr":
        return {"/health": {"status": "healthy"}, "/api/v2/stats": {"strikes": {"total": 9, "byType": {"Stalled": 9}, "recovered": 2}, "removals": {"total": 3, "byReason": {"Stalled": 2, "FailedImport": 1}},
                "cleaned": {"total": 4, "byReason": {}}, "searches": {"total": 3, "completed": 3, "failed": 0, "grabbed": 2}}}.get(path, (404, {}))
    if svc == "frigate":
        if path.endswith(".jpg"):
            return ("jpg", JPG)
        if path == "/api/config":
            return {"cameras": {"front": {"enabled": True}, "drive": {"enabled": True}}}
        if path == "/api/events" and "before" in p:
            return []
        if path == "/api/events":
            return [
                {
                    "id": f"e{i}",
                    "camera": "front",
                    "label": "person",
                    "sub_label": None,
                    "zones": ["porch"],
                    "top_score": None,
                    "start_time": time.time() - 600 * i,
                    "end_time": time.time() - 600 * i + 9,
                    "has_snapshot": True,
                    "has_clip": True,
                    "data": {"description": "a person", "score": 0.8, "top_score": 0.9},
                }
                for i in range(5)
            ]
        return {"service": {"uptime": 10}}
    if svc == "synology":
        return syn({k: v[0] for k, v in (parse_qs(body) if isinstance(body, str) else p).items()})
    if svc == "weather":
        return weather(p)
    if svc == "ollama":
        return ollama(path, body)
    if svc == "searx":
        return {"results": [{"title": "R", "url": "http://127.0.0.1:9/a", "content": "c"}]}
    if svc == "stt":
        return {"text": "what's the weather"}
    if svc == "tts":
        return ("wav", b"RIFF$\0\0\0WAVEfmt \x10\0\0\0\1\0\1\0\x80>\0\0\0}\0\0\2\0\x10\0data\0\0\0\0")
    return {"id": "ok", "ok": True}


import io

try:
    from PIL import Image

    b = io.BytesIO()
    Image.new("RGB", (64, 48), (90, 90, 90)).save(b, "JPEG")
    JPG = b.getvalue()
except Exception:
    JPG = b"\xff\xd8\xff\xd9"


def mutate(x, mode, r):
    if isinstance(x, dict):
        out = {}
        for k, v in x.items():
            if k in ("response", "success", "entity_id", "Id"):
                out[k] = mutate(v, mode, r)
                continue
            if r.random() < 0.3:
                if mode == "missing":
                    continue
                out[k] = None
                continue
            out[k] = mutate(v, mode, r)
        return out
    if isinstance(x, list):
        return [mutate(v, mode, r) for v in x]
    return x


def empty(x):
    if isinstance(x, list):
        return []
    if isinstance(x, dict):
        return {k: (empty(v) if isinstance(v, (list, dict)) else v) for k, v in x.items()}
    return x


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def out(self, code, ct, data):
        self.send_response(code)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def go(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        try:
            body = json.loads(raw) if raw else {}
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {"_": body}
        u = urlparse(self.path)
        parts = u.path.split("/", 2)
        svc = parts[1]
        path = "/" + (parts[2] if len(parts) > 2 else "")
        p = parse_qs(u.query)
        if svc == "_mode":
            s, m = path.strip("/").split("/")
            if s == "all":
                MODE.clear()
                MODE["*"] = m
            else:
                MODE[s] = m
            return self.out(200, "application/json", b"{}")
        if svc == "_hits":
            return self.out(200, "application/json", json.dumps(HITS).encode())
        HITS[svc] = HITS.get(svc, 0) + 1
        mode = MODE.get(svc, MODE.get("*", "good"))
        if mode == "e500":
            return self.out(500, "text/plain", b"boom")
        if mode == "e401":
            return self.out(401, "application/json", b'{"error":"unauthorized"}')
        if mode == "html":
            return self.out(200, "text/html", b"<html><body>Sign in</body></html>")
        if mode == "hang":
            time.sleep(40)
        if svc == "ollama" and path == "/api/chat":
            msg = llm(body)
            done = {
                "model": body.get("model"),
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 900,
                "eval_count": 20,
                "total_duration": 1,
                "message": {"role": "assistant", "content": ""},
            }
            time.sleep(0.02)
            if body.get("stream"):
                lines = []
                if msg.get("tool_calls"):
                    lines.append({"message": msg, "done": False})
                else:
                    lines += [{"message": {"role": "assistant", "content": w + " "}, "done": False} for w in msg["content"].split()]
                return self.out(200, "application/x-ndjson", ("\n".join(json.dumps(l) for l in lines + [done]) + "\n").encode())
            return self.out(200, "application/json", json.dumps({**done, "message": msg}).encode())
        r = route(svc, path, self.command, p, raw.decode() if svc == "synology" else body)
        code = 200
        if isinstance(r, tuple):
            if r[0] == "text":
                return self.out(200, "text/plain", r[1].encode())
            if r[0] == "jpg":
                return self.out(200, "image/jpeg", r[1])
            if r[0] == "wav":
                return self.out(200, "audio/wav", r[1])
            code, r = r
        elif mode == "empty":
            r = empty(r)
        elif mode in ("nulls", "missing"):
            r = mutate(r, mode, RND)
        self.out(code, "application/json", json.dumps(r).encode())

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = go


class S(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):   # a client that hung up isn't a finding
        pass

    request_queue_size = 256


if __name__ == "__main__":
    S(("127.0.0.1", int(sys.argv[1]) if len(sys.argv) > 1 else 9900), H).serve_forever()
