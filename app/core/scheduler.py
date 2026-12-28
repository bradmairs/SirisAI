"""Background jobs: deliver due reminders/timers, watch SirisAI's own
health, and run the proactive checks (app/notify/proactive.py) that used
to need an external cron job. One asyncio task started with the app
(app/main.py); each job is a plain function so tests call it directly.
"""

import asyncio
import json
import logging
import re
import sys
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock
from app.core.health import broken_tools
from app.notify import proactive
from app.remediation import runner as remediation
from app.anticipation import habits
from app.learning import feedback
from app.energy import service as energy
from app.reminders.service import MAX_ATTEMPTS
from app.second_brain import jobs as brain_jobs

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

_ALERT_COOLDOWN_SECONDS = 24 * 3600
_HEALTH_EVERY_SECONDS = 300


# What went wrong inside the job running on this thread (4.92.0). Most jobs caught their own errors and only logged
# them, so the breakage watch and the weekly report, which look at JOB_STATUS, thought they were fine.
_running = threading.local()


def _failed(message: str, *args: object) -> None:
    """Log the error being handled, and tell the job loop about it. Nothing is raised: the rest of the job goes on."""
    logger.exception(message, *args)
    problems = getattr(_running, "problems", None)
    if problems is not None:
        problems.append(repr(sys.exc_info()[1]))


class _Logged(logging.Handler):
    """What a job's own parts caught and only logged (4.127.0): "Reading today's calendar failed" was in the log, and
    the job itself looked fine everywhere else. Only errors with an exception behind them, on the job's own thread."""

    def emit(self, record: logging.LogRecord) -> None:
        logged = getattr(_running, "logged", None)
        if logged is not None and record.exc_info and record.exc_info[1] is not None:
            what = str(record.msg) % record.args if record.args else str(record.msg)
            logged.append(f"{what[:120]}: {record.exc_info[1]!r}")


logging.getLogger("app").addHandler(_Logged(level=logging.ERROR))


@contextmanager
def caught() -> Iterator[list[str]]:
    """The errors logged by whatever runs inside, on this thread. One within another keeps its own."""
    before = getattr(_running, "logged", None)
    _running.logged = mine = []
    try:
        yield mine
    finally:
        _running.logged = before


class Caught(list[str]):
    """What a job caught. `whole`: the job said it had failed, so it's worth another go soon; a part of it that didn't
    work is told, but the rest was done, and isn't done again for it."""

    whole = True


def _run_job(job: "Job", siris: "SirisAI") -> list[str]:
    """Run it, and return what it caught along the way."""
    _running.problems = []
    try:
        with caught() as logged:
            job.call(siris)
        out = Caught(_running.problems or logged)
        out.whole = bool(_running.problems)
        return out
    finally:
        _running.problems = None


def _push(siris: "SirisAI", message: str, title: str, priority: str = "default", category: str = "notify", actions: list[dict[str, Any]] | None = None) -> None:
    if siris._notify_client is not None:
        siris._notify_client.send(message, title=title, priority=priority, **({"actions": actions} if actions else {}))
    else:
        siris.pending_notifications.queue(message, "notify", category)


def _snooze_button(siris: "SirisAI", reminder_id: int) -> list[dict[str, Any]] | None:
    """4.89.0: "Snooze 10 min" on the notification, when the phone can reach SirisAI."""
    try:
        if not siris.settings.public_base_url or siris.tools.get("snooze_reminder") is None:
            return None
        from app.notify.confirmation import push_headers

        path, body = "/siris/tools/snooze_reminder/run", json.dumps({"arguments": {"reminder_id": reminder_id, "in_minutes": 10}})
        return [{"action": "http", "label": "Snooze 10 min", "url": f"{siris.settings.public_base_url.rstrip('/')}{path}", "method": "POST",
                 "headers": push_headers(siris, path, body), "body": body, "clear": True}]
    except Exception:  # noqa: BLE001 - the reminder matters more than its button
        logger.info("No snooze button for reminder %s", reminder_id, exc_info=True)
        return None


def deliver_due_reminders(siris: "SirisAI", now: datetime | None = None) -> int:
    """Push every reminder that has come due. Returns how many were sent."""
    sent = 0
    for reminder in siris.reminders.due(now):
        try:
            from app.cortex import schedules

            message = schedules.due(siris, reminder["message"])   # 4.103.0: one that holds a question says its answer
            if message is None:
                siris.reminders.mark_sent(reminder["id"])
                continue
            _push(siris, message, "Reminder", priority="high", category="reminder", actions=_snooze_button(siris, reminder["id"]))
        except Exception:
            _failed("Delivering reminder %s failed", reminder["id"])
            status = siris.reminders.record_failure(reminder["id"])
            if status == "failed":
                logger.error("Reminder %s gave up after %s attempts", reminder["id"], MAX_ATTEMPTS)
                from app.notify import outbox

                outbox.keep(siris, "Reminder", reminder["message"], "high")   # 4.128.0: three tries are over in minutes; it still arrives, late
            continue
        siris.reminders.mark_sent(reminder["id"])
        sent += 1
    return sent


