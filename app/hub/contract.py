"""The hub contract, version 1: what SirisOS (or any other home screen) may
rely on from SirisAI, served under /siris/hub/v1.

Before this, SirisOS ran SirisAI tools by name and read their raw results,
so renaming a tool or reshaping a result quietly emptied part of its daily
brief and nothing in either repo noticed. These models are the contract
instead: every hub response is built as one of them (so SirisAI can't send
something else), `contracts/hub-v1/schema.json` is generated from them (a
test fails when the two drift), and `contracts/hub-v1/examples/` holds one
real-shaped payload per endpoint that SirisOS's own tests parse.

Rules for changing it:
- Adding an optional field is fine within v1: regenerate the schema
  (`python -m app.hub.contract`) and refresh the examples.
- Removing or renaming a field, or changing its type, is a v2.

Response models forbid unknown fields so a composer can't drift from the
schema; request bodies are equally strict.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, SecretStr

CONTRACT_VERSION = "1"
CONTRACT_DIR = Path(__file__).resolve().parents[2] / "contracts" / "hub-v1"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# -- GET /siris/hub/v1 ---------------------------------------------------------


class HubInfo(_Model):
    contract: Literal["1"] = CONTRACT_VERSION
    app: Literal["SirisAI"] = "SirisAI"
    user: str = Field(description="Who the request is acting as (X-Siris-User, or 'default').")
    guest_mode: bool = Field(description="While on, personal sections are left out and should be hidden by the client too.")
    guest_until: str | None = None
    features: dict[str, bool] = Field(description="Which optional integrations are configured, by name.")
    personal_sections: list[str] = Field(description="Brief/widget sections that are personal (hidden in guest mode).")


# -- GET /siris/hub/v1/brief ---------------------------------------------------


class WeatherNow(_Model):
    temperature_c: float | None = None
    conditions: str | None = None
    humidity_percent: float | None = None
    wind_kmh: float | None = None


class ForecastDay(_Model):
    date: str | None = None
    conditions: str | None = None
    high_c: float | None = None
    low_c: float | None = None
    rain_chance_percent: float | None = None
    precipitation_mm: float | None = None
    uv_index_max: float | None = Field(None, description="6.88: the day's peak UV index")
    sun_protection_from: str | None = Field(None, description="6.88: first hour (HH:MM, local) at UV 3 or more")
    sun_protection_to: str | None = Field(None, description="6.88: end of the last hour at UV 3 or more")


class Weather(_Model):
    now: WeatherNow | None = None
    today: ForecastDay | None = None


class CalendarEvent(_Model):
    title: str
    start: str | None = Field(None, description="ISO date-time, or a bare date for all-day events.")
    end: str | None = None
    all_day: bool = False
    location: str | None = None
    calendar: str | None = Field(None, description="Which calendar it's on, e.g. Gmail or an iCloud calendar's name.")
    attendees: list[str] = Field([], description="Attendee and organiser email addresses, when the calendar has them.")


class CalendarRange(_Model):
    """Every event from `start` up to (not including) `end`, local dates."""

    start: str = Field(description="First day, YYYY-MM-DD.")
    end: str = Field(description="The day after the last day, YYYY-MM-DD.")
    guest_mode: bool
    events: list[CalendarEvent] | None = Field(None, description="Null in guest mode or when no calendar answered.")
    unavailable: bool = Field(False, description="No calendar is set up, or every calendar failed.")


class Forecast(_Model):
    """The daily forecast at home, today first."""

    days: list[ForecastDay] | None = Field(None, description="Null when no forecast is set up or it failed.")
    unavailable: bool = False


class TodoItem(_Model):
    summary: str
    list: str | None = None
    due: str | None = None


class ImportantEmail(_Model):
    sender: str = Field(description="Display name, falling back to the address.")
    subject: str
    why: list[str] = []


class EmailSummary(_Model):
    unread: int
    important: list[ImportantEmail] = []


class HealthMetric(_Model):
    latest: float | None = None
    day: str | None = None
    week_average: float | None = None
    baseline: float | None = None


class HealthSummary(_Model):
    metrics: dict[str, HealthMetric] = {}
    notes: list[str] = []


class CarSummary(_Model):
    name: str
    summary: str
    battery_percent: float | None = None
    range: float | None = None
    range_unit: str | None = None
    charging: bool | None = None
    plugged_in: bool | None = None
    locked: bool | None = None
    location: str | None = None
    low_battery: bool = False


class ParcelSummary(_Model):
    id: int
    label: str
    status: str | None = None
    status_text: str | None = None
    carrier: str | int | None = None
    eta: str | None = None
    last_event: str | None = None


class EnergySummary(_Model):
    configured: bool
    cheap_now: bool
    reasons: list[str] = []
    solar_watts: float | None = None
    price: float | None = None
    next_cheap_window: str | None = None
    waiting_jobs: int = 0


class OverdueTask(_Model):
    task: str
    note: str | None = None
    days_late: int | None = None


class Deadline(_Model):
    title: str
    days_left: int


class BrainSummary(_Model):
    inbox: int = 0
    overdue_tasks: list[OverdueTask] = []
    deadlines: list[Deadline] = []
    auto_linked: int = 0
    pending_auto_links: int = 0
    unsure_links: int = 0
    highlights: list[str] = []
    topics: list[str] = Field([], description="Tags growing in the vault lately, most active first.")


class AttentionCounts(_Model):
    open: int = 0
    urgent: int = 0


class Brief(_Model):
    generated_at: str
    guest_mode: bool
    hidden: list[str] = Field(description="Sections left out because guest mode is on.")
    weather: Weather | None = None
    calendar: list[CalendarEvent] | None = None
    todo: list[TodoItem] | None = None
    email: EmailSummary | None = None
    health: HealthSummary | None = None
    car: CarSummary | None = None
    parcels: list[ParcelSummary] | None = None
    energy: EnergySummary | None = None
    brain: BrainSummary | None = None
    attention: AttentionCounts
    unavailable: list[str] = Field(description="Configured sections that failed this time (each fails alone).")


# -- GET /siris/hub/v1/widgets -------------------------------------------------


class ProtocolInfo(_Model):
    name: str
    description: str = ""
    builtin: bool = False
    steps: list[str] = []
    active: bool = Field(True, description="5.11: off, it doesn't run (by hand or by itself) and isn't offered.")
    notify: bool = Field(True, description="5.11: off, nothing about it goes to the phone, and its notify steps are skipped.")


class LastProtocolRun(_Model):
    protocol: str | None = None
    at: str | None = None
    undone: bool = False
    can_undo: bool = False


class AutonomyItem(_Model):
    time: str
    local_time: str | None = None
    what: str
    why: str | None = None
    tool: str
    outcome: str = "done"
    verified: bool | None = None


class Autonomy(_Model):
    summary: str
    items: list[AutonomyItem] = []


class Widgets(_Model):
    generated_at: str
    guest_mode: bool
    hidden: list[str]
    car: CarSummary | None = None
    parcels: list[ParcelSummary] | None = None
    energy: EnergySummary | None = None
    protocols: list[ProtocolInfo] = []
    last_protocol: LastProtocolRun | None = None
    cameras: list[str] = []
    autonomy: Autonomy | None = None
    attention: AttentionCounts
    unavailable: list[str]


# -- GET /siris/hub/v1/search --------------------------------------------------


class SearchHit(_Model):
    kind: Literal["note", "chat", "memory"]
    title: str
    snippet: str = ""
    ref: str = Field(description="Note title, conversation id or memory id: what the client deep-links with.")
    when: str | None = None
    note_type: str | None = None


class SearchResults(_Model):
    query: str
    hits: list[SearchHit]
    unavailable: list[str] = []


# -- Attention feed (/siris/hub/v1/attention) ------------------------------------


class AttentionAction(_Model):
    id: str = Field(description="Pass to POST .../attention/{item}/act.")
    label: str
    style: Literal["primary", "secondary", "danger"] = "secondary"
    confirm: str | None = Field(None, description="If set, ask the user this before acting.")


# -- the day: presence, reminders, email with people, upkeep, health by day -------


class Presence(_Model):
    home: bool | None = Field(description="Whether the last presence check found someone home; null when presence isn't set up.")
    checked_at: str | None = None
    since: str | None = Field(default=None, description="When that state began (an arrival or a departure); null until "
                              "there's been a change since tracking started.")
    phones: list["PresencePhone"] = Field(default_factory=list, description="The phones that count as someone home (4.4): "
                                          "home only while any is connected, away once all have gone.")


class PresencePhone(_Model):
    name: str = Field(description="The UniFi client name (matched ignoring case, spaces and punctuation).")
    source: Literal["settings", "added"] = Field(description="settings: SIRISAI_PRESENCE_DEVICE_NAMES; added: from SirisOS.")
    home: bool | None = Field(default=None, description="Connected at the last check; null before one.")


class PresenceDevices(_Model):
    added: list[str] = Field(description="The phones added from SirisOS, on top of SIRISAI_PRESENCE_DEVICE_NAMES.")


class Reminder(_Model):
    id: int
    message: str
    due_at: str = Field(description="ISO date-time, UTC.")
    status: Literal["pending", "sent"]


class ReminderList(_Model):
    guest_mode: bool
    reminders: list[Reminder] | None = Field(None, description="Pending and recently sent reminders; null in guest mode.")


class Planned(_Model):
    """4.95.0: something SirisAI has been asked to do that hasn't happened yet, or happens every time."""
    id: str = Field(description="once:3, when:4 or every:1766800000000. Send it back to remove or pause it.")
    kind: Literal["once", "when", "every"] = Field(description="once: at a time. when: once, when something happens. every: a Home Assistant automation it made.")
    what: str
    when: str | None = Field(None, description="In words: 'at 11 pm', 'when Sam gets home'. For every, null unless a day is being skipped: 'skipping tomorrow' (4.103.0).")
    at: str | None = Field(None, description="ISO date-time, UTC, for once.")
    until: str | None = Field(None, description="ISO date-time, UTC: when it stops waiting, for when.")
    on: bool = Field(True, description="False when an every is paused.")
    broken: bool = Field(False, description="Home Assistant can't run it any more.")
    last_ran: str | None = Field(None, description="ISO date-time, for every.")


