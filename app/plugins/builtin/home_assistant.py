"""Home Assistant tools.

Deliberately generic -- domain/service/entity_id, the same shape Home
Assistant's own service-call model uses -- rather than one tool per device,
so this works for whatever's actually in a given homelab without code
changes. Registered only when SIRISAI_HOME_ASSISTANT_BASE_URL and
SIRISAI_HOME_ASSISTANT_TOKEN are both set (see app/core/siris.py); until
then SirisAI simply doesn't offer these tools to the model.
"""

import difflib
import re
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from app.home_assistant import came_true
from app.home_assistant.client import HomeAssistantClient
from app.memory.events import EventMemoryStore
from app.plugins.base import Tool, ToolPermission, ToolVerification

# How close a name_hint word has to be to some word actually in an entity's
# id/friendly name to count as a match when it isn't a literal substring
# (a user-requested hardening pass: matching used to require every word to
# appear verbatim -- "lounge lamp" would never match a "Lounge Light" entity,
# and a one-letter typo like "loung" would never match "lounge" at all).
# 0.8 is deliberately conservative: it catches a typo or a simple plural
# ("lamp" vs "lamps", ratio ~0.89) without also catching genuinely different
# words that happen to share a few letters. This is still literal/fuzzy
# *spelling* tolerance, not semantic understanding -- "lamp" won't match
# "light" (they don't look alike), only sound-alike/spelled-alike variants
# of the words already present. Real synonym matching would need embedding
# search, a much larger change; this is scoped to what "a slight variation"
# actually asked for.
_FUZZY_MATCH_CUTOFF = 0.8


def _word_in(word: str, haystack: str, words: list[str]) -> bool:
    """A short word has to be a word of the name, or start one ("bed" in "Bedroom"). 4.87.0: any run of letters
    counted, so "turn it off" was the k-it-chen light and "the ac" the terr-ac-e."""
    if len(word) >= 4:
        return word in haystack
    if len(word) == 3:
        return any(w.startswith(word) for w in words) or word in ("fan", "led") and word in haystack
    return any(re.fullmatch(rf"{re.escape(word)}(?:s|\d+)?", w) or word in ("tv", "pc", "ac") and w.endswith(word) for w in words)


def _entity_name_matches(name_hint_words: list[str], haystack: str) -> bool:
    """Whether every word in `name_hint_words` is present in `haystack`
    (entity_id + friendly name, already lowercased) -- literally, as
    before, or as a close spelling match against one of haystack's own
    words. Order-independent either way, same as the original
    substring-only check."""
    haystack_words = haystack.replace(".", " ").replace("_", " ").replace("-", " ").split()
    for word in name_hint_words:
        if _word_in(word, haystack, haystack_words):
            continue
        if difflib.get_close_matches(word, haystack_words, n=1, cutoff=_FUZZY_MATCH_CUTOFF):
            continue
        return False
    return True

# 4.42: words in a name that say nothing about which device it is. "the Bat Symbol" had to match "the" as well,
# so the nightly self-test's "Is the Bat Symbol on or off right now?" found nothing three nights running.
_FILLER = frozenset("the a an my our your is are it its please right now currently status state on off in of".split())


def name_words(text: str) -> list[str]:
    """A loose name as the words that identify it: lowercased, punctuation and filler words gone."""
    cleaned = "".join(ch if ch.isalnum() else " " for ch in str(text).lower())
    words = [w for w in cleaned.split() if w not in _FILLER]
    return words or cleaned.split()


def _friendly(state: dict) -> str:
    return str((state.get("attributes") or {}).get("friendly_name") or "")


def find_by_name(client: "HomeAssistantClient", text: str, domain: str | None = None) -> list[dict]:
    """4.42: entities a loose name or a guessed entity_id points at, best first.

    An exact friendly name ("Bat Symbol") wins outright; then every word matching the friendly name or entity_id
    (spelling-tolerant); entities in `domain` come before others, which are only looked at when `domain` has none."""
    words = name_words(text)
    if not words:
        return []
    target = " ".join(words)

    def ranked(states: list[dict]) -> list[dict]:
        exact = [st for st in states if " ".join(name_words(_friendly(st))) == target]
        hits = [st for st in states if st not in exact and _entity_name_matches(words, f"{st['entity_id']} {_friendly(st)}".lower())]
        # Exact names first, then the fewest extra words: "Bat Symbol" before "Bat Symbol Plug".
        return exact + sorted(hits, key=lambda st: (len(name_words(_friendly(st)) or st["entity_id"].split("_")), st["entity_id"]))

    if domain:
        found = ranked(client.list_states(domain=domain))
        if found:
            return found
    return ranked(client.list_states())


# How long verify() waits for a device's reported state to catch up with
# the call (found live, 2026-09-19: a real light accepted turn_on and was
# "on" 2 seconds later, but verify() read it back instantly, saw "off",
# and recorded verified=False -- a false alarm on every toggle of a
# device that's slow to report). Polls up to _VERIFY_ATTEMPTS times,
# _VERIFY_POLL_SECONDS apart, and stops the moment the state matches, so
# a fast device costs nothing extra and only a genuinely-wrong state
# (offline/unavailable) pays the full wait.
_VERIFY_ATTEMPTS = 4
_VERIFY_POLL_SECONDS = 1.0

# Always require confirmation for these domains, even when
# SIRISAI_HOME_ASSISTANT_NO_CONFIRM_DOMAINS is "*" (every other domain) --
# a direct user request: physical security (a door lock, and a garage
# door, which Home Assistant models as a `cover` entity) should never be
# auto-approved just because "everything else" is. Not configurable, same
# reasoning as HomeAssistantCreateAutomationTool/DeleteAutomationTool's
# unconditional CONFIRM_REQUIRED.
_ALWAYS_CONFIRM_DOMAINS = {"lock", "cover"}


_TARGET_KEYWORDS = {"all", "none"}


# 4.48: kinds of thing a question can be about, and the domains Home Assistant keeps them in.
_KIND_DOMAINS: dict[str, tuple[str, ...]] = {
    "door": ("lock", "cover", "binary_sensor"), "lock": ("lock",), "garage": ("cover", "binary_sensor"),
    "gate": ("cover", "lock", "binary_sensor"), "window": ("binary_sensor", "cover"), "blind": ("cover",),
    "temperature": ("sensor", "climate"), "thermostat": ("climate",), "light": ("light",), "lamp": ("light",),
}
_MAX_LISTED = 40