def alert_on_broken_tools(siris: "SirisAI", now: datetime | None = None) -> list[str]:
    """Tell the user once a day about each tool the circuit breaker has
    paused (found live: Docker failed 15 times before anyone noticed)."""
    now_ts = time.time()
    alerted: list[str] = []
    for name in sorted(broken_tools(siris, now)):
        last = siris._tool_alerts.get(name, 0.0)
        if now_ts - last < _ALERT_COOLDOWN_SECONDS:
            continue
        recent = siris.audit.find_recent(name, limit=1)
        reason = (recent[0]["error"] or "unknown error")[:140] if recent else "unknown error"
        try:
            _push(siris, f"'{name}' keeps failing ({reason}). I've stopped offering it in chat for now.", "SirisAI tool problem", category="tool_health")
        except Exception:
            _failed("Sending tool-health alert for %s failed", name)
            continue
        siris._tool_alerts[name] = now_ts
        alerted.append(name)
        try:
            from app.upkeep import issues

            issues.propose(siris, f"'{name}' keeps failing", f"The circuit breaker paused `{name}` after repeated failures. Latest error: {reason}", fingerprint=f"tool:{name}")
        except Exception:
            _failed("Proposing an issue for %s failed", name)
    return alerted


def run_proactive_check(siris: "SirisAI", now: datetime | None = None) -> None:
    """The same check POST /siris/proactive/check runs, on
    SIRISAI_PROACTIVE_CHECK_INTERVAL_MINUTES instead of needing an
    external cron job. Best-effort: a failure here shouldn't take the
    scheduler down, same posture as everything else in this module."""
    try:
        proactive.run_health_check(siris, "proactive check: automated schedule")
    except Exception:
        _failed("Scheduled proactive check failed")


def _has_geofence_reminders(siris: "SirisAI") -> bool:
    try:
        return bool(siris.geofence.list_all(enabled_only=True))
    except Exception:  # a stand-in SirisAI, or the store unavailable: let the check decide
        return True


def run_presence_and_geofence_checks(siris: "SirisAI") -> None:
    """presence_check and geofence_reminder_check, on
    SIRISAI_PRESENCE_CHECK_INTERVAL_MINUTES -- both "did a zone transition
    happen" checks, and both no-ops (None) when their underlying
    capability isn't configured."""
    for run_check, label in (
        (proactive.run_presence_check, "presence"),
        (proactive.run_geofence_check, "geofence"),
    ):
        if label == "geofence" and not _has_geofence_reminders(siris):
            continue  # nothing to watch: don't run (and log) a check every few minutes
        try:
            run_check(siris, f"proactive check: automated schedule ({label})")
        except Exception:
            _failed("Scheduled %s check failed", label)


def run_intruder_check(siris: "SirisAI") -> None:
    """intruder_check (app/skills/builtin/intruder.py), when Frigate is configured."""
    if siris.tools.get("intruder_check") is None:
        return
    try:
        siris.tools.get("intruder_check").run()  # type: ignore[union-attr]
    except Exception:
        _failed("Scheduled intruder check failed")


def run_self_healing(siris: "SirisAI") -> None:
    """Self-healing (app/remediation/runner.py), when containers are watched."""
    if siris._docker_client is None or not siris.settings.remediation_container_list():
        return
    try:
        remediation.run(siris)
    except Exception:
        _failed("Scheduled self-healing check failed")


def _same(line: str) -> str:
    """The same thing said six hours later: "last successful run was 32 hours ago" is still that backup."""
    return re.sub(r"\d+", "#", line)


def run_security_watch(siris: "SirisAI") -> dict | None:
    """security_briefing on a schedule, acting only on problems: an urgent
    push for failed/stale backups or a certificate about to expire, a note
    for the daily briefing for everything else."""
    try:
        report = siris.tools.get("security_briefing").run()  # type: ignore[union-attr]
    except Exception:
        _failed("Scheduled security check failed")
        return None
    trigger = "security watch: automated schedule"
    # 4.125.0: once a day for each thing. This runs every six hours, and a backup that failed on Friday was pushed
    # as urgent four times a day until somebody was home to fix it.
    now = datetime.now(UTC)
    told = {line: at for line, at in (siris.state.get("security:urgent") or {}).items() if now - datetime.fromisoformat(at) < timedelta(hours=23)}
    fresh = [line for line in report["urgent"] if _same(line) not in told]
    siris.state.set("security:urgent", told | {_same(line): now.isoformat() for line in fresh})
    if fresh:
        if siris.tools.get("notify") is not None:
            siris.run_tool("notify", {"title": "SirisAI: security", "message": "; ".join(fresh), "priority": "urgent"}, trigger=trigger, evidence=fresh)
        else:
            for line in fresh:
                siris.pending_notifications.queue(line, severity="urgent", category="security")
    unread = (report.get("backups") or {}).get("unread")
    told = siris.state.get("security:unread") or {}
    again = unread and told.get("said") == unread and datetime.now(UTC) - datetime.fromisoformat(told["at"]) < timedelta(days=7)
    if unread and not again:
        siris.state.set("security:unread", {"said": unread, "at": datetime.now(UTC).isoformat()})
    for line in report["warnings"]:
        if line == unread and again:
            continue   # it needs a setting changed: once a week is enough
        siris.pending_notifications.queue(line, severity="warning", category="security")
    return report