class PlannedList(_Model):
    guest_mode: bool = False
    planned: list[Planned] | None = Field(None, description="In the order they come; null in guest mode.")


class PlannedChange(_Model):
    """Pause or start again something that happens every time."""
    on: bool


class ListItem(_Model):
    summary: str
    status: Literal["needs_action", "completed"] = "needs_action"
    due: str | None = None
    section: str | None = Field(None, description="On the shopping list: the part of the shop it's in, one of the list's sections")


class HomeList(_Model):
    entity_id: str = Field(description="Home Assistant's todo entity, e.g. todo.shopping_list")
    name: str
    items: list[ListItem] = Field(default_factory=list, description="What's still to do, then what was done recently")
    sections: list[str] | None = Field(None, description="On the shopping list: the sections with something still to get, in the order of the shop. Missing on any other list")


class OwnListItem(_Model):
    text: str
    done: bool = False


class OwnList(_Model):
    """One you've made with SirisAI (a packing list, a camping checklist)."""
    id: str
    name: str
    items: list[OwnListItem] = Field(default_factory=list, description="In the list's own order, ticked or not")
    touched_at: AwareDatetime | None = Field(None, description="When it was last used")


class HomeLists(_Model):
    """6.88: Home Assistant's to-do lists (a shopping list, chores), for SirisOS's Tasks."""
    guest_mode: bool
    available: bool = Field(True, description="False when Home Assistant isn't connected or can't be reached")
    lists: list[HomeList] | None = Field(None, description="null in guest mode")
    own: list[OwnList] | None = Field(None, description="Your own lists, kept by SirisAI, the newest first; null in guest mode")
    can_restore: str | None = Field(None, description="The name of the own list deleted last, while it can be brought back")


class OwnListMake(_Model):
    name: str = Field(min_length=1, max_length=80)
    items: list[str] = Field(default_factory=list, max_length=150)


class OwnListItemName(_Model):
    item: str = Field(min_length=1, max_length=200)


class ListItemChange(_Model):
    item: str = Field(min_length=1, max_length=200)
    done: bool = True


class ReminderDone(_Model):
    id: int
    status: str


