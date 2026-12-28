"""Pick which tools to show the model for one turn.

Every tool spec is sent to the model on every turn: with 110 tools that was
~14,200 prompt tokens (vs ~1,050 with none) -- seconds of extra latency on
the home GPU and a model that spends its reasoning listing tools. Most turns
need a handful. This scores each tool against the user's message and offers
the best `max_tools`, always keeping:

- a small core set (memory, clock, gap reporting), and
- any tool already used earlier in this conversation, so a follow-up like
  "now turn it off" still has what it needs.

Scoring: category hints for the things people actually ask about, plus word
overlap between the message and each tool's name and description, weighted so
rare words count more. When an embedding model is configured
(SIRISAI_EMBEDDING_PROVIDER, shared with semantic memory), tools are also
matched by meaning -- "has anything arrived in the post?" finds parcel_list
without sharing a word with it: the tools closest to the message's embedding
get a bonus by rank (rank, not raw similarity, so it behaves the same across
embedding models). Tool embeddings are computed once, in one batch, and
reused; if embedding fails, selection quietly falls back to keywords alone.
A tool the selector wrongly drops can't be called, so the cap is generous and
`max_tools=0` turns selection off entirely. evals/tool_choice.jsonl measures
how often the right tool makes the cut (app/evals/tool_choice.py).
"""

import logging
import math
import re
from collections.abc import Callable, Iterable
from contextvars import ContextVar
from typing import Any

logger = logging.getLogger(__name__)

Embedder = Callable[[list[str]], list[list[float]]]

_WORD_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    "a an and are as at be by can do for from get has have how i if in is it its me my of on or our so that "
    "the their them then there this to up use was we what when where which who will with you your please tell show "
    "undo one no not "
    "give make set run list check".split()
)

# 5.52: web search and fetch are always offered (when they're turned on). Only questions that said "search" or
# "latest" got them before, so "who won the grand final?" was answered from the model's 2023 training instead.
CORE_TOOLS = frozenset(
    {"remember", "recall", "delete_memory", "recall_entity_facts", "remember_entity_fact", "get_current_time", "report_capability_gap",
     "web_search", "web_fetch"}
)

# 4.48: "Do I have anything on tomorrow?" offered both calendars and llama3.1 picked Home Assistant's every time,
# which only holds the Radarr release schedule. It's offered only when the message names it.
_GIVES_WAY: dict[str, tuple[str, frozenset[str]]] = {
    "home_assistant_get_calendar_events": ("calendar_upcoming_events", frozenset({"home", "assistant", "ha", "radarr", "media", "release", "releases"})),
}