def run_image_scan(siris: "SirisAI") -> None:
    tool = siris.tools.get("security_scan_images")
    if tool is None:
        return
    try:
        tool.run()
    except Exception:
        _failed("Scheduled image scan failed")


def run_habit_check(siris: "SirisAI") -> list[dict]:
    """Mine habits and push each new suggestion, with one-tap Create/Dismiss
    buttons when SIRISAI_PUBLIC_BASE_URL is set."""
    if siris.tools.get("habit_suggestions") is None:
        return []
    try:
        fresh = habits.refresh(siris)
    except Exception:
        _failed("Scheduled habit check failed")
        return []
    for suggestion in fresh:
        actions = None
        if siris.settings.public_base_url:
            from app.notify.confirmation import push_headers

            base = siris.settings.public_base_url.rstrip("/")
            body = json.dumps({"arguments": {"suggestion_id": suggestion["id"]}, "confirmed": True})
            accept, dismiss = "/siris/tools/accept_habit_suggestion/run", "/siris/tools/dismiss_habit_suggestion/run"
            actions = [  # 6.68: each button carries a token for its own request, not the key
                {"action": "http", "label": "Create automation", "url": f"{base}{accept}", "method": "POST", "headers": push_headers(siris, accept, body), "body": body},
                {"action": "http", "label": "No thanks", "url": f"{base}{dismiss}", "method": "POST", "headers": push_headers(siris, dismiss, body), "body": body},
            ]
        message = f"{suggestion['description']} Want me to automate it?"
        if feedback.muted(siris, "attention:habits"):
            continue  # you've turned most of these down: it waits in the attention feed instead of buzzing your phone
        try:
            if siris.tools.get("notify") is not None:
                siris.run_tool("notify", {"title": "SirisAI: automation idea", "message": message, "actions": actions}, trigger="habit check: automated schedule", evidence=suggestion)
            else:
                siris.pending_notifications.queue(message, severity="info", category="habit")
        except Exception:
            _failed("Sending a habit suggestion failed")
    return fresh


def run_attention_sync(siris: "SirisAI") -> None:
    """Bring the attention feed's synced sources (habit suggestions, waiting
    jobs, queued notices, second-brain reviews) up to date."""
    from app.hub.attention import sync_all

    try:
        sync_all(siris)
    except Exception:
        _failed("Attention sync failed")


def run_server_watch(siris: "SirisAI") -> dict | None:
    """Server health (app/servers/watch.py), every SIRISAI_SERVER_WATCH_MINUTES."""
    if siris.ssh_client is None:
        return None
    from app.servers import watch

    try:
        return watch.check_health(siris)
    except Exception:
        _failed("Server watch failed")
        return None


def _quiet(siris: "SirisAI", module: str, func: str) -> object:
    """Run `module.func(siris)`, logging rather than raising (6.58's small jobs)."""
    import importlib

    try:
        return getattr(importlib.import_module(module), func)(siris)
    except Exception:
        _failed("%s.%s failed", module, func)
        return None


def run_action_follow_up(siris: "SirisAI") -> list | None:
    """Actions whose check failed, checked again (app/core/followup.py)."""
    from app.core import followup

    try:
        return followup.check(siris)
    except Exception:
        _failed("Action follow-up failed")
        return None


def run_release_check(siris: "SirisAI") -> dict | None:
    """Once per new version, after start-up: what broke (app/upkeep/release_check.py)."""
    from app.upkeep import release_check

    if not release_check.due(siris):
        return None
    try:
        return release_check.run(siris)
    except Exception:
        _failed("Release check failed")
        return None


def run_cron_watch(siris: "SirisAI") -> int | None:
    """Cron jobs that didn't run or failed (app/cron/watch.py)."""
    if siris.cron_client is None:
        return None
    from app.cron import watch

    try:
        return watch.check(siris)
    except Exception:
        _failed("Cron watch failed")
        return None


def run_power_follow_up(siris: "SirisAI") -> list | None:
    """Did each reboot or shutdown happen, and is the server back (app/servers/power.py)?"""
    if siris.ssh_client is None:
        return None
    from app.servers import power

    try:
        return power.tick(siris)
    except Exception:
        _failed("Power follow-up failed")
        return None