def _no_such_entity(client: HomeAssistantClient, entity_id: str, domain: str, object_id: str) -> dict[str, Any]:
    """What to say when nothing matches a guessed entity: every entity of that kind with its state (so "are any lights
    on?" is answered from the real lights), or plainly that Home Assistant has none of that kind."""
    words = name_words(object_id)
    domains = [domain] if domain else []
    for word in words:
        for kind, kind_domains in _KIND_DOMAINS.items():
            if word.startswith(kind):
                domains += [d for d in kind_domains if d not in domains]
    listed: list[dict[str, Any]] = []
    empty: list[str] = []
    for d in domains:
        states = client.list_states(domain=d)
        if d in ("binary_sensor", "sensor"):  # thousands of sensors: only the ones of the kind asked about
            kinds = [w for w in words if len(w) > 2]
            states = [st for st in states if any(w in f"{st['entity_id']} {_friendly(st)}".lower() for w in kinds)]
        if not states:
            empty.append(d)
        listed += [{"entity_id": st["entity_id"], "friendly_name": _friendly(st) or None, "state": st.get("state")}
                   for st in states[:_MAX_LISTED]]
    out: dict[str, Any] = {"error": f"There's no entity '{entity_id}' in Home Assistant.", "found": False, "did_you_mean": []}
    outside = " For the weather outside use weather_current." if domain == "sensor" or {"outside", "outdoor", "weather"} & set(words) else ""
    if listed:
        out["entities_of_that_kind"] = listed
        out["hint"] = ("Nothing has that exact name. These are all of that kind, each with its current state: answer from "
                       "them (e.g. which are on), or ask which one was meant." + outside)
    else:
        out["hint"] = (f"Home Assistant has nothing like '{' '.join(words) or entity_id}'"
                       + (f" (no {', '.join(empty)} entities of that kind)" if empty else "")
                       + ". Say so plainly; don't guess its state." + outside)
    return out


class HomeAssistantListEntitiesTool(Tool):
    name = "home_assistant_list_entities"
    description = (
        "List Home Assistant entities and their current state. Optionally filter by "
        "domain (e.g. 'light', 'switch', 'sensor', 'climate', 'lock', 'cover') to narrow down a large "
        "home. Use for questions about several things or a kind of thing: 'are any lights on?', "
        "'what's the temperature inside?', 'is anything unlocked?' (filter by domain and read the states). "
        "Also to discover entity_ids before calling home_assistant_get_state or home_assistant_call_service."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "domain": {
                "type": "string",
                "description": "Optional Home Assistant domain to filter by, e.g. 'light' or 'switch'.",
            },
        },
        "required": [],
    }

    def __init__(self, client: HomeAssistantClient) -> None:
        self._client = client

    def run(self, domain: str | None = None, **kwargs: Any) -> Any:
        return [
            {
                "entity_id": s["entity_id"],
                "name": s.get("attributes", {}).get("friendly_name"),
                "state": s["state"],
                # A room or a group is a light too: with what's in it, the same lamp isn't counted twice.
                **({"members": inside} if isinstance(inside := s.get("attributes", {}).get("entity_id"), list) and inside else {}),
                # 4.89.1: a door, a doorbell's motion and a door sensor's battery are all "binary_sensor.door..."
                **({"type": s["attributes"]["device_class"]} if domain == "binary_sensor" and (s.get("attributes") or {}).get("device_class") else {}),
            }
            for s in self._client.list_states(domain=domain)
        ]


class HomeAssistantGetStateTool(Tool):
    name = "home_assistant_get_state"
    description = (
        "Get the current state and attributes of one Home Assistant device or sensor in the house "
        "(a light, door, lock, room temperature). entity_id may also be the device's name as the user said it "
        "(e.g. 'Bat Symbol'): it's looked up by name. Don't make up an id like light.living_room: for 'are any "
        "lights on' or 'is the door locked' use home_assistant_list_entities with a domain. For the weather "
        "outside use weather_current."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "entity_id": {
                "type": "string",
                "description": "The entity to look up, e.g. 'light.living_room'.",
            },
        },
        "required": ["entity_id"],
    }

    def __init__(self, client: HomeAssistantClient) -> None:
        self._client = client

    def run(self, entity_id: str = "", **kwargs: Any) -> Any:
        state = self._client.get_state_or_none(entity_id)
        if state is not None:
            return state
        # 6.07: the model often guesses an id from the name ("light.tv_light_3"
        # for light.lounge_tv_light_3, "sensor.outside_temperature"), and the
        # 404 ended the turn (found by the nightly self-test). One close match
        # in the same domain is used, with a note; otherwise say so, with the
        # candidates, so the model can pick one or try another tool.
        # 4.42: a name instead of an id ("Bat Symbol", "bat_symbol"), filler in a guessed id ("light.the_bat_symbol"),
        # or a guess in the wrong domain are looked up by name too, across every domain when the guessed one has none.
        domain, dot, object_id = entity_id.partition(".")
        if not dot:
            domain, object_id = "", entity_id
        known_domain = bool(domain) and domain.isidentifier() and domain.islower()
        candidates = find_by_name(self._client, object_id, domain if known_domain else None)
        if len(candidates) == 1 or (candidates and " ".join(name_words(_friendly(candidates[0]))) == " ".join(name_words(object_id))):
            return {**candidates[0], "note": f"'{entity_id}' doesn't exist -- this is '{candidates[0]['entity_id']}' ({_friendly(candidates[0]) or 'no name'})."}
        if not candidates:
            # 4.48: nothing by that name. A guessed id for a kind of thing ("light.living_room" for "are any lights
            # on?", "binary_sensor.front_door") ended in an error the model answered over anyway ("the living room
            # light is off" with 8 lights on; "the garage door is closed" with no garage door in Home Assistant).
            # Now the answer comes with every entity of that kind and its state, or says there are none.
            return _no_such_entity(self._client, entity_id, domain if known_domain else "", object_id)
        return {
            "error": f"There's no entity '{entity_id}' in Home Assistant.",
            "did_you_mean": [
                {"entity_id": st["entity_id"], "friendly_name": _friendly(st) or None, "state": st.get("state")}
                for st in candidates[:8]
            ],
            "hint": ("Each one's state is above: answer from the one meant, or ask which." if candidates else
                     "Use home_assistant_resolve_entity to find it by name")
            + (", or weather_current for the weather outside." if domain == "sensor" and not candidates else "" if candidates else "."),
        }


