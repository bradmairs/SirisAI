"""The SirisAI core service.

Everything in the app -- endpoints, tools, the LLM backend, memory -- hangs
off a single `SirisAI` instance. Right now it's thin (settings + a tool
registry + a placeholder LLM client), but new subsystems (memory, an LLM
tool-use loop, home automation clients, ...) attach here rather than
spreading global state across modules.

FastAPI gets a single shared instance via `get_siris()`, used as a
dependency, so routes never construct their own.
"""

import json
import logging
import os
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

import httpx

from app import __version__
from app.audit.autonomy import is_autonomous
from app.audit.service import AuditLogStore
from app.capabilities.service import CapabilityGapStore
from app.calendar.client import CalendarClient, CalendarSet
from app.calendar.ics import parse_feeds
from app.calendar.remember import RememberedCalendar
from app.context.engine import ContextEngine
from app.conversation.service import ConversationStore
from app.core import approvals, outcome, taint, undo
from app.core.health import broken_tools
from app.core.config import Settings, get_settings
from app.db.session import SessionLocal
from app.docker.client import DockerClient
from app.geofence.service import GeofenceReminderStore
from app.goals.service import GoalStore
from app.network_devices.service import KnownDeviceStore
from app.hermes.client import HermesClient
from app.home_assistant.client import HomeAssistantClient
from app.integrations.openapi import DiscoveredOperation, discover_get_operations
from app.integrations.service import IntegrationStore
from app.learning import feedback
from app.learning.outcomes import OutcomeStore
from app.llm.base import LLMClient
from app.llm.embeddings import OllamaEmbeddingClient
from app.llm.factory import build_llm_client, think_setting
from app.llm.metering import MeteredLLMClient
from app.llm.router import ModelRouter
from app.memory.entities import EntityMemoryStore
from app.memory.events import EventMemoryStore
from app.memory.service import MemoryStore
from app.metrics.service import MetricsStore
from app.notify.client import NotifyClient
from app.notify.confirmation import notify_confirmation_needed
from app.notify.pending import PendingNotificationStore
from app.plex.client import PlexClient
from app.plugins.base import ConfirmationRequired, Tool, ToolPermission, ToolRegistry
from app.plugins.builtin.audit import ExplainRecentActionTool, TrustLedgerTool
from app.plugins.builtin.capability_gap import (
    DismissCapabilityGapTool,
    ListCapabilityGapsTool,
    ReportCapabilityGapTool,
    ResolveCapabilityGapTool,
)
from app.plugins.builtin.calendar import (
    CalendarCheckConflictsTool,
    CalendarCreateEventTool,
    CalendarFindEventTool,
    CalendarMoveEventTool,
    CalendarRemoveEventTool,
    CalendarUpcomingEventsTool,
)
from app.plugins.builtin.bazarr import (
    BazarrSearchWantedSubtitlesTool,
    BazarrWantedEpisodesTool,
    BazarrWantedMoviesTool,
)
from app.plugins.builtin.cleanuparr import CleanuparrReportTool, CleanuparrStatusTool
from app.plugins.builtin.cron import CRON_TOOLS
from app.plugins.builtin.clock import BriefMeTool, GetCurrentTimeTool
from app.plugins.selector import ToolSelector
from app.plugins.builtin.docker import (
    DockerGetContainerLogsTool,
    DockerListContainersTool,
    DockerResolveContainerTool,
    DockerRestartContainerTool,
)
from app.plugins.builtin.echo import EchoTool
from app.plugins.builtin.frigate import (
    FrigateDescribeEventTool,
    FrigateListCamerasTool,
    FrigateLookAtCameraTool,
    FrigateRecentEventsTool,
)
from app.vision.client import VisionClient
from app.plugins.builtin.geofence import (
    CreateGeofenceReminderTool,
    ListGeofenceRemindersTool,
    SetGeofenceReminderEnabledTool,
)
from app.plugins.builtin.goals import (
    AddGoalObjectiveTool,
    CompleteGoalObjectiveTool,
    CreateGoalTool,
    ListGoalsTool,
    UpdateGoalStatusTool,
)
from app.plugins.builtin.hermes import HermesRunTaskTool, HermesStatusTool, RebuildAndRestartTool
from app.plugins.builtin.home_assistant import (
    HomeAssistantCallServiceTool,
    HomeAssistantCreateAutomationTool,
    HomeAssistantDeleteAutomationTool,
    HomeAssistantGetHistoryTool,
    HomeHistoryTool,
    HomeAssistantGetLogbookTool,
    HomeAssistantGetStateTool,
    HomeAssistantListEntitiesTool,
    HomeAssistantRenderTemplateTool,
    HomeAssistantResolveEntityTool,
    HomeAssistantAddTodoItemTool,
    HomeAssistantClearTodoListTool,
    HomeAssistantCompleteTodoItemTool,
    HomeAssistantGetCalendarEventsTool,
    HomeAssistantGetTodoItemsTool,
    HomeAssistantListMediaPlayersTool,
    HomeAssistantMediaControlTool,
)
from app.plugins.builtin.listenarr import ListenarrLibraryTool, ListenarrQueueTool, ListenarrSystemStatusTool
from app.plugins.builtin.memory import (
    DeleteMemoryTool,
    LogEventTool,
    RecallEntityFactsTool,
    RecallEntityRelationshipsTool,
    RecallEventsTool,
    RecallTool,
    RememberEntityFactTool,
    RememberEntityRelationshipTool,
    RememberTool,
    DeleteEntityFactTool,
    DeleteEntityRelationshipTool,
    DeleteEventTool,
)
from app.plugins.builtin.notify import ListPendingNotificationsTool, NotifyTool
from app.plugins.builtin.obsidian import (
    ObsidianCreateOrUpdateNoteTool,
    ObsidianGetNoteTool,
    ObsidianListNotesTool,
    ObsidianSearchTool,
)
from app.plugins.builtin.second_brain import (
    BrainBriefTool,
    BrainDeleteNoteTool,
    BrainGetNoteTool,
    BrainInsightsTool,
    BrainLearnTool,
    BrainLinkNotesTool,
    BrainMergeNotesTool,
    BrainNotesDistinctTool,
    BrainMarkReviewedTool,
    BrainRestoreNoteTool,
    BrainUndoTool,
    BrainSearchTool,
    BrainPastProjectsTool,
    BrainPastTool,
    BrainNotCPEngEvidenceTool,
    BrainUnlinkNotesTool,
    BrainDoneTool,
    BrainProjectStatusTool,
    BrainRecordDecisionTool,
)
from app.plugins.builtin.openapi_tool import DynamicOpenAPITool, build_dynamic_tools
from app.plugins.builtin.plex import (
    PlexLibrarySectionsTool,
    PlexNowPlayingTool,
    PlexSearchTool,
    PlexRecentlyAddedTool,
    PlexSuggestTool,
    WatchlistAddTool,
    WatchlistTool,
)
from app.plugins.builtin.radarr import (
    RadarrAddMovieTool,
    RadarrCalendarTool,
    RadarrDeleteMovieTool,
    RadarrListMoviesTool,
    RadarrListQualityProfilesTool,
    RadarrListRootFoldersTool,
    RadarrLookupMovieTool,
    RadarrQueueTool,
    RadarrRemoveQueueItemTool,
    RadarrSearchMovieTool,
)
from app.plugins.builtin.routines import (
    CreateRoutineTool,
    ListRoutinesTool,
    SetRoutineEnabledTool,
)
from app.plugins.builtin.satellites import SpeakInCurrentRoomTool
from app.plugins.builtin.scenes import CreateSceneTool, DeleteSceneTool, ListScenesTool
from app.plugins.builtin.service_health import CheckServiceEndpointTool
from app.plugins.builtin.sonarr import (
    SonarrAddSeriesTool,
    SonarrCalendarTool,
    SonarrDeleteSeriesTool,
    SonarrListQualityProfilesTool,
    SonarrListRootFoldersTool,
    SonarrListSeriesTool,
    SonarrLookupSeriesTool,
    SonarrQueueTool,
    SonarrRemoveQueueItemTool,
    SonarrSearchSeriesTool,
)
from app.plugins.builtin.speedtest import RunSpeedTestTool
from app.plugins.builtin.system_info import SystemInfoTool
from app.plugins.builtin.synology import SynologyGetStatusTool
from app.plugins.builtin.tautulli import (
    TautulliCurrentActivityTool,
    TautulliGetLibrariesTool,
    TautulliGetUsersTool,
    TautulliHomeStatsTool,
    TautulliRecentHistoryTool,
    TautulliWatchedTool,
    TautulliTerminateSessionTool,
)
from app.plugins.builtin.unifi import (
    UniFiBlockClientTool,
    UniFiListClientsTool,
    UniFiListDevicesTool,
    UniFiReconnectClientTool,
    UniFiResolveClientTool,
    UniFiRestartDeviceTool,
    UniFiUnblockClientTool,
)
from app.plugins.builtin.web import WebFetchTool, WebSearchTool
from app.websearch.client import WebSearchClient
from app.plugins.builtin.conversations import RecentConversationsTool, SearchConversationsTool
from app.plugins.builtin.currency import CurrencyConvertTool
from app.plugins.builtin.phones import MyPlacesTool, PhoneBatteryTool, PhoneMessageTool, PhoneRingTool, TripTimeTool
from app.plugins.builtin.weather import WeatherCurrentTool, WeatherElsewhereTool, WeatherForecastTool, WeatherHoursTool
from app.plugins.builtin.reminders import CancelReminderTool, ChangeReminderTool, ListRemindersTool, ReminderToAppleTool, SetReminderTool, SnoozeReminderTool
from app.plugins.builtin.integration_health import IntegrationHealthTool
from app.core.scheduler_state import SchedulerStateStore
from app.reminders.service import ReminderStore
from app.bazarr.client import BazarrClient
from app.cleanuparr.client import CleanuparrClient
from app.cron.client import CronHostsClient, parse_cron_hosts
from app.plugins.builtin.ssh import SshListServersTool, SshPowerTool, SshRunTool, SshServerHealthTool
from app.plugins.builtin.servers import (
    DiskForecastTool,
    NetworkMapTool,
    ServerTimelineTool,
    SshDiskHealthTool,
    SshPowerScheduledTool,
    SshRebootNeededTool,
    SshInstallUpdatesTool,
    SshRestartServiceTool,
    SshServerPermissionsTool,
    SshServerUpdatesTool,
    SshWakeTool,
)
from app.plugins.builtin.household import AuditDigestTool, CameraSummaryTool, EnergyByDeviceTool, EnergyReportTool
from app.plugins.builtin.life import BillPaidTool, BillsUpcomingTool, DocumentsSearchTool, TravelUpcomingTool
from app.plugins.builtin.undo import UndoLastTool
from app.plugins.builtin.household_more import (
    NewsBriefTool,
    PeopleLastSeenTool,
    PeopleRememberTool,
    PeopleUpcomingTool,
    ThingsAddTool,
    ThingsFindTool,
)
from app.plugins.builtin.homelab import (
    DockerCheckUpdatesTool,
    DockerUpdateContainersTool,
    ExpiryCheckTool,
    InternetOutagesTool,
    NetworkNameDeviceTool,
    ServerBackupsCheckTool,
    ServerBackupTestTool,
)
from app.ssh import sudo
from app.ssh.client import SshClient, parse_ssh_hosts
from app.frigate.client import FrigateClient
from app.listenarr.client import ListenarrClient
from app.obsidian.client import ObsidianClient
from app.radarr.client import RadarrClient
from app.routines.service import RoutineStore
from app.satellites.service import SatelliteStore
from app.second_brain.client import SecondBrainClient
from app.scenes.service import SceneStore
from app.skills.base import SkillTool
from app.skills.builtin.daily_briefing import DailyBriefingSkill
from app.skills.builtin.event_reaction import EventReactionSkill
from app.skills.builtin.event_timing import EventTimingSkill
from app.skills.builtin.geofence_reminder import GeofenceReminderCheckSkill
from app.skills.builtin.goal_check_in import GoalCheckInSkill
from app.skills.builtin.goal_decomposition import GoalDecompositionCheckSkill
from app.skills.builtin.bedtime import BedtimeCheckSkill
from app.skills.builtin.house_status import HouseStatusSkill
from app.skills.builtin.meeting_prep import MeetingPrepSkill
from app.skills.builtin.new_device_alert import NewDeviceAlertSkill
from app.skills.builtin.presence import PresenceSkill
from app.skills.builtin.rollback import RollbackLastActionSkill
from app.skills.builtin.run_scene import RunSceneSkill
from app.skills.builtin.self_maintenance import SelfMaintenanceSkill
from app.skills.builtin.server_health import ServerHealthSkill
from app.sonarr.client import SonarrClient
from app.speedtest.client import SpeedTestClient
from app.synology.client import SynologyClient
from app.core import identity, secrets, secrets_guard
from app.learning import tool_failures
from app.tautulli.client import TautulliClient
from app.unifi.client import UniFiClient
from app.voice.base import SpeechToTextClient, TextToSpeechClient
from app.voice.factory import build_stt_client, build_tts_client
from app.voice.hearing import expect_names
from app.voice.speaker import SpeakerEncoder
from app.core import guest
from app.core.user_context import get_turn_role, set_current_conversation_id
from app.core.state import StateStore
from app.protocols.service import ProtocolStore
from app.plugins.builtin.protocols import (
    CreateProtocolTool,
    DeleteProtocolTool,
    GuestModeStatusTool,
    ListProtocolsTool,
    RunProtocolSkill,
    SetGuestModeTool,
    UndoLastProtocolSkill,
)
from app.skills.builtin.intruder import IntruderCheckSkill
from app.skills.builtin.departure import DepartureCheckSkill
from app.energy.service import DeferredJobStore
from app.email.client import EmailClient
from app.health.service import HealthStore
from app.car import service as car_service
from app.parcels.service import ParcelStore, SeventeenTrackClient
from app.hub.attention import AttentionFeed
from app.plugins.builtin.sirisos import (
    CareerChartershipStatusTool,
    CareerCpdStatusTool,
    EngineeringCalcNoteTool,
    EngineeringCalculateTool,
    EngineeringCalculatorsTool,
    EngineeringProjectsTool,
    EngineeringStandardsSearchTool,
    SirisHydroAskTool,
    SirisOSAppsStatusTool,
    SirisOSFactsTool,
)
from app.plugins.builtin.tasks import TaskAddTool, TaskDeleteTool, TaskDoneTool, TaskMoveTool
from app.sirisos.client import SirisOSClient
from app.plugins.builtin.car_parcels import CarPreconditionTool, CarStatusTool, ParcelAddTool, ParcelDoneTool, ParcelListTool
from app.plugins.builtin.health_data import HEALTH_TOOLS, HealthSummaryTool
from app.plugins.builtin.autonomy import WhatDidYouDoTool
from app.plugins.builtin.learning import WhatHaveYouLearnedTool
from app.goals import review as _goal_review  # noqa: F401 - registers its attention actions
from app.hub import cards as _cards  # noqa: F401 - 4.67: registers its attention actions
from app.upkeep import tool_usage as _tool_usage  # noqa: F401 - registers its attention actions (7.27)
from app.learning import fixes as learned_fixes  # 7.27: also registers its attention actions
from app.media import watching  # 7.27: watchlist and next seasons (registers its attention actions)
from app.memory import tidy as _memory_tidy  # noqa: F401 - 7.6: registers its attention actions
from app.second_brain import people_notes as _people_notes  # noqa: F401 - 4.83.0: registers its attention actions
from app.second_brain import projects as _note_projects  # noqa: F401 - 4.74: registers its attention actions
from app.second_brain import asking as _note_asking  # noqa: F401 - 4.68: registers its attention actions
from app.second_brain import disagree as _note_disagree  # noqa: F401 - 4.64: registers its attention actions
from app.capabilities import review as _capability_review  # noqa: F401 - 7.6: registers its attention actions
from app.upkeep import model_server as _model_server  # noqa: F401 - 4.47.0: registers its attention actions
from app.upkeep import drift as _drift  # noqa: F401 - 4.47.0: registers its attention actions
from app.upkeep import obsidian_direct as _obsidian_direct  # noqa: F401 - 4.47.0: registers its attention actions
from app.upkeep import rediscover as _rediscover  # noqa: F401 - 4.29.0: registers its attention actions
from app.plugins.builtin.upkeep import UpkeepStatusTool
from app.upkeep import issues as _issues, updates as _updates  # noqa: F401 - register their attention actions
from app.upkeep import models as upkeep_models
from app.plugins.builtin.career import CareerDraftsTool, CareerLogCpdTool
from app.triage import morning as _triage  # noqa: F401 - registers its attention actions
from app.plugins.builtin.errands import CancelErrandTool, ErrandsTool, LookIntoTool
from app.plugins.builtin.week import CalendarFindFreeTimeTool, WeekAheadTool
from app.plugins.builtin.email import (
    EmailDraftReplyTool,
    EmailListUnreadTool,
    EmailReadTool,
    EmailSearchTool,
    EmailSendReplyTool,
    EmailSendTool,
    EmailWaitingTool,
    EmailWriteDraftTool,
)
from app.plugins.builtin.energy import CancelDeferredJobTool, EnergyStatusTool, ListDeferredJobsTool, ScheduleForCheapEnergyTool
from app.plugins.builtin.prices import PRICE_TOOLS
from app.evals import compare as _compare  # noqa: F401 - registers its attention actions
from app.triage import today as _today  # noqa: F401 - registers its attention actions
from app.email import waiting as _email_waiting  # noqa: F401 - registers its attention actions
from app.calendar import from_email as _email_events  # noqa: F401 - registers its attention actions
from app.plugins.builtin.remediation import RemediationStatusTool
from app.plugins.builtin.tracking import ListUntrackedTool, ResumeTrackingTool, StopTrackingTool
from app.plugins.builtin.habits import AcceptHabitSuggestionSkill, DismissHabitSuggestionTool, HabitSuggestionsSkill, LearningStatusTool
from app.skills.builtin.security import BackupCheckSkill, SecurityBriefingSkill, SecurityScanImagesSkill
from app.voice.voiceprints import VoiceprintStore
from app.plugins.builtin.voiceprints import DeleteVoiceprintTool, ListVoiceprintsTool
from app.weather.client import WeatherClient