def run_device_watch(siris: "SirisAI") -> dict | None:
    """New devices on the network (app/homelab/devices.py)."""
    from app.homelab import devices

    if not devices.enabled(siris):
        return None
    try:
        return devices.check(siris)
    except Exception:
        _failed("Network device watch failed")
        return None


def run_camera_digest(siris: "SirisAI") -> dict | None:
    """What the cameras saw (app/household/cameras.py), at the digest hours."""
    from app.household import cameras

    try:
        return cameras.digest(siris) if cameras.due(siris) else None
    except Exception:
        _failed("Camera digest failed")
        return None


def run_health_checks(siris: "SirisAI") -> None:
    """The wind-down nudge (once an evening) and the stalled-import alert."""
    from app.health import insights, overview

    for name, job in (("wind-down", insights.wind_down_check), ("stale import", overview.check_stale)):
        try:
            job(siris)
        except Exception:
            _failed("Health %s check failed", name)


def run_speed_test(siris: "SirisAI") -> dict | None:
    from app.homelab import internet

    try:
        return internet.speed_test(siris)
    except Exception:
        _failed("Scheduled speed test failed")
        return None


async def _internet_loop(siris: "SirisAI") -> None:
    """The outage log's probe (app/homelab/internet.py), on its own so a long
    job in the main loop can't leave gaps in it."""
    from app.homelab import internet

    while True:
        interval = siris.settings.internet_probe_seconds
        if interval > 0:
            try:
                await asyncio.to_thread(internet.probe, siris)
            except Exception:
                logger.exception("Internet probe failed")
        await asyncio.sleep(interval if interval > 0 else 60)


def report_update(siris: "SirisAI") -> None:
    """Say how the last self-update went (app/upkeep/updates.py), once."""
    from app.upkeep import updates

    try:
        updates.report(siris)
    except Exception:
        _failed("Reporting the update outcome failed")


def run_parcel_refresh(siris: "SirisAI") -> list[dict]:
    """Refresh tracked parcels from 17TRACK and push the ones that just went
    out for delivery, arrived, or hit a problem."""
    if siris.parcel_tracker is None:
        return []
    from app.parcels import service as parcels

    try:
        changed = parcels.refresh(siris.parcels, siris.parcel_tracker)
    except Exception:
        _failed("Parcel refresh failed")
        return []
    for parcel in changed:
        message = f"{parcel['label']} is {parcel['status_text']}." + (f" {parcel['last_event']}" if parcel.get("last_event") else "")
        try:
            _push(siris, message, "SirisAI: parcel", priority="high" if parcel["status"] in ("OutForDelivery", "DeliveryFailure") else "default", category="parcels")
        except Exception:
            _failed("Parcel notification failed")
    return changed


def run_tool_choice_eval(siris: "SirisAI") -> dict | None:
    if siris.settings.llm_provider == "none":
        return None
    from app.evals import tool_choice

    try:
        result = tool_choice.run_and_record(siris)
    except Exception:
        _failed("Scheduled tool-choice eval failed")
        return None
    try:  # 7.27: fixes learned from corrections, to approve in the feed
        from app.learning import fixes

        result["proposed_fixes"] = fixes.propose(siris)
    except Exception:
        _failed("Proposing learned fixes failed")
    return result


def _eval_due_for_new_model(siris: "SirisAI") -> bool:
    from app.evals import tool_choice

    try:
        return tool_choice.due_for_new_model(siris)
    except Exception:
        return False


def maybe_run_daily_briefing(siris: "SirisAI", now: datetime | None = None) -> bool:
    """Runs daily_briefing once, the first scheduler tick at or past
    SIRISAI_BRIEFING_HOUR_LOCAL on a calendar day it hasn't already run on
    (SchedulerStateStore, persisted -- see that module's own docstring for
    why this one needs a real row instead of an in-memory timer). Returns
    whether it ran. Disabled (does nothing, returns False) when
    SIRISAI_BRIEFING_HOUR_LOCAL is unset."""
    hour = siris.settings.briefing_hour_local
    if hour is None:
        return False
    local_now = (now or datetime.now(UTC)).astimezone(clock.get_zone(siris.settings.timezone))
    if local_now.hour < hour:
        return False
    today = local_now.date().isoformat()
    if siris.scheduler_state.last_briefing_date() == today:
        return False
    try:
        proactive.run_daily_briefing(siris, "proactive check: automated schedule (daily briefing)")
    except Exception:
        _failed("Scheduled daily briefing failed")
    # Marked sent even on failure -- a broken briefing should surface once
    # (in the logs) and get investigated, not retry every tick for the
    # rest of the day.
    siris.scheduler_state.mark_briefing_sent(today)
    return True