class HomeAssistantResolveEntityTool(Tool):
    name = "home_assistant_resolve_entity"
    description = (
        "Find Home Assistant entities matching a loose name (e.g. 'office light' or 'front "
        "door'), checking both entity_id and friendly name. Tolerant of small spelling "
        "variations and plurals (e.g. 'lounge lamps' still matches an entity named 'Lounge "
        "Lamp') -- but not synonyms for a different word entirely. Returns every match, not "
        "just the best one -- use this before calling home_assistant_call_service on something "
        "the user referred to by description rather than an exact entity_id, and if "
        "`ambiguous` comes back true, ask which one was meant rather than guessing."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "name_hint": {
                "type": "string",
                "description": "Loose name or description to match, e.g. 'office light'.",
            },
            "domain": {
                "type": "string",
                "description": "Optional Home Assistant domain to narrow the search, e.g. 'light'.",
            },
        },
        "required": ["name_hint"],
    }

    def __init__(self, client: HomeAssistantClient) -> None:
        self._client = client

    def run(self, name_hint: str = "", domain: str | None = None, **kwargs: Any) -> Any:
        # 4.42: filler words ("the", "is", "on or off") and punctuation no longer have to match; an exact friendly
        # name is the one meant even when longer names share its words ("Bat Symbol" over "Bat Symbol Plug").
        found = find_by_name(self._client, name_hint, domain)
        matches = [{"entity_id": st["entity_id"], "friendly_name": _friendly(st) or None, "state": st["state"]} for st in found]
        exact = bool(found) and " ".join(name_words(_friendly(found[0]))) == " ".join(name_words(name_hint))
        out: dict[str, Any] = {"matches": matches, "ambiguous": len(matches) > 1 and not exact}
        if exact and len(matches) >= 1:
            out["best"] = matches[0]
        return out