# words in the user's message -> tool-name prefixes / exact names to favour
_HINTS: list[tuple[frozenset[str], tuple[str, ...]]] = [
    (
        frozenset(
            "light lights lamp lamps bulb bulbs switch switches thermostat climate fan heater blind blinds cover lock unlock "
            "door garage automation automations sensor sensors logbook history template on off dim brightness colour color "
            "temperature humidity homeassistant assistant home lounge office kitchen bedroom bathroom hallway study "
            "speaker speakers media play pause volume music".split()
        ),
        ("home_assistant_",),
    ),
    (
        frozenset("movie movies film films tv series show shows episode episodes season radarr sonarr download downloads downloading queue "
                  "subtitle subtitles bazarr plex watch watched watching watchlist tautulli library libraries stream streaming audiobook".split()),
        ("plex_", "tautulli_", "radarr_", "sonarr_", "bazarr_", "cleanuparr_", "listenarr_", "watchlist", "watchlist_"),
    ),
    # 4.66: "download the movie Dune" was offered the queues but nothing that adds a film.
    (frozenset("download grab".split()), ("radarr_lookup_movie", "radarr_add_movie")),
    (
        frozenset("network wifi wi-fi unifi client clients device devices router gateway internet speed bandwidth ping latency online offline reachable endpoint".split()),
        ("unifi_", "run_speed_test", "check_service_endpoint", "new_device_alert"),
    ),
    (frozenset("phone phones ring text tell message traffic commute drive far away".split()), ("phone_", "trip_time", "my_places")),   # 4.105.0
    (frozenset("docker container containers image restart logs".split()), ("docker_",)),
    (
        frozenset("server cpu memory ram disk storage health uptime load resources hermes terminal command maintenance".split()),
        ("system_info", "server_health_check", "self_maintenance_check", "hermes_", "rebuild_and_restart"),
    ),
    (frozenset("note notes obsidian vault".split()), ("obsidian_",)),
    (frozenset("brain knowledge learned learn note notes vault".split()), ("brain_",)),
    (frozenset("brief rundown overview changed history back since then".split()), ("brain_brief", "brain_past")),
    (frozenset("goal goals objective objectives".split()), ("create_goal", "list_goals", "update_goal_status", "add_goal_objective", "complete_goal_objective", "goal_")),
    (frozenset("routine routines every nightly daily weekday weekdays weekend".split()), ("create_routine", "list_routines", "set_routine_enabled")),
    (
        frozenset("remind reminder reminders snooze timer timers alarm minutes hours notify notification push alert".split()),
        ("set_reminder", "list_reminders", "cancel_reminder", "snooze_reminder", "change_reminder", "reminder_to_apple", "timer_control", "reminders_sent", "create_geofence_reminder", "list_geofence_reminders", "set_geofence_reminder_enabled", "notify", "list_pending_notifications"),
    ),
    (frozenset("wrong problem problems broken issue issues status check everything fine ok".split()), ("check_everything",)),   # 4.118.0
    (frozenset("day week today yesterday went recap review summary".split()), ("look_back",)),
    (frozenset("cron crontab scheduled schedule jobs".split()), ("cron_",)),
    (frozenset("weather forecast rain raining umbrella sunny cold hot wind".split()), ("weather_",)),
    (frozenset("holiday holidays weekend easter christmas".split()), ("public_holidays",)),   # 4.129.0
    (frozenset("watched watch seen episode finished film movie show series".split()), ("tautulli_watched", "tautulli_recent_history")),   # 4.129.0
    (frozenset("calendar meeting meetings appointment event events agenda today tomorrow".split()), ("calendar_", "day_plan", "meeting_prep", "home_assistant_get_calendar_events")),
    (frozenset("todo todos to-do task tasks overdue due tick ticked reminders list done finished".split()), ("task_", "sirisos_facts")),
    (frozenset("todo todos to-do shopping groceries list tasks task".split()), ("home_assistant_get_todo_items", "home_assistant_add_todo_item", "home_assistant_complete_todo_item", "home_assistant_clear_todo_list")),
    (frozenset("list lists checklist pack packing packed ideas presents gifts items".split()), ("my_lists",)),   # 4.128.0
    (frozenset("gift gifts present presents birthday christmas idea ideas anniversary".split()), ("people_",)),
    (frozenset("usual usually buy bought low shopping groceries run running".split()), ("shopping_usuals",)),
    (frozenset("shopping groceries shops supermarket aisle bought".split()), ("shopping_trip",)),
    (frozenset("counted counting tally practised practiced pushups target".split()), ("keep_count", "counted")),
    (frozenset("rated rating cast stars actor seasons runtime".split()), ("title_facts",)),
    (frozenset("search web google news latest lookup online website article".split()), ("web_search", "web_fetch")),
    (frozenset("forget remember memory memories know saved earlier previously conversation conversations discussed talked".split()), ("search_conversations", "recent_conversations", "asked_lately")),
    (frozenset("why explain undo rollback trust audit activity did".split()), ("explain_recent_action", "rollback_last_action", "trust_ledger")),
    (
        frozenset("briefing morning goodnight bed sleep night evening day house everything".split()),
        ("daily_briefing", "bedtime_check", "house_status_check", "server_health_check"),
    ),
    (frozenset("camera cameras frigate".split()), ("frigate_",)),
    (frozenset("synology nas backup backups".split()), ("synology_",)),
    (frozenset("gap capability capabilities missing".split()), ("list_capability_gaps", "dismiss_capability_gap", "resolve_capability_gap")),
    (frozenset("event events happened recently log".split()), ("log_event", "recall_events", "delete_event", "event_")),
    (frozenset("relationship relationships depends depend affected runs uses".split()), ("remember_entity_relationship", "recall_entity_relationships")),
    (frozenset("who home present presence away".split()), ("home_assistant_list_entities", "home_assistant_get_state", "presence_")),
    # 6.06: questions about how something is right now. "Is the TV light on or off?" and "what's the temperature
    # outside?" were offered call_service and list_entities but not get_state, so llama3.1 wrote a get_state call
    # as its answer (found by the nightly self-test).
    (frozenset("on off open closed shut locked unlocked state status reading temperature humidity currently right now".split()),
     ("home_assistant_get_state", "home_assistant_resolve_entity")),
    (frozenset("test services everything check".split()), ("test_my_services",)),
    (frozenset("reliable unreliable failing misses missing responding".split()), ("device_reliability",)),   # 4.107.0   # 4.66
    (frozenset("model models compare llama qwen".split()), ("compare_models",)),
    (frozenset("integration integrations working broken health status".split()), ("integration_health",)),
    # Felt temperature: "it's freezing in here" is a heating request.
    (frozenset("cold freezing chilly warm warmer cooler stuffy heating heat".split()), ("home_assistant_",)),
    (
        frozenset("protocol protocols lockdown secure lock away leaving guest guests visitors visitor mates friends private privacy".split()),
        ("run_protocol", "list_protocols", "create_protocol", "undo_last_protocol", "set_guest_mode", "guest_mode_status", "departure_check"),
    ),
    (frozenset("heading going leaving out".split()), ("departure_check",)),
    (frozenset("email emails emailed mail inbox reply replied message messages unread write send".split()), ("email_",)),
    (frozenset("week plan ahead fit free time spare gap slot find".split()), ("week_ahead", "calendar_find_free_time")),
    (frozenset("look into research investigate find out compare best background".split()), ("look_into", "errands")),
    (frozenset("sleep slept rest tired steps walking walked exercise heart fitness health weight".split()), ("health_summary",)),
    (frozenset("waist hips measurement measurements measure measured tape arms thigh thighs calf calves neck bodyfat".split()), ("health_measurements",)),
    (frozenset("readiness flat why changed low recover recovery hrv".split()), ("health_explain", "health_overview")),
    # 4.76.0: SirisOS Health's week, together.
    (frozenset("week weekly trends trend measurements measurement waist recovery fat muscle".split()), ("health_week",)),
    (frozenset("gym lift lifts lifting bench squat deadlift press row workout workouts pr prs record records deload strength sets reps trending".split()), ("gym_progress", "gym_sessions")),
    (frozenset("session sessions workout workouts gym lifted trained training".split()), ("gym_sessions",)),
    (frozenset("compare compared better worse stalled stall stalling plateau plateaued progress".split()), ("gym_compare",)),
    (frozenset("anything need know alerts alert attention going feed urgent dismiss".split()), ("attention_summary", "attention_act")),
    (frozenset("disk disks fill filling full space growing".split()), ("disk_forecast",)),
    (frozenset("depends depend breaks break map network runs where goes down".split()), ("network_map",)),
    (frozenset("cost costs costing device devices standby away left electricity power".split()), ("energy_by_device",)),
    (frozenset("plan week train training days schedule".split()), ("gym_plan_week",)),
    (frozenset("sleep slept sleeping drinking alcohol caffeine coffee screen hurting affect".split()), ("health_sleep_factors", "health_sleep_tag")),
    (frozenset("rest timer seconds minute minutes".split()), ("gym_rest_timer",)),
    (frozenset("month monthly progress report".split()), ("gym_month_report",)),
    (frozenset("briefing brief morning leave hide first".split()), ("briefing_preferences",)),
    (frozenset("when finishes finished done washing dishwasher dryer machine remind reminder".split()), ("create_state_reminder", "create_geofence_reminder")),
    (frozenset("undo undone back history earlier ago".split()), ("undo_history", "undo_last")),
    (frozenset("review week weekly recap".split()), ("weekly_review",)),
    (frozenset("slow working properly yourself health dashboard broken failing".split()), ("sirisai_health",)),
    (frozenset("car ev charge charging battery range drive driving precondition vehicle".split()), ("car_",)),
    (frozenset("parcel parcels package packages delivery deliveries post courier tracking arrived".split()), ("parcel_",)),
    (frozenset("energy electricity power solar cheap tariff price dishwasher washing dryer".split()), ("energy_status", "schedule_for_cheap_energy", "list_deferred_jobs", "cancel_deferred_job")),
    (frozenset("security secure certificate certificates ssl tls cert vulnerability vulnerabilities cve intrusion hacked snooping".split()), ("security_briefing", "security_scan_images")),
    (frozenset("backup backups".split()), ("backup_check",)),
    (frozenset("habit habits automate automatically routine suggestion suggestions".split()), ("habit_suggestions", "accept_habit_suggestion")),
    (frozenset("learn learned learnt learning noticed".split()), ("learning_status", "habit_suggestions")),
    (frozenset("yourself own autonomously today fixed".split()), ("what_did_you_do", "remediation_status")),
    (frozenset("voice voices recognise recognize".split()), ("list_voiceprints", "delete_voiceprint")),
    # 7.6: meals (app/household/meals.py)
    (frozenset("cook cooking dinner lunch breakfast meal meals recipe recipes fridge pantry eat eating ingredients".split()),
     ("cook", "meal_", "meal_context", "home_assistant_get_todo_items")),
    # 4.85.0: once, later (app/cortex/later.py)
    (frozenset("minutes hour hours later timer planned tonight".split()), ("do_later", "planned_actions", "cancel_planned_action", "when_happens")),
    (frozenset("schedule schedules pause resume skip automation automations every weekday".split()), ("planned_actions", "schedule_change", "schedule_move")),
    (frozenset("price prices cheaper drops drop below sale http https www".split()), ("price_watch", "price_watches")),   # 4.85.0
    # 7.6: "tell me when..." (app/reminders/watches.py)
    (frozenset("happened happen left opened open long often cold hot warm overnight yesterday home".split()), ("home_history", "home_recap")),
    (frozenset("why who changed happened was were earlier yesterday overnight ago opened turned came switched".split()), ("home_why", "home_then")),   # 4.113.0
    (frozenset("cold hot warm heat heating heater heats warming freezing stuffy degrees".split()), ("home_warmth",)),
    (frozenset("notification notifications alert alerts push buzz buzzed".split()), ("notifications_lately",)),
    (frozenset("tell let know alert notify ping when once until".split()), ("watch_for", "watches", "create_state_reminder", "when_happens")),
    # 4.98.0: app/plugins/builtin/around.py
    (frozenset("phrase phrases say mean means teach taught nickname call".split()), ("teach_phrase", "taught_phrases", "forget_phrase")),
    (frozenset("jarvis butler personality plainly sir call manner".split()), ("set_manner",)),
    (frozenset("announce announcement tell everyone everybody broadcast say".split()), ("announce",)),
    (frozenset("disturb quiet quietly silence silent dnd hush".split()), ("be_quiet",)),
    (frozenset("changed replaced cleaned mowed serviced descaled last often overdue chore chores".split()), ("did_it", "when_last")),
    (frozenset("lent lend borrow borrowed borrowing loan loaned returned back".split()), ("lend", "lent_and_borrowed", "returned")),
    (frozenset("stopwatch".split()), ("stopwatch",)),
    # 7.27: music by voice (app/plugins/builtin/music.py)
    (frozenset("music song songs playing play album artist playlist radio jazz rock pause speaker speakers tune tunes sings singing".split()),
     ("music_", "home_assistant_media_control")),
    (frozenset("look see outside snooping intruder somebody someone door doorbell front porch driveway yard".split()), ("frigate_look_at_camera", "frigate_recent_events")),
    (frozenset("crash crashing falling down keeps restarting".split()), ("docker_", "remediation_status")),
    (
        frozenset("standard standards clause as3500 as/nzs guideline guidelines authority code engineering civil hydraulic hydraulics "
                  "stormwater sewer sewerage drainage culvert pit pits".split()),
        ("engineering_standards_search", "sirishydro_ask"),
    ),
    (
        frozenset("calculate calculation calculator manning pipe pipes flow capacity grade slope velocity headloss head weir orifice "
                  "detention rational catchment runoff hazen-williams darcy pump buoyancy channel".split()),
        ("engineering_calculate", "engineering_calculators"),
    ),
    (frozenset("project projects job jobs".split()), ("engineering_projects",)),
    (frozenset("sirisos apd reviewer archive gvw timesheet timesheets sirisdrone apps app tile tiles".split()), ("sirisos_apps_status",)),
    (
        frozenset("cpd career chartered chartership cpeng charter registration registered register ner rpe rpev competency competencies "
                  "promotion progression mieaust ea".split()),
        ("career_",),
    ),
]

