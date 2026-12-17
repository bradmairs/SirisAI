"""Memory tools -- how the LLM reads and writes SirisAI's memory during a
conversation. Four categories, each with its own storage
(app/memory/service.py, app/memory/entities.py, app/memory/events.py) and
its own pair of tools below:

- Free-text long-term memory (`remember`/`recall`) -- general facts and
  preferences, searched by embedding similarity when SIRISAI_EMBEDDING_PROVIDER
  is configured (plain substring match otherwise -- see app/memory/service.py).
  The original, still the right choice for anything that isn't clearly about
  one named thing.
- Entity memory (`remember_entity_fact`/`recall_entity_facts`) -- facts
  about a specific named person/service/device/project, looked up by that
  name rather than searched.
- Event memory (`log_event`/`recall_events`) -- things that happened,
  optionally tagged to an entity, so "has Plex been playing up lately?"
  can be answered from history instead of just current state.
- Entity relationships (`remember_entity_relationship`/
  `recall_entity_relationships`) -- the world model (milestone 21): typed
  edges between entities (e.g. Plex RUNS_ON main-server), so SirisAI can
  answer "what depends on X" instead of only "what do you know about X".

`delete_memory` (user-requested) is a deliberate reversal of
`MemoryStore.delete()`'s original "not exposed as a model tool"
decision -- deciding what to forget was intentionally withheld from the
LLM at first, but a user can ask SirisAI to forget something directly
("forget that I mentioned X"), and the Memory tab (app/web/static/index.html)
needed a delete action of its own regardless. SAFE_ACTION, same tier as
`delete_scene`: a memory (like a scene) is low-stakes to lose --
deleting it doesn't touch any device -- even though, unlike a scene,
there's no undo once it's gone.

With a second brain configured (SIRISAI_BRAIN_PATH), `remember` and
`remember_entity_fact` also copy each new fact into it via
`mirror_to_brain()` (app/plugins/builtin/second_brain.py) after their own
store succeeds: an entity fact becomes an update on that entity's note
("Dom" lands on "Dom Mairs"), and a free-text memory is sent untitled so
the vault's router files it: on the note it opens by naming, or in the
memory inbox. Duplicates the store already caught aren't copied again.
The copy's outcome is reported under `second_brain` and never fails the
memory itself.
"""

from typing import Any

from app.core.clock import to_local
from app.memory.entities import EntityMemoryStore
from app.memory.events import EventMemoryStore
from app.memory.service import MemoryStore
from app.plugins.base import Tool, ToolPermission
from app.plugins.builtin.second_brain import mirror_to_brain
from app.second_brain.client import SecondBrainClient


class RememberTool(Tool):
    name = "remember"
    description = (
        "Save a general piece of information to long-term memory for later recall -- "
        "facts about the user, their hobbies, preferences, etc. If the information is "
        "clearly about one specific named person/service/device, prefer "
        "remember_entity_fact instead so it can be looked up by that name later."
    )
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {
            "content": {"type": "string", "description": "The information to remember."},
        },
        "required": ["content"],
    }

    def __init__(self, memory: MemoryStore, brain: SecondBrainClient | None = None) -> None:
        self._memory = memory
        self._brain = brain

    def run(self, content: str = "", **kwargs: Any) -> Any:
        result = self._memory.remember(content)
        # The store returns an earlier memory instead when this one is a near-duplicate.
        if self._brain is not None and isinstance(result, dict) and result.get("content") == content:
            # No title: the vault's router files it on the note it opens by naming ("Dom loves...")
            # or, failing that, in its memory inbox.
            result = {**result, "second_brain": mirror_to_brain(self._brain, "", content)}
        return result


class RecallTool(Tool):
    name = "recall"
    description = (
        "Search long-term memory for previously saved information about the "
        "user. Omit the query to get the most recently saved memories."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Optional search text."},
        },
        "required": [],
    }

    def __init__(self, memory: MemoryStore, brain: Any = None) -> None:
        self._memory = memory
        self._brain = brain

    def run(self, query: str | None = None, **kwargs: Any) -> Any:
        memories = self._memory.recall(query=query)
        if not query or self._brain is None:
            return memories
        # 4.48.3: "which kennel is the puppy coming from?" went to recall, which only had an unrelated memory, so
        # the self-test was wrong four nights running while Siris's "Getting a Puppy" note said Glenbrook. A
        # question about Brad's world looks in his notes too, whichever of the two tools the model picks.
        try:
            notes = self._brain.search(query, limit=3) or []
        except Exception:  # noqa: BLE001 - the vault being down mustn't break memory
            return memories
        return {
            "memories": memories,
            "from_your_notes": [
                {"title": n.get("title"), "excerpts": list(n.get("excerpts") or [])[:2]} for n in notes if isinstance(n, dict)
            ],
            "note": "Answer from whichever of these actually answers the question; cite a note by its title.",
        }