class HomeAssistantCallServiceTool(Tool):
    name = "home_assistant_call_service"
    description = (
        "Call any Home Assistant service to control a device -- e.g. domain='light', "
        "service='turn_on', entity_id='light.living_room'. The same request however it's "
        "phrased -- 'turn off the lounge lamps' and 'turn the lounge lamps off' both mean "
        "service='turn_off' -- what matters is the verb and the device, not their order. Use "
        "home_assistant_resolve_entity first if you don't know the exact entity_id -- if you "
        "give one that doesn't exist anyway, this still checks for a single close match "
        "before giving up. Extra service-specific fields (like 'brightness_pct' or "
        "'temperature') go in service_data."
    )
    # Arbitrary/unbounded: this can call *any* Home Assistant service --
    # including ones with real physical consequences (unlocking a door,
    # disarming an alarm) that a routine "turn on the light" doesn't carry.
    # CONFIRM_REQUIRED by default; needs_confirmation() below narrows that
    # per-call via a configurable domain allowlist (a direct user request
    # -- lights/switches/etc shouldn't need confirming every time --
    # rather than removing confirmation outright, which would drop the
    # safety net for locks/alarms/covers too).
    permission = ToolPermission.CONFIRM_REQUIRED
    parameters = {
        "type": "object",
        "properties": {
            "domain": {
                "type": "string",
                "description": "Service domain, e.g. 'light', 'switch', 'climate'.",
            },
            "service": {
                "type": "string",
                "description": "Service to call, e.g. 'turn_on', 'turn_off', 'toggle', 'set_temperature'.",
            },
            "entity_id": {
                "type": "string",
                "description": "The entity to target, e.g. 'light.living_room', or 'all' for every entity in the domain.",
            },
            "service_data": {
                "type": "object",
                "description": "Extra service-specific fields, e.g. {'brightness_pct': 50}.",
            },
        },
        "required": ["domain", "service"],
    }

    def __init__(
        self,
        client: HomeAssistantClient,
        events: EventMemoryStore,
        no_confirm_domains: list[str] | None = None,
    ) -> None:
        self._client = client
        self._events = events
        self._no_confirm_domains = set(no_confirm_domains or [])

    def needs_confirmation(self, arguments: dict[str, Any]) -> bool:
        """Skips confirmation for a call whose `domain` is in
        SIRISAI_HOME_ASSISTANT_NO_CONFIRM_DOMAINS -- everything else
        (an unconfigured/empty allowlist means everything) still needs
        it, same as before this existed. A single "*" in the allowlist
        means every domain, EXCEPT _ALWAYS_CONFIRM_DOMAINS (lock, cover),
        which always need it regardless -- that floor can't be bypassed
        by "*" or by explicitly listing "lock"/"cover" either."""
        domain = arguments.get("domain")
        if domain in _ALWAYS_CONFIRM_DOMAINS:
            return True
        if "*" in self._no_confirm_domains:
            return False
        return domain not in self._no_confirm_domains

    def run(
        self,
        domain: str = "",
        service: str = "",
        entity_id: str | list[str] | None = None,
        service_data: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> Any:
        target_entity_id = entity_id
        resolution_note: str | None = None
        # Fuzzy fallback (a user-requested hardening pass): the model is
        # supposed to call home_assistant_resolve_entity first when it
        # doesn't already know the exact entity_id, but when it skips
        # that and guesses wrong, this used to just fail/no-op against
        # Home Assistant with no recovery. Only ever substitutes when
        # exactly one same-domain entity is a close spelling match --
        # zero or multiple candidates fall through to the original
        # (still-wrong) entity_id, same "let it fail/no-op rather than
        # guess among several" caution home_assistant_resolve_entity's
        # own `ambiguous` flag already uses.
        # "all"/"none" are Home Assistant keywords and a list is explicit --
        # only a single entity id can be a misspelling worth resolving (found
        # while building protocols: "all" fuzzy-matched light.hall, so "turn
        # off all lights" would have turned off just the hall).
        single = isinstance(entity_id, str) and entity_id.lower() not in _TARGET_KEYWORDS
        if single and entity_id and self._client.get_state_or_none(entity_id) is None:
            target_entity_id, resolution_note = self._resolve_fallback(domain, entity_id)

        result = self._client.call_service(
            domain, service, entity_id=target_entity_id, **(service_data or {})
        )
        # Behavioral pattern anomalies (milestone 41): log this as an
        # Event, grouped by "{domain}.{service}" + entity_id (e.g.
        # "light.turn_off" on "light.office"), so EventMemoryStore's
        # existing timing-baseline machinery (37) can learn when this
        # normally happens and flag it when it doesn't -- "the office
        # lights are usually off by 11" is the same shape of anomaly as
        # "the backup didn't run", once the action is visible as a
        # recurring Event signature. No new detection logic needed:
        # event_timing_check already does the rest once this exists.
        self._events.log_event(
            f"{domain}.{service}",
            entity_name=", ".join(target_entity_id) if isinstance(target_entity_id, list) else target_entity_id,
            source="home_assistant_call_service",
        )
        if resolution_note:
            # Wrapped rather than returned bare: callers (verify() here,
            # and anyone reading /siris/activity) need to know the
            # substitution happened and what it actually ran against.
            # Unwrapped in the common case (no substitution) so every
            # existing caller/test of the normal path is unaffected.
            return {"result": result, "resolved_entity_id": target_entity_id, "note": resolution_note}
        return result

    def _resolve_fallback(self, domain: str, entity_id: str) -> tuple[str, str | None]:
        """entity_id doesn't exist -- see if exactly one same-domain
        entity is a close spelling match (same tokenize-and-compare
        helper home_assistant_resolve_entity uses), same discipline: one
        match substitutes, zero or several leave `entity_id` untouched
        rather than guess."""
        states = self._client.list_states(domain=domain)
        needle_words = entity_id.lower().replace(".", " ").replace("_", " ").replace("-", " ").split()
        candidates = [
            state["entity_id"]
            for state in states
            if _entity_name_matches(
                needle_words,
                f"{state['entity_id']} {state.get('attributes', {}).get('friendly_name', '')}".lower(),
            )
        ]
        if len(candidates) == 1:
            return candidates[0], f"'{entity_id}' doesn't exist -- matched it to '{candidates[0]}' instead."
        return entity_id, None

    def verify(self, arguments: dict[str, Any], result: Any) -> ToolVerification:
        """Independent check that the call actually took effect, not just
        that Home Assistant's API accepted it (milestone 65): a device
        that's off the network is the common failure. What counts as done
        for each kind of device is app/home_assistant/came_true.py; anything
        with no one right answer (a scene, a slow fade) raises
        `NotImplementedError`.

        Checks the entity the call actually ran against: when run()'s fuzzy
        fallback substituted a different entity_id, `result` carries
        `resolved_entity_id`."""
        entity = result["resolved_entity_id"] if isinstance(result, dict) and "resolved_entity_id" in result else arguments.get("entity_id")
        domain, service, data = str(arguments.get("domain") or ""), str(arguments.get("service") or ""), arguments.get("service_data") or {}
        if not entity or not came_true.checkable(domain, service, data) or (isinstance(entity, str) and entity.lower() == "none"):
            raise NotImplementedError(f"{self.name} does not support verify for this domain/service")
        return _came_true(self._client, domain, service, data, entity)

    def again(self, arguments: dict[str, Any], missed: tuple[str, ...], since: datetime) -> tuple[str, dict[str, Any]]:
        """Once more, to the ones that missed it (app/core/followup.py)."""
        domain, service, data = str(arguments.get("domain") or ""), str(arguments.get("service") or ""), arguments.get("service_data") or {}
        if not came_true.repeatable(domain, service, data):
            return "no", {}
        to = [e for e in missed if not _used_since(self._client, e, since)]
        if not to:
            return "left", {}
        target = to[0] if len(to) == 1 else to
        self._client.call_service(domain, service, entity_id=target, **data)  # type: ignore[arg-type]
        return "sent", {**arguments, "entity_id": target}


def _used_since(client: HomeAssistantClient, entity_id: str, since: datetime) -> bool:
    """Someone has used it since: it answers, and it changed well after it was asked. One that's just come back to life
    changed too, out of "unavailable", and that's when to ask it again."""
    state = client.get_state_or_none(entity_id) or {}
    try:
        changed = datetime.fromisoformat(str(state["last_changed"]).replace("Z", "+00:00"))
        if state.get("state") in came_true.GONE or changed <= since + timedelta(seconds=5):
            return False
        before = [s for at, s in client.get_history_many([entity_id], since, datetime.now(UTC)).get(entity_id, []) if at < changed]
        return bool(before) and before[-1] not in came_true.GONE
    except Exception:  # noqa: BLE001 - can't tell: once more does no harm
        return False


def _came_true(client: HomeAssistantClient, domain: str, service: str, data: dict[str, Any], entity: str | list[str]) -> ToolVerification:
    """Looks until everything's as asked, or a few seconds have passed. All of them are looked at together, so ten lights
    take no longer than one, and one that isn't responding isn't waited for."""
    everything = isinstance(entity, str) and entity.lower() == "all"
    found: dict[str, tuple[str, str]] = {}
    for attempt in range(_VERIFY_ATTEMPTS):
        states: dict[str, dict[str, Any] | None]
        if everything:   # the ones that aren't responding were probably unplugged long ago, and aren't news
            states = {s["entity_id"]: s for s in client.list_states(domain=domain) if s.get("state") not in came_true.GONE}
        elif isinstance(entity, list):
            every = {s["entity_id"]: s for s in client.list_states()}
            states = {e: every.get(e) for e in entity}
        else:
            states = {str(entity): client.get_state(str(entity))}
        found = {e: came_true.look(e, service, data, s) for e, s in states.items()}
        if all(how in ("so", "gone") for how, _ in found.values()):
            break
        if attempt < _VERIFY_ATTEMPTS - 1:
            time.sleep(_VERIFY_POLL_SECONDS)
    bad = {e: words for e, (how, words) in found.items() if how in ("not", "gone")}
    if bad:
        said = came_true.together(list(bad.values()))
        return ToolVerification(verified=False, detail=f"{said[:1].upper()}{said[1:]}.", missed=tuple(bad))
    moving = {e: words for e, (how, words) in found.items() if how == "moving"}
    if moving:
        said = "; ".join(moving.values())
        return ToolVerification(verified=False, detail=f"{said[:1].upper()}{said[1:]}.", missed=tuple(moving), pending=True)
    said = next(iter(found.values()))[1] if len(found) == 1 else f"all {len(found)} are as asked"
    return ToolVerification(verified=True, detail=f"{said[:1].upper()}{said[1:]}.")


def _normalize_automation_actions(actions: list[Any]) -> list[Any]:
    """Home Assistant wants `{"service": "light.turn_off", ...}`. The model
    often writes `{"domain": "light", "service": "turn_off", ...}` (found
    live: HA rejected it with a 400). Rewrite that shape; leave anything
    else exactly as given."""
    fixed: list[Any] = []
    for item in actions:
        if isinstance(item, dict) and "domain" in item and isinstance(item.get("service"), str) and "." not in item["service"]:
            item = {**item}
            item["service"] = f"{item.pop('domain')}.{item['service']}"
        fixed.append(item)
    return fixed


class HomeAssistantCreateAutomationTool(Tool):
    name = "home_assistant_create_automation"
    description = (
        "Create a new Home Assistant automation -- a standing rule that keeps firing on its own "
        "(e.g. 'if motion is detected and it's dark, turn on the hallway light'), not a one-off "
        "action. trigger/condition/action use Home Assistant's own automation YAML shape (the same "
        "one used in automations.yaml or the UI's 'edit in YAML' view) -- pass them through as you "
        "already know them, they aren't re-validated here. Use home_assistant_list_entities first "
        "to find real entity_ids for the trigger/condition/action to reference. Use "
        "home_assistant_list_entities with domain='automation' to see automations that already exist."
    )
    # CONFIRM_REQUIRED, and deliberately not eligible for the
    # SIRISAI_HOME_ASSISTANT_NO_CONFIRM_DOMAINS allowlist that
    # HomeAssistantCallServiceTool.needs_confirmation() checks (this is a
    # separate Tool class, so it just gets Tool.needs_confirmation()'s
    # default of True, unconditionally) -- creating a standing automation
    # is a different order of consequence than one call_service
    # invocation. A one-off "turn on the kitchen light" being allowlisted
    # says nothing about whether "always turn on the kitchen light when
    # motion is detected, forever, until someone notices and removes it"
    # should skip a human actually looking at it first.
    permission = ToolPermission.CONFIRM_REQUIRED
    parameters = {
        "type": "object",
        "properties": {
            "alias": {
                "type": "string",
                "description": "The automation's display name in Home Assistant.",
            },
            "trigger": {
                "type": "array",
                "items": {"type": "object"},
                "description": "One or more Home Assistant triggers, e.g. "
                "[{'platform': 'state', 'entity_id': 'binary_sensor.hallway_motion', 'to': 'on'}].",
            },
            "action": {
                "type": "array",
                "items": {"type": "object"},
                "description": "One or more Home Assistant actions, e.g. "
                "[{'service': 'light.turn_on', 'target': {'entity_id': 'light.hallway'}}]. Put the "
                "domain and service together as 'light.turn_on' in one 'service' key -- never separate "
                "'domain' and 'service' keys.",
            },
            "condition": {
                "type": "array",
                "items": {"type": "object"},
                "description": "Optional conditions that must also hold, e.g. "
                "[{'condition': 'sun', 'after': 'sunset'}].",
            },
            "mode": {
                "type": "string",
                "description": "Optional: how overlapping runs are handled -- 'single' (default), "
                "'restart', 'queued', or 'parallel'.",
            },
            "description": {
                "type": "string",
                "description": "Optional longer description of what this does.",
            },
        },
        "required": ["alias", "trigger", "action"],
    }

    def __init__(self, client: HomeAssistantClient) -> None:
        self._client = client

    def run(
        self,
        alias: str = "",
        trigger: list[dict[str, Any]] | None = None,
        action: list[dict[str, Any]] | None = None,
        condition: list[dict[str, Any]] | None = None,
        mode: str | None = None,
        description: str | None = None,
        **kwargs: Any,
    ) -> Any:
        # Never an automation that unlocks, opens or disarms by itself (4.6).
        from app.automations import guard

        guard.check(action or [])
        return self._client.create_automation(
            alias,
            trigger or [],
            _normalize_automation_actions(action or []),
            condition=condition,
            mode=mode,
            description=description,
        )

    def dry_run(self, **kwargs: Any) -> Any:
        """The draft in plain English, and whether the safety floor would
        refuse it (app/automations/guard.py)."""
        from app.automations import guard

        return {"would_create": kwargs.get("alias"), "summary": guard.summarize(kwargs), "refused": guard.problems(kwargs.get("action") or [])}

    def verify(self, arguments: dict[str, Any], result: Any) -> ToolVerification:
        """Same gap as HomeAssistantCallServiceTool.verify() (milestone
        65): create_automation() hitting HA's config-editor endpoint
        without raising doesn't prove the automation actually persisted
        -- that endpoint isn't part of HA's documented REST API (see
        app/home_assistant/client.py's module docstring), so a
        malformed payload or a version mismatch is exactly the kind of
        thing that could accept the write and not actually register it.
        Re-lists domain='automation' entities and checks the new
        automation_id shows up among their `id` attributes -- the same
        lookup this client's own docstring describes as the only way to
        find an automation's id from its entity."""
        automation_id = (
            result.get("automation_id") if isinstance(result, dict) else None
        )
        if not automation_id:
            raise NotImplementedError(
                f"{self.name} does not support verify without an automation_id"
            )

        # A new automation registers a moment after HA accepts it, so poll
        # instead of reading once (same race as call_service's verify()).
        found = False
        for attempt in range(_VERIFY_ATTEMPTS):
            automations = self._client.list_states(domain="automation")
            found = any(a.get("attributes", {}).get("id") == automation_id for a in automations)
            if found:
                break
            if attempt < _VERIFY_ATTEMPTS - 1:
                time.sleep(_VERIFY_POLL_SECONDS)
        if found:
            return ToolVerification(
                verified=True, detail=f"Automation {automation_id} confirmed present."
            )
        return ToolVerification(
            verified=False,
            detail=f"Automation {automation_id} not found among registered automations.",
        )


class HomeAssistantGetLogbookTool(Tool):
    name = "home_assistant_get_logbook"
    description = (
        "Look up Home Assistant's logbook -- what happened and, where Home Assistant knows it, "
        "why (which automation or entity caused it) -- not just current state. Use this to "
        "answer 'why did X happen' questions (e.g. 'why did the hallway light turn on') by "
        "inspecting recent history for that entity, or omit entity_id for the whole home's "
        "recent activity. entity_id must be the real Home Assistant id (e.g. 'light.hallway'), "
        "not a friendly name -- use home_assistant_list_entities first if you don't know it."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "entity_id": {
                "type": "string",
                "description": "Optional entity to filter to, e.g. 'light.hallway'. Omit for everything.",
            },
            "hours": {
                "type": "integer",
                "description": "How far back to look, in hours. Defaults to 24.",
            },
        },
        "required": [],
    }

    def __init__(self, client: HomeAssistantClient) -> None:
        self._client = client

    def run(self, entity_id: str | None = None, hours: int = 24, **kwargs: Any) -> Any:
        since = datetime.now(UTC) - timedelta(hours=hours)
        return self._client.get_logbook(entity_id=entity_id, since=since)


