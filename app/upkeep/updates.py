"""Self-update with rollback.

SirisAI runs in a container, so it can't rebuild itself. The work is split:

- **SirisAI** (here) checks once a day (SIRISAI_UPDATE_CHECK_HOUR_LOCAL,
  4am, after both apps' backups) for a newer release of itself or SirisOS.
  With SIRISAI_UPDATE_MODE `auto` (the default since NEXT_VERSION) it asks
  for the update straight away, so the server is never more than a night
  behind; `notify` puts "SirisAI 1.3 is out" in the attention feed with the
  release notes and an "Update now" button; `off` doesn't check. A version
  that was rolled back isn't tried again until there's a newer one, and an
  automatic update missed overnight waits for the next night. Asking means
  writing `request.json` into SIRISAI_UPDATE_DIR (the data folder's
  `update/`), with the versions wanted and today's tool selection accuracy
  as the bar the new SirisAI has to clear.
- **The updater** (`deploy/updater.sh`, run every minute by cron on the
  server; `make auto-update` installs it) picks the request up: it refuses
  if either checkout has local edits, fast-forwards each app to its release
  tag, rebuilds and restarts, then checks both apps answer with the version
  they should be, and the selection eval hasn't got worse. If any check fails it puts both checkouts back where they were,
  rebuilds, and records why in `status.json`.
- **SirisAI again**, once it's back up, reads `status.json` and says how it
  went: "Updated to 1.3", or "Update to 1.3 rolled back: ..." pushed, with a
  GitHub issue proposed. A request nobody picks up for 15 minutes means the
  updater isn't installed, and it says that too.
"""

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx

from app import __version__
from app.core import clock
from app.hub.attention import action, register_action
from app.upkeep import alerts, backups

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

SOURCE = "updates"
SEEN_KEY = "update_status_seen"
UNCLAIMED_AFTER = timedelta(minutes=15)
NIGHT_HOURS = 2  # an automatic update starts within this long of its hour, or waits a night
FRESH_BACKUP = timedelta(hours=12)


def update_dir(siris: "SirisAI") -> Path:
    return Path(siris.settings.update_dir) if siris.settings.update_dir else backups.data_dir(siris.settings) / "update"


def as_version(version: str) -> tuple[int, int, int] | None:
    """Section.Feature.Fix (4.24.1) as a tuple to compare (since 2026-11-22). The old decimal numbers (7.61) come
    back as None: their releases were renumbered, so nothing compares against them any more."""
    try:
        parts = version.strip().lstrip("v").split(".")
    except AttributeError:
        return None
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return None
    return int(parts[0]), int(parts[1]), int(parts[2])


def is_newer(candidate: str, current: str = __version__) -> bool:
    a, b = as_version(candidate), as_version(current)
    return a is not None and b is not None and a > b


def _latest_json(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any] | None:
    """What the updater last read with git on the server, if it's from the last two days."""
    try:
        body = json.loads((update_dir(siris) / "latest.json").read_text())
        at = datetime.fromisoformat(str(body.get("checked_at")).replace("Z", "+00:00"))
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    return None if (now or datetime.now(UTC)) - at > timedelta(days=2) else body


def newer_sirisos(siris: "SirisAI", now: datetime | None = None) -> str | None:
    """SirisOS's newest release, when it's newer than the one running."""
    body = _latest_json(siris, now) or {}
    latest, running = str(body.get("sirisos") or ""), str(body.get("sirisos_running") or "")
    return latest if is_newer(latest, running) else None


def from_updater(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any] | None:
    """The newest release tag the updater read with git on the server (4.5), if it's from the last two days."""
    body = _latest_json(siris, now)
    if not body or not body.get("version"):
        return None
    repo = siris.settings.update_repo
    return {"version": str(body["version"]).lstrip("v"), "notes": "", "url": f"https://github.com/{repo}/releases/tag/v{body['version']}", "via": "git"}


