"""Notification intelligence (milestone 26): scores each warning
server_health_check (15) produces and decides what to do with it --
"urgent" / "notify" / "log_only" -- instead of the old flat "unhealthy ->
send one message joining every warning" logic in
POST /siris/proactive/check. Also correlates related warnings into one
message using the world model (21): if a container that's down has a
recorded relationship (remember_entity_relationship) pointing at
something else also flagged -- e.g. a disk usage warning for the storage
it depends on -- they're merged into one message explaining the likely
link instead of surfacing as two separate, seemingly unrelated warnings.

Classification here is deliberately simple keyword/pattern matching
against known message shapes ("CPU usage is high: ...", "Container 'X'
is exited", "Expected recurring event is overdue: ...", "Goal 'X' hasn't
been updated ...", "Unrecognized device connected: ...", "Event flagged:
...", ...) -- server_health_check's (15) and, since later hardening
passes, event_timing_check's, goal_check_in's, new_device_alert's, and
event_reaction_check's -- not a general NLP/anomaly detection system;
confidence is always 1.0 because
every warning reaching here already cleared its own deterministic
threshold check, so nothing here ever lands on "ignore" either. A future
source with genuine uncertainty (an LLM's own assessment) would populate
a lower confidence and could legitimately use the fuller
ignore/log_only/notify/urgent range this milestone's action field
supports even though these skills only ever produce the top two.

Correlation is exact-name matching against the container name and disk
path server_health_check's own messages already contain -- it doesn't
try to fuzzy-match "Plex" against a relationship recorded as "plex". A
recorded relationship only helps if it uses the same names these
messages do.

Cross-domain correlation (a Jarvis-concept brainstorm item): a flagged
event's " (entity: X)" suffix (event_reaction_check, once it logs one)
is the same kind of named-entity anchor a container name or disk path
already is, so it's now eligible on both sides of `_correlate()` --
as the "cause" whose relationships get looked up (same role a container
name plays) and as a "partner" other items get matched against (same
role a disk path plays). A container name is still only ever a cause,
never a partner, exactly as before this -- narrowly extending what
correlates with what, not turning this into a generic graph match over
every possible pairing.
"""

import re
from dataclasses import dataclass, field

from app.memory.entities import EntityMemoryStore

_CONTAINER_PATTERN = re.compile(r"Container '(.+?)' is")
_STOPPED_PATTERN = re.compile(r"' is (?:exited|dead)\b")  # NEXT_VERSION: its state, not a name like "deadline-tracker"
_DISK_PATH_PATTERN = re.compile(r"Disk usage on (.+?) is high")
_EVENT_ENTITY_PATTERN = re.compile(r"\(entity: (.+?)\)$")


def _cause_entity_name(message: str) -> str | None:
    """The entity whose world-model relationships get looked up for a
    correlation partner -- a container name, or (a Jarvis-concept
    brainstorm item) a flagged event's own named entity. Disk is
    deliberately not eligible here, same as before this extension: it's
    always the effect side of a correlation (the storage a container
    depends on), never the cause looked up first."""
    container = _CONTAINER_PATTERN.search(message)
    if container is not None:
        return container.group(1)
    event_entity = _EVENT_ENTITY_PATTERN.search(message)
    if event_entity is not None:
        return event_entity.group(1)
    return None


def _partner_entity_name(message: str) -> str | None:
    """The entity a candidate correlation partner names, checked against
    a cause's related entities -- a disk path, or (a Jarvis-concept
    brainstorm item) a flagged event's own named entity. A container is
    deliberately not eligible here, same as before this extension: it's
    always the cause side, never matched as someone else's partner."""
    disk = _DISK_PATH_PATTERN.search(message)
    if disk is not None:
        return disk.group(1)
    event_entity = _EVENT_ENTITY_PATTERN.search(message)
    if event_entity is not None:
        return event_entity.group(1)
    return None


@dataclass
class NotificationItem:
    message: str
    severity: str  # "critical" | "warning"
    category: str  # "resource" | "docker" | "correlated"
    confidence: float
    action: str  # "urgent" | "notify" | "log_only" | "ignore"
    correlated_with: list[str] = field(default_factory=list)


class NotificationManager:
    def __init__(self, entities: EntityMemoryStore) -> None:
        self._entities = entities

    def summarize(self, warnings: list[str]) -> list[NotificationItem]:
        return self._correlate([self._classify(warning) for warning in warnings])

    def _classify(self, warning: str) -> NotificationItem:
        is_docker = warning.startswith("Container ")
        is_resource = warning.startswith(("CPU usage", "Memory usage", "Disk usage"))
        is_timing = warning.startswith("Expected recurring event is overdue")
        is_goal = warning.startswith("Goal '")
        is_network = warning.startswith("Unrecognized device connected")
        is_event = warning.startswith("Event flagged:")
        category = (
            "docker"
            if is_docker
            else "resource"
            if is_resource
            else "timing"
            if is_timing
            else "goals"
            if is_goal
            else "network"
            if is_network
            else "event"
            if is_event
            else "other"
        )

        # A "network" item never escalates to critical/urgent (only
        # is_docker can) -- a guest's phone or a new IoT device is a
        # plausible, non-alarming reason for this, not just a compromised
        # network; "notify" (surfaced, not buried) without treating it as
        # confirmed trouble is the honest default given that false-positive
        # rate. "event" items never escalate either, for the same reason
        # but stronger: EventReactionSkill's keyword scan runs against a
        # completely freeform description from any external source, so
        # even a keyword hit carries less confidence than server_health_check's
        # own fixed, known message shapes do.
        critical = is_docker and _STOPPED_PATTERN.search(warning) is not None
        severity = "critical" if critical else "warning"

        return NotificationItem(
            message=warning,
            severity=severity,
            category=category,
            confidence=1.0,
            action="urgent" if severity == "critical" else "notify",
        )

    def _correlate(self, items: list[NotificationItem]) -> list[NotificationItem]:
        merged_indices: set[int] = set()
        result: list[NotificationItem] = []

        for i, item in enumerate(items):
            if i in merged_indices:
                continue

            cause_entity = _cause_entity_name(item.message)
            if cause_entity is None:
                result.append(item)
                continue

            related_entities = self._related_entity_names(cause_entity)
            partner = self._find_partner(items, related_entities, skip={i, *merged_indices})

            if partner is None:
                result.append(item)
                continue

            partner_index, partner_item = partner
            merged_indices.add(partner_index)
            result.append(
                NotificationItem(
                    message=f"{item.message} -- likely related to: {partner_item.message}",
                    severity="critical" if item.severity == "critical" else partner_item.severity,
                    category="correlated",
                    confidence=min(item.confidence, partner_item.confidence),
                    action="urgent" if item.action == "urgent" else partner_item.action,
                    correlated_with=[partner_item.message],
                )
            )

        return result

    def _related_entity_names(self, container: str) -> set[str]:
        edges = self._entities.relationships_for(container)
        return {edge["object_entity"] for edge in edges["outgoing"]} | {
            edge["subject_entity"] for edge in edges["incoming"]
        }

    @staticmethod
    def _find_partner(
        items: list[NotificationItem], related_entities: set[str], skip: set[int]
    ) -> tuple[int, NotificationItem] | None:
        for j, other in enumerate(items):
            if j in skip:
                continue
            partner_entity = _partner_entity_name(other.message)
            if partner_entity is not None and partner_entity in related_entities:
                return j, other
        return None