class HomeAssistantGetHistoryTool(Tool):
    name = "home_assistant_get_history"
    description = (
        "Get how one Home Assistant entity's state has changed over time (e.g. 'how has the "
        "temperature changed today') -- a raw value series, not discrete named events with a cause "
        "(use home_assistant_get_logbook for that). entity_id must be the real Home Assistant id "
        "(e.g. 'sensor.living_room_temperature'), not a friendly name."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "entity_id": {
                "type": "string",
                "description": "The entity to look up, e.g. 'sensor.living_room_temperature'.",
            },
            "hours": {
                "type": "integer",
                "description": "How far back to look, in hours. Defaults to 24.",
            },
        },
        "required": ["entity_id"],
    }

    def __init__(self, client: HomeAssistantClient) -> None:
        self._client = client

    def run(self, entity_id: str = "", hours: int = 24, **kwargs: Any) -> Any:
        return self._client.get_history(entity_id, hours=hours)


class HomeHistoryTool(Tool):
    """4.94.0: Home Assistant's history added up (app/cortex/house_history.py)."""

    name = "home_history"
    description = (
        "What one thing in the house has been doing, added up: when it last went on, off, open or closed, how often and for how many minutes, or for a sensor "
        "the lowest and highest and when. For 'when did the front door last open', 'how long was the TV on today', 'how cold did the bedroom get last night', "
        "'what time did Sam get home' (person.sam). Easier to read than home_assistant_get_history."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "entity_id": {"type": "string", "description": "The entity, e.g. 'binary_sensor.front_door', or its name."},
            "hours": {"type": "number", "description": "How far back to look. Defaults to 24; at most 240."},
            "start": {"type": "string", "description": "Or from this local date and time, e.g. '2026-09-27T20:00'."},
            "end": {"type": "string", "description": "Optional: to this one. Defaults to now."},
            "states": {"type": "array", "items": {"type": "string"}, "description": "Optional: count these states as one, 'yes', and the rest as 'no'."},
        },
        "required": ["entity_id"],
    }

    def __init__(self, client: HomeAssistantClient, timezone: str = "UTC") -> None:
        self._client = client
        self._timezone = timezone

    def run(self, entity_id: str = "", hours: float = 24, start: str = "", end: str = "", states: Any = None, **kwargs: Any) -> Any:
        from app.core import clock
        from app.cortex import house_history

        zone, now = clock.get_zone(self._timezone), datetime.now(UTC)

        def moment(text: str) -> datetime:
            at = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
            return (at if at.tzinfo else at.replace(tzinfo=zone)).astimezone(UTC)

        until = min(moment(end), now) if end and str(end).strip().lower() not in ("now", "none", "null") else now   # 4.105.2: the model does say "now"
        since = moment(start) if start else now - timedelta(hours=float(hours or 24))
        since = max(since, now - timedelta(days=house_history.FURTHEST_DAYS))
        if since >= until:
            raise ValueError("The end has to be after the start, and within the last ten days.")
        if self._client.get_state_or_none(entity_id) is None:
            found = find_by_name(self._client, entity_id.partition(".")[2] or entity_id, None)
            if len(found) != 1:
                raise ValueError(f"There's no one thing called '{entity_id}' in Home Assistant. Look it up with home_assistant_list_entities.")
            entity_id = found[0]["entity_id"]
        out = house_history.look(self._client, entity_id, since, until, [str(s) for s in states] if isinstance(states, list) and states else None)
        for row in [out, *(out.get("states") or {}).values(), *(out[k] for k in ("lowest", "highest") if k in out)]:   # in the house's own time
            for key in ("from", "to", "since", "last", "at"):
                if row.get(key):
                    row[key] = moment(row[key]).astimezone(zone).isoformat(timespec="seconds")
        return out