def run_deferred_jobs(siris: "SirisAI", now: datetime | None = None) -> list[dict]:
    try:
        return energy.run_due(siris, now)
    except Exception:
        _failed("Running deferred jobs failed")
        return []


def run_daily_jobs(siris: "SirisAI", now: datetime | None = None) -> dict:
    from app.core import daily_jobs

    try:
        return daily_jobs.run_due(siris, now)
    except Exception:
        _failed("Daily jobs failed")
        return {}


def tick(siris: "SirisAI", now: datetime | None = None, run_health: bool = False) -> dict[str, object]:
    result: dict[str, object] = {"reminders_sent": deliver_due_reminders(siris, now)}
    result["deferred_jobs"] = run_deferred_jobs(siris, now)
    if run_health:
        result["tool_alerts"] = alert_on_broken_tools(siris, now)
    result["briefing_sent"] = maybe_run_daily_briefing(siris, now)
    return result


async def _run_brain_jobs(siris: "SirisAI") -> None:
    try:
        await brain_jobs.run_due(siris)
    except Exception:
        logger.exception("Second brain jobs failed")


def should_warm(siris: "SirisAI", now: datetime | None = None) -> bool:
    """Whether to keep the chat model loaded now: inside
    SIRISAI_OLLAMA_WARM_HOURS (4.6), so the first question of the morning
    doesn't wait for Ollama to load it."""
    hours = (siris.settings.ollama_warm_hours or "").strip()
    from app.cortex import trial

    if trial.arm(siris, now) == "old":  # a speed trial day without the changes
        return False
    if not hours or siris.llm is None or getattr(siris.llm, "warm", None) is None:
        return False
    try:
        start, end = (int(h) for h in hours.split("-", 1))
    except ValueError:
        return False
    hour = (now or datetime.now(UTC)).astimezone(clock.get_zone(siris.settings.timezone)).hour
    return start <= hour < end if start <= end else (hour >= start or hour < end)


# Each job runs on its own loop (4.6): before, ~20 jobs ran one after another
# in one loop, so a server check stuck on an SSH timeout held up reminders,
# the morning brief and everything else behind it. Now a slow job only delays
# itself. JOB_STATUS says when each last ran, how long it took, and whether
# it's still going (GET /siris/scheduler/jobs).
JOB_STATUS: dict[str, dict[str, object]] = {}
RETRY_AFTER = 900.0   # a job that runs less often than this is tried again after a failure, not left until its next turn
RETRIES = 3
NOTE_GAP = 600.0   # a job that runs every few seconds and fails each time is written down this often, not each time
_EXECUTOR = ThreadPoolExecutor(max_workers=24, thread_name_prefix="siris-job")
# The app's event loop, set when the scheduler starts (6.05). The model
# clients keep their connections on it, so a job thread that needs the model
# hands its coroutine here (run_on_main_loop) instead of starting a loop of
# its own, which fails with "Event loop is closed" on the second call.
MAIN_LOOP: asyncio.AbstractEventLoop | None = None


def run_on_main_loop(coro, timeout: float = 600.0):  # type: ignore[no-untyped-def]
    """Run `coro` on the app's loop from a job thread and wait for it; with
    no app loop running (tests, scripts), in a new loop of its own."""
    loop = MAIN_LOOP
    try:
        on_it = asyncio.get_running_loop() is loop
    except RuntimeError:
        on_it = False
    if loop is None or not loop.is_running() or on_it:
        return asyncio.run(coro)
    return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout)
# A job still going after this long is flagged "slow" in JOB_STATUS. It
# isn't stopped (a thread can't be), and it won't be started again until
# it finishes, so a hung check never piles up copies of itself.
SLOW_AFTER_SECONDS = 600


@dataclass
class Job:
    name: str
    call: Callable[["SirisAI"], object]
    every: Callable[["SirisAI"], float]  # seconds; 0 or less = off
    at_boot: bool = True  # False: one interval after it last ran, counted through restarts when that's an hour or more
    is_async: bool = False


def _settings_every(attr: str, unit: float) -> Callable[["SirisAI"], float]:
    return lambda siris: float(getattr(siris.settings, attr)) * unit