def latest_release(siris: "SirisAI") -> dict[str, Any]:
    """The newest release: from GitHub's API, or (4.5) from the tag the updater read with git, which needs no token.
    SirisAI's repo is private, so without SIRISAI_GITHUB_TOKEN the API answers 404."""
    headers = {"Accept": "application/vnd.github+json"}
    if siris.settings.github_token:
        headers["Authorization"] = f"Bearer {siris.settings.github_token}"
    try:
        with httpx.Client(base_url=siris.settings.github_api_url.rstrip("/"), headers=headers, timeout=20) as http:
            response = http.get(f"/repos/{siris.settings.update_repo}/releases/latest")
            response.raise_for_status()
            body = response.json()
    except httpx.HTTPError as exc:
        local = from_updater(siris)
        if local:
            return local
        code = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
        if code in (401, 403, 404):
            raise RuntimeError(f"GitHub answered {code} for {siris.settings.update_repo}: it's private, so either set SIRISAI_GITHUB_TOKEN "
                               "(read access to its contents), or let the updater check with git: run `make update` in SirisAI/deploy "
                               "once, which installs it.") from exc
        raise
    return {"version": str(body.get("tag_name", "")).lstrip("v"), "notes": body.get("body") or "", "url": body.get("html_url")}


def _baseline(siris: "SirisAI") -> float | None:
    try:
        from app.evals import tool_choice

        return tool_choice.selection_report(siris)["accuracy"]
    except Exception:  # noqa: BLE001 - no bar is better than no update
        logger.exception("Selection eval for the update baseline failed")
        return None


def request(siris: "SirisAI", version: str, reason: str = "asked", now: datetime | None = None) -> dict[str, Any]:
    """Ask the updater for SirisAI `version`, along with SirisOS's newest when that's newer. `version` can be the
    running one, when only SirisOS has a new release."""
    sirisos = newer_sirisos(siris, now)
    if not is_newer(version) and not (version == __version__ and sirisos):
        raise ValueError(f"{version} isn't newer than the running {__version__}")
    folder = update_dir(siris)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "request.json"
    if path.exists() or (folder / "request.processing.json").exists():
        return {"requested": False, "detail": "An update is already waiting for the updater", **json.loads((path if path.exists() else folder / "request.processing.json").read_text())}
    body = {
        "version": version,
        "from_version": __version__,
        "sirisos_version": sirisos,
        "baseline_selection_accuracy": _baseline(siris) if version != __version__ else None,
        "reason": reason,
        "requested_at": datetime.now(UTC).isoformat(),
    }
    path.write_text(json.dumps(body, indent=2))
    return {"requested": True, **body}


def named(version: str | None, from_version: str | None, sirisos: str | None) -> str:
    """"SirisAI 4.75.0 and SirisOS 12.75.0", or whichever of them it is."""
    parts = [f"SirisAI {version}"] if version and version != from_version else []
    return " and ".join(parts + ([f"SirisOS {sirisos}"] if sirisos else [])) or f"SirisAI {version}"


def _automatic(siris: "SirisAI", version: str, now: datetime | None) -> dict[str, Any]:
    """Tonight's update. `version` is the running one when only SirisOS is newer."""
    sirisos = newer_sirisos(siris, now)
    out: dict[str, Any] = {"latest": named(version, __version__, sirisos) if sirisos else version, "running": __version__, "sirisos": sirisos, "update": True}
    if version == __version__ and not sirisos:
        return {**out, "update": False}
    last = status(siris, now).get("last") or {}
    if last.get("state") in ("rolled_back", "failed") and (last.get("version"), last.get("sirisos_version")) == (version, sirisos):
        return {**out, "requested": False, "detail": "This version was rolled back, so I'm waiting for a newer one"}
    at = siris.settings.update_check_hour_local
    local = (now or datetime.now(UTC)).astimezone(clock.get_zone(siris.settings.timezone))
    if at is not None and not 0 <= local.hour - at < NIGHT_HOURS:  # the server was off or busy then: not in the middle of the day
        return {**out, "requested": False, "detail": "It was missed overnight, so it waits for tonight"}
    kept = backups.list_backups(siris.settings)
    if not kept or (now or datetime.now(UTC)) - datetime.fromisoformat(kept[0]["at"]) > FRESH_BACKUP:
        out["backup"] = backups.make_backup(siris, now)
    return {**out, **request(siris, version, "automatic", now)}


def check(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any]:
    mode = siris.settings.update_mode
    if mode == "off":
        return {"skipped": "SIRISAI_UPDATE_MODE=off"}
    try:
        release = latest_release(siris)
    except Exception:
        if mode != "auto" or not newer_sirisos(siris, now):
            raise
        logger.exception("SirisAI's newest release couldn't be read; updating SirisOS only")
        release = {"version": __version__}
    if mode == "auto":
        return _automatic(siris, release["version"] if is_newer(release["version"]) else __version__, now)
    if not is_newer(release["version"]):
        return {"latest": release["version"], "running": __version__, "update": False}
    siris.attention.raise_item(
        f"update:{release['version']}",
        "suggestion",
        f"SirisAI {release['version']} is out",
        source=SOURCE,
        severity="info",
        body=(release["notes"][:1500] or "A new version is available.") + f"\n\nYou're on {__version__}. Updating rebuilds and restarts SirisAI and SirisOS, and rolls back on its own if they don't come back healthy.",
        link=release.get("url"),
        actions=[action("apply", "Update now", "primary", confirm="Rebuild and restart SirisAI and SirisOS now?"), action("not_now", "Not now")],
        payload={"version": release["version"]},
        reopen=False,
    )
    return {"latest": release["version"], "running": __version__, "update": True, "asked": True}