# Prefix -> capability category, checked longest-first so "home_assistant_"
# doesn't fall through to a shorter accidental match. New builtin tools
# follow this "<integration>_<action>" naming convention (see
# app/plugins/builtin/), so this stays accurate without a per-tool
# declaration -- add a new integration's prefix here when its client
# lands, same as every other tool wiring in this file.
_CATEGORY_PREFIXES: list[tuple[str, str]] = [
    ("home_assistant_", "home_assistant"),
    ("health_", "health"),
    ("gym_", "health"),
    ("documents_", "documents"),
    ("bill", "bills"),   # bills_upcoming, bill_paid
    ("travel_", "travel"),
    ("things_", "things"),
    ("people_", "people"),
    ("docker_", "docker"),
    ("plex_", "plex"),
    ("unifi_", "unifi"),
    ("weather_", "weather"),
    ("calendar_", "calendar"),
    ("hermes_", "hermes"),
    ("tautulli_", "tautulli"),
    ("radarr_", "radarr"),
    ("sonarr_", "sonarr"),
    ("bazarr_", "bazarr"),
    ("listenarr_", "listenarr"),
    ("cleanuparr_", "cleanuparr"),
    ("obsidian_", "obsidian"),
    ("brain_", "second_brain"),
    ("synology_", "synology"),
    ("cron_", "cron"),
    ("ssh_", "ssh"),
    ("frigate_", "frigate"),
    ("email_", "email"),
    ("car_", "car"),
    ("parcel_", "parcels"),
]
_CATEGORY_NAMES: dict[str, str] = {
    "my_lists": "things",
    "shopping_usuals": "things",
    "shopping_trip": "things",
    "keep_count": "things",
    "counted": "things",
    "title_facts": "radarr",
    "remember": "memory",
    "delete_memory": "memory",
    "recall": "memory",
    "remember_entity_fact": "memory",
    "recall_entity_facts": "memory",
    "remember_entity_relationship": "memory",
    "recall_entity_relationships": "memory",
    "log_event": "memory",
    "recall_events": "memory",
    "delete_entity_fact": "memory",
    "delete_entity_relationship": "memory",
    "delete_event": "memory",
    "get_current_time": "system",
    "integration_health": "system",
    "web_search": "web",
    "web_fetch": "web",
    "currency_convert": "web",
    "phone_ring": "phones",
    "phone_message": "phones",
    "phone_battery": "phones",
    "trip_time": "phones",
    "my_places": "phones",
    "public_holidays": "weather",
    "look_into": "web",
    "errands": "web",
    "cancel_errand": "web",
    "week_ahead": "calendar",
    "search_conversations": "memory",
    "recent_conversations": "memory",
    "set_reminder": "reminders",
    "list_reminders": "reminders",
    "cancel_reminder": "reminders",
    "snooze_reminder": "reminders",
    "change_reminder": "reminders",
    "timer_control": "reminders",
    "reminders_sent": "reminders",
    "day_plan": "calendar",
    "look_back": "health",   # steps, sleep and spending
    "check_everything": "system",
    "asked_lately": "memory",
    "learning_status": "memory",
    "notify": "notify",
    "list_pending_notifications": "notify",
    "notifications_lately": "notify",
    "system_info": "system",
    "run_speed_test": "system",
    "explain_recent_action": "audit",
    "what_did_you_do": "audit",
    "what_have_you_learned": "audit",
    "upkeep_status": "system",
    "report_capability_gap": "capabilities",
    "list_capability_gaps": "capabilities",
    "dismiss_capability_gap": "capabilities",
    "resolve_capability_gap": "capabilities",
    "rebuild_and_restart": "hermes",
    "create_goal": "goals",
    "list_goals": "goals",
    "update_goal_status": "goals",
    "add_goal_objective": "goals",
    "complete_goal_objective": "goals",
    "create_routine": "routines",
    "list_routines": "routines",
    "set_routine_enabled": "routines",
    "speak_in_current_room": "satellites",
    "announce": "satellites",
    "be_quiet": "notify",
    "lend": "things",
    "did_it": "things",
    "task_add": "reminders", "task_delete": "reminders", "task_done": "reminders", "task_move": "reminders", "reminder_to_apple": "reminders",
    "when_last": "things",
    "lent_and_borrowed": "things",
    "returned": "things",
    "teach_phrase": "memory",
    "set_manner": "memory",
    "taught_phrases": "memory",
    "forget_phrase": "memory",
    "list_voiceprints": "voice",
    "remediation_status": "docker",
    "health_summary": "health",
    "energy_status": "energy",
    "schedule_for_cheap_energy": "energy",
    "list_deferred_jobs": "energy",
    "cancel_deferred_job": "energy",
    "dismiss_habit_suggestion": "home_assistant",
    "set_guest_mode": "modes",
    "guest_mode_status": "modes",
    "list_protocols": "protocols",
    "create_protocol": "protocols",
    "delete_protocol": "protocols",
    "delete_voiceprint": "voice",
}