class ReminderCreate(_Model):
    """A reminder another Siris app sets (SirisOS 9.5: pay day from the budget)."""

    message: str = Field(min_length=1, max_length=300)
    due_at: str = Field(description="ISO date-time with its offset (or UTC with Z).", max_length=40)


class EmailBrief(_Model):
    uid: str
    sender: str
    subject: str
    date: str | None = None
    snippet: str = ""


class EmailWith(_Model):
    guest_mode: bool
    configured: bool
    messages: list[EmailBrief] | None = Field(None, description="Newest first; null in guest mode or when email isn't set up.")


class BackupStatus(_Model):
    newest: str | None = Field(None, description="When the newest backup was made, ISO.")
    count: int = 0
    stale: bool = False
    last_drill: str | None = None
    drill_ok: bool | None = None


class UpdateStatus(_Model):
    current: str
    latest: str | None = None
    available: bool = False
    checked_at: str | None = None
    mode: str | None = Field(None, description="SIRISAI_UPDATE_MODE: notify, auto or off (4.03).")
    updater_running: bool | None = Field(None, description="deploy/updater.sh has checked in within 5 minutes (4.03); false: run make auto-update on the server.")
    waiting: str | None = Field(None, description="The version an update has been asked for and the updater hasn't finished (4.03).")
    last: dict[str, Any] | None = Field(None, description="How the last update went: state, detail, version (the updater's status.json).")


class Upkeep(_Model):
    backups: BackupStatus | None = None
    update: UpdateStatus


class HealthDay(_Model):
    date: str
    metrics: dict[str, float] = {}


class HealthDays(_Model):
    guest_mode: bool
    days: list[HealthDay] | None = Field(None, description="Oldest first; null in guest mode.")


class HealthOverview(_Model):
    """Everything the Health section shows (SirisAI 3.51; SirisOS 5.8 reads it
    instead of keeping its own store). The sections are open objects so they
    can grow without a v2; see app/health/overview.py and scores.py."""

    guest_mode: bool
    today: str | None = None
    available: bool = False
    sources: dict[str, Any] = {}
    readiness: dict[str, Any] | None = Field(None, description="score 0-100, band (Primed/Steady/Recover), advice, early, contributors, summary; locked (kept as it was this morning, 3.62) and locked_at; without_sleep (4.137.5), only on a score worked out without last night's sleep: {label, text, waiting}, waiting while the night may still come in")
    readiness_recent: list[dict[str, Any]] | None = Field(None, description="The last mornings' kept readiness (4.06), oldest first: [{date, score, band, without_sleep?}], for SirisGym's deload check")
    readiness_history: list[dict[str, Any]] | None = Field(None, description="The kept readiness of the last 90 mornings (4.44), oldest first: [{date, score, band, without_sleep?}], for the trend graph in SirisOS Health")
    strain: dict[str, Any] | None = Field(None, description="Strain 0-21 (4.03): today, target [lo, hi] from readiness, status, workouts [{name, start, minutes, strain}], week [{date, strain}], max_hr, advice")
    sleep_week: dict[str, Any] | None = Field(None, description="The week's sleep report (4.03): nights, average, need, debt, bedtime_spread_min, short_nights, best, worst, factors, tip")
    setup: dict[str, Any] | None = Field(None, description="Health Auto Export set up right (4.03): connected, metrics and workouts (what the last exports looked like), problems (each names the setting to change)")
    energy: dict[str, Any] | None = Field(None, description="Today's energy (3.62): now and start (0-100), wake, timeline [{time, value}], spent {awake, activity, stress}, regained, summary, estimated. When it's My SETSTRA's charge (4.71), also source, band and workouts [{label, time, points}]")
    sleep: dict[str, Any] | None = Field(None, description="need, last_night (hours, stages, start, end), score, debt_7d, debt_h (4.60: hours owed against debt_target_h over the last 14 nights, null with fewer than 7 on file), debt_nights, debt_target_h, debt_in_readiness, bedtime_spread_min, average_7d, nights")
    sleep_debt_settings: dict[str, Any] | None = Field(None, description="The sleep debt settings (4.60): target_h, in_readiness, updated_at")
    rested_learning: dict[str, Any] | None = Field(None, description="4.63: readiness and hours slept against How rested you feel: mornings, readiness_match and sleep_match (-1 to 1), rested_sleep_h, tired_sleep_h, rested_readiness, tired_readiness, target_h, suggested_target_h, better_guide, text")
    tags: dict[str, Any] | None = Field(None, description="4.63: yesterday's tags for the morning card: date, tags [{key, label, on, source: you|apple_health|null}]")
    activity: dict[str, Any] | None = Field(None, description="steps, energy, exercise, load (ratio, zone), series, workouts")
    vitals: list[dict[str, Any]] | None = None
    weight: dict[str, Any] | None = Field(None, description="latest, trend (smoothed), per_week, goal_kg, to_go_kg, weeks_to_goal, series")
    body: dict[str, Any] | None = Field(None, description="4.78.0: body measurements: parts [{part, label, unit, value, date, change {by, since}, goal {target, set, to_go, reached}}], sides [{part, bigger, by, date}], measured (the latest day)")
    getting_sick: dict[str, Any] | None = Field(None, description="Set when temperature, resting heart rate and HRV point to illness: level 'likely' (two days running) or 'early' (today, 3.82)")
    trends: list[dict[str, Any]] | None = Field(None, description="This week against your last 30 days (3.82): key, label, unit, week, baseline, change_pct, direction (up/down/steady), good")
    logged: dict[str, Any] | None = Field(None, description="Today's water, caffeine, drinks, mood, and the week's notes (symptoms, supplements, meals)")
    insights: list[dict[str, Any]] | None = Field(None, description="Findings like 'after a late meeting you sleep 40 min less'")
    bedtime: dict[str, Any] | None = Field(None, description="Tonight's suggested bedtime and why")
    sleep_plan: dict[str, Any] | None = Field(None, description="The 8-hour plan (4.49): target_h, wake, goal_bed, bed (this week's step), at_goal, week {made, nights, average_h}, history, month, caffeine_by, rested {average_pct, ratings, today}, factors {factors, clearest, text}, gp, text; null when off")