def _jobs(interval_seconds: float) -> list[Job]:
    # Lambdas look the functions up by name when they run, so tests can
    # replace any of them on this module.
    every_tick = lambda _siris: interval_seconds  # noqa: E731
    return [
        Job("reminders", lambda s: tick(s, datetime.now(UTC)), every_tick),
        Job("later", lambda s: _quiet(s, "app.cortex.later", "run") if s.state.get("later:actions") else None, lambda _s: 15),  # 4.85.0
        Job("away", lambda s: _quiet(s, "app.cortex.away", "check") if s.state.get("away:asked") else None, lambda _s: 15),  # 4.107.0
        Job("shopping_watch", lambda s: _quiet(s, "app.household.usuals", "watch") if getattr(s, "_home_assistant_client", None) is not None else None, lambda _s: 900),
        Job("asked_again", lambda s: _quiet(s, "app.cortex.ask_again", "check") if s.state.get("model:asked") else None, lambda _s: 60),  # 4.132.0
        Job("when", lambda s: _quiet(s, "app.cortex.whenever", "check") if s.state.get("later:when") else None, lambda _s: 15),  # 4.94.0
        Job("skipped", lambda s: _quiet(s, "app.cortex.schedules", "check") if s.state.get("plans:skips") else None, lambda _s: 30),  # 4.103.0
        Job("standing", lambda s: _quiet(s, "app.cortex.plans", "check") if s.state.get("plans:every") else None, lambda _s: 3600, at_boot=False),  # 4.95.0
        Job("errands", lambda s: _quiet(s, "app.cortex.errands", "run") if (s.state.get("errands") or {}).get("waiting") else None, lambda _s: 20),
        Job("tool_alerts", lambda s: alert_on_broken_tools(s, datetime.now(UTC)), lambda _s: _HEALTH_EVERY_SECONDS),
        Job("spoken_brief", _spoken_brief, every_tick),
        Job("brief_ready", lambda s: _brief_ready(s), lambda _s: 600),
        Job("proactive", lambda s: run_proactive_check(s, datetime.now(UTC)), _settings_every("proactive_check_interval_minutes", 60)),
        Job("presence", lambda s: run_presence_and_geofence_checks(s), _settings_every("presence_check_interval_minutes", 60)),
        Job("intruder", lambda s: run_intruder_check(s), _settings_every("intruder_check_interval_minutes", 60)),
        Job("self_healing", lambda s: run_self_healing(s), _settings_every("remediation_check_interval_minutes", 60)),
        Job("security", lambda s: run_security_watch(s), _settings_every("security_check_interval_hours", 3600), at_boot=False),
        Job("image_scan", lambda s: run_image_scan(s), _settings_every("security_scan_interval_days", 86400), at_boot=False),
        Job("habits", lambda s: run_habit_check(s), _settings_every("habit_check_interval_days", 86400), at_boot=False),
        Job("parcels", lambda s: run_parcel_refresh(s), _settings_every("parcel_refresh_minutes", 60)),
        Job("tool_choice_eval", lambda s: run_tool_choice_eval(s), _settings_every("eval_interval_days", 86400), at_boot=False),
        Job("tool_choice_eval_new_model", lambda s: run_tool_choice_eval(s) if _eval_due_for_new_model(s) else None, lambda _s: 600, at_boot=False),
        Job("attention", lambda s: (run_attention_sync(s), report_update(s)), _settings_every("attention_sync_minutes", 60), at_boot=False),
        Job("servers", lambda s: run_server_watch(s), _settings_every("server_watch_minutes", 60)),
        Job("power_follow_up", lambda s: run_power_follow_up(s), lambda _s: 30),
        Job("cron_watch", lambda s: run_cron_watch(s), _settings_every("cron_watch_minutes", 60), at_boot=False),
        Job("release_check", lambda s: run_release_check(s), lambda _s: 60),
        Job("action_follow_up", lambda s: run_action_follow_up(s), lambda _s: 15),
        Job("rest_timer", lambda s: _quiet(s, "app.health.rest_timer", "check"), lambda _s: 5),
        Job("state_reminders", lambda s: _quiet(s, "app.reminders.conditions", "check") if getattr(s, "_home_assistant_client", None) else None, lambda _s: 60),
        Job("calendar_warm", lambda s: _quiet(s, "app.calendar.remember", "warm"), lambda _s: 300),  # 4.80.2
        Job("prefetch", lambda s: _quiet(s, "app.core.prefetch", "run"), lambda _s: 60),
        Job("rediscover", lambda s: _quiet(s, "app.upkeep.rediscover", "check"), lambda _s: 900, at_boot=False),
        Job("gpu_fit", lambda s: _quiet(s, "app.upkeep.known_fixes", "gpu_fit"), lambda _s: 900, at_boot=False),  # 4.30.0
        Job("model_server", lambda s: _quiet(s, "app.upkeep.model_server", "check"), lambda _s: 900),  # 4.47.0
        Job("obsidian_direct", lambda s: _quiet(s, "app.upkeep.obsidian_direct", "check") if s.settings.obsidian_api_key else None, lambda _s: 21600, at_boot=False),
        Job("drift", lambda s: _quiet(s, "app.upkeep.drift", "check") if getattr(s, "_docker_client", None) is not None else None, lambda _s: 3600),
        Job("door", lambda s: _quiet(s, "app.household.door", "check") if getattr(s, "_frigate_client", None) is not None and s.settings.door_announce else None, lambda _s: 30),
        Job("watches", lambda s: _quiet(s, "app.reminders.watches", "check") if s.state.get("reminders:watches") else None, lambda _s: 60),
        Job("quiet_over", lambda s: _quiet(s, "app.notify.quiet", "check") if s.state.get("quiet:until") else None, lambda _s: 60),  # 4.98.0
        Job("outbox", lambda s: _quiet(s, "app.notify.outbox", "flush") if s.state.get("notify:outbox") else None, lambda _s: 60),  # 4.128.0
        Job("overnight", lambda s: _quiet(s, "app.notify.quiet", "overnight") if s.settings.briefing_hour_local is None else None, lambda _s: 300, at_boot=False),  # 4.128.0
        Job("music_follow", lambda s: _quiet(s, "app.plugins.builtin.music", "follow") if s.settings.music_follow_me else None, lambda _s: 20),
        Job("meeting_prep", lambda s: _quiet(s, "app.meetings.prep", "check") if s.settings.meeting_prep_minutes > 0 else None, lambda _s: 300),  # 4.66
        Job("today", lambda s: _quiet(s, "app.triage.today", "check"), lambda _s: 600),  # 4.85.0
        Job("email_events", lambda s: _quiet(s, "app.calendar.from_email", "check") if s.settings.email_events_minutes > 0 else None, _settings_every("email_events_minutes", 60)),
        Job("leave_by", lambda s: _quiet(s, "app.meetings.leave", "check") if s.settings.leave_by != "off" else None, lambda _s: 300),
        Job("trouble", lambda s: _quiet(s, "app.homelab.trouble", "check"), lambda _s: 1800, at_boot=False),   # 4.125.0: stuck downloads, the NAS
        Job("devices", lambda s: run_device_watch(s), _settings_every("network_device_watch_minutes", 60)),
        Job("camera_digest", lambda s: run_camera_digest(s), every_tick),
        Job("health_checks", lambda s: run_health_checks(s), lambda _s: 300),
        Job("speed_test", lambda s: run_speed_test(s), _settings_every("internet_speedtest_hours", 3600), at_boot=False),
        Job("daily_jobs", lambda s: run_daily_jobs(s), every_tick),
        Job("brain_watch", lambda s: _brain_watch(s), lambda _s: 900, at_boot=False),
        Job("warm_model", _warm, lambda _s: 240, is_async=True),
        Job("speed_trial", lambda s: _finish_trial(s), lambda _s: 3600),
        Job("house_watch", lambda s: _house_watch(s), lambda s: s.settings.house_watch_seconds),
        Job("breakage_watch", lambda s: _breakage_watch(s), lambda _s: 900, at_boot=False),
        Job("conversation_summaries", _summaries, lambda _s: 600, at_boot=False, is_async=True),
    ]