def _categorize_tool(tool: Tool) -> str:
    if isinstance(tool, SkillTool):
        return "skills"
    if isinstance(tool, DynamicOpenAPITool):
        # All auto-discovered tools (milestone 32) group under one
        # category regardless of which integration discovered them --
        # same reasoning as "skills" being one category rather than one
        # per skill.
        return "discovered"
    for prefix, category in _CATEGORY_PREFIXES:
        if tool.name.startswith(prefix):
            return category
    return _CATEGORY_NAMES.get(tool.name, "misc")


# What run_tool is told when it was your words, understood without the model, and not the model's or a routine's idea.
_YOU_ASKED = ("chat: quick command", "chat: you said which one you meant", "undo:")


def _all_at_once(name: str, arguments: dict[str, Any]) -> bool:
    """A Home Assistant call for every light, switch or heater there is."""
    if name != "home_assistant_call_service" or arguments.get("domain") not in ("light", "switch", "climate", "media_player", "fan", "input_boolean", "homeassistant"):
        return False
    more = arguments.get("service_data") if isinstance(arguments.get("service_data"), dict) else {}
    entity = arguments.get("entity_id") or more.get("entity_id")
    many = entity if isinstance(entity, list) else re.split(r"\s*,\s*", str(entity or "").strip())
    return any(str(e).lower() == "all" for e in many) or not entity and not any(more.get(k) for k in ("area_id", "device_id", "floor_id", "label_id"))


def _describe_policy(tool: Tool, confirmed: bool, call_needs_confirmation: bool) -> str:
    """What allowed (or blocked) this call, for the audit log's `policy`
    field (milestone 28) -- derived from the tool's own ToolPermission,
    not something a caller of run_tool() invents itself.

    `call_needs_confirmation` is `tool.needs_confirmation(arguments)`,
    only meaningful when `permission` is CONFIRM_REQUIRED -- a per-call
    allowlist bypass (see `Tool.needs_confirmation()`) takes precedence
    in the message over whether `confirmed` was also passed, since a
    call that never needed confirmation didn't get "explicitly
    confirmed" so much as skip the question entirely."""
    if tool.permission is ToolPermission.READ:
        return "READ: no side effects, always runs"
    if tool.permission is ToolPermission.SAFE_ACTION:
        return (
            "SAFE_ACTION: routine and reversible, runs immediately without confirmation"
        )
    if tool.permission is ToolPermission.CONFIRM_REQUIRED:
        if not call_needs_confirmation:
            return "CONFIRM_REQUIRED: this call's arguments are allowlisted to skip confirmation"
        return (
            "CONFIRM_REQUIRED: explicitly confirmed before running"
            if confirmed
            else "CONFIRM_REQUIRED: blocked pending confirmation"
        )
    return "RESTRICTED: blocked unless explicitly enabled via SIRISAI_RESTRICTED_TOOLS_ENABLED"


logger = logging.getLogger(__name__)