class SleepPlanChange(_Model):
    """Change the 8-hour plan (4.49). A new target or wake-up time starts the steps again from where you are."""

    on: bool | None = None
    target_h: float | None = Field(None, ge=6, le=10)
    wake: str | None = Field(None, pattern=r"^\d{2}:\d{2}$", description="HH:MM; leave out to keep, send null (with clear_wake) for the usual wake-up")
    clear_wake: bool = False


class SleepDebtChange(_Model):
    """Change the sleep debt settings (4.60), from SirisOS or My SETSTRA. The newer change wins: one older than the
    settings kept changes nothing, and the answer has the newer ones for the app to take."""

    target_h: float | None = Field(None, ge=6, le=10, description="The hours a night sleep debt is counted against")
    in_readiness: bool | None = Field(None, description="Whether significant sleep debt counts against readiness")
    updated_at: str | None = Field(None, description="When it was changed (ISO 8601) in the app that changed it; now when left out")


class SleepDebtSettings(_Model):
    guest_mode: bool
    target_h: float | None = None
    in_readiness: bool | None = None
    updated_at: str | None = Field(None, description="When they were last changed, in either app; null while never changed")
    changed: bool | None = Field(None, description="After a change: whether it changed them (false when the kept ones were newer)")
    rescored: int | None = Field(None, description="After a change: how many kept mornings' readiness changed")


class SleepTags(_Model):
    """An evening's tags (4.63): late caffeine, alcohol, enough water and the rest, yours or ticked from Apple Health."""

    guest_mode: bool
    date: str | None = None
    tags: list[dict[str, Any]] | None = Field(None, description="[{key, label, on, source: you|apple_health|null, front, auto, night}]: "
                                              "front is shown before opening the rest (4.72), auto can be filled in from Apple Health, "
                                              "night is about the night that followed (4.82.0)")
    night: str | None = Field(None, description="How broken that night was, in a line (4.82.0): wake-ups, the longest and the time awake")
    suggest: dict[str, Any] | None = Field(None, description="{key, label, auto}: a tag to try, when one has gone (4.72)")
    removed: list[dict[str, Any]] | None = Field(None, description="[{key, label, on}]: taken off as never used, and when (4.72)")
    first: str | None = Field(None, description="The earliest evening that can be looked at and changed")
    yours: bool | None = Field(None, description="You set at least one of these tags yourself")


class SleepTagsHistory(_Model):
    """Earlier evenings and their tags, newest first, to look back at and change."""

    guest_mode: bool
    first: str | None = Field(None, description="The earliest evening that can be looked at and changed")
    evenings: list[dict[str, Any]] | None = Field(None, description="[{date, tags: [{key, label, source, night}] that were on, yours, sleep_h, readiness, rested, without_sleep?}]: "
                                                  "the last three are the night and morning that followed")


class SleepTagsChange(_Model):
    date: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$", description="The evening; yesterday when left out")
    tags: dict[str, bool | None] = Field(max_length=40, description="key: on, for the tags you set; null takes back what you said")


class SleepTagsListChange(_Model):
    """Add a tag to your list (a suggestion, or one that went), or turn a suggestion down for good (4.72)."""

    key: str = Field(max_length=40)
    action: Literal["add", "decline"]


class WokeSensors(_Model):
    """The bedroom sensors your wake-ups are checked against (4.84.0): Home Assistant entity ids."""

    temperature: list[str] = Field(default_factory=list, max_length=1)
    noise: list[str] = Field(default_factory=list, max_length=5)
    movement: list[str] = Field(default_factory=list, max_length=5)


class WhatWokeYou(_Model):
    """Your wake-ups against the bedroom's temperature, noise and movement (4.84.0, app/health/woke.py)."""

    guest_mode: bool
    available: bool = Field(False, description="Home Assistant answered")
    sensors: WokeSensors | None = None
    chosen: bool = Field(False, description="You chose the sensors; false means they were found by name")
    choices: dict[str, list[dict[str, str]]] | None = Field(None, description="temperature, noise and movement: [{id, name}], the bedroom's first")
    text: str | None = None
    causes: list[dict[str, Any]] | None = Field(None, description="[{kind, title, likely, enough, hits, of, text}], the likeliest first")
    nights: int = 0
    wakeups: int = 0
    read: int = Field(0, description="Nights the sensors were read for")
    recent: list[dict[str, Any]] | None = Field(None, description="The last 7 nights: [{day, wakes: [{at, minutes, temperature, noise, movement}]}]; "
                                                "noise and movement say whether there was any in the 5 minutes before")


class AppReadinessPart(_Model):
    key: str = Field(max_length=60)
    label: str = Field("", max_length=80)
    unit: str = Field("", max_length=20)
    value: float | None = None
    usual: float | None = None
    score: int | None = None
    text: str = Field("", max_length=300)


class AppReadinessDay(_Model):
    """One morning's readiness as My SETSTRA worked it out (SETSTRA's `Readiness`)."""

    day: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    score: int = Field(ge=0, le=100)
    band: str = Field("", max_length=20)
    advice: str = Field("", max_length=400)
    early: bool = False
    parts: list[AppReadinessPart] = Field(default_factory=list, max_length=12)
    summary: str = Field("", max_length=300)
    flags: list[str] = Field(default_factory=list, max_length=6)
    base: float | None = Field(None, ge=0, le=100, description="4.86.0: the score unrounded, before what you logged goes on top")
    drop: float | None = Field(None, ge=0, le=100, description="4.86.0: points HRV and resting heart rate already took off")


class AppReadiness(_Model):
    """My SETSTRA's kept mornings (4.63), so SirisOS shows exactly the score the app does."""

    days: list[AppReadinessDay] = Field(max_length=200)
    signature: str = Field(max_length=40, description="The sleep debt settings they were scored by (DebtRule.signature)")
    rules: int | None = None
    app_version: str = Field("", max_length=40)


class LoggedMorning(_Model):
    """What you logged that bears on one morning's readiness (4.86.0, app/health/logged.py)."""

    day: str
    drinks: float | None = Field(None, description="Drinks the day and evening before, and after midnight; null with none logged")
    rested: int | None = Field(None, description="How rested you feel, 1 to 5")
    cap: int | None = Field(None, description="The most readiness can be, from a symptom you logged")
    tagged: bool = Field(False, description="The Alcohol tag with no number of drinks, so `drinks` is what it counts as")