class HomeAssistantRenderTemplateTool(Tool):
    name = "home_assistant_render_template"
    description = (
        "Evaluate a Home Assistant Jinja2 template against its current state and return the "
        "rendered text -- read-only, for computing something no single existing tool returns "
        "directly (e.g. an average across several sensors), using Home Assistant's own templating "
        "(https://www.home-assistant.io/docs/configuration/templating/) rather than fetching every "
        "entity and computing it yourself."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "template": {
                "type": "string",
                "description": "The Jinja2 template to render, e.g. "
                "\"{{ states('sensor.living_room_temperature') }}\".",
            },
        },
        "required": ["template"],
    }

    def __init__(self, client: HomeAssistantClient) -> None:
        self._client = client

    def run(self, template: str = "", **kwargs: Any) -> Any:
        return {"rendered": self._client.render_template(template)}


class HomeAssistantDeleteAutomationTool(Tool):
    name = "home_assistant_delete_automation"
    description = (
        "Delete a Home Assistant automation, using its automation_id -- not the entity_id. Find it "
        "via home_assistant_get_state on the automation's entity_id (e.g. 'automation.hallway_light'); "
        "the id is in its attributes."
    )
    # Same reasoning as HomeAssistantCreateAutomationTool: removing a
    # standing rule is a different order of consequence than a one-off
    # call_service, and deliberately not eligible for the
    # SIRISAI_HOME_ASSISTANT_NO_CONFIRM_DOMAINS allowlist -- this is a
    # separate Tool class with no needs_confirmation() override.
    permission = ToolPermission.CONFIRM_REQUIRED
    parameters = {
        "type": "object",
        "properties": {
            "automation_id": {
                "type": "string",
                "description": "The automation's config id, from its entity's 'id' attribute.",
            },
        },
        "required": ["automation_id"],
    }

    def __init__(self, client: HomeAssistantClient) -> None:
        self._client = client

    def run(self, automation_id: str = "", **kwargs: Any) -> Any:
        return self._client.delete_automation(automation_id)

    def verify(self, arguments: dict[str, Any], result: Any) -> ToolVerification:
        """Mirror of HomeAssistantCreateAutomationTool.verify(): a 200
        from HA's config-editor DELETE endpoint doesn't prove the
        automation is actually gone, for the same reason a 200 from its
        create counterpart doesn't prove it's actually there. Re-lists
        domain='automation' entities and confirms the deleted
        automation_id no longer shows up among their `id` attributes."""
        automation_id = arguments.get("automation_id")
        if not automation_id:
            raise NotImplementedError(
                f"{self.name} does not support verify without an automation_id"
            )

        automations = self._client.list_states(domain="automation")
        still_present = any(
            a.get("attributes", {}).get("id") == automation_id for a in automations
        )
        if not still_present:
            return ToolVerification(
                verified=True, detail=f"Automation {automation_id} confirmed removed."
            )
        return ToolVerification(
            verified=False,
            detail=f"Automation {automation_id} is still present after delete.",
        )


# -- To-do lists, calendars and media players (Home Assistant already has all
# three; SirisAI had no way to reach them -- "what's on my calendar?" said the
# calendar wasn't configured, and "to-do list" answered with goals).


def _resolve_entity_id(client: HomeAssistantClient, domain: str, hint: str | None, what: str) -> str:
    """The entity_id for `hint` (an id or a loose name) within `domain`. With
    no hint and exactly one entity, that one; anything ambiguous raises with
    the candidates so the model can ask instead of guessing."""
    states = client.list_states(domain=domain)
    if not states:
        raise ValueError(f"Home Assistant has no {what}.")
    if hint:
        hint_l = hint.strip().lower()
        for st in states:
            if st["entity_id"].lower() == hint_l:
                return st["entity_id"]
        words = hint_l.split()
        matches = [
            st
            for st in states
            if _entity_name_matches(words, f"{st['entity_id']} {st.get('attributes', {}).get('friendly_name', '')}".lower())
        ]
    else:
        matches = states
    if len(matches) == 1:
        return matches[0]["entity_id"]
    options = ", ".join(
        f"{m['entity_id']} ({m.get('attributes', {}).get('friendly_name') or m['state']})" for m in (matches or states)
    )
    raise ValueError(f"Which {what}? Options: {options}")