def _brain_watch(siris: "SirisAI") -> None:
    if siris.second_brain is None:
        return
    from app.second_brain import watch

    watch.check(siris)


def _breakage_watch(siris: "SirisAI") -> None:
    from app.upkeep import breakage

    breakage.check(siris)


def _brief_ready(siris: "SirisAI") -> None:
    from app.voice import brief_cache

    brief_cache.refresh(siris)


def _spoken_brief(siris: "SirisAI") -> None:
    from app.voice import morning

    if morning.configured(siris):
        morning.check(siris)


async def _warm(siris: "SirisAI") -> None:
    if should_warm(siris):
        assert siris.llm is not None
        await siris.llm.warm()  # type: ignore[attr-defined]


def _house_watch(siris: "SirisAI") -> None:
    if getattr(siris, "_home_assistant_client", None) is None:
        return
    from app.household import watch

    watch.check(siris)


def _finish_trial(siris: "SirisAI") -> None:
    from app.cortex import trial

    trial.finish_if_due(siris)


async def _summaries(siris: "SirisAI") -> None:
    from app.conversation import summaries

    await summaries.run(siris)


LAST_RAN_KEY = "scheduler:last_ran"   # {job: when it last started}, for the ones hours or days apart
KEPT_FROM = 3600.0
SETTLE_SECONDS = 300.0


def _since_last(siris: "SirisAI", job: Job, now: datetime | None = None) -> float:
    """Seconds since a job that doesn't run at startup last ran, through restarts (4.123.0). Counted only from startup,
    one that runs each week never did on a server that restarts for its nightly update. One that's overdue waits
    SETTLE_SECONDS after startup, and one that has never run counts from now."""
    try:
        every = job.every(siris)
        if every < KEPT_FROM:
            return 0.0
        now = now or datetime.now(UTC)
        kept = (siris.state.get(LAST_RAN_KEY) or {}).get(job.name)
        if kept is None:
            _ran(siris, job.name, now)
            return 0.0
        return max(0.0, min((now - datetime.fromisoformat(kept)).total_seconds(), every - SETTLE_SECONDS))
    except Exception:  # noqa: BLE001 - counted from startup, as before
        logger.warning("Couldn't read when the %s job last ran", job.name, exc_info=True)
        return 0.0