@dataclass
class SirisAI:
    """The core service. Thin today, the anchor point for everything later."""

    settings: Settings
    llm: LLMClient | None = None
    stt: SpeechToTextClient | None = None
    tts: TextToSpeechClient | None = None
    cloud_llm: "LLMClient | None" = None   # 7.27: optional hosted model (app/llm/cloud.py)
    model_router: ModelRouter | None = None
    tools: ToolRegistry = field(default_factory=ToolRegistry)
    context: ContextEngine = field(default_factory=ContextEngine)
    memory: MemoryStore = field(default_factory=lambda: MemoryStore(SessionLocal))
    entities: EntityMemoryStore = field(
        default_factory=lambda: EntityMemoryStore(SessionLocal)
    )
    events: EventMemoryStore = field(
        default_factory=lambda: EventMemoryStore(SessionLocal)
    )
    goals: GoalStore = field(default_factory=lambda: GoalStore(SessionLocal))
    geofence: GeofenceReminderStore = field(
        default_factory=lambda: GeofenceReminderStore(SessionLocal)
    )
    scenes: SceneStore = field(default_factory=lambda: SceneStore(SessionLocal))
    capability_gaps: CapabilityGapStore = field(
        default_factory=lambda: CapabilityGapStore(SessionLocal)
    )
    routines: RoutineStore = field(default_factory=lambda: RoutineStore(SessionLocal))
    satellites: SatelliteStore = field(
        default_factory=lambda: SatelliteStore(SessionLocal)
    )
    known_devices: KnownDeviceStore = field(
        default_factory=lambda: KnownDeviceStore(SessionLocal)
    )
    metrics: MetricsStore = field(default_factory=lambda: MetricsStore(SessionLocal))
    pending_notifications: PendingNotificationStore = field(
        default_factory=lambda: PendingNotificationStore(SessionLocal)
    )
    integrations: IntegrationStore = field(
        default_factory=lambda: IntegrationStore(SessionLocal)
    )
    conversation: ConversationStore = field(
        default_factory=lambda: ConversationStore(SessionLocal)
    )
    audit: AuditLogStore = field(default_factory=lambda: AuditLogStore(SessionLocal))
    reminders: ReminderStore = field(default_factory=lambda: ReminderStore(SessionLocal))
    scheduler_state: SchedulerStateStore = field(default_factory=lambda: SchedulerStateStore(SessionLocal))
    voiceprints: VoiceprintStore = field(default_factory=lambda: VoiceprintStore(SessionLocal))
    state: StateStore = field(default_factory=lambda: StateStore(SessionLocal))
    protocols: ProtocolStore = field(default_factory=lambda: ProtocolStore(SessionLocal))
    deferred_jobs: DeferredJobStore = field(default_factory=lambda: DeferredJobStore(SessionLocal))
    health: HealthStore = field(default_factory=lambda: HealthStore(SessionLocal))
    parcels: ParcelStore = field(default_factory=lambda: ParcelStore(SessionLocal))
    attention: AttentionFeed = field(default_factory=lambda: AttentionFeed(SessionLocal))
    outcomes: OutcomeStore = field(default_factory=lambda: OutcomeStore(SessionLocal))

    def __post_init__(self) -> None:
        secrets.register(self.settings)   # 4.29.0: masked wherever they'd be written down
        self.attention.offer = self._offer_fix   # 4.37.0: problem cards offer Fix it (app/hub/fixes.py)
        self.attention.quiet = self._quiet_cards   # 4.67: kinds of card kept for the weekly summary (app/hub/cards.py)
        try:
            from app.upkeep import week_review

            week_review.note_version(self)   # the week's "updated to ..."
        except Exception:  # noqa: BLE001 - before the database exists (tests), it's noted next time
            pass
        self.health.priority = [p.strip() for p in self.settings.health_source_priority.split(",") if p.strip()]
        if self.llm is None:
            # Wrapped in MeteredLLMClient (milestone 47) so every call's
            # token usage, when the backend reports any, is recorded into
            # `metrics` -- entirely transparent to Cortex/Planner, which
            # only ever see the plain LLMClient interface either way.
            self.llm = MeteredLLMClient(
                build_llm_client(
                    self.settings.llm_provider,
                    self.settings.ollama_base_url,
                    self.settings.ollama_model,
                    self.settings.ollama_keep_alive,
                    think=think_setting(self.settings.ollama_think),
                    fallback_base_urls=self.settings.ollama_fallback_url_list(),
                    num_ctx=self.settings.ollama_num_ctx if self.settings.ollama_num_ctx > 0 else None,  # -1: matched later
                ),
                self.metrics,
            )
        if self.model_router is None:
            fast_llm = None
            if self.settings.fast_llm_provider != "none":
                fast_llm = MeteredLLMClient(
                    build_llm_client(
                        self.settings.fast_llm_provider,
                        self.settings.fast_llm_ollama_base_url,
                        self.settings.fast_llm_ollama_model,
                        self.settings.ollama_keep_alive,
                        think=think_setting(self.settings.fast_llm_think),
                        num_ctx=self.settings.ollama_num_ctx if self.settings.ollama_num_ctx > 0 else None,
                        fallback_base_urls=[u for u in [self.settings.ollama_base_url, *self.settings.ollama_fallback_url_list()]
                                            if u != self.settings.fast_llm_ollama_base_url],
                    ),
                    self.metrics,
                )
            if self.cloud_llm is None and self.settings.cloud_llm_base_url and self.settings.cloud_llm_model:
                from app.llm.openai_compat import OpenAICompatibleLLMClient

                self.cloud_llm = MeteredLLMClient(   # 7.27: only used under app/llm/cloud.py's rules
                    OpenAICompatibleLLMClient(self.settings.cloud_llm_base_url, self.settings.cloud_llm_api_key, self.settings.cloud_llm_model),
                    self.metrics,
                )
            self.model_router = ModelRouter(
                fast=fast_llm,
                policy=self.settings.model_router_policy,
                fast_max_prompt_chars=self.settings.model_router_fast_max_prompt_chars,
            )
        # Semantic memory recall (app/llm/embeddings.py, app/memory/service.py).
        # Rebuilding `self.memory` here (rather than a dataclass field
        # default_factory, like every other *Store field above) is the one
        # exception -- it needs `self.settings`, not available yet when
        # field defaults are evaluated. "none" (default) leaves `memory`
        # exactly as its field default already constructed it, and
        # `self._embedding_client` stays None (see `aclose()`).
        self._embedding_client: OllamaEmbeddingClient | None = None
        if self.settings.embedding_provider == "ollama":
            self._embedding_client = OllamaEmbeddingClient(
                base_url=self.settings.embedding_base_url or self.settings.ollama_base_url,
                model=self.settings.embedding_model,
            )
            self.memory = MemoryStore(
                SessionLocal, embedding_client=self._embedding_client
            )
        if self.stt is None:
            self.stt = build_stt_client(self.settings)
            expect_names(self, self.stt)
        if self.tts is None:
            self.tts = build_tts_client(self.settings)
        self._home_assistant_client: HomeAssistantClient | None = None
        self.integration_notes: dict[str, str] = {}
        self._tool_alerts: dict[str, float] = {}
        self._broken_cache: tuple[float, set[str]] = (0.0, set())
        self.tool_selector = ToolSelector(
            self.settings.tool_selection_max,
            embed=self._embedding_client.embed_many
            if self._embedding_client is not None and self.settings.tool_selection_semantic
            else None,
            narrow=self.settings.tool_selection_narrow,
        )
        self._docker_client: DockerClient | None = None
        self._plex_client: PlexClient | None = None
        self._unifi_client: UniFiClient | None = None
        self._weather_client: WeatherClient | None = None
        # Every calendar as one (CalDAV + .ics feeds), for the hub's date-range reads.
        self.calendar: CalendarSet | None = None
        self._notify_client: NotifyClient | None = None
        self._hermes_client: HermesClient | None = None
        self._tautulli_client: TautulliClient | None = None
        self._radarr_client: RadarrClient | None = None
        self._sonarr_client: SonarrClient | None = None
        self._bazarr_client: BazarrClient | None = None
        self._listenarr_client: ListenarrClient | None = None
        self._cleanuparr_client: CleanuparrClient | None = None
        self._obsidian_client: ObsidianClient | None = None
        self._frigate_client: FrigateClient | None = None
        self._sirisos_client: SirisOSClient | None = None
        self.parcel_tracker: SeventeenTrackClient | None = (
            SeventeenTrackClient(self.settings.seventeentrack_api_key, base_url=self.settings.seventeentrack_base_url)
            if self.settings.seventeentrack_api_key
            else None
        )
        self.vision: VisionClient | None = None
        if self.settings.vision_model:
            self.vision = VisionClient(
                base_url=self.settings.vision_base_url or self.settings.ollama_base_url,
                model=self.settings.vision_model,
            )
        self._synology_client: SynologyClient | None = None
        self.cron_client: CronHostsClient | None = None
        self.ssh_client: SshClient | None = None
        self._speaker_encoder: SpeakerEncoder | None = None
        self._speaker_encoder_checked = False
        self._openapi_http_clients: list[httpx.Client] = []
        # Before tool registration: the memory tools mirror into it.
        self.second_brain: SecondBrainClient | None = (
            SecondBrainClient(
                self.settings.brain_path,
                git_sync=self.settings.brain_git_sync,
                pull_interval=self.settings.brain_pull_interval_seconds,
                commit_interval=self.settings.brain_commit_interval_seconds,
                keep_warm=self.settings.brain_keep_warm,
                engine_env={
                    "BRAIN_TZ": self.settings.timezone,
                    **(
                        {"BRAIN_EMBED_URL": self.settings.embedding_base_url or self.settings.ollama_base_url, "BRAIN_EMBED_MODEL": self.settings.embedding_model}
                        if self.settings.embedding_provider == "ollama"
                        else {}
                    ),
                },
            )
            if self.settings.brain_path
            else None
        )
        self._register_builtin_tools()
        upkeep_models.apply_override(self)  # a model switched to after an eval trial

    def _offer_fix(self, title: str, body: str, kind: str) -> list[dict[str, Any]] | None:
        from app.hub.attention import _fix_actions

        return _fix_actions(self, title, body, kind)

    def _register_builtin_tools(self) -> None:
        self.tools.register(EchoTool())
        mirror = self.second_brain if self.settings.brain_mirror_memory else None
        self.tools.register(RememberTool(self.memory, brain=mirror))
        self.tools.register(RecallTool(self.memory, brain=self.second_brain))
        self.tools.register(DeleteMemoryTool(self.memory))
        self.tools.register(RememberEntityFactTool(self.entities, brain=mirror))
        self.tools.register(RecallEntityFactsTool(self.entities, brain=self.second_brain))
        self.tools.register(RememberEntityRelationshipTool(self.entities))
        self.tools.register(RecallEntityRelationshipsTool(self.entities))
        self.tools.register(LogEventTool(self.events))
        self.tools.register(RecallEventsTool(self.events, timezone=self.settings.timezone))
        self.tools.register(DeleteEntityFactTool(self.entities))
        self.tools.register(DeleteEntityRelationshipTool(self.entities))
        self.tools.register(DeleteEventTool(self.events))
        self.tools.register(GetCurrentTimeTool(self.settings.timezone))
        self.tools.register(BriefMeTool(self))
        self.reminders.timezone = self.settings.timezone
        self.tools.register(SetReminderTool(self.reminders, self.settings.timezone, self))
        self.tools.register(ListRemindersTool(self.reminders, self.settings.timezone, self))
        self.tools.register(CancelReminderTool(self.reminders))
        self.tools.register(SnoozeReminderTool(self.reminders, self.settings.timezone))
        self.tools.register(ChangeReminderTool(self.reminders, self.settings.timezone, self))
        self.tools.register(IntegrationHealthTool(self))
        self.tools.register(SearchConversationsTool(self.conversation, self.settings.timezone, self))
        self.tools.register(RecentConversationsTool(self.conversation, self.settings.timezone))
        if self.settings.web_tools_enabled:
            web_client = self.web_client = WebSearchClient(searx_url=self.settings.web_search_url)
            self.tools.register(WebSearchTool(web_client))
            self.tools.register(WebFetchTool(web_client))
            for errand_tool in (LookIntoTool, ErrandsTool, CancelErrandTool):
                self.tools.register(errand_tool(self))
            for price_tool in PRICE_TOOLS:   # 4.85.0
                self.tools.register(price_tool(self))
        self.tools.register(CreateGoalTool(self.goals))
        self.tools.register(ListGoalsTool(self.goals))
        self.tools.register(UpdateGoalStatusTool(self.goals))
        self.tools.register(AddGoalObjectiveTool(self.goals))
        self.tools.register(CompleteGoalObjectiveTool(self.goals))
        self.tools.register(CreateGeofenceReminderTool(self.geofence))
        self.tools.register(ListGeofenceRemindersTool(self.geofence))
        self.tools.register(SetGeofenceReminderEnabledTool(self.geofence))
        self.tools.register(CreateRoutineTool(self.routines, self.tools))
        self.tools.register(ListRoutinesTool(self.routines))
        self.tools.register(SetRoutineEnabledTool(self.routines))
        self.tools.register(SystemInfoTool(self.settings.system_info_disk_path_list()))
        self.tools.register(RunSpeedTestTool(SpeedTestClient()))
        self.tools.register(CheckServiceEndpointTool())
        self.tools.register(ListPendingNotificationsTool(self.pending_notifications))
        self.tools.register(ExplainRecentActionTool(self.audit))
        self.tools.register(TrustLedgerTool(self.audit))
        self.tools.register(WhatDidYouDoTool(self))
        self.tools.register(WhatHaveYouLearnedTool(self))
        self.tools.register(UpkeepStatusTool(self))
        self.tools.register(CareerLogCpdTool(self))
        self.tools.register(CareerDraftsTool(self))
        self.tools.register(ReportCapabilityGapTool(self.capability_gaps))
        self.tools.register(ListCapabilityGapsTool(self.capability_gaps))
        self.tools.register(DismissCapabilityGapTool(self.capability_gaps))
        self.tools.register(SetGuestModeTool(self))
        self.tools.register(GuestModeStatusTool(self))
        self.tools.register(ListVoiceprintsTool(self.voiceprints))
        self.tools.register(DeleteVoiceprintTool(self.voiceprints))

        if self.settings.home_assistant_base_url and self.settings.home_assistant_token:
            self._home_assistant_client = HomeAssistantClient(
                base_url=self.settings.home_assistant_base_url,
                token=self.settings.home_assistant_token,
            )
            self.tools.register(
                HomeAssistantListEntitiesTool(self._home_assistant_client)
            )
            self.tools.register(HomeAssistantGetStateTool(self._home_assistant_client))
            self.tools.register(
                HomeAssistantResolveEntityTool(self._home_assistant_client)
            )
            self.tools.register(
                HomeAssistantCallServiceTool(
                    self._home_assistant_client,
                    self.events,
                    self.settings.home_assistant_no_confirm_domain_list(),
                )
            )
            self.tools.register(
                HomeAssistantGetLogbookTool(self._home_assistant_client)
            )
            self.tools.register(
                HomeAssistantCreateAutomationTool(self._home_assistant_client)
            )
            self.tools.register(
                HomeAssistantGetHistoryTool(self._home_assistant_client)
            )
            self.tools.register(HomeHistoryTool(self._home_assistant_client, self.settings.timezone))
            for phone_tool in (MyPlacesTool, PhoneRingTool, PhoneMessageTool, PhoneBatteryTool, TripTimeTool):   # 4.105.0
                self.tools.register(phone_tool(self))
            self.tools.register(
                HomeAssistantRenderTemplateTool(self._home_assistant_client)
            )
            self.tools.register(
                HomeAssistantDeleteAutomationTool(self._home_assistant_client)
            )
            self.tools.register(HomeAssistantGetTodoItemsTool(self._home_assistant_client))
            self.tools.register(HomeAssistantAddTodoItemTool(self._home_assistant_client))
            self.tools.register(HomeAssistantCompleteTodoItemTool(self._home_assistant_client))
            self.tools.register(HomeAssistantClearTodoListTool(self._home_assistant_client))
            self.tools.register(
                HomeAssistantGetCalendarEventsTool(
                    self._home_assistant_client,
                    timezone=self.settings.timezone,
                    exclude=self.settings.home_assistant_calendar_exclude,
                )
            )
            self.tools.register(HomeAssistantListMediaPlayersTool(self._home_assistant_client))
            self.tools.register(HomeAssistantMediaControlTool(self._home_assistant_client))
            # 7.27: music by name, what's playing, pause everything, move rooms (app/plugins/builtin/music.py)
            from app.plugins.builtin.music import MusicMoveTool, MusicNowPlayingTool, MusicPauseAllTool, MusicPlayTool

            for tool in (MusicPlayTool, MusicNowPlayingTool, MusicPauseAllTool, MusicMoveTool):
                self.tools.register(tool(self))
            self.tools.register(
                SkillTool(
                    GeofenceReminderCheckSkill(), self, permission=ToolPermission.SAFE_ACTION
                )
            )
            if car_service.configured(self.settings):
                self.tools.register(CarStatusTool(self))
                if self.settings.car_climate_entity_id:
                    self.tools.register(CarPreconditionTool(self))
            self.tools.register(SkillTool(HabitSuggestionsSkill(), self))
            self.tools.register(SkillTool(AcceptHabitSuggestionSkill(), self, permission=ToolPermission.CONFIRM_REQUIRED))
            self.tools.register(DismissHabitSuggestionTool(self))
            self.tools.register(CreateSceneTool(self.scenes))
            self.tools.register(ListScenesTool(self.scenes))
            self.tools.register(DeleteSceneTool(self.scenes))
            self.tools.register(
                SkillTool(RunSceneSkill(), self, permission=ToolPermission.CONFIRM_REQUIRED)
            )

        # Plex before Docker on purpose: DockerRestartContainerTool's
        # dry_run() optionally reports active Plex sessions a restart
        # would interrupt, so self._plex_client needs to exist (or stay
        # None) before that tool is constructed.
        if self.settings.plex_base_url and self.settings.plex_token:
            self._plex_client = PlexClient(
                base_url=self.settings.plex_base_url, token=self.settings.plex_token
            )
            self.tools.register(PlexNowPlayingTool(self._plex_client, lambda: identity.names(self.settings, "plex")))
            self.tools.register(PlexLibrarySectionsTool(self._plex_client))
            self.tools.register(PlexSearchTool(self._plex_client))
            self.tools.register(PlexSuggestTool(self._plex_client, self._my_plex_titles, lambda: watching.watchlist(self)))
            self.tools.register(PlexRecentlyAddedTool(self._plex_client))
            self.tools.register(WatchlistAddTool(self))
            self.tools.register(WatchlistTool(self))

        docker_url = self.settings.docker_base_url
        if docker_url.startswith("unix://") and not os.path.exists(docker_url.removeprefix("unix://")):
            # Configured, but the socket isn't mounted into this container:
            # offering the tools would just make every call fail (found live,
            # 2026-09-26). Say so in status instead.
            self.integration_notes["docker"] = (
                f"{docker_url} isn't mounted in this container (uncomment the docker.sock "
                "volume in docker-compose.yml to enable the docker_* tools)"
            )
            docker_url = ""
        if docker_url:
            self._docker_client = DockerClient(base_url=docker_url)
            self.tools.register(DockerListContainersTool(self._docker_client))
            from app.plugins.builtin.days import DockerUsageTool

            self.tools.register(DockerUsageTool(self._docker_client))
            self.tools.register(DockerResolveContainerTool(self._docker_client))
            self.tools.register(DockerGetContainerLogsTool(self._docker_client))
            self.tools.register(RemediationStatusTool(self))
            self.tools.register(StopTrackingTool(self))
            self.tools.register(ResumeTrackingTool(self))
            self.tools.register(ListUntrackedTool(self))
            self.tools.register(
                DockerRestartContainerTool(
                    self._docker_client, self.entities, self._plex_client
                )
            )
            self.tools.register(DockerCheckUpdatesTool(self))
            self.tools.register(DockerUpdateContainersTool(self))

        if self.settings.unifi_base_url and self.settings.unifi_api_key:
            self._unifi_client = UniFiClient(
                base_url=self.settings.unifi_base_url,
                api_key=self.settings.unifi_api_key,
                site=self.settings.unifi_site,
                verify_ssl=self.settings.unifi_verify_ssl,
            )
            self.tools.register(UniFiListDevicesTool(self._unifi_client))
            self.tools.register(UniFiListClientsTool(self._unifi_client))
            self.tools.register(UniFiResolveClientTool(self._unifi_client))
            self.tools.register(UniFiBlockClientTool(self._unifi_client))
            self.tools.register(UniFiUnblockClientTool(self._unifi_client))
            self.tools.register(UniFiReconnectClientTool(self._unifi_client))
            self.tools.register(UniFiRestartDeviceTool(self._unifi_client))
            self.tools.register(NetworkNameDeviceTool(self))

            if self.settings.presence_device_names:
                self.tools.register(
                    SkillTool(
                        PresenceSkill(), self, permission=ToolPermission.SAFE_ACTION
                    )
                )

        if (
            self.settings.weather_latitude is not None
            and self.settings.weather_longitude is not None
        ):
            self._weather_client = WeatherClient(
                base_url=self.settings.weather_base_url,
                latitude=self.settings.weather_latitude,
                longitude=self.settings.weather_longitude,
            )
            self.tools.register(WeatherCurrentTool(self._weather_client))
            self.tools.register(WeatherForecastTool(self._weather_client, timezone=self.settings.timezone))
            self.tools.register(WeatherHoursTool(self._weather_client, timezone=self.settings.timezone))   # 4.103.0
            self.tools.register(WeatherElsewhereTool(self._weather_client))

        if self.settings.currency_base_url:
            self.tools.register(CurrencyConvertTool(self.settings.currency_base_url, self.settings.home_currency))   # 4.104.0

        feeds = parse_feeds(self.settings.calendar_ics_urls, timezone=self.settings.timezone)
        if self.settings.caldav_url or feeds:
            calendar_client = CalendarSet(
                RememberedCalendar(
                    CalendarClient(
                        url=self.settings.caldav_url,
                        username=self.settings.caldav_username,
                        password=self.settings.caldav_password,
                    ),
                    timezone=self.settings.timezone,
                )
                if self.settings.caldav_url
                else None,
                feeds=[RememberedCalendar(feed, timezone=self.settings.timezone) for feed in feeds],
                exclude=self.settings.calendar_exclude,
                timezone=self.settings.timezone,
            )
            self.calendar = calendar_client
            self.tools.register(CalendarUpcomingEventsTool(calendar_client))
            self.tools.register(CalendarCheckConflictsTool(calendar_client))
            self.tools.register(CalendarCreateEventTool(calendar_client))
            self.tools.register(CalendarFindEventTool(calendar_client))
            self.tools.register(CalendarMoveEventTool(calendar_client))
            self.tools.register(CalendarRemoveEventTool(calendar_client))
            self.tools.register(CalendarFindFreeTimeTool(self))
            self.tools.register(WeekAheadTool(self))

        self.email_client: EmailClient | None = None
        if self.settings.email_imap_host and self.settings.email_username and self.settings.email_password:
            email_client = self.email_client = EmailClient(
                imap_host=self.settings.email_imap_host,
                imap_port=self.settings.email_imap_port,
                username=self.settings.email_username,
                password=self.settings.email_password,
                smtp_host=self.settings.email_smtp_host,
                smtp_port=self.settings.email_smtp_port,
                from_address=self.settings.email_from,
                drafts_folder=self.settings.email_drafts_folder,
                use_ssl=self.settings.email_use_ssl,
            )
            self.tools.register(EmailListUnreadTool(email_client))
            self.tools.register(EmailReadTool(email_client))
            self.tools.register(EmailDraftReplyTool(email_client))
            self.tools.register(EmailSendReplyTool(email_client))
            self.tools.register(EmailSearchTool(email_client))
            self.tools.register(EmailWaitingTool(self))
            self.tools.register(EmailWriteDraftTool(email_client))
            self.tools.register(EmailSendTool(email_client))

        if self.settings.ntfy_topic:
            from app.notify.routing import RoutedNotifyClient

            self._notify_client = RoutedNotifyClient(NotifyClient(
                base_url=self.settings.ntfy_base_url, topic=self.settings.ntfy_topic,
                click_url=self.settings.sirisos_public_url, token=self.settings.ntfy_token,
            ), self)
            self.tools.register(NotifyTool(self._notify_client, siris=self))

        if self.settings.hermes_base_url:
            self._hermes_client = HermesClient(
                base_url=self.settings.hermes_base_url,
                model=self.settings.hermes_model,
                api_key=self.settings.hermes_api_key or None,
                timeout=self.settings.hermes_timeout_seconds,
            )
            self.tools.register(HermesRunTaskTool(self._hermes_client))
            self.tools.register(HermesStatusTool(self._hermes_client))
            self.tools.register(
                ResolveCapabilityGapTool(
                    self.capability_gaps,
                    self._hermes_client,
                    notify=self._notify_client,
                    public_base_url=self.settings.public_base_url,
                    api_key=self.settings.api_key or "",
                )
            )
            self.tools.register(RebuildAndRestartTool(self._hermes_client, self))

        if self.settings.tautulli_base_url and self.settings.tautulli_api_key:
            self._tautulli_client = TautulliClient(
                base_url=self.settings.tautulli_base_url,
                api_key=self.settings.tautulli_api_key,
            )
            my_plex = lambda: ", ".join(identity.names(self.settings, "plex"))  # noqa: E731 -- 7.17: "me" on Plex
            self.tools.register(TautulliCurrentActivityTool(self._tautulli_client, my_plex))
            self.tools.register(TautulliRecentHistoryTool(self._tautulli_client, my_plex))
            self.tools.register(TautulliWatchedTool(self._tautulli_client, my_plex))
            self.tools.register(TautulliHomeStatsTool(self._tautulli_client, my_plex))
            self.tools.register(TautulliTerminateSessionTool(self._tautulli_client))
            self.tools.register(TautulliGetUsersTool(self._tautulli_client))
            self.tools.register(TautulliGetLibrariesTool(self._tautulli_client))

        if self.settings.radarr_base_url and self.settings.radarr_api_key:
            self._radarr_client = RadarrClient(
                base_url=self.settings.radarr_base_url,
                api_key=self.settings.radarr_api_key,
                timezone=self.settings.timezone,
            )
            self.tools.register(RadarrListMoviesTool(self._radarr_client))
            self.tools.register(RadarrQueueTool(self._radarr_client))
            self.tools.register(RadarrSearchMovieTool(self._radarr_client))
            self.tools.register(RadarrLookupMovieTool(self._radarr_client))
            self.tools.register(RadarrListRootFoldersTool(self._radarr_client))
            self.tools.register(RadarrListQualityProfilesTool(self._radarr_client))
            self.tools.register(RadarrAddMovieTool(self._radarr_client))
            self.tools.register(RadarrDeleteMovieTool(self._radarr_client))
            self.tools.register(RadarrCalendarTool(self._radarr_client))
            self.tools.register(RadarrRemoveQueueItemTool(self._radarr_client))

        if self.settings.sonarr_base_url and self.settings.sonarr_api_key:
            self._sonarr_client = SonarrClient(
                base_url=self.settings.sonarr_base_url,
                api_key=self.settings.sonarr_api_key,
                timezone=self.settings.timezone,
            )
            self.tools.register(SonarrListSeriesTool(self._sonarr_client))
            self.tools.register(SonarrQueueTool(self._sonarr_client))
            self.tools.register(SonarrSearchSeriesTool(self._sonarr_client))
            self.tools.register(SonarrLookupSeriesTool(self._sonarr_client))
            self.tools.register(SonarrListRootFoldersTool(self._sonarr_client))
            self.tools.register(SonarrListQualityProfilesTool(self._sonarr_client))
            self.tools.register(SonarrAddSeriesTool(self._sonarr_client))
            self.tools.register(SonarrDeleteSeriesTool(self._sonarr_client))
            self.tools.register(SonarrCalendarTool(self._sonarr_client))
            self.tools.register(SonarrRemoveQueueItemTool(self._sonarr_client))

        if self.settings.bazarr_base_url and self.settings.bazarr_api_key:
            self._bazarr_client = BazarrClient(
                base_url=self.settings.bazarr_base_url,
                api_key=self.settings.bazarr_api_key,
            )
            self.tools.register(BazarrWantedMoviesTool(self._bazarr_client))
            self.tools.register(BazarrWantedEpisodesTool(self._bazarr_client))
            self.tools.register(BazarrSearchWantedSubtitlesTool(self._bazarr_client))

        if self.settings.listenarr_base_url and self.settings.listenarr_api_key:
            self._listenarr_client = ListenarrClient(
                base_url=self.settings.listenarr_base_url,
                api_key=self.settings.listenarr_api_key,
            )
            self.tools.register(ListenarrSystemStatusTool(self._listenarr_client))
            self.tools.register(ListenarrQueueTool(self._listenarr_client))
            self.tools.register(ListenarrLibraryTool(self._listenarr_client))

        if self.settings.cleanuparr_base_url and self.settings.cleanuparr_api_key:
            self._cleanuparr_client = CleanuparrClient(
                base_url=self.settings.cleanuparr_base_url,
                api_key=self.settings.cleanuparr_api_key,
            )
            self.tools.register(CleanuparrStatusTool(self._cleanuparr_client))
            self.tools.register(CleanuparrReportTool(self._cleanuparr_client))

        if self.settings.obsidian_base_url and self.settings.obsidian_api_key:
            self._obsidian_client = ObsidianClient(
                base_url=self.settings.obsidian_base_url,
                api_key=self.settings.obsidian_api_key,
                verify_ssl=self.settings.obsidian_verify_ssl,
            )
            self.tools.register(ObsidianListNotesTool(self._obsidian_client))
            self.tools.register(ObsidianGetNoteTool(self._obsidian_client))
            self.tools.register(ObsidianSearchTool(self._obsidian_client))
            self.tools.register(ObsidianCreateOrUpdateNoteTool(self._obsidian_client))

        if self.second_brain is not None:
            self.tools.register(BrainSearchTool(self.second_brain))
            self.tools.register(BrainPastProjectsTool(self.second_brain))
            self.tools.register(BrainNotCPEngEvidenceTool(self.second_brain, self.state))
            self.tools.register(BrainGetNoteTool(self.second_brain))
            self.tools.register(BrainInsightsTool(self.second_brain))
            self.tools.register(BrainBriefTool(self.second_brain))
            self.tools.register(BrainPastTool(self.second_brain))
            self.tools.register(BrainLinkNotesTool(self.second_brain))
            self.tools.register(BrainMergeNotesTool(self.second_brain))
            self.tools.register(BrainNotesDistinctTool(self.second_brain))
            self.tools.register(BrainUnlinkNotesTool(self.second_brain))
            self.tools.register(BrainDoneTool(self.second_brain))
            self.tools.register(BrainRecordDecisionTool(self.second_brain))
            self.tools.register(BrainProjectStatusTool(self.second_brain))
            self.tools.register(BrainMarkReviewedTool(self.second_brain))
            self.tools.register(BrainDeleteNoteTool(self.second_brain))
            self.tools.register(BrainRestoreNoteTool(self.second_brain))
            self.tools.register(BrainUndoTool(self.second_brain))
            self.tools.register(BrainLearnTool(self.second_brain))

        if self.settings.sirisos_url:
            self._sirisos_client = SirisOSClient(self.settings.sirisos_url, self.settings.sirisos_service_key)
            self.tools.register(SirisOSAppsStatusTool(self._sirisos_client))
            self.tools.register(EngineeringStandardsSearchTool(self._sirisos_client))
            self.tools.register(EngineeringCalculatorsTool(self._sirisos_client))
            self.tools.register(EngineeringCalculateTool(self._sirisos_client))
            self.tools.register(EngineeringProjectsTool(self._sirisos_client))
            self.tools.register(SirisHydroAskTool(self._sirisos_client))
            self.tools.register(CareerCpdStatusTool(self._sirisos_client))
            self.tools.register(CareerChartershipStatusTool(self._sirisos_client))
            self.tools.register(EngineeringCalcNoteTool(self._sirisos_client, brain=self.second_brain))
            self.tools.register(SirisOSFactsTool(self._sirisos_client))
            for task_tool in (TaskAddTool, TaskDeleteTool, TaskDoneTool, TaskMoveTool, ReminderToAppleTool):   # 4.115.0
                self.tools.register(task_tool(self))

        if self.settings.frigate_base_url:
            self._frigate_client = FrigateClient(
                base_url=self.settings.frigate_base_url,
                api_key=self.settings.frigate_api_key,
            )
            self.tools.register(FrigateListCamerasTool(self._frigate_client))
            self.tools.register(FrigateRecentEventsTool(self._frigate_client))
            if self.vision is not None:
                self.tools.register(FrigateLookAtCameraTool(self._frigate_client, self.vision))
                self.tools.register(FrigateDescribeEventTool(self._frigate_client, self.vision))

        if (
            self.settings.synology_base_url
            and self.settings.synology_username
            and self.settings.synology_password
        ):
            self._synology_client = SynologyClient(
                base_url=self.settings.synology_base_url,
                username=self.settings.synology_username,
                password=self.settings.synology_password,
                verify_ssl=self.settings.synology_verify_ssl,
            )
            self.tools.register(SynologyGetStatusTool(self._synology_client))

        if self.settings.cron_hosts:
            self.cron_client = CronHostsClient(parse_cron_hosts(self.settings.cron_hosts), reuse_seconds=self.settings.ssh_reuse_seconds)
            for cron_tool in CRON_TOOLS:
                self.tools.register(cron_tool(self.cron_client))

        ssh_spec = self.settings.ssh_hosts or ",".join(
            h.strip() for h in self.settings.cron_hosts.split(",") if h.strip()
        )
        if ssh_spec:
            self.ssh_client = SshClient(parse_ssh_hosts(ssh_spec), timeout=self.settings.ssh_command_timeout_seconds,
                                        reuse_seconds=self.settings.ssh_reuse_seconds)
            self.tools.register(SshListServersTool(self.ssh_client))
            self.tools.register(SshServerHealthTool(self.ssh_client))
            self.tools.register(
                SshRunTool(
                    self.ssh_client,
                    safe_prefixes=[c.strip() for c in self.settings.ssh_safe_commands.split(",") if c.strip()],
                    allow_changes=self.settings.ssh_allow_changes,
                )
            )
            for server_tool in (SshWakeTool, SshServerUpdatesTool, SshInstallUpdatesTool, SshRestartServiceTool, SshDiskHealthTool, SshServerPermissionsTool,
                                SshRebootNeededTool, SshPowerScheduledTool, ServerTimelineTool, DiskForecastTool):
                self.tools.register(server_tool(self))
            if self.settings.server_backups:
                self.tools.register(ServerBackupsCheckTool(self))
                self.tools.register(ServerBackupTestTool(self))
            self.tools.register(
                SshPowerTool(
                    self.ssh_client,
                    self_server=self.settings.ssh_self_server,
                    allowed=self.settings.ssh_allow_power and self.settings.ssh_allow_changes,
                    on_started=self._track_power,
                    siris=self,
                )
            )

        self.tools.register(InternetOutagesTool(self))
        self.tools.register(ExpiryCheckTool(self))
        self.tools.register(AuditDigestTool(self))
        self.tools.register(DocumentsSearchTool(self))
        self.tools.register(UndoLastTool(self))
        self.tools.register(NetworkMapTool(self))
        for extra in (ThingsFindTool, ThingsAddTool, PeopleUpcomingTool, PeopleRememberTool, PeopleLastSeenTool):
            self.tools.register(extra(self))
        from app.plugins.builtin.attention_voice import AttentionActTool, AttentionSummaryTool
        from app.plugins.builtin.everyday import EVERYDAY_TOOLS
        from app.plugins.builtin.undo import UndoHistoryTool

        from app.plugins.builtin.meals import MEAL_TOOLS

        from app.plugins.builtin.holidays import PublicHolidaysTool

        self.tools.register(PublicHolidaysTool(self))
        for meal_tool in MEAL_TOOLS:   # 7.6: shopping and meals
            self.tools.register(meal_tool(self))
        for everyday_tool in EVERYDAY_TOOLS:
            if everyday_tool.name in ("create_state_reminder", "state_reminders", "when_happens", "home_recap", "schedule_change", "schedule_move") and getattr(self, "_home_assistant_client", None) is None:
                continue
            self.tools.register(everyday_tool(self))
        self.tools.register(UndoHistoryTool(self))
        from app.plugins.builtin.follow_through import AnswerWhenBackTool

        self.tools.register(AnswerWhenBackTool(self))   # 4.132.0
        if getattr(self, "_home_assistant_client", None) is not None:
            from app.plugins.builtin.follow_through import FOLLOW_THROUGH_TOOLS

            for follow_through in FOLLOW_THROUGH_TOOLS:   # 4.107.0
                self.tools.register(follow_through(self))
            from app.plugins.builtin.house_past import HOUSE_TOOLS

            for house_tool in HOUSE_TOOLS:   # 4.113.0
                self.tools.register(house_tool(self))
        if self._notify_client is not None:
            from app.plugins.builtin.house_past import NotificationsLatelyTool

            self.tools.register(NotificationsLatelyTool(self))
        from app.plugins.builtin.around import AROUND_TOOLS, AnnounceTool
        from app.plugins.builtin.days import DAY_TOOLS
        from app.plugins.builtin.done_log import DidItTool, WhenLastTool
        from app.plugins.builtin.overall import OVERALL_TOOLS
        from app.plugins.builtin.tally import CountedTool, KeepCountTool
        from app.plugins.builtin.title_facts import TitleFactsTool

        self.tools.register(LearningStatusTool(self))   # 4.123.0
        for around_tool in (*AROUND_TOOLS, *DAY_TOOLS, *OVERALL_TOOLS, DidItTool, WhenLastTool, CountedTool, KeepCountTool, *((TitleFactsTool,) if getattr(self, "_radarr_client", None) or getattr(self, "_sonarr_client", None) else ())):   # 4.98.0: phrases you teach it, quiet, who has what
            self.tools.register(around_tool(self))
        if self.settings.tts_provider != "none" or getattr(self, "_home_assistant_client", None) is not None:
            self.tools.register(AnnounceTool(self))

        self.tools.register(AttentionSummaryTool(self))
        self.tools.register(AttentionActTool(self))
        if self.settings.news_feeds or self.settings.podcast_feeds:
            self.tools.register(NewsBriefTool(self))
        if self.email_client is not None:
            self.tools.register(BillsUpcomingTool(self))
            self.tools.register(BillPaidTool(self))
        if self.calendar is not None:
            self.tools.register(TravelUpcomingTool(self))
        if self._home_assistant_client is not None:
            self.tools.register(EnergyReportTool(self))
            self.tools.register(EnergyByDeviceTool(self))
        if self._frigate_client is not None:
            self.tools.register(CameraSummaryTool(self))

        # Room-aware voice push (milestone 48) -- needs a real TTS backend
        # to synthesize speech, independent of whether any satellite
        # happens to be registered right now (that's runtime state, not
        # configuration); speak_in_current_room itself no-ops gracefully
        # when SatelliteStore.current_room() has nothing to report.
        if self.settings.tts_provider != "none":
            self.tools.register(
                SpeakInCurrentRoomTool(
                    self.satellites,
                    self.settings.tts_base_url,
                    self.settings.tts_model,
                    self.settings.tts_voice,
                    settings=self.settings,
                )
            )

        self._register_builtin_skills()
        self._register_discovered_integrations()

    def _register_builtin_skills(self) -> None:
        # Protocols last among tools: their built-ins adapt to whichever
        # tools (notify, Home Assistant...) are registered by now.
        self.tools.register(ListProtocolsTool(self))
        self.tools.register(CreateProtocolTool(self))
        self.tools.register(DeleteProtocolTool(self))
        self.tools.register(SkillTool(RunProtocolSkill(), self, permission=ToolPermission.CONFIRM_REQUIRED))
        self.tools.register(SkillTool(UndoLastProtocolSkill(), self, permission=ToolPermission.CONFIRM_REQUIRED))
        if self._frigate_client is not None:
            self.tools.register(SkillTool(IntruderCheckSkill(), self, permission=ToolPermission.SAFE_ACTION))
        self.tools.register(SkillTool(DepartureCheckSkill(), self, permission=ToolPermission.SAFE_ACTION))
        self.tools.register(HealthSummaryTool(self))
        for health_tool in HEALTH_TOOLS:
            self.tools.register(health_tool(self))
        self.tools.register(ParcelAddTool(self))
        self.tools.register(ParcelListTool(self))
        self.tools.register(ParcelDoneTool(self))
        self.tools.register(EnergyStatusTool(self))
        self.tools.register(ScheduleForCheapEnergyTool(self))
        self.tools.register(ListDeferredJobsTool(self))
        self.tools.register(CancelDeferredJobTool(self))
        self.tools.register(SkillTool(SecurityBriefingSkill(), self))
        if self._synology_client is not None:
            self.tools.register(SkillTool(BackupCheckSkill(), self))
        if self._docker_client is not None:
            self.tools.register(SkillTool(SecurityScanImagesSkill(), self))
        self.tools.register(SkillTool(ServerHealthSkill(), self))
        self.tools.register(SkillTool(SelfMaintenanceSkill(), self))
        self.tools.register(SkillTool(EventTimingSkill(), self))
        self.tools.register(SkillTool(EventReactionSkill(), self))
        self.tools.register(SkillTool(DailyBriefingSkill(), self))
        self.tools.register(SkillTool(GoalCheckInSkill(), self))
        self.tools.register(SkillTool(GoalDecompositionCheckSkill(), self))
        self.tools.register(SkillTool(NewDeviceAlertSkill(), self))
        self.tools.register(SkillTool(HouseStatusSkill(), self))
        self.tools.register(SkillTool(BedtimeCheckSkill(), self))
        self.tools.register(SkillTool(MeetingPrepSkill(), self))
        self.tools.register(
            SkillTool(
                RollbackLastActionSkill(),
                self,
                permission=ToolPermission.CONFIRM_REQUIRED,
            )
        )

    def _register_discovered_integrations(self) -> None:
        """Re-registers every persisted integration's tools (milestone 32)
        -- IntegrationStore only remembers what's needed to regenerate
        them, the ToolRegistry itself is in-memory and empty again on
        every restart. include_secrets=True here is deliberate and
        internal-only: this is the one place auth_header_value is read
        back, to actually build an authenticated httpx client."""
        for integration in self.integrations.list_integrations(include_secrets=True):
            operations = discover_get_operations(integration["spec"])
            self.register_discovered_integration_tools(
                integration["name"],
                operations,
                integration["base_url"],
                integration["auth_header_name"],
                integration.get("auth_header_value"),
            )

    def register_discovered_integration_tools(
        self,
        integration_name: str,
        operations: list[DiscoveredOperation],
        base_url: str,
        auth_header_name: str | None,
        auth_header_value: str | None,
    ) -> list[str]:
        """Builds one shared httpx.Client for `integration_name` (see
        build_dynamic_tools' docstring for why one client, not one per
        operation), registers one DynamicOpenAPITool per operation
        against it -- skipping any whose name is already taken rather
        than crashing -- tracks the client for aclose(), and returns the
        names actually registered. Shared by startup re-registration
        above and POST /siris/integrations so this logic lives in
        exactly one place."""
        if not operations:
            return []
        tools, client = build_dynamic_tools(
            integration_name, operations, base_url, auth_header_name, auth_header_value
        )
        self._openapi_http_clients.append(client)

        registered = []
        for tool in tools:
            if self.tools.get(tool.name) is not None:
                logger.warning("Skipping duplicate discovered tool name: %s", tool.name)
                continue
            self.tools.register(tool)
            registered.append(tool.name)
        return registered

    def speaker_encoder(self) -> SpeakerEncoder | None:
        """The voiceprint encoder, loaded on first use -- None when its
        weights aren't installed (SIRISAI_SPEAKER_ID_MODEL_PATH), which just
        means voices aren't recognised."""
        if not self._speaker_encoder_checked:
            self._speaker_encoder_checked = True
            path = self.settings.speaker_id_model_path
            if path and os.path.exists(path):
                try:
                    self._speaker_encoder = SpeakerEncoder.load(path)
                except Exception:
                    logger.exception("Loading the speaker encoder from %s failed", path)
        return self._speaker_encoder

    def identify_speaker(self, audio: bytes) -> dict[str, Any] | None:
        """Who is speaking in `audio`, among enrolled voiceprints: {"user_id"
        (None if no confident match), "score", "scores"}. None when speaker
        recognition isn't available or the audio has too little speech."""
        encoder = self.speaker_encoder()
        if encoder is None:
            return None
        embedding = encoder.embed(audio)
        if embedding is None:
            return None
        return self.voiceprints.identify(embedding, self.settings.speaker_id_threshold)

    def restricted_tool_names_to_exclude(self) -> set[str]:
        """RESTRICTED-permission tool names not in the allowlist -- these
        shouldn't even be offered to the model (see `available_tool_specs`)."""
        allowed = self.settings.restricted_tools_allowlist()
        return {
            tool.name
            for tool in self.tools.list()
            if tool.permission is ToolPermission.RESTRICTED and tool.name not in allowed
        }

    def _quiet_cards(self) -> set[str]:
        from app.hub import cards
        from app.triage import today

        return cards.quiet(self) | today.folding(self)   # 4.85.0: and the ones the Today card covers

    def hidden_tool_names(self) -> set[str]:
        """Tools you chose not to offer the model (7.27, SIRISAI_HIDDEN_TOOLS)."""
        return {n.strip() for n in (self.settings.hidden_tools or "").split(",") if n.strip()}

    def _my_plex_titles(self) -> list[str]:
        """What you've watched lately, for plex_suggest (7.17): empty without Tautulli."""
        if self.tools.get("tautulli_recent_history") is None:
            return []
        found = self.tools.get("tautulli_recent_history").run(user="me", length=50)  # type: ignore[union-attr]
        rows = found["history"] if isinstance(found, dict) else found
        return [r.get("title") or "" for r in rows]

    def available_tool_specs(
        self, prompt: str | None = None, recent_tool_names: Iterable[str] = ()
    ) -> list[dict[str, Any]]:
        """Tool specs to offer the model: everything registered except
        disabled RESTRICTED tools. With a `prompt`, narrowed to the tools
        relevant to it (SIRISAI_TOOL_SELECTION_MAX, app/plugins/selector.py)
        plus any in `recent_tool_names`."""
        from app.upkeep import tool_usage

        hidden = self.hidden_tool_names()
        # 4.67: a hidden tool asked for by name is offered for this question.
        exclude = self.restricted_tool_names_to_exclude() | (hidden - tool_usage.named(prompt or "", hidden))
        if prompt is None:
            return self.tools.specs(exclude=exclude)
        # Tools whose backing service is down are left out for a while so
        # they stop steering the model into a wall (app/core/health.py).
        specs = self.tools.specs(exclude=exclude | self._paused_tools() | self._guest_hidden_tools())
        specs = learned_fixes.apply(self, specs)  # 7.27: examples learned from your corrections
        return self.tool_selector.select(prompt, specs, recent_tool_names)

    def other_tool_specs(self, prompt: str, offered: Iterable[str]) -> list[dict[str, Any]]:
        """The next best tools for `prompt`, past the ones that were offered and didn't help (4.97.0)."""
        seen = set(offered)
        hidden = self.hidden_tool_names()
        exclude = self.restricted_tool_names_to_exclude() | hidden | self._paused_tools() | self._guest_hidden_tools()
        rest = [s for s in self.tools.specs(exclude=exclude) if s["function"]["name"] not in seen]
        return self.tool_selector.select(prompt, rest)

    def _guest_hidden_tools(self) -> set[str]:
        """Personal-data tools, while guest mode is on (app/core/guest.py), or
        while a child or guest is the one speaking (5.0), who also don't get
        anything that needs confirming."""
        role = get_turn_role()
        if role in ("child", "guest"):
            return {
                tool.name for tool in self.tools.list()
                if guest.is_personal_tool(tool.name, _categorize_tool(tool)) or tool.permission is ToolPermission.CONFIRM_REQUIRED
            }
        if not guest.is_on(self):
            return set()
        return {tool.name for tool in self.tools.list() if guest.is_personal_tool(tool.name, _categorize_tool(tool))}

    def _paused_tools(self) -> set[str]:
        stamp, cached = self._broken_cache
        if time.monotonic() - stamp < 30:
            return cached
        try:
            broken = broken_tools(self)
        except Exception:
            logger.exception("Circuit-breaker check failed")
            broken = set()
        self._broken_cache = (time.monotonic(), broken)
        return broken

    def list_tools(self) -> list[dict[str, Any]]:
        """Every registered tool -- including skills, which are just tools
        whose implementation happens to chain other tool calls (see
        app/skills/base.py) -- with the full detail `/siris/status`'s bare
        name list doesn't carry: description, parameters, permission
        level. For developer/UI introspection (milestone 22), not offered
        to the model (that's `available_tool_specs`, which also excludes
        disabled RESTRICTED tools -- this list doesn't filter anything)."""
        return [
            {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
                "permission": tool.permission.value,
            }
            for tool in self.tools.list()
        ]

    def list_skills(self) -> list[dict[str, Any]]:
        """The subset of `list_tools()` that are skills (SkillTool-wrapped)
        rather than a plain single-purpose tool."""
        return [
            {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
                "permission": tool.permission.value,
            }
            for tool in self.tools.list()
            if isinstance(tool, SkillTool)
        ]

    def _track_power(self, **started: Any) -> None:
        """ssh_power started a reboot or shutdown: follow it up (app/servers/power.py)."""
        from app.servers import power

        power.track(self, **started)

    def capabilities(self) -> dict[str, list[str]]:
        """Registered tool names grouped by category -- "what can SirisAI
        do", coarser than the full detail in `list_tools()`. Categories are
        derived from each tool's name (the `docker_`/`plex_`/etc prefix
        convention every builtin tool follows) rather than declared
        per-tool, so this stays accurate without a second place to update
        when a tool is added. A skill is its own "skills" category rather
        than whatever prefix its name happens to have, since composing
        other tools is what makes it a skill."""
        result: dict[str, list[str]] = {}
        for tool in self.tools.list():
            category = _categorize_tool(tool)
            result.setdefault(category, []).append(tool.name)
        return {category: sorted(names) for category, names in sorted(result.items())}

    def system_state(self) -> dict[str, Any]:
        """The world model (milestone 21) in full: every known entity and
        every relationship between them. For introspection/UI -- to ask
        about one entity specifically, recall_entity_relationships (or the
        recall_entity_relationships tool) is the targeted query."""
        return {
            "entities": self.entities.all_entity_names(),
            "relationships": self.entities.all_relationships(),
        }

    def available_model_roles(self) -> list[str]:
        assert self.model_router is not None
        return self.model_router.available_roles()

    def run_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        conversation_id: str | None = None,
        confirmed: bool = False,
        trigger: str | None = None,
        evidence: Any = None,
    ) -> Any:
        """Look up and invoke a registered tool by name.

        Raises `ValueError` for an unknown name, `PermissionError` for a
        RESTRICTED tool that isn't enabled, and `ConfirmationRequired` for a
        CONFIRM_REQUIRED tool called with `confirmed=False` (the default) --
        pass `confirmed=True` to actually run it (see `POST
        /siris/chat/confirm`). Every call, whichever of those it hits, is
        recorded to the audit log (app/audit/service.py) along with how
        long it took.

        Explainable autonomy (milestone 28): `trigger` (what caused this
        call, e.g. "chat: model chose this tool") and `evidence` (JSON-
        serializable supporting data, if any) are the caller's to supply
        and just get carried through to the audit entry -- `policy` isn't
        a parameter, it's derived here from the tool's own permission
        level plus `confirmed`, since that's determined by SirisAI, not by
        whoever's calling. Together they're what
        `explain_recent_action` reads back later.

        Deterministic per-tool verification (a hardening pass): after a
        successful `run()`, also calls the tool's own `verify()` if it
        defines one -- an independent check of whether the result
        actually reflects success (e.g. a restarted container that's
        actually running afterward, not just that the restart API call
        returned 200). Recorded to the same audit entry as
        `verified`/`verification_detail`, null for the tools (most of
        them) that don't define a verifier. Never changes this method's
        own return value or raises on its own account -- a failed or
        missing verification is information about the outcome, not a
        reason to treat the call itself as having failed.

        The learning loop (app/learning/feedback.py): an unconfirmed,
        non-READ call from an autonomous trigger that the user has mostly
        undone or declined before is held for confirmation like a
        CONFIRM_REQUIRED one, and raised in the attention feed.
        """
        start = time.monotonic()

        tool = self.tools.get(name)
        if tool is not None:  # 4.27.1: "5" or 5.0 for an integer, "true" for a boolean
            from app.core import tool_args

            arguments = tool_args.fit_enums(tool_args.coerce(arguments, getattr(tool, "parameters", None)), getattr(tool, "parameters", None))
            wrong = tool_args.problems(arguments, getattr(tool, "parameters", None))   # 4.29.0: checked before it runs
            if wrong and self.settings.check_tool_arguments:
                message = f"Can't run {name}: " + "; ".join(wrong) + ". Correct the arguments and call it again."
                self.audit.record(name, arguments, error=message, duration_ms=(time.monotonic() - start) * 1000,
                                  conversation_id=conversation_id, trigger=trigger, evidence=evidence)
                raise ValueError(message)
        if tool is not None and (kept := secrets_guard.refuse_to_keep(name, arguments)) is not None:
            # 4.49: a password told to SirisAI was kept as a fact and written into Siris
            self.audit.record(name, {"withheld": "arguments held a secret"}, error=kept, duration_ms=(time.monotonic() - start) * 1000,
                              conversation_id=conversation_id, trigger=trigger, evidence=None)
            raise ValueError(kept)
        if tool is None:
            duration_ms = (time.monotonic() - start) * 1000
            self.audit.record(
                name,
                arguments,
                error="Unknown tool",
                duration_ms=duration_ms,
                conversation_id=conversation_id,
                trigger=trigger,
                evidence=evidence,
            )
            raise ValueError(f"Unknown tool: {name}")

        call_needs_confirmation = (
            tool.permission is ToolPermission.CONFIRM_REQUIRED
            and tool.needs_confirmation(arguments)
        )
        # 4.105.2: everything of a kind at once ("all", or no device named) is never the model's own idea to act on. Asked to
        # leave the heater on, it turned off every light. What you say plainly ("turn off all the lights") doesn't come this way.
        at_once = not confirmed and not call_needs_confirmation and _all_at_once(name, arguments) and (trigger or "").startswith(("chat: model chose", "planner:"))
        # 4.117.0: a task is deleted straight away only when your own words named it. Anything else that thinks of it asks.
        not_asked = not confirmed and name == "task_delete" and not (trigger or "").startswith(_YOU_ASKED)
        call_needs_confirmation = call_needs_confirmation or at_once or not_asked
        role = get_turn_role()
        if role in ("child", "guest") and (
            call_needs_confirmation or guest.is_personal_tool(name, _categorize_tool(tool))
        ):
            # Who's speaking (5.0): a child or an unrecognised voice can't
            # reach personal information or anything that needs an OK.
            self.audit.record(name, arguments, error=f"Not for a {role}", duration_ms=(time.monotonic() - start) * 1000,
                              conversation_id=conversation_id, trigger=trigger, evidence=evidence)
            raise PermissionError(f"That needs an adult's voice: SirisAI didn't recognise you as one ({role}).")
        if role == "self_test" and tool.permission is not ToolPermission.READ:
            self.audit.record(name, arguments, error="The nightly self-test only reads", duration_ms=(time.monotonic() - start) * 1000,
                              conversation_id=conversation_id, trigger=trigger, evidence=evidence)
            raise PermissionError("The nightly self-test only asks questions; it doesn't change anything.")
        policy = _describe_policy(tool, confirmed, call_needs_confirmation)
        if at_once:
            policy = "CONFIRM_REQUIRED: held for confirmation -- the model chose everything of a kind at once"
        if not_asked:
            policy = "SAFE_ACTION: held for confirmation -- deleting a task that wasn't asked for in plain words"
        if not confirmed and not call_needs_confirmation and tool.permission is ToolPermission.SAFE_ACTION:
            copied = taint.copied_from_context(name, arguments)
            if copied is not None:
                call_needs_confirmation = True
                policy = (
                    "SAFE_ACTION: held for confirmation -- an argument was copied from background "
                    "context (recent events/memories), not from anything the user said"
                )

        demoted = False
        if not confirmed and not call_needs_confirmation and tool.permission is not ToolPermission.READ and is_autonomous(trigger):
            why = feedback.demotion(self, name, arguments)
            if why is not None:
                call_needs_confirmation, demoted = True, True
                policy = f"{tool.permission.name}: held for confirmation -- {why}"

        if (
            tool.permission is ToolPermission.RESTRICTED
            and name not in self.settings.restricted_tools_allowlist()
        ):
            duration_ms = (time.monotonic() - start) * 1000
            error = "Restricted tool not enabled (SIRISAI_RESTRICTED_TOOLS_ENABLED)"
            self.audit.record(
                name,
                arguments,
                error=error,
                duration_ms=duration_ms,
                conversation_id=conversation_id,
                trigger=trigger,
                evidence=evidence,
                policy=policy,
            )
            raise PermissionError(f"Tool '{name}' is restricted and not enabled.")

        if call_needs_confirmation and not confirmed:
            duration_ms = (time.monotonic() - start) * 1000
            self.audit.record(
                name,
                arguments,
                duration_ms=duration_ms,
                conversation_id=conversation_id,
                confirmation_required=True,
                trigger=trigger,
                evidence=evidence,
                policy=policy,
            )
            if demoted and not (trigger or "").lower().startswith("routine"):  # a routine asks for itself
                try:
                    notify_confirmation_needed(self, trigger or "SirisAI", name, arguments)
                except Exception:
                    logger.exception("Asking to confirm a held action failed")
            raise ConfirmationRequired(name, arguments)

        if call_needs_confirmation and confirmed:
            try:
                approvals.require(self, name, arguments)
            except approvals.PinRequired as exc:
                self.audit.record(name, arguments, error=str(exc), duration_ms=(time.monotonic() - start) * 1000, conversation_id=conversation_id, trigger=trigger, evidence=evidence, policy=policy)
                raise

        prior = undo.capture(self, name, arguments)  # what "undo that" would put back (5.0)
        from app.core import prefetch

        ready, kept = prefetch.get(self, name, arguments)  # 6.58: fetched just before the usual time
        try:
            set_current_conversation_id(conversation_id)
            result = kept if ready else tool.run(**arguments)
            if name in ("home_assistant_list_entities", "home_assistant_get_state", "home_assistant_resolve_entity") and (role in ("child", "guest") or (trigger or "").startswith("chat") and guest.is_on(self)):
                result = guest.withhold(result)
        except Exception as exc:
            duration_ms = (time.monotonic() - start) * 1000
            message = secrets.scrub(str(exc))   # 4.29.0: no key in what the model, the audit log or the feed sees
            self.audit.record(
                name,
                arguments,
                error=message,
                duration_ms=duration_ms,
                conversation_id=conversation_id,
                trigger=trigger,
                evidence=evidence,
                policy=policy,
            )
            try:
                if not isinstance(exc, sudo.SudoRequired | sudo.SudoRejected):   # asking for a password isn't a bug
                    tool_failures.record(self, name, arguments, message, type(exc).__name__)   # 4.29.0: bugs from real failures
            except Exception:  # noqa: BLE001 - never in the way of the error itself
                logger.debug("Recording a tool failure failed", exc_info=True)
            if message != str(exc):
                raise secrets.ScrubbedError(message) from None
            raise

        if name in taint.EXTERNAL_CONTENT_TOOLS:
            taint.add_untrusted(json.dumps(result, default=str))

        if name in ("home_assistant_call_service", "home_assistant_media_control"):   # 4.107.0: what was asked of it before is over
            from app.core import followup

            followup.newer(followup.devices(arguments, result))
        verification = None
        try:
            verification = tool.verify(arguments, result)
        except NotImplementedError:
            pass
        except Exception:
            # Verification is a bonus check on top of an already-successful
            # call, not a dependency of it -- a broken verify() shouldn't
            # take the tool call down with it, same "best-effort" posture
            # as the chat follow-up call in Cortex._run_single_tool.
            logger.exception("Tool '%s' verify() failed", name)
        if verification is not None and not verification.verified:
            from app.core import followup

            followup.later(name, arguments, result, verification.detail, trigger, missed=verification.missed, pending=verification.pending)  # 6.38: check again, then say so
        if verification is not None:
            outcome.note(name, arguments, verification)
            if name in ("home_assistant_call_service", "home_assistant_media_control"):
                from app.household import missed

                try:
                    missed.note(self, arguments, result, verification)   # 4.107.0: which devices keep missing what they're asked
                except Exception:  # noqa: BLE001 - only a count
                    logger.debug("Counting a missed command failed", exc_info=True)

        duration_ms = (time.monotonic() - start) * 1000
        self.audit.record(
            name,
            arguments,
            result=result,
            duration_ms=duration_ms,
            conversation_id=conversation_id,
            trigger=trigger,
            evidence=evidence,
            policy=policy,
            verified=verification.verified if verification is not None and not verification.pending else None,
            verification_detail=verification.detail
            if verification is not None
            else None,
        )
        undo.record(self, name, arguments, result, prior, trigger)
        if name == "notify":
            # Every push also lands in the attention feed (app/hub/attention.py).
            try:
                from app.hub.attention import on_push

                on_push(self, arguments, trigger)
            except Exception:
                logger.exception("Adding a push to the attention feed failed")
        return result

    def status(self) -> dict[str, object]:
        """A snapshot of the core service's state, for the status endpoint."""
        return {
            "app_name": self.settings.app_name,
            "version": __version__,
            "environment": self.settings.environment,
            "llm_provider": self.settings.llm_provider,
            "stt_provider": self.settings.stt_provider,
            "tts_provider": self.settings.tts_provider,
            "model_router_policy": self.settings.model_router_policy,
            "model_router_roles": self.available_model_roles(),
            "tools": [tool.name for tool in self.tools.list()],
            "restricted_tools_disabled": sorted(
                self.restricted_tool_names_to_exclude()
            ),
            "integration_notes": dict(self.integration_notes),
            "speaker_recognition": self.speaker_encoder() is not None,
        }

    async def aclose(self) -> None:
        """Release resources held by the core service (e.g. the LLM/STT/TTS
        clients' connection pools). Call once, at app shutdown."""
        assert self.llm is not None
        assert self.stt is not None
        assert self.tts is not None
        assert self.model_router is not None
        await self.llm.aclose()
        await self.stt.aclose()
        await self.tts.aclose()
        await self.model_router.aclose()
        sync_clients = (
            self._home_assistant_client,
            self._docker_client,
            self._plex_client,
            self._unifi_client,
            self._weather_client,
            self._notify_client,
            self._hermes_client,
            self._tautulli_client,
            self._radarr_client,
            self._sonarr_client,
            self._bazarr_client,
            self._listenarr_client,
            self._cleanuparr_client,
            self._obsidian_client,
            self.second_brain,
            self._frigate_client,
            self._synology_client,
            self._embedding_client,
            self.vision,
            self.parcel_tracker,
        )
        for client in sync_clients:
            if client is not None:
                client.close()
        for openapi_client in self._openapi_http_clients:
            openapi_client.close()


@lru_cache
def get_siris() -> SirisAI:
    """Cached accessor for the shared SirisAI instance -- use as a FastAPI dependency."""
    return SirisAI(settings=get_settings())