class HomeAssistantGetTodoItemsTool(Tool):
    name = "home_assistant_get_todo_items"
    description = (
        "Get the open items on a Home Assistant to-do or shopping list. With no list named, returns every list "
        "and its open items. Use for 'what's on my to-do list', 'what do I need from the shops'."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "list_name": {"type": "string", "description": "Optional list entity_id or loose name, e.g. 'shopping'."},
            "include_completed": {"type": "boolean", "description": "Also return completed items. Defaults to false."},
        },
        "required": [],
    }

    def __init__(self, client: HomeAssistantClient) -> None:
        self._client = client

    def run(self, list_name: str | None = None, include_completed: bool = False, **kwargs: Any) -> Any:
        if list_name:
            entity_ids = [_resolve_entity_id(self._client, "todo", list_name, "to-do list")]
        else:
            # A list whose integration is gone or signed out answers every read with a 500: it isn't asked.
            states = self._client.list_states(domain="todo")
            gone = [s["entity_id"] for s in states if s.get("state") == "unavailable"]
            entity_ids = [s["entity_id"] for s in states if s["entity_id"] not in gone]
        status = None if include_completed else "needs_action"
        out = [] if list_name else [{"list": eid, "items": [], "error": "Home Assistant says this list is unavailable"} for eid in gone]
        for eid in entity_ids:
            try:
                items = self._client.get_todo_items(eid, status=status)
                out.append({"list": eid, "items": [{k: v for k, v in i.items() if k != "uid"} if isinstance(i, dict) else i for i in items]})
            except httpx.HTTPStatusError as exc:
                if list_name:
                    raise
                # One list Home Assistant can't read (a 500 from one integration) shouldn't hide the others.
                out.append({"list": eid, "items": [], "error": f"Home Assistant couldn't read it ({exc.response.status_code})"})
        return out


class HomeAssistantAddTodoItemTool(Tool):
    name = "home_assistant_add_todo_item"
    description = (
        "Add an item to a Home Assistant to-do or shopping list, e.g. item='milk', list_name='shopping'. "
        "If there is only one list it is used automatically. `already_on_it` means it was there, and nothing was added."
    )
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {
            "item": {"type": "string", "description": "The item to add, e.g. 'milk'."},
            "list_name": {"type": "string", "description": "Optional list entity_id or loose name."},
        },
        "required": ["item"],
    }

    def __init__(self, client: HomeAssistantClient) -> None:
        self._client = client

    def run(self, item: str = "", list_name: str | None = None, **kwargs: Any) -> Any:
        entity_id = _resolve_entity_id(self._client, "todo", list_name, "to-do list")
        from app.household import shop

        return shop.put_on(self._client, entity_id, item)   # NEXT_VERSION: what's on it already isn't added twice


class HomeAssistantCompleteTodoItemTool(Tool):
    name = "home_assistant_complete_todo_item"
    description = "Tick off an item on a Home Assistant to-do or shopping list by its text (as returned by home_assistant_get_todo_items)."
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {
            "item": {"type": "string", "description": "The item's exact text."},
            "list_name": {"type": "string", "description": "Optional list entity_id or loose name."},
        },
        "required": ["item"],
    }

    def __init__(self, client: HomeAssistantClient) -> None:
        self._client = client

    def run(self, item: str = "", list_name: str | None = None, **kwargs: Any) -> Any:
        entity_id = _resolve_entity_id(self._client, "todo", list_name, "to-do list")
        self._client.complete_todo_item(entity_id, item)
        return {"completed": item, "list": entity_id}


class HomeAssistantClearTodoListTool(Tool):
    """4.93.0: "clear the shopping list". Everything on it is ticked off, so Home Assistant still has it as done."""

    name = "home_assistant_clear_todo_list"
    description = "Tick off everything on a Home Assistant to-do or shopping list, after the user OKs it. For one thing use home_assistant_complete_todo_item."
    permission = ToolPermission.CONFIRM_REQUIRED
    parameters = {"type": "object", "properties": {"list_name": {"type": "string", "description": "The list's entity_id or loose name."}}, "required": ["list_name"]}

    def __init__(self, client: HomeAssistantClient) -> None:
        self._client = client

    def run(self, list_name: str | None = None, **kwargs: Any) -> Any:
        entity_id = _resolve_entity_id(self._client, "todo", list_name, "to-do list")
        done = []
        for i in self._client.get_todo_items(entity_id, status="needs_action"):
            item = str(i.get("uid") or i.get("summary") or "")   # by its id: two things can have one name
            if item:
                self._client.complete_todo_item(entity_id, item)
                done.append(str(i.get("summary") or item))
        return {"ticked_off": done, "list": entity_id}


def _describe_event_start(start: dict[str, Any], zone: Any) -> str:
    """"Sun 27 Sep (all day)" / "Sat 26 Sep 09:30" -- with the weekday worked
    out here, because the model got weekdays for bare ISO dates wrong (found
    live: "Sunday, September 21" for a 27 September event)."""
    try:
        if "dateTime" in start:
            moment = datetime.fromisoformat(str(start["dateTime"]).replace("Z", "+00:00")).astimezone(zone)
            return moment.strftime("%a %-d %b %H:%M")
        if "date" in start:
            return datetime.fromisoformat(str(start["date"])).strftime("%a %-d %b") + " (all day)"
    except ValueError:
        pass
    return str(start.get("dateTime") or start.get("date") or "")


class HomeAssistantGetCalendarEventsTool(Tool):
    name = "home_assistant_get_calendar_events"
    description = (
        "Get upcoming events from Home Assistant's own calendars (all of them unless one is named), for the next "
        "N days starting now, soonest first. When calendar_upcoming_events is offered, that's the user's own "
        "calendar: use it for 'what's on my calendar' instead."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "days": {"type": "integer", "description": "How many days ahead to look, 1-30. Defaults to 1 (today)."},
            "calendar": {"type": "string", "description": "Optional calendar entity_id or loose name."},
        },
        "required": [],
    }

    def __init__(self, client: HomeAssistantClient, timezone: str = "UTC", exclude: str = "") -> None:
        self._client = client
        self._timezone = timezone
        self._exclude = [e.strip().lower() for e in exclude.split(",") if e.strip()]

    def _wanted(self, cal: dict) -> bool:
        """Leave out media schedules (Sonarr/Radarr...) unless named explicitly."""
        text = f"{cal.get('entity_id', '')} {cal.get('name', '')}".lower()
        return not any(term in text for term in self._exclude)

    def run(self, days: int = 1, calendar: str | None = None, **kwargs: Any) -> Any:
        from app.core.clock import get_zone

        zone = get_zone(self._timezone)
        now = datetime.now(zone)
        days = max(1, min(int(days), 30))
        end = (now + timedelta(days=days)).replace(hour=23, minute=59, second=59) if days == 1 else now + timedelta(days=days)
        if calendar and calendar.strip().lower() in ("all", "any", "every", "everything", "my", "mine", "default"):
            calendar = None   # 4.48: "all" asked Which calendar? and the turn ended with no answer
        if calendar:
            calendars = [{"entity_id": _resolve_entity_id(self._client, "calendar", calendar, "calendar"), "name": calendar}]
        else:
            calendars = [cal for cal in self._client.list_calendars() if self._wanted(cal)]
            if not calendars:
                # 4.48: an error, not a note: with a note the model said "your calendar is empty" without looking.
                return {"error": "Home Assistant has no personal calendars (only media schedules), so this isn't the "
                                 "user's calendar. Call calendar_upcoming_events for their events.", "found": False}
        events: list[dict[str, Any]] = []
        for cal in calendars:
            for ev in self._client.get_calendar_events(cal["entity_id"], now, end):
                start = ev.get("start") or {}
                stamp = start.get("dateTime") or start.get("date") or ""
                events.append(
                    {
                        "calendar": cal.get("name") or cal["entity_id"],
                        "summary": ev.get("summary"),
                        "when": _describe_event_start(start, zone),
                        "start": stamp,
                        "all_day": "date" in start and "dateTime" not in start,
                        "location": ev.get("location"),
                    }
                )
        events.sort(key=lambda e: e["start"])
        return events