class DeleteMemoryTool(Tool):
    name = "delete_memory"
    description = (
        "Permanently delete a saved memory, e.g. when asked to forget something. Use the "
        "memory's id field from recall (not its position -- position shifts as memories are "
        "added or deleted, id doesn't). There is no undo."
    )
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {
            "memory_id": {"type": "integer", "description": "The memory's id, from recall."},
        },
        "required": ["memory_id"],
    }

    def __init__(self, memory: MemoryStore) -> None:
        self._memory = memory

    def run(self, memory_id: int = 0, **kwargs: Any) -> Any:
        deleted = self._memory.delete(memory_id)
        if not deleted:
            raise ValueError(f"Unknown memory id: {memory_id}")
        return {"deleted": True, "id": memory_id}


class RememberEntityFactTool(Tool):
    name = "remember_entity_fact"
    description = (
        "Save a fact about a specific named entity -- a person, service, device, or "
        "project (e.g. entity_name='Plex', fact='runs on the media server, port 32400'). "
        "Multiple facts can be saved about the same entity over time; use "
        "recall_entity_facts to get all of them back."
    )
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {
            "entity_name": {"type": "string", "description": "The entity this fact is about, e.g. 'Plex'."},
            "fact": {"type": "string", "description": "The fact to remember."},
        },
        "required": ["entity_name", "fact"],
    }

    def __init__(self, entities: EntityMemoryStore, brain: SecondBrainClient | None = None) -> None:
        self._entities = entities
        self._brain = brain

    def run(self, entity_name: str = "", fact: str = "", **kwargs: Any) -> Any:
        result = self._entities.remember_fact(entity_name, fact)
        if self._brain is not None and isinstance(result, dict) and not result.get("duplicate"):
            result = {**result, "second_brain": mirror_to_brain(self._brain, entity_name, fact)}
        return result


class RecallEntityFactsTool(Tool):
    name = "recall_entity_facts"
    description = "Get everything remembered about a specific named entity (person, service, device, project, etc)."
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "entity_name": {"type": "string", "description": "The entity to recall facts about, e.g. 'Plex'."},
        },
        "required": ["entity_name"],
    }

    def __init__(self, entities: EntityMemoryStore) -> None:
        self._entities = entities

    def run(self, entity_name: str = "", **kwargs: Any) -> Any:
        return self._entities.facts_about(entity_name)


class LogEventTool(Tool):
    name = "log_event"
    description = (
        "Record that something happened -- a status change, failure, completion, etc -- "
        "optionally tagged to an entity (e.g. entity_name='Plex', description='container "
        "crashed and restarted'). Use this for a point-in-time occurrence, not a standing "
        "fact -- use remember_entity_fact for those."
    )
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {
            "description": {"type": "string", "description": "What happened."},
            "entity_name": {"type": "string", "description": "Optional entity this event relates to."},
        },
        "required": ["description"],
    }

    def __init__(self, events: EventMemoryStore) -> None:
        self._events = events

    def run(self, description: str = "", entity_name: str | None = None, **kwargs: Any) -> Any:
        return self._events.log_event(description, entity_name=entity_name)


class RecallEventsTool(Tool):
    name = "recall_events"
    description = (
        "Get recent events, optionally filtered to one entity -- e.g. for 'has Plex been "
        "playing up lately?', call with entity_name='Plex' to see its recent history."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "entity_name": {"type": "string", "description": "Optional entity to filter events to."},
            "limit": {"type": "integer", "description": "Max events to return. Defaults to 20."},
        },
        "required": [],
    }

    def __init__(self, events: EventMemoryStore, timezone: str = "UTC") -> None:
        self._events = events
        self._timezone = timezone

    def run(self, entity_name: str | None = None, limit: int = 20, **kwargs: Any) -> Any:
        events = self._events.recent_events(entity_name=entity_name, limit=limit)
        # Stored times are UTC; give the model (and so the user) local ones.
        return [{**e, "at_local": to_local(e["created_at"], self._timezone)} for e in events]