class LoggedMornings(_Model):
    guest_mode: bool
    days: list[LoggedMorning] = Field(default_factory=list)


class HealthNoteRemoved(_Model):
    guest_mode: bool
    removed: int | None = None


class AppReadinessKept(_Model):
    guest_mode: bool
    kept: int | None = None
    days: int | None = None
    used: bool | None = Field(None, description="False when they were scored by other sleep debt settings than SirisAI's, so they wait")


class AppChargeWorkout(_Model):
    label: str = Field("", max_length=160)
    at: AwareDatetime
    points: int = Field(ge=0, le=100)


class AppCharge(_Model):
    """Today's charge as My SETSTRA has it (4.71): SirisAI's energy is worked out from it by the app's rule."""

    day: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    start: int = Field(ge=0, le=100, description="This morning's readiness, or 70 with none")
    woke: AwareDatetime = Field(description="When you woke, or 7 in the morning")
    workouts: list[AppChargeWorkout] = Field(default_factory=list, max_length=40)
    app_version: str = Field("", max_length=40)


class AppChargeKept(_Model):
    guest_mode: bool
    kept: bool | None = Field(None, description="False when a later day's is already kept")
    day: str | None = None


class SleepPlan(_Model):
    guest_mode: bool
    plan: dict[str, Any] | None = None


class RestedRating(_Model):
    """How rested you feel this morning, 1 (exhausted) to 5 (fully rested) (4.49)."""

    rating: int = Field(ge=1, le=5)
    date: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class RestedRecorded(_Model):
    guest_mode: bool
    date: str | None = None
    rating: int | None = None
    pct: float | None = None


class HealthWorkouts(_Model):
    """Workouts, newest first (SirisAI 3.51): for SirisOS's training plan
    (what was actually run, race predictions, heart-rate zones)."""

    guest_mode: bool
    workouts: list[dict[str, Any]] | None = Field(None, description="date, name, start, minutes, km, kcal, avg_hr, max_hr, source")


class AttentionItem(_Model):
    id: int
    key: str = Field(description="Stable identity of the underlying thing (a suggestion, a job, an alert).")
    kind: Literal["alert", "confirm", "suggestion", "review", "waiting", "notice"]
    severity: Literal["urgent", "attention", "info"]
    title: str
    body: str = ""
    source: str = Field(description="What raised it, e.g. 'intruder_check', 'routines', 'habits'.")
    link: str | None = Field(None, description="A hint where to look, e.g. 'brain:links' or 'cameras:front_door'.")
    actions: list[AttentionAction] = []
    status: Literal["open", "done", "dismissed"]
    outcome: str | None = None
    created_at: str
    updated_at: str


class AttentionList(_Model):
    items: list[AttentionItem]
    counts: AttentionCounts


class AttentionActRequest(_Model):
    action: str
    body: str | None = Field(None, max_length=20000, description="For a triage reply's 'send': the reply as edited, instead of the draft. For a new device's 'name': the name to give it in UniFi (needed since 4.114.0).")
    pin: str | None = Field(
        None,
        max_length=32,
        description="The approval PIN, when SirisAI has one and this approves a high-risk action. Without it the reply is 403 with detail starting 'pin_required'.",
    )
    sudo_password: SecretStr | None = Field(
        None,
        max_length=256,
        description="The server account's password, only after a 403 with detail starting 'sudo_required' (or 'sudo_rejected': it was wrong). Used once and never kept. Ask the person each time; don't store it.",
    )


class AttentionActResult(_Model):
    item: AttentionItem
    result: Any = None


class AttentionEvent(_Model):
    """One message on GET /siris/hub/v1/attention/stream (an SSE `data:` line).
    `snapshot` comes first with every open item; then `upsert` / `remove`."""

    type: Literal["snapshot", "upsert", "remove"]
    items: list[AttentionItem] = []
    counts: AttentionCounts


# -- Protocols and cameras -------------------------------------------------------


class ProtocolStep(_Model):
    label: str
    tool: str
    would_run: bool
    reason: str | None = None


class ProtocolPreview(_Model):
    name: str
    description: str = ""
    steps: list[ProtocolStep]


class ProtocolRunRequest(_Model):
    confirmed: bool = Field(False, description="Protocols change locks, covers and modes: the user must confirm first.")


class ProtocolRunResult(_Model):
    name: str
    ran: list[str] = []
    skipped: list[str] = []
    failed: list[str] = []
    can_undo: bool = False


class ProtocolStepDef(_Model):
    tool: str = Field(description="home_assistant_call_service, notify or set_guest_mode (others only as made in chat).")
    arguments: dict[str, Any] = {}
    label: str | None = None
    when: Any = Field(None, description="nobody_home, someone_home, night, day, {entity, state|not_state}, or null for always.")
    undo: dict[str, Any] | None = Field(None, description="A step's own undo (set in chat; kept as it is).")


class ProtocolDef(_Model):
    name: str
    description: str = ""
    builtin: bool = Field(False, description="A built-in as it comes; false once it's yours (made here or in chat).")
    customised: bool = Field(False, description="Your version of a built-in: deleting it brings the original back.")
    steps: list[ProtocolStepDef]
    active: bool = Field(True, description="5.11: off, it doesn't run (by hand or by itself) and isn't offered.")
    notify: bool = Field(True, description="5.11: off, nothing about it goes to the phone, and its notify steps are skipped.")


class ProtocolSwitches(_Model):
    """5.11: turn a protocol on or off, and its notifications. Either may be left out."""
    active: bool | None = None
    notify: bool | None = None


class ProtocolSwitched(_Model):
    name: str
    active: bool
    notify: bool


class ProtocolEntity(_Model):
    entity_id: str
    name: str
    domain: str
    device_class: str | None = None


class ProtocolCatalogue(_Model):
    protocols: list[ProtocolDef]
    actions: dict[str, list[str]] = Field(description="Home Assistant actions a step can take, per domain.")
    entities: list[ProtocolEntity] = []
    home_assistant: bool


class ProtocolSave(_Model):
    description: str = ""
    steps: list[ProtocolStepDef] = Field(min_length=1, max_length=30)


class ProtocolDeleted(_Model):
    name: str
    deleted: bool
    restored_builtin: bool = False


