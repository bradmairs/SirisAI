"""Jobs that run once a day (or week, or month) at a set local hour: the
nightly reflection, the weekly goal review, and the upkeep jobs that keep
SirisAI running without anyone tending it (app/upkeep/: backups, the
restore drill, housekeeping, update checks, model trials), the morning
triage of email and calendar, and the evening CPD/evidence capture.

Each job runs on the first scheduler tick at or after its hour, on a day it
hasn't already run, with the last run date kept in app_state so a restart
neither skips nor repeats it. One job failing never stops the others, and
since 4.92.0 it's tried again half an hour later, up to three times
that day (a service that was restarting at 8 am used to mean no check until
the next day). The breakage watch hears about it (app/upkeep/breakage.py); the
outcome of each is kept for `GET /siris/learning/jobs`.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

STATE_KEY = "daily_jobs_last_run"
RESULTS_KEY = "daily_jobs_results"
RETRY_KEY = "daily_jobs_retry"   # {job: {"day", "tries", "next"}}
RETRY_AFTER = timedelta(minutes=30)
TRIES = 4


@dataclass(frozen=True)
class DailyJob:
    name: str
    hour: Callable[["SirisAI"], int | None]  # local hour, None = off
    run: Callable[["SirisAI", datetime], Any]
    weekday: Callable[["SirisAI"], int | None] = lambda s: None  # 0 = Monday; None = every day
    monthday: int | None = None  # e.g. 1 = the first of the month
    again: bool = True   # tried again later the same day when it fails (4.92.0)


def _things(siris: "SirisAI", now: datetime) -> Any:
    from app.things import service

    service.link_receipts(siris)  # 4.55: things with no receipt, given theirs when one that's surely it has come in
    return service.check(siris, now)


def _people(siris: "SirisAI", now: datetime) -> Any:
    from app.people import service

    try:
        service.import_calendar(siris, now)
    except Exception:  # noqa: BLE001 - reminders still go out for the people known
        logger.exception("Importing birthdays from the calendar failed")
    return len(service.check(siris, now))


def _watching(siris: "SirisAI", now: datetime) -> Any:
    from app.media import watching

    return watching.check(siris, now)


def _capability_review(siris: "SirisAI", now: datetime) -> Any:
    from app.capabilities import review

    return review.review(siris, now)


def _memory_tidy(siris: "SirisAI", now: datetime) -> Any:
    from app.memory import tidy

    return tidy.review(siris, now)


def _tool_trim(siris: "SirisAI", now: datetime) -> Any:
    from app.upkeep import tool_usage

    return tool_usage.propose(siris, now)


def _house_health(siris: "SirisAI", now: datetime) -> Any:
    from app.household import watch

    return watch.monthly(siris, now)


def _house_batteries(siris: "SirisAI", now: datetime) -> Any:
    from app.household import watch

    return watch.weekly_batteries(siris, now)


def _house_missed(siris: "SirisAI", now: datetime) -> Any:
    from app.household import missed

    return [r["name"] for r in missed.weekly(siris, now)]


def _reliability(siris: "SirisAI", now: datetime) -> Any:
    from app.upkeep import reliability

    return reliability.weekly(siris, now)["ok"]


def _bills(siris: "SirisAI", now: datetime) -> Any:
    from app.bills import service

    return service.scan(siris, now=now)


def _things_email(siris: "SirisAI", now: datetime) -> Any:
    from app.things import from_email

    return from_email.daily(siris, now)


def _travel(siris: "SirisAI", now: datetime) -> Any:
    from app.travel import service

    return [t["title"] for t in service.check(siris, now)]


def _price_watch(siris: "SirisAI", now: datetime) -> Any:
    from app.shopping import prices

    return prices.check(siris, now)


def _compare_new(siris: "SirisAI", now: datetime) -> Any:
    from app.evals import compare

    return compare.nightly(siris, now)


def _reflect(siris: "SirisAI", now: datetime) -> Any:
    from app.learning.reflection import reflect

    return reflect(siris, now)


def _goal_review(siris: "SirisAI", now: datetime) -> Any:
    from app.goals.review import review

    return review(siris, now)


def _backup(siris: "SirisAI", now: datetime) -> Any:
    from app.upkeep import backups

    return backups.make_backup(siris, now)


def _restore_drill(siris: "SirisAI", now: datetime) -> Any:
    from app.upkeep import backups

    return backups.restore_drill(siris, now)


def _housekeeping(siris: "SirisAI", now: datetime) -> Any:
    from app.upkeep import housekeeping

    return housekeeping.run(siris, now)


def _update_check(siris: "SirisAI", now: datetime) -> Any:
    from app.upkeep import updates

    return updates.check(siris, now)


def _self_test(siris: "SirisAI", now: datetime) -> Any:
    from app.upkeep import self_test

    result = self_test.run(siris, now)
    return {"passed": result["passed"], "failed": result["failed"]}


def _card_trim(siris: "SirisAI", now: datetime) -> Any:
    from app.hub import cards

    return cards.propose(siris, now)


def _top_20(siris: "SirisAI", now: datetime) -> Any:
    from app.evals import favourites

    found = favourites.run(siris, now)
    return {"passed": found["passed"], "tried": found["tried"]}


def _replay(siris: "SirisAI", now: datetime) -> Any:
    from app.evals import replay

    return replay.run(siris, now)


def _rewordings(siris: "SirisAI", now: datetime) -> Any:
    from app.cortex import reworded

    return reworded.nightly(siris, now)


def _model_trial(siris: "SirisAI", now: datetime) -> Any:
    from app.upkeep import models

    return models.weekly(siris, now)


def _triage(siris: "SirisAI", now: datetime) -> Any:
    from app.triage import morning

    return morning.run(siris, now)


def _career_capture(siris: "SirisAI", now: datetime) -> Any:
    from app.career import capture

    return capture.capture(siris, now)


def _server_updates(siris: "SirisAI", now: datetime) -> Any:
    from app.servers import watch

    return watch.check_updates(siris, now) if siris.ssh_client is not None else {"skipped": "no SSH servers"}


def _container_updates(siris: "SirisAI", now: datetime) -> Any:
    from app.homelab import containers

    return containers.check(siris, now)


def _server_backups(siris: "SirisAI", now: datetime) -> Any:
    from app.homelab import backups

    return backups.check(siris, now)


def _server_backup_test(siris: "SirisAI", now: datetime) -> Any:
    from app.homelab import backups

    return backups.restore_test(siris, now)


def _internet_weekly(siris: "SirisAI", now: datetime) -> Any:
    from app.homelab import internet

    return internet.weekly(siris, now)


def _expiry(siris: "SirisAI", now: datetime) -> Any:
    from app.homelab import expiry

    return expiry.check(siris, now)


def _energy_days(siris: "SirisAI", now: datetime) -> Any:
    from app.household import energy_days

    return energy_days.keep(siris, now)


def _energy_weekly(siris: "SirisAI", now: datetime) -> Any:
    from app.household import energy

    return energy.weekly(siris, now)


def _audit_weekly(siris: "SirisAI", now: datetime) -> Any:
    from app.audit import digest

    return digest.weekly(siris, now)


def _health_check(siris: "SirisAI", now: datetime) -> Any:
    from app.health import insights, woke

    return {"getting_sick": insights.check_sick(siris, now), "woke": woke.morning(siris)}


def _health_weekly(siris: "SirisAI", now: datetime) -> Any:
    from app.health import insights

    return insights.weekly(siris, now)


def _health_monthly(siris: "SirisAI", now: datetime) -> Any:
    from app.health import insights

    return insights.monthly(siris, now)


def _server_disks(siris: "SirisAI", now: datetime) -> Any:
    from app.servers import watch

    return watch.check_disks(siris, now) if siris.ssh_client is not None else {"skipped": "no SSH servers"}


def _week_ahead(siris: "SirisAI", now: datetime) -> Any:
    from app.planning import week

    return week.weekly(siris, now)


def _email_waiting(siris: "SirisAI", now: datetime) -> Any:
    from app.email import waiting

    return waiting.check(siris, now)


JOBS: list[DailyJob] = [
    DailyJob("reflection", lambda s: s.settings.reflection_hour_local, _reflect),
    DailyJob("goal_review", lambda s: s.settings.goal_review_hour_local, _goal_review, weekday=lambda s: s.settings.goal_review_day),
    DailyJob("backup", lambda s: s.settings.backup_hour_local, _backup),
    DailyJob("restore_drill", lambda s: s.settings.restore_drill_hour_local, _restore_drill, monthday=1),
    DailyJob("housekeeping", lambda s: s.settings.housekeeping_hour_local, _housekeeping),
    DailyJob("morning_triage", lambda s: s.settings.triage_hour_local, _triage),
    DailyJob("career_capture", lambda s: s.settings.career_capture_hour_local, _career_capture),
    DailyJob("server_updates", lambda s: s.settings.server_updates_hour_local if s.ssh_client is not None else None, _server_updates),
    DailyJob("server_disks", lambda s: s.settings.server_disks_hour_local if s.ssh_client is not None else None, _server_disks),
    DailyJob("container_updates", lambda s: s.settings.container_updates_hour_local if getattr(s, "_docker_client", None) is not None else None, _container_updates),
    DailyJob("server_backups", lambda s: s.settings.server_backups_hour_local if s.settings.server_backups and s.ssh_client is not None else None, _server_backups),
    DailyJob("server_backup_test", lambda s: s.settings.server_backups_hour_local if s.settings.server_backups and s.ssh_client is not None else None, _server_backup_test, monthday=1, again=False),
    DailyJob("internet_weekly", lambda s: s.settings.internet_report_hour_local if s.settings.internet_probe_seconds > 0 else None, _internet_weekly, weekday=lambda s: 0),
    DailyJob("energy_days", lambda s: 1 if getattr(s, "_home_assistant_client", None) is not None else None, _energy_days),   # 4.123.0
    DailyJob("energy_weekly", lambda s: s.settings.energy_report_hour_local if getattr(s, "_home_assistant_client", None) is not None else None, _energy_weekly, weekday=lambda s: 0),
    # 4.66: its lines are in the weekly summary (reliability_weekly); its own card only when that's off.
    DailyJob("audit_weekly", lambda s: s.settings.audit_digest_hour_local if s.settings.reliability_hour_local is None else None, _audit_weekly, weekday=lambda s: 6),
    DailyJob("things_warranties", lambda s: 9, _things),
    DailyJob("people", lambda s: 8, _people),
    DailyJob("house_health", lambda s: 9 if getattr(s, "_home_assistant_client", None) is not None else None, _house_health, monthday=1),
    DailyJob("watching", lambda s: 17 if s.tools.get("tautulli_recent_history") is not None or getattr(s, "_plex_client", None) is not None else None, _watching),
    DailyJob("capability_review", lambda s: 10, _capability_review, monthday=3),
    DailyJob("memory_tidy", lambda s: 10, _memory_tidy, monthday=2),
    DailyJob("tool_trim", lambda s: 11 if s.settings.tool_trim_after_days > 0 else None, _tool_trim, monthday=1),
    DailyJob("card_trim", lambda s: 11, _card_trim, monthday=4),
    DailyJob("house_batteries", lambda s: 10 if getattr(s, "_home_assistant_client", None) is not None else None, _house_batteries, weekday=lambda s: 5),
    DailyJob("house_missed", lambda s: 10 if getattr(s, "_home_assistant_client", None) is not None else None, _house_missed, weekday=lambda s: 5),   # 4.107.0
    DailyJob("reliability_weekly", lambda s: s.settings.reliability_hour_local, _reliability, weekday=lambda s: 6),
    DailyJob("bills", lambda s: s.settings.bills_hour_local if getattr(s, "email_client", None) is not None else None, _bills),
    DailyJob("week_ahead", lambda s: s.settings.week_ahead_hour_local if getattr(s, "calendar", None) is not None else None, _week_ahead, weekday=lambda s: 6),
    DailyJob("email_waiting", lambda s: 9 if getattr(s, "email_client", None) is not None and s.settings.email_waiting_days > 0 else None, _email_waiting),
    DailyJob("things_from_email", lambda s: s.settings.things_email_hour_local if getattr(s, "email_client", None) is not None else None, _things_email),
    DailyJob("travel", lambda s: s.settings.travel_hour_local if getattr(s, "calendar", None) is not None else None, _travel),
    DailyJob("price_watch", lambda s: s.settings.price_watch_hour_local if s.state.get("prices:watches") else None, _price_watch),
    DailyJob("compare_new_models", lambda s: 2 if s.settings.compare_new_models and s.settings.llm_provider == "ollama" else None, _compare_new),
    DailyJob("health_check", lambda s: s.settings.health_check_hour_local, _health_check),
    DailyJob("health_weekly", lambda s: 19, _health_weekly, weekday=lambda s: 6),
    DailyJob("health_monthly", lambda s: 19, _health_monthly, monthday=1),
    DailyJob("expiry_check", lambda s: s.settings.expiry_check_hour_local if (s.settings.security_cert_hosts or s.settings.security_domains or (s.settings.expiry_check_servers and s.ssh_client is not None)) else None, _expiry),
    DailyJob("self_test", lambda s: s.settings.self_test_hour_local if s.settings.llm_provider != "none" else None, _self_test),
    DailyJob("top_20", lambda s: s.settings.self_test_hour_local if s.settings.llm_provider != "none" else None, _top_20),
    DailyJob("replay", lambda s: s.settings.self_test_hour_local if s.settings.llm_provider != "none" else None, _replay),
    DailyJob("rewordings", lambda s: s.settings.self_test_hour_local if s.settings.quick_commands and s.settings.understand_rewordings and "ollama" in (s.settings.llm_provider, s.settings.fast_llm_provider) else None, _rewordings),
    DailyJob("model_trial", lambda s: s.settings.model_trial_hour_local if s.settings.candidate_models else None, _model_trial, weekday=lambda s: s.settings.model_trial_day),
    # Last, so the self-tests at the same hour are done before the restart.
    DailyJob("update_check", lambda s: s.settings.update_check_hour_local if s.settings.update_mode != "off" else None, _update_check, again=False),
]


def last_runs(siris: "SirisAI") -> dict[str, str]:
    return dict(siris.state.get(STATE_KEY) or {})


CATCH_UP_WEEKLY, CATCH_UP_MONTHLY = 2, 7   # days after its day that a missed one still runs


def due(siris: "SirisAI", job: DailyJob, local_now: datetime, runs: dict[str, str]) -> bool:
    """At or after its hour, on its day. 4.93.0: a weekly or monthly one whose day went by with the server off runs on
    one of the next few days instead of being skipped until the next week or month. Not one that has never run: that's
    new, and waits for its day."""
    hour = job.hour(siris)
    today, last = local_now.date(), runs.get(job.name)
    if hour is None or local_now.hour < hour or last == today.isoformat():
        return False
    weekday = job.weekday(siris)
    if weekday is None and job.monthday is None:
        return True
    behind = (today.weekday() - weekday) % 7 if weekday is not None else today.day - (job.monthday or 1)
    if behind == 0:
        return True
    most = CATCH_UP_WEEKLY if weekday is not None else CATCH_UP_MONTHLY
    return last is not None and 0 < behind <= most and last < (today - timedelta(days=behind)).isoformat()


def run_now(siris: "SirisAI", job: DailyJob, now: datetime | None = None) -> Any:
    """Run one job now (POST /siris/learning/jobs/{name}/run). Doesn't count
    as its scheduled run, but its result is kept like one."""
    now = now or datetime.now(UTC)
    result = job.run(siris, now)
    _tell(siris, job.name, None)
    kept = dict(siris.state.get(RESULTS_KEY) or {})
    kept[job.name] = {"at": now.isoformat(), "result": result}
    siris.state.set(RESULTS_KEY, kept)
    return result


def _tell(siris: "SirisAI", name: str, error: str | None) -> None:
    """The scheduler's own list of jobs, which the breakage watch and the weekly report read."""
    from app.core import scheduler

    status = scheduler.JOB_STATUS.setdefault(name, {"runs": 0})
    status.update(runs=int(status.get("runs") or 0) + 1, last_start=datetime.now(UTC).isoformat(), running=False, slow=False, last_error=error)  # type: ignore[call-overload]
    if error:
        scheduler._note_failure(siris, name, error)  # noqa: SLF001