class DeleteEntityFactTool(Tool):
    name = "delete_entity_fact"
    description = (
        "Delete one saved fact about an entity, by its id (from recall_entity_facts). Use this "
        "when a fact is wrong or the user asks to forget it. There is no undo."
    )
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {"fact_id": {"type": "integer", "description": "The fact's id, from recall_entity_facts."}},
        "required": ["fact_id"],
    }

    def __init__(self, entities: EntityMemoryStore) -> None:
        self._entities = entities

    def run(self, fact_id: int = 0, **kwargs: Any) -> Any:
        if not self._entities.delete_fact(fact_id):
            raise ValueError(f"Unknown entity fact id: {fact_id}")
        return {"deleted": True, "id": fact_id}


class DeleteEntityRelationshipTool(Tool):
    name = "delete_entity_relationship"
    description = (
        "Delete one saved relationship between entities, by its id (from "
        "recall_entity_relationships). There is no undo."
    )
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {
            "relationship_id": {"type": "integer", "description": "The relationship's id, from recall_entity_relationships."}
        },
        "required": ["relationship_id"],
    }

    def __init__(self, entities: EntityMemoryStore) -> None:
        self._entities = entities

    def run(self, relationship_id: int = 0, **kwargs: Any) -> Any:
        if not self._entities.delete_relationship(relationship_id):
            raise ValueError(f"Unknown relationship id: {relationship_id}")
        return {"deleted": True, "id": relationship_id}


class DeleteEventTool(Tool):
    name = "delete_event"
    description = "Delete one logged event by its id (from recall_events), e.g. one that was logged by mistake. There is no undo."
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {"event_id": {"type": "integer", "description": "The event's id, from recall_events."}},
        "required": ["event_id"],
    }

    def __init__(self, events: EventMemoryStore) -> None:
        self._events = events

    def run(self, event_id: int = 0, **kwargs: Any) -> Any:
        if not self._events.delete_event(event_id):
            raise ValueError(f"Unknown event id: {event_id}")
        return {"deleted": True, "id": event_id}


class RememberEntityRelationshipTool(Tool):
    name = "remember_entity_relationship"
    description = (
        "Record a typed relationship between two entities, e.g. "
        "(subject_entity='Plex', relation='RUNS_ON', object_entity='main-server') or "
        "(subject_entity='Plex', relation='DEPENDS_ON', object_entity='media-storage'). "
        "relation is free text you choose -- common ones are RUNS_ON, USES, DEPENDS_ON, "
        "EXPOSED_THROUGH -- but use whatever best describes the connection. This builds up "
        "a world model SirisAI can later query with recall_entity_relationships, e.g. to "
        "answer 'what would shutting down X affect'."
    )
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {
            "subject_entity": {"type": "string", "description": "The entity the relationship starts from."},
            "relation": {"type": "string", "description": "How subject_entity relates to object_entity, e.g. 'RUNS_ON'."},
            "object_entity": {"type": "string", "description": "The entity the relationship points to."},
        },
        "required": ["subject_entity", "relation", "object_entity"],
    }

    def __init__(self, entities: EntityMemoryStore) -> None:
        self._entities = entities

    def run(self, subject_entity: str = "", relation: str = "", object_entity: str = "", **kwargs: Any) -> Any:
        return self._entities.add_relationship(subject_entity, relation, object_entity)


class RecallEntityRelationshipsTool(Tool):
    name = "recall_entity_relationships"
    description = (
        "Get every known relationship touching a named entity, split into 'outgoing' "
        "(this entity is the subject, e.g. what it RUNS_ON or USES) and 'incoming' (this "
        "entity is the object -- what points at it, e.g. what DEPENDS_ON it). Use the "
        "incoming list to answer 'what would shutting down X affect'."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "entity_name": {"type": "string", "description": "The entity to look up relationships for, e.g. 'Plex'."},
        },
        "required": ["entity_name"],
    }

    def __init__(self, entities: EntityMemoryStore) -> None:
        self._entities = entities

    def run(self, entity_name: str = "", **kwargs: Any) -> Any:
        return self._entities.relationships_for(entity_name)