class CameraLookRequest(_Model):
    question: str | None = None


class CameraLook(_Model):
    camera: str
    description: str
    question: str | None = None


# -- POST /siris/hub/v1/llm/complete ---------------------------------------------


class LLMCompleteRequest(_Model):
    task: str = Field(min_length=1, max_length=64, description="Who is asking and why, e.g. 'sirishydro'. Logged.")
    system: str = Field("", max_length=8000)
    prompt: str = Field(min_length=1, max_length=48000)
    role: Literal["general", "fast"] | None = None


class LLMCompleteResult(_Model):
    text: str
    role: str
    model: str | None = None


# -- Home controls (/siris/hub/v1/controls, SirisOS 4.2) ---------------------------


class Control(_Model):
    entity_id: str
    name: str
    kind: Literal["light", "switch", "garage", "lock"]
    state: str = Field(description="Home Assistant's state: on/off, open/closed/opening/closing, locked/unlocked...")
    brightness_pct: int | None = None
    confirm: str | None = Field(None, description="Set when the action needs the user's yes first (garage doors and locks).")


class SceneControl(_Model):
    id: str = Field(description="siris:<n> for a Siris scene, or a Home Assistant scene.* entity id.")
    name: str
    source: Literal["siris", "home_assistant"]


class Controls(_Model):
    configured: bool
    guest_mode: bool
    controls: list[Control] = []
    scenes: list[SceneControl] = []


class ControlRequest(_Model):
    action: Literal["toggle", "turn_on", "turn_off", "open", "close", "lock", "unlock"]
    confirmed: bool = Field(False, description="Garage doors and locks: the user said yes.")


class ControlResult(_Model):
    entity_id: str
    action: str
    state: str | None = None


class NetworkBlockRequest(_Model):
    blocked: bool = Field(description="True blocks the client; false lets it back in.")


class NetworkNameRequest(_Model):
    name: str = Field(max_length=80, description="4.114.0: the name to give the client in UniFi.")


class NetworkNameResult(_Model):
    id: str = Field(description="The client's MAC address.")
    name: str = Field(description="Its name in UniFi now, read back.")


class NetworkBlockResult(_Model):
    id: str = Field(description="The client's MAC address.")
    blocked: bool


# -- Power use (/siris/hub/v1/energy/usage, SirisOS 5.3's house view) -----------


class PowerSensor(_Model):
    entity_id: str
    name: str
    watts: float = Field(description="Power right now, in watts (kW sensors are converted).")


class EnergyMeter(_Model):
    entity_id: str
    name: str
    kwh: float = Field(description="The meter's reading, a total that only goes up (kWh; Wh converted).")


class EnergyUsage(_Model):
    configured: bool = Field(description="Home Assistant is set up.")
    house_watts: float | None = Field(None, description="The whole house now: SIRISAI_ENERGY_GRID_ENTITY_ID, else none.")
    solar_watts: float | None = Field(None, description="SIRISAI_ENERGY_SOLAR_ENTITY_ID right now.")
    house_meter: str | None = Field(None, description="SIRISAI_ENERGY_METER_ENTITY_ID: the whole house's kWh meter, if set.")
    house_power: str | None = Field(None, description="SIRISAI_ENERGY_GRID_ENTITY_ID: which power sensor is the whole house, if set (4.115.1).")
    rate: float | None = Field(None, description="The electricity price per kWh from Settings, if set (4.115.1).")
    power: list[PowerSensor] = []
    meters: list[EnergyMeter] = []


# -- The network, live (/siris/hub/v1/network, SirisOS 4.5's house view) -----------


class NetworkNode(_Model):
    id: str = Field(description="The MAC address.")
    name: str
    kind: Literal["gateway", "switch", "access_point", "client"]
    model: str | None = None
    wired: bool | None = None
    online: bool = True
    uplink: str | None = Field(None, description="The id of the switch or access point it connects through (null: the gateway).")
    rx_bps: float = Field(0, description="Bytes per second it's receiving now.")
    tx_bps: float = Field(0, description="Bytes per second it's sending now.")
    named: bool | None = Field(None, description="A client with a name set in UniFi (3.83).")
    first_seen: float | None = Field(None, description="When UniFi first saw this client, epoch seconds (3.83).")


class Network(_Model):
    configured: bool
    device_alerts: bool = Field(False, description="SirisAI raises its own new-device alerts (3.83), so other apps needn't.")
    guest_mode: bool
    checked_at: str
    wan: dict[str, float | str | None] | None = Field(None, description="The internet link: rx_bps, tx_bps, isp.")
    nodes: list[NetworkNode] = []



# -- 7.3: for SirisOS's weekend planner, garden, watch tonight, container updates, internet history, bedroom ---------

class HourlyWeather(_Model):
    time: str = Field(description="Local time, YYYY-MM-DDTHH:MM")
    temperature_c: float | None = None
    rain_chance_percent: float | None = None
    rain_mm: float | None = None
    conditions: str | None = None
    uv_index: float | None = None
    wind_kmh: float | None = None


class SunTimes(_Model):
    date: str
    sunrise: str | None = None
    sunset: str | None = None


class HourlyForecast(_Model):
    unavailable: bool = False
    latitude: float | None = Field(None, description="Where the forecast is for (SirisAI's weather location); null in guest mode")
    longitude: float | None = None
    hours: list[HourlyWeather] | None = None
    sun: list[SunTimes] | None = None
    past_rain_mm: float | None = Field(None, description="Rain over the past_days asked for (0 when none were)")


class WatchItem(_Model):
    title: str
    type: str | None = None
    show: str | None = None
    year: int | None = None
    genres: list[str] = []
    rating: float | None = None
    summary: str = ""
    added_at: int | None = None


class UpcomingEpisode(_Model):
    series: str | None = None
    episode: str | None = None
    season: int | None = None
    number: int | None = None
    air_date: str | None = None


class UpcomingMovie(_Model):
    title: str | None = None
    release: str | None = None
    kind: str | None = Field(None, description="digital, physical or cinema")