def _ran(siris: "SirisAI", name: str, now: datetime) -> None:
    siris.state.set(LAST_RAN_KEY, {**(siris.state.get(LAST_RAN_KEY) or {}), name: now.isoformat()})


async def _job_loop(siris: "SirisAI", job: Job, tick_seconds: float) -> None:
    loop = asyncio.get_running_loop()
    last = 0.0 if job.at_boot else time.monotonic() - _since_last(siris, job)
    noted = float("-inf")
    running: asyncio.Future | None = None
    status = JOB_STATUS.setdefault(job.name, {"runs": 0})
    while True:
        try:
            every = job.every(siris)
        except Exception:  # noqa: BLE001 - a bad setting turns the job off, not the loop
            every = 0
        if running is not None and not running.done():
            started = status.get("started_monotonic") or time.monotonic()
            status["slow"] = time.monotonic() - float(started) > SLOW_AFTER_SECONDS  # type: ignore[arg-type]
        elif every > 0 and time.monotonic() - last >= (min(every, RETRY_AFTER) if 0 < int(status.get("failed_in_a_row") or 0) <= RETRIES else every):  # type: ignore[call-overload]
            last = time.monotonic()
            began = time.monotonic()
            if not job.at_boot and every >= KEPT_FROM:
                try:
                    _ran(siris, job.name, datetime.now(UTC))
                except Exception:  # noqa: BLE001 - it still runs
                    logger.warning("Couldn't keep when the %s job ran", job.name, exc_info=True)
            status.update(started_monotonic=began, last_start=datetime.now(UTC).isoformat(), running=True, slow=False)
            running = asyncio.ensure_future(job.call(siris)) if job.is_async else loop.run_in_executor(_EXECUTOR, _run_job, job, siris)
            try:
                # Wait a short while so quick jobs finish inside this pass;
                # anything longer carries on while the loop keeps ticking.
                await asyncio.wait({running}, timeout=max(tick_seconds, 1.0))
            except asyncio.CancelledError:
                running.cancel()
                raise
        if running is not None and running.done() and status.get("running"):
            status["running"] = False
            status["runs"] = int(status.get("runs") or 0) + 1  # type: ignore[call-overload]
            status["last_seconds"] = round(time.monotonic() - float(status["started_monotonic"]), 2)  # type: ignore[arg-type]
            error = running.exception() if not running.cancelled() else None
            found = running.result() if error is None and not running.cancelled() and not job.is_async else None
            wrong = repr(error) if error else found[0] if found else None
            status["last_error"] = wrong
            status["failed_in_a_row"] = int(status.get("failed_in_a_row") or 0) + 1 if wrong and getattr(found, "whole", True) else 0  # type: ignore[call-overload]
            if error is not None:
                logger.error("Scheduled job %s failed", job.name, exc_info=error)
            if wrong:
                if time.monotonic() - noted >= NOTE_GAP:
                    noted = time.monotonic()
                    _note_failure(siris, job.name, wrong)
            elif float(status["last_seconds"]) > SLOW_AFTER_SECONDS:  # type: ignore[arg-type]
                _note_failure(siris, job.name, f"took {status['last_seconds']} s", slow=True)
        await asyncio.sleep(tick_seconds)


def _note_failure(siris: "SirisAI", name: str, error: str, slow: bool = False) -> None:
    """For the weekly reliability report (app/upkeep/reliability.py)."""
    try:
        from app.upkeep import reliability

        reliability.note_job_failure(siris, name, error, slow)
    except Exception:  # noqa: BLE001
        logger.debug("Noting a job failure failed", exc_info=True)


def job_status() -> list[dict[str, object]]:
    return [
        {"name": name, **{k: v for k, v in status.items() if k != "started_monotonic"}}
        for name, status in sorted(JOB_STATUS.items())
    ]


async def run(siris: "SirisAI", interval_seconds: float = 20.0) -> None:
    global MAIN_LOOP
    MAIN_LOOP = asyncio.get_running_loop()
    tasks = [asyncio.create_task(_job_loop(siris, job, interval_seconds)) for job in _jobs(interval_seconds)]
    tasks.append(asyncio.create_task(_internet_loop(siris)))
    brain_task: asyncio.Task | None = None
    try:
        while True:
            # Second brain growth jobs: each decides for itself whether it's due today.
            # They run beside the other jobs -- a brain job can take the
            # better part of an hour. Never two at once, so their order (import before
            # upkeep) holds.
            if siris.second_brain is not None and (brain_task is None or brain_task.done()):
                brain_task = asyncio.create_task(_run_brain_jobs(siris))
            await asyncio.sleep(interval_seconds)
    finally:
        for task in tasks:
            task.cancel()
        if brain_task is not None:
            brain_task.cancel()