_HINT_WEIGHT = 4.0
_PER_GROUP = 2
_SEMANTIC_TOP = 12
_SEMANTIC_WEIGHT = 5.0
# 4.66: fewer still when some tools clearly fit better: one scoring under this share of the best is left out, always
# keeping the best few by score, the few closest in meaning and the best of each family the message hints at. On the eval cases 0.4 lost nothing; 0.5 did.
_NEAR_BEST = 0.4
_ALWAYS_BEST = 5
_ALWAYS_CLOSEST = 3
_ALWAYS_HINTED = 1
_FORGET = frozenset("forget delete remove wrong erase".split())
# The model comparison (app/evals/compare.py) turns the narrowing off for one question at a time.
NARROW: ContextVar[bool | None] = ContextVar("tool_narrowing", default=None)


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _tokens(text: str) -> list[str]:
    out = []
    for word in _WORD_RE.findall(text.lower()):
        if word in _STOPWORDS or len(word) < 3:
            continue
        # crude plural stemming: "lights" -> "light"
        out.append(word[:-1] if word.endswith("s") and len(word) > 3 else word)
    return out


def _spec_name(spec: dict[str, Any]) -> str:
    return spec["function"]["name"]


class ToolSelector:
    def __init__(self, max_tools: int = 20, embed: Embedder | None = None, narrow: bool = False) -> None:
        self.max_tools = max_tools
        self.narrow = narrow
        self.embed = embed
        self._doc_cache: dict[str, set[str]] = {}
        self._idf: dict[str, float] = {}
        self._idf_for: int = -1
        self._vectors: dict[str, tuple[str, list[float]]] = {}

    def _semantic_bonus(self, prompt: str, specs: list[dict[str, Any]]) -> dict[str, float]:
        """Rank-based bonus for the tools closest in meaning to `prompt`."""
        if self.embed is None:
            return {}
        try:
            texts = {
                _spec_name(s): f"{_spec_name(s).replace('_', ' ')}: {s['function'].get('description') or ''}" for s in specs
            }
            missing = [n for n, t in texts.items() if self._vectors.get(n, ("", []))[0] != t]
            if missing:
                vectors = self.embed([texts[n] for n in missing])
                for name, vector in zip(missing, vectors, strict=True):
                    self._vectors[name] = (texts[name], vector)
            query = self.embed([prompt])[0]
        except Exception:
            logger.warning("Embedding tools for selection failed; using keywords only", exc_info=True)
            return {}
        ranked = sorted(texts, key=lambda n: _cosine(query, self._vectors[n][1]), reverse=True)[:_SEMANTIC_TOP]
        return {name: _SEMANTIC_WEIGHT * (1 - rank / _SEMANTIC_TOP) for rank, name in enumerate(ranked)}

    def _prepare(self, specs: list[dict[str, Any]]) -> None:
        # 7.27: keyed on the descriptions too, since a learned fix (app/learning/fixes.py) adds examples to one.
        key = hash(tuple((s["function"]["name"], s["function"].get("description") or "") for s in specs))
        if self._idf_for == key:
            return
        self._doc_cache = {}
        df: dict[str, int] = {}
        for spec in specs:
            fn = spec["function"]
            words = set(_tokens(fn["name"].replace("_", " ") + " " + (fn.get("description") or "")))
            self._doc_cache[fn["name"]] = words
            for w in words:
                df[w] = df.get(w, 0) + 1
        n = max(len(specs), 1)
        self._idf = {w: math.log(1 + n / c) for w, c in df.items()}
        self._idf_for = key

    def select(
        self,
        prompt: str,
        specs: list[dict[str, Any]],
        recent_tool_names: Iterable[str] = (),
    ) -> list[dict[str, Any]]:
        if self.max_tools <= 0 or len(specs) <= self.max_tools:
            return specs
        self._prepare(specs)

        prompt_tokens = set(_tokens(prompt))
        raw_words = set(_WORD_RE.findall(prompt.lower()))
        hinted: list[str] = []
        groups: list[tuple[str, ...]] = []
        for words, prefixes in _HINTS:
            if raw_words & words or prompt_tokens & words:
                hinted.extend(prefixes)
                groups.append(prefixes)

        semantic = self._semantic_bonus(prompt, specs)
        scores: dict[str, float] = {}
        for spec in specs:
            name = _spec_name(spec)
            score = sum(self._idf.get(w, 0.0) for w in prompt_tokens & self._doc_cache.get(name, set()))
            if any(name == h or (h.endswith("_") and name.startswith(h)) for h in hinted):
                score += _HINT_WEIGHT
            scores[name] = score + semantic.get(name, 0.0)

        recent = set(recent_tool_names)
        keep: set[str] = {n for n in CORE_TOOLS} | recent
        by_name = {_spec_name(s): s for s in specs}
        keep &= set(by_name)
        # Every family the message points at gets its best couple of tools
        # first: "who's at the front door?" hints both Home Assistant (17
        # tools) and the cameras, and on a tie the bigger family used to
        # fill the whole cap (found by the tool-choice evals).
        hinted: set[str] = set()   # each family's best, which narrowing below leaves alone
        for prefixes in groups:
            members = [n for n in scores if any(n == h or (h.endswith("_") and n.startswith(h)) for h in prefixes)]
            for name in sorted(members, key=lambda n: -scores[n])[:_PER_GROUP]:
                if len(keep) < self.max_tools:
                    keep.add(name)
            hinted |= set(sorted(members, key=lambda n: -scores[n])[:_ALWAYS_HINTED])
        for name, score in sorted(scores.items(), key=lambda kv: -kv[1]):
            if len(keep) >= self.max_tools:
                break
            if score > 0:
                keep.add(name)
        override = NARROW.get()
        if self.narrow if override is None else override:
            extra = sorted((n for n in keep if n not in CORE_TOOLS and n not in recent), key=lambda n: -scores[n])
            closest = set(sorted(semantic, key=lambda n: -semantic[n])[:_ALWAYS_CLOSEST])
            floor = _NEAR_BEST * scores[extra[0]] if extra else 0.0
            keep -= {n for i, n in enumerate(extra) if i >= _ALWAYS_BEST and scores[n] < floor and n not in closest and n not in hinted}
            if "delete_memory" not in recent and not raw_words & _FORGET:
                keep.discard("delete_memory")
        # 4.48: a tool that's only right when asked for by name gives way to the everyday one beside it.
        for name, (instead, words) in _GIVES_WAY.items():
            if name in keep and instead in by_name and not raw_words & words:
                keep.discard(name)
                keep.add(instead)
        # Preserve the registry's own order so the prompt stays stable.
        return [s for s in specs if _spec_name(s) in keep]