class Watch(_Model):
    guest_mode: bool = False
    on_deck: list[WatchItem] | None = Field(None, description="Continue watching; null when Plex isn't set up")
    new_unwatched: list[WatchItem] | None = Field(None, description="Recently added and not watched yet")
    episodes: list[UpcomingEpisode] | None = Field(None, description="Sonarr: airing in the next days; null when not set up")
    movies: list[UpcomingMovie] | None = Field(None, description="Radarr: released in the next days; null when not set up")


class ContainerUpdate(_Model):
    container: str
    image: str | None = None
    current: str | None = None
    available: str | None = None
    notes: str | None = None


class ContainerUpdates(_Model):
    available: bool = Field(description="Docker is set up")
    checked_at: str | None = None
    updates: list[ContainerUpdate] = []
    up_to_date: list[str] = []
    skipped: dict[str, str] = {}
    running: bool = Field(False, description="An update run is going now")


class ContainerUpdateStarted(_Model):
    started: int
    order: list[str] = []
    message: str = ""


class SpeedSample(_Model):
    at: str
    down: float | None = None
    up: float | None = None
    ping: float | None = None


class Outage(_Model):
    start: str
    end: str
    seconds: float


class Internet(_Model):
    available: bool = True
    days: float
    speeds: list[SpeedSample] = []
    outages: list[Outage] = []
    average_down_mbps: float | None = None
    average_up_mbps: float | None = None
    minutes_down: float = 0
    down_now_since: str | None = None
    text: str = ""


class SensorState(_Model):
    entity_id: str
    name: str | None = None
    state: str | None = None
    unit: str | None = None
    device_class: str | None = None
    updated: str | None = None


class SensorStates(_Model):
    guest_mode: bool = False
    available: bool = True
    sensors: list[SensorState] = []

class WatchedSensor(_Model):
    """4.36: a sensor worth watching for something not right at home (SirisOS 12.12 learns what's normal for it)."""
    kind: Literal["power", "cold", "door", "leak", "water", "appliance"] = Field(
        description="power: watts; cold: a fridge or freezer temperature; door: a door, window or garage; leak: a water leak sensor; "
                    "water: water flow; appliance (4.41): a washer's, dryer's or dishwasher's own state sensor (run, finished...)")
    entity_id: str
    name: str | None = None
    state: str | None = None
    unit: str | None = None
    device_class: str | None = None
    updated: str | None = None
    changed: str | None = Field(default=None, description="When the state last changed (a door opened).")


class HomeWatch(_Model):
    guest_mode: bool = False
    available: bool = True
    sensors: list[WatchedSensor] = []


class Whereabouts(_Model):
    """4.36: where you are, from Home Assistant: the zone of your person entity and whether your phone says you're driving."""
    guest_mode: bool = False
    available: bool = True
    person: str | None = None
    zone: str | None = Field(default=None, description="The zone's name as Home Assistant has it (home, Work, Gym...), not_home, or null.")
    driving: bool | None = Field(default=None, description="The phone's activity sensor says Automotive; null without one.")
    since: str | None = None
    latitude: float | None = Field(default=None, description="4.41: the person's latitude, when Home Assistant has it (for SirisOS's places).")
    longitude: float | None = None
    accuracy_m: float | None = Field(default=None, description="4.41: the GPS accuracy in metres.")
    zones: list[str] = Field(default_factory=list, description="4.45: the names of Home Assistant's zones (not home), as the person's state shows them, so SirisOS can ask which are the gym and work.")
    people: list["HAPerson"] = Field(default_factory=list, description="4.56: Home Assistant's people, so SirisOS can ask which is you and send it back as ?person=.")


class HAPerson(_Model):
    """4.56: someone in Home Assistant."""
    id: str = Field(description="The entity, e.g. person.alex.")
    name: str


class FixRequest(_Model):
    """4.37: a problem card from SirisOS (an app down or degraded) for SirisAI to fix (POST /siris/hub/v1/fix)."""
    title: str = Field(min_length=1, max_length=300)
    body: str = Field(default="", max_length=2000)
    app: str | None = Field(default=None, max_length=120)


class FixResult(_Model):
    """4.37: what Fix it did. `fixed` false keeps the card; `ask` is a question for a chat with SirisAI to look further."""
    fixed: bool
    message: str
    steps: list[str] = Field(default_factory=list)
    ask: str | None = None


class DoneItem(_Model):
    """4.38: one thing SirisAI did on its own."""
    time: str
    local_time: str | None = None
    area: str = "misc"
    what: str
    why: str | None = None
    outcome: str = "done"
    undo: int | None = Field(default=None, description="Its number for POST /done-for-you/undo, while it can still be undone (2 hours).")


class LearnedFix(_Model):
    target: str
    how: str = ""
    fixes_this_week: int = 0


class DoneForYou(_Model):
    """4.38: what SirisAI did for you (its autonomy timeline), what can still be undone, and the fixes it learned."""
    guest_mode: bool = False
    summary: str = ""
    items: list[DoneItem] = Field(default_factory=list)
    learned: list[LearnedFix] = Field(default_factory=list)


class UndoRequest(_Model):
    number: int = Field(ge=1, le=50)


class UndoResult(_Model):
    undone: str | None = None
    message: str = ""


class OnThisDayNote(_Model):
    title: str
    when: str | None = None
    text: str = ""
    ago: str | None = None


class OnThisDay(_Model):
    """4.38: Siris notes and updates from this time a year ago (or 1, 3 or 6 months while the vault is young)."""
    guest_mode: bool = False
    available: bool = True
    notes: list[OnThisDayNote] = Field(default_factory=list)


# -- the work register (docs/work-register.md) -----------------------------------------------------------------------


class RegisterSource(_Model):
    type: str = Field(description="chat, debrief, decision_log, meeting or note; there may be more.")
    label: str = Field(description="Where it came from, in words to show.")
    date: str = Field("", description="The day it was noticed (YYYY-MM-DD), or written for a note: a good first suggestion when the entry's own date is missing.")
    ref: str = Field("", description="The conversation's id, for a chat. The note's title, for a note.")


class RegisterDraft(_Model):
    id: str
    kind: str = Field(description="decision, advice or review; there may be more.")
    status: Literal["waiting", "completed", "changed", "declined"]
    fields: dict[str, str] = Field(description="What's known, by field name. Only what was said.")
    missing: list[str] = Field(default_factory=list, description="Fields to ask for.")
    optional: list[str] = Field(default_factory=list, description="Fields that can stay empty, or are filled in later.")
    quote: str = Field(description="The words it was drafted from.")
    source: RegisterSource
    created_at: str
    updated_at: str
    entry_id: str | None = Field(None, description="SirisOS's own id for the entry, once there is one.")