_MEDIA_ACTIONS = {
    "play": "media_play",
    "pause": "media_pause",
    "stop": "media_stop",
    "next": "media_next_track",
    "previous": "media_previous_track",
    "on": "turn_on",
    "off": "turn_off",
    "mute": "volume_mute",
    "unmute": "volume_mute",
    "volume": "volume_set",
    "play_media": "play_media",
    "seek": "media_seek",
}


def _seek_to(player: dict[str, Any], seconds: float, now: datetime) -> float:
    """Where to jump to, from where it's up to now (4.106.0). Home Assistant gives the place as of when it last looked."""
    more = player.get("attributes") or {}
    name, at = more.get("friendly_name") or player["entity_id"], more.get("media_position")
    if player.get("state") not in ("playing", "paused") or at is None:
        raise ValueError(f"{name} isn't playing anything that says where it's up to.")
    if not int(more.get("supported_features") or 0) & 2:
        raise ValueError(f"{name} can't be moved forward or back from Home Assistant.")
    place = float(at)
    if player["state"] == "playing" and more.get("media_position_updated_at"):
        seen = datetime.fromisoformat(str(more["media_position_updated_at"]).replace("Z", "+00:00"))
        place += max(0.0, (now - (seen if seen.tzinfo else seen.replace(tzinfo=UTC))).total_seconds())
    end = more.get("media_duration")
    return round(max(0.0, min(place + seconds, float(end) - 1) if end else place + seconds), 1)


class HomeAssistantListMediaPlayersTool(Tool):
    name = "home_assistant_list_media_players"
    description = "List media players (speakers, TVs) with their state, volume and what is playing. Use before controlling one."
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def __init__(self, client: HomeAssistantClient) -> None:
        self._client = client

    def run(self, **kwargs: Any) -> Any:
        out = []
        for st in self._client.list_states(domain="media_player"):
            attrs = st.get("attributes", {})
            out.append(
                {
                    "entity_id": st["entity_id"],
                    "name": attrs.get("friendly_name"),
                    "state": st["state"],
                    "volume_percent": round(attrs["volume_level"] * 100) if isinstance(attrs.get("volume_level"), (int, float)) else None,
                    "playing": attrs.get("media_title"),
                    "source": attrs.get("source"),
                }
            )
        return out


class HomeAssistantMediaControlTool(Tool):
    name = "home_assistant_media_control"
    description = (
        "Control a media player (speaker or TV): play, pause, stop, next, previous, volume (with volume_percent), "
        "mute, unmute, on, off, seek (with seconds: 30 skips ahead, -10 goes back), or play_media (with media_content_id and media_content_type such as 'music'). The "
        "player can be an entity_id or a loose name like 'lounge speaker'. Note: playing something by name (like "
        "'jazz') needs a content id the player understands; many players (e.g. Echo) can't be asked for a genre."
    )
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {
            "player": {"type": "string", "description": "Media player entity_id or loose name."},
            "action": {"type": "string", "enum": sorted(_MEDIA_ACTIONS), "description": "What to do."},
            "volume_percent": {"type": "integer", "description": "For action=volume: 0-100."},
            "seconds": {"type": "number", "description": "For action=seek: how far, from where it is now. Negative goes back."},
            "media_content_id": {"type": "string", "description": "For action=play_media."},
            "media_content_type": {"type": "string", "description": "For action=play_media, e.g. 'music'."},
        },
        "required": ["player", "action"],
    }

    def __init__(self, client: HomeAssistantClient) -> None:
        self._client = client

    def run(
        self,
        player: str = "",
        action: str = "",
        volume_percent: int | None = None,
        media_content_id: str | None = None,
        media_content_type: str | None = None,
        seconds: float | None = None,
        **kwargs: Any,
    ) -> Any:
        service = _MEDIA_ACTIONS.get(action)
        if service is None:
            raise ValueError(f"Unknown action '{action}'. Options: {', '.join(sorted(_MEDIA_ACTIONS))}")
        entity_id = _resolve_entity_id(self._client, "media_player", player, "media player")
        data: dict[str, Any] = {}
        if action == "volume":
            if volume_percent is None or not 0 <= volume_percent <= 100:
                raise ValueError("volume needs volume_percent between 0 and 100.")
            data["volume_level"] = volume_percent / 100
        elif action in ("mute", "unmute"):
            data["is_volume_muted"] = action == "mute"
        elif action == "seek":
            if not seconds or abs(seconds) > 6 * 3600:
                raise ValueError("seek needs seconds, such as 30 or -10.")
            data["seek_position"] = _seek_to(self._client.get_state(entity_id), float(seconds), datetime.now(UTC))
        elif action == "play_media":
            if not media_content_id or not media_content_type:
                raise ValueError("play_media needs media_content_id and media_content_type.")
            data["media_content_id"] = media_content_id
            data["media_content_type"] = media_content_type
        self._client.call_service("media_player", service, entity_id=entity_id, **data)
        return {"player": entity_id, "action": action, **({"volume_percent": volume_percent} if action == "volume" else {})}

    def verify(self, arguments: dict[str, Any], result: Any) -> ToolVerification:
        """Off is off and the volume is the volume (4.107.0). Playing or pausing depends on what's there to play."""
        action, entity = arguments.get("action"), result.get("player") if isinstance(result, dict) else None
        if not entity or action not in ("on", "off", "volume"):
            raise NotImplementedError(f"{self.name} can't check {action}")
        data = {"volume_level": (arguments.get("volume_percent") or 0) / 100} if action == "volume" else {}
        return _came_true(self._client, "media_player", {"on": "turn_on", "off": "turn_off", "volume": "volume_set"}[str(action)], data, entity)

    def again(self, arguments: dict[str, Any], missed: tuple[str, ...], since: datetime) -> tuple[str, dict[str, Any]]:
        if arguments.get("action") not in ("off", "volume") or not missed:
            return "no", {}
        if _used_since(self._client, missed[0], since):
            return "left", {}
        self.run(**{**arguments, "player": missed[0]})
        return "sent", {**arguments, "player": missed[0]}