def run_due(siris: "SirisAI", now: datetime | None = None, jobs: list[DailyJob] | None = None) -> dict[str, Any]:
    from app.core import scheduler

    now = now or datetime.now(UTC)
    local_now = now.astimezone(clock.get_zone(siris.settings.timezone))
    runs = last_runs(siris)
    results: dict[str, Any] = {}
    today = local_now.date().isoformat()
    retry = {n: r for n, r in (siris.state.get(RETRY_KEY) or {}).items() if r["day"] == today}
    for job in jobs if jobs is not None else JOBS:
        if not due(siris, job, local_now, runs):
            continue
        waiting = retry.get(job.name)
        if waiting is not None and datetime.fromisoformat(waiting["next"]) > now:
            continue
        try:
            with scheduler.caught() as logged:   # NEXT_VERSION: a part of it that failed and was only logged
                results[job.name] = job.run(siris, now)
        except Exception as exc:  # noqa: BLE001 - one job failing never stops the others
            logger.exception("Daily job %s failed", job.name)
            error = f"{type(exc).__name__}: {exc}"[:300]
            results[job.name] = {"error": error}
            _tell(siris, job.name, error)
            tries = (waiting["tries"] if waiting else 0) + 1
            if job.again and tries < TRIES:
                retry[job.name] = {"day": today, "tries": tries, "next": (now + RETRY_AFTER).isoformat()}
                siris.state.set(RETRY_KEY, retry)
                continue
        else:
            _tell(siris, job.name, logged[0][:300] if logged else None)
        if retry.pop(job.name, None) is not None:
            siris.state.set(RETRY_KEY, retry)
        runs[job.name] = today
        siris.state.set(STATE_KEY, runs)
    if results:
        kept = dict(siris.state.get(RESULTS_KEY) or {})
        for name, result in results.items():
            kept[name] = {"at": now.isoformat(), "result": result}
        siris.state.set(RESULTS_KEY, kept)
    return results