def status(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any]:
    folder = update_dir(siris)
    out: dict[str, Any] = {"running": __version__, "mode": siris.settings.update_mode, "dir": str(folder)}
    for name, key in (("request.json", "pending"), ("request.processing.json", "processing"), ("status.json", "last")):
        path = folder / name
        if path.exists():
            try:
                out[key] = json.loads(path.read_text())
            except (OSError, json.JSONDecodeError):
                out[key] = {"unreadable": True}
    beat = folder / "heartbeat"
    try:
        seen = datetime.fromisoformat(beat.read_text().strip().replace("Z", "+00:00")) if beat.exists() else None
    except (OSError, ValueError):
        seen = None
    # The updater writes a heartbeat every minute (4.03); none for 5 minutes and it isn't running.
    out["updater_seen"] = seen.isoformat() if seen else None
    out["updater_running"] = bool(seen and (now or datetime.now(UTC)) - seen < timedelta(minutes=5))
    pending = out.get("pending")
    if pending and pending.get("requested_at"):
        waited = (now or datetime.now(UTC)) - datetime.fromisoformat(pending["requested_at"])
        out["updater_missing"] = waited > UNCLAIMED_AFTER
    return out


def report(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any] | None:
    """Say how the last update went, once; and whether the updater is missing."""
    current = status(siris, now)
    if current.get("updater_missing"):
        alerts.raise_alert(
            siris,
            "upkeep:updater-missing",
            "The updater isn't running",
            f"SirisAI asked for {named(current['pending'].get('version'), current['pending'].get('from_version'), current['pending'].get('sirisos_version'))} but nothing has picked it up. On the server, run `make update` (or `make auto-update`) in SirisAI/deploy once to install the updater.",
        )
    last = current.get("last")
    if not last or not last.get("finished_at") or last.get("state") == "running":
        return None
    if siris.state.get(SEEN_KEY) == last["finished_at"]:
        return None
    siris.state.set(SEEN_KEY, last["finished_at"])
    siris.attention.resolve_key("upkeep:updater-missing", "The updater picked the request up")
    state, version = last.get("state"), last.get("version")
    sirisos = last.get("sirisos_version")
    if sirisos:
        version = named(version, last.get("from_version"), sirisos)
    if state == "updated":
        if last.get("version") != last.get("from_version"):  # SirisOS alone says so itself, with What's new on Home
            alerts.raise_alert(siris, f"upkeep:update:{version}", f"Updated to {version}", f"SirisAI {last.get('from_version')} → {last.get('version')}, checked healthy." + (f" {last['detail']}" if last.get("detail") else ""), severity="info")
        siris.outcomes.record("updates", "kept", key=f"update:{version}", source="updater", ref=f"update:{last['finished_at']}")
    elif state == "skipped":
        alerts.raise_alert(siris, f"upkeep:update:{version}", f"Update to {version} skipped", last.get("detail") or "The updater didn't apply it.")
    else:
        detail = last.get("detail") or "no detail"
        tail = (last.get("log_tail") or "")[-1500:]
        alerts.raise_alert(
            siris,
            f"upkeep:update:{version}",
            f"Update to {version} rolled back" if state == "rolled_back" else f"Update to {version} failed",
            f"{detail}. I'm still on {__version__}." + (f"\n\nLast log lines:\n{tail}" if tail else ""),
            severity="urgent" if state != "rolled_back" else "attention",
            push=True,
            issue=True,
        )
        siris.outcomes.record("updates", "undone", key=f"update:{version}", source="updater", detail={"why": detail}, ref=f"update:{last['finished_at']}")
    return last


def _apply(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
    result = request(siris, payload["version"], "approved in the attention feed")
    return result, f"Update to {payload['version']} requested"


def _not_now(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
    return None, "Not now"


register_action(SOURCE, "apply", _apply)
register_action(SOURCE, "not_now", _not_now)