class RegisterDrafts(_Model):
    guest_mode: bool = False
    on: bool = True
    drafts: list[RegisterDraft] = Field(default_factory=list)


class RegisterAnswer(_Model):
    outcome: Literal["completed", "changed", "declined"]
    entry_id: str | None = Field(None, max_length=80)
    fields: dict[Annotated[str, Field(max_length=60)], Annotated[str, Field(max_length=5000)]] | None = Field(
        None, max_length=40, description="The entry as he left it.")


ENDPOINTS: dict[str, type[BaseModel]] = {
    "register_drafts": RegisterDrafts,
    "register_answer_request": RegisterAnswer,
    "register_answer": RegisterDraft,
    "info": HubInfo,
    "lists": HomeLists,
    "forecast_hourly": HourlyForecast,
    "watch": Watch,
    "containers": ContainerUpdates,
    "containers_update": ContainerUpdateStarted,
    "internet": Internet,
    "sensors": SensorStates,
    "home_watch": HomeWatch,
    "whereabouts": Whereabouts,
    "fix_request": FixRequest,
    "done_for_you": DoneForYou,
    "undo_request": UndoRequest,
    "undo": UndoResult,
    "on_this_day": OnThisDay,
    "fix": FixResult,
    "brief": Brief,
    "widgets": Widgets,
    "search": SearchResults,
    "calendar": CalendarRange,
    "forecast": Forecast,
    "attention": AttentionList,
    "attention_act_request": AttentionActRequest,
    "attention_act": AttentionActResult,
    "attention_event": AttentionEvent,
    "protocol_preview": ProtocolPreview,
    "protocol_run_request": ProtocolRunRequest,
    "protocol_run": ProtocolRunResult,
    "protocols": ProtocolCatalogue,
    "protocol_save": ProtocolSave,
    "protocol_saved": ProtocolDef,
    "protocol_deleted": ProtocolDeleted,
    "camera_look_request": CameraLookRequest,
    "camera_look": CameraLook,
    "llm_complete_request": LLMCompleteRequest,
    "llm_complete": LLMCompleteResult,
    "presence": Presence,
    "presence_phones_request": PresenceDevices,
    "reminders": ReminderList,
    "reminder_done": ReminderDone,
    "planned": PlannedList,
    "planned_change_request": PlannedChange,
    "email_with": EmailWith,
    "upkeep": Upkeep,
    "health_days": HealthDays,
    "health_overview": HealthOverview,
    "health_workouts": HealthWorkouts,
    "health_sleep_plan_request": SleepPlanChange,
    "health_sleep_plan": SleepPlan,
    "health_sleep_debt_request": SleepDebtChange,
    "health_sleep_debt": SleepDebtSettings,
    "health_rested_request": RestedRating,
    "health_rested": RestedRecorded,
    "health_readiness_app_request": AppReadiness,
    "health_charge_app_request": AppCharge,
    "health_charge_app": AppChargeKept,
    "health_tags_request": SleepTagsChange,
    "health_tags": SleepTags,
    "health_tags_list_request": SleepTagsListChange,
    "health_woke": WhatWokeYou,
    "health_woke_request": WokeSensors,
    "health_readiness_app": AppReadinessKept,
    "health_readiness_logged": LoggedMornings,
    "health_note_removed": HealthNoteRemoved,
    "controls": Controls,
    "control_request": ControlRequest,
    "control": ControlResult,
    "network": Network,
    "network_block_request": NetworkBlockRequest,
    "network_block": NetworkBlockResult,
    "network_name_request": NetworkNameRequest,
    "network_name": NetworkNameResult,
    "energy_usage": EnergyUsage,
}


def schema() -> dict[str, Any]:
    """One JSON Schema document with a definition per endpoint model."""
    defs: dict[str, Any] = {}
    roots: dict[str, Any] = {}
    for name, model in ENDPOINTS.items():
        doc = model.model_json_schema(ref_template="#/$defs/{model}")
        defs.update(doc.pop("$defs", {}))
        defs[model.__name__] = doc
        roots[name] = {"$ref": f"#/$defs/{model.__name__}"}
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "SirisAI hub contract",
        "version": CONTRACT_VERSION,
        "endpoints": roots,
        "$defs": dict(sorted(defs.items())),
    }


def schema_text() -> str:
    return json.dumps(schema(), indent=2, sort_keys=False) + "\n"


if __name__ == "__main__":
    # python -m app.hub.contract            -> rewrite contracts/hub-v1/schema.json
    # python -m app.hub.contract --check    -> exit 1 if it's out of date
    path = CONTRACT_DIR / "schema.json"
    if "--check" in sys.argv:
        sys.exit(0 if path.exists() and path.read_text() == schema_text() else 1)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(schema_text())
    print(f"wrote {path}")


# -- tracking (5.51) ---------------------------------------------------------------


class TrackedContainer(_Model):
    name: str
    state: str = ""
    status: str = ""
    tracked: bool = True


class UntrackedThing(_Model):
    kind: str
    name: str
    since: str = ""
    why: str = ""


class Tracking(_Model):
    """What SirisAI watches (Docker's containers, tracked or not; null when Docker isn't set up) and what you've
    asked it to stop tracking: nothing about those is checked, restarted, offered for update or pushed."""
    containers: list[TrackedContainer] | None = None
    untracked: list[UntrackedThing] = []


class TrackingChange(_Model):
    kind: Literal["container"] = "container"
    name: str = Field(min_length=1, max_length=120)
    tracked: bool
    why: str = Field("", max_length=200)


# -- away mode (5.63) ---------------------------------------------------------------


class AwayMode(_Model):
    """What happens when everyone's out (the presence check, after its grace period): `auto` runs the away
    protocol, `ask` offers it, `off` does nothing (when Apple Home's own automation already does it)."""
    mode: Literal["off", "ask", "auto"]
    protocol: str = "away"
    away_after_minutes: float = 10.0


class AwayModeChange(_Model):
    mode: Literal["off", "ask", "auto"]
