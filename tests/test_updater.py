"""deploy/updater.sh, run against stand-in git, docker and curl: it applies a
requested update, refuses with local edits, and rolls back when the new
version isn't healthy or its tool-selection eval got worse."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

FAKE_GIT = r"""#!/usr/bin/env bash
echo "git $*" >> "$FAKE_STATE/calls"
args="$*"
case "$args" in
  *"status --porcelain"*) [ -f "$FAKE_STATE/dirty" ] && echo " M app/main.py"; exit 0 ;;
  *"rev-parse HEAD"*) echo "old-sha"; exit 0 ;;
  *"rev-parse -q --verify refs/tags/v"*) [ -f "$FAKE_STATE/no_tag" ] && exit 1; exit 0 ;;
  *SirisOS*"merge -q --ff-only v"*) echo "${args##*--ff-only v}" > "$FAKE_OS/VERSION"; exit 0 ;;
  *SirisOS*"reset -q --hard"*) echo 12.0.0 > "$FAKE_OS/VERSION"; touch "$FAKE_STATE/os_back"; exit 0 ;;
  *"merge -q --ff-only v"*) echo "${args##*--ff-only v}" > "$FAKE_STATE/version"; exit 0 ;;
  *"reset -q --hard"*) cat "$FAKE_STATE/from" > "$FAKE_STATE/version"; touch "$FAKE_STATE/rolled_back"; exit 0 ;;
  *) exit 0 ;;
esac
"""

FAKE_DOCKER = r"""#!/usr/bin/env bash
case "$*" in
  *service=sirisai*working_dir*) cat "$FAKE_STATE/ai_dir" 2>/dev/null; exit 0 ;;
  *service=sirisos*working_dir*) cat "$FAKE_STATE/os_dir" 2>/dev/null; exit 0 ;;
esac
echo "docker $* in $(basename "$PWD")" >> "$FAKE_STATE/calls"
if [ "$2" = "build" ] && [ -f "$FAKE_STATE/build_fails" ] && [ ! -f "$FAKE_STATE/rolled_back" ]; then exit 1; fi
exit 0
"""

FAKE_CURL = r"""#!/usr/bin/env bash
url="${@: -1}"
case "$url" in
  *:8094/health)
    v=$(cat "$FAKE_OS/VERSION")
    [ -f "$FAKE_STATE/os_stuck" ] && [ ! -f "$FAKE_STATE/os_back" ] && v="12.0.0"
    echo "{\"version\": \"$v\"}" ;;
  *:8094/) [ -f "$FAKE_STATE/os_blank" ] && [ ! -f "$FAKE_STATE/os_back" ] && exit 22; exit 0 ;;
  */health) exit 0 ;;
  */siris/settings)
    case "$*" in
      *PUT*) cat > "$FAKE_STATE/setting"; grep -q '"pin": "1234"' "$FAKE_STATE/setting" || exit 22 ;;
      *) echo '{"pin_enabled": true}' ;;
    esac ;;
  */siris/status)
    v=$(cat "$FAKE_STATE/version")
    [ -f "$FAKE_STATE/unhealthy" ] && [ ! -f "$FAKE_STATE/rolled_back" ] && v="still-starting"
    echo "{\"version\": \"$v\"}" ;;
  */siris/evals/run*)
    acc=$(cat "$FAKE_STATE/accuracy" 2>/dev/null || echo 100.0)
    echo "{\"selection\": {\"accuracy\": $acc}}" ;;
esac
"""


FAKE_CRONTAB = r"""#!/usr/bin/env bash
if [ "$1" = "-l" ]; then cat "$FAKE_STATE/crontab" 2>/dev/null; else cat > "$FAKE_STATE/crontab.new" && mv "$FAKE_STATE/crontab.new" "$FAKE_STATE/crontab"; fi
"""


@pytest.fixture
def stage(tmp_path: Path):
    if shutil.which("python3") is None:
        pytest.skip("needs python3")
    deploy = tmp_path / "SirisAI" / "deploy"
    deploy.mkdir(parents=True)
    shutil.copy(ROOT / "deploy" / "updater.sh", deploy / "updater.sh")
    (tmp_path / "SirisAI" / ".git").mkdir()
    (tmp_path / "SirisOS" / ".git").mkdir(parents=True)
    bin_dir, state = tmp_path / "bin", tmp_path / "state"
    bin_dir.mkdir()
    state.mkdir()
    for name, body in (("git", FAKE_GIT), ("docker", FAKE_DOCKER), ("curl", FAKE_CURL), ("crontab", FAKE_CRONTAB)):
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    (state / "version").write_text("1.2")
    (state / "ai_dir").write_text(f"{deploy}\n")
    (tmp_path / "SirisOS" / "VERSION").write_text("12.0.0\n")
    (state / "from").write_text("1.2")
    update_dir = tmp_path / "update"
    update_dir.mkdir()
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "FAKE_STATE": str(state),
        "FAKE_OS": str(tmp_path / "SirisOS"),
        "UPDATE_DIR": str(update_dir),
        "SIRISOS_SRC": str(tmp_path / "SirisOS"),
        # Whole seconds (date +%s): 1 could expire before the first check when
        # the run starts late in a second, rolling back a healthy update.
        "HEALTH_TIMEOUT": "3",
        "HEALTH_POLL": "0.1",
    }

    def run(request: dict | None = None) -> dict | None:
        if request is not None:
            (update_dir / "request.json").write_text(json.dumps({"version": "1.3", "from_version": "1.2", "baseline_selection_accuracy": 90.0, **request}))
        subprocess.run(["bash", str(deploy / "updater.sh"), "once"], env=env, check=True, timeout=30)
        path = update_dir / "status.json"
        return json.loads(path.read_text()) if path.exists() else None

    def command(*args: str, typed: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.run(["bash", str(deploy / "updater.sh"), *args], env=env, input=typed, capture_output=True, text=True, timeout=30)

    run.env, run.command, run.root = env, command, tmp_path  # type: ignore[attr-defined]
    run.state = state  # type: ignore[attr-defined]
    run.update_dir = update_dir  # type: ignore[attr-defined]
    return run


def _calls(stage) -> str:
    return (stage.state / "calls").read_text()


def test_nothing_to_do_without_a_request(stage) -> None:
    assert stage() is None
    calls = (stage.state / "calls").read_text().splitlines() if (stage.state / "calls").exists() else []
    assert all("ls-remote --tags" in c for c in calls)  # only the hourly look at the newest release tag (4.5), read-only
    # Every run leaves a heartbeat (4.03), so SirisAI can tell the updater is installed.
    assert (stage.update_dir / "heartbeat").read_text().strip().endswith("Z")


def test_the_status_says_whether_the_updater_is_running(tmp_path) -> None:
    from datetime import UTC, datetime, timedelta

    from app.core.config import Settings
    from app.core.siris import SirisAI
    from app.upkeep import updates

    siris = SirisAI(settings=Settings(update_dir=str(tmp_path)))
    assert updates.status(siris)["updater_running"] is False
    now = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
    (tmp_path / "heartbeat").write_text((now - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert updates.status(siris, now)["updater_running"] is True
    assert updates.status(siris, now + timedelta(minutes=10))["updater_running"] is False


def test_an_update_is_applied_and_checked(stage) -> None:
    status = stage({})
    assert status["state"] == "updated" and status["version"] == "1.3" and status["from_version"] == "1.2"
    assert "tool selection 100.0%" in status["detail"] and status["finished_at"]
    calls = _calls(stage)
    assert "merge -q --ff-only v1.3" in calls and "pull -q --ff-only" in calls
    assert "docker compose build" in calls and "docker compose up -d" in calls and "reset" not in calls
    assert not (stage.update_dir / "request.json").exists() and not (stage.update_dir / "request.processing.json").exists()
    assert not (stage.update_dir / ".lock").exists()


def test_local_edits_are_never_overwritten(stage) -> None:
    (stage.state / "dirty").touch()
    status = stage({})
    assert status["state"] == "skipped" and "local edits" in status["detail"]
    assert "merge" not in _calls(stage) and "docker" not in _calls(stage)


def test_a_missing_tag_is_skipped(stage) -> None:
    (stage.state / "no_tag").touch()
    assert stage({})["detail"] == "there's no v1.3 tag"


def test_an_unhealthy_new_version_is_rolled_back(stage) -> None:
    (stage.state / "unhealthy").touch()
    status = stage({})
    assert status["state"] == "rolled_back" and "didn't come up healthy" in status["detail"] and "rolled back to 1.2" in status["detail"]
    assert "reset -q --hard old-sha" in _calls(stage)
    assert (stage.state / "version").read_text().strip() == "1.2"


def test_a_failed_build_is_rolled_back(stage) -> None:
    (stage.state / "build_fails").touch()
    assert stage({})["detail"].startswith("the build failed")


def test_worse_tool_selection_is_rolled_back(stage) -> None:
    (stage.state / "accuracy").write_text("80.0")
    status = stage({})
    assert status["state"] == "rolled_back" and "tool selection got worse on 1.3 (90.0% -> 80.0%)" in status["detail"]


def test_no_baseline_skips_the_eval_gate(stage) -> None:
    (stage.state / "accuracy").write_text("10.0")
    assert stage({"baseline_selection_accuracy": None})["state"] == "updated"


OS_ONLY = {"version": "1.2", "sirisos_version": "12.1.0", "baseline_selection_accuracy": None}


def test_sirisos_alone_goes_to_its_own_tag(stage) -> None:
    status = stage(OS_ONLY)
    assert status["state"] == "updated" and status["sirisos_version"] == "12.1.0"
    calls = _calls(stage)
    assert "merge -q --ff-only v12.1.0" in calls and "ff-only v1.2" not in calls and " pull " not in calls


@pytest.mark.parametrize("trouble", ["os_stuck", "os_blank"])  # still the old version, or no page to open
def test_a_sirisos_that_doesnt_start_properly_goes_back(stage, trouble: str) -> None:
    (stage.state / trouble).touch()
    status = stage(OS_ONLY)
    assert status["state"] == "rolled_back" and "SirisOS 12.1.0 didn't come up healthy" in status["detail"]
    assert (stage.state / "os_back").exists()


def test_both_at_once(stage) -> None:
    status = stage({"sirisos_version": "12.1.0"})
    assert status["state"] == "updated" and status["version"] == "1.3" and status["sirisos_version"] == "12.1.0"
    assert _calls(stage).count("docker compose build") == 1


def test_an_update_cut_off_by_a_restart_doesnt_stop_the_next(stage) -> None:
    lock = stage.update_dir / ".lock"
    lock.mkdir()
    (stage.update_dir / "request.processing.json").write_text(json.dumps({"version": "1.3", "from_version": "1.2"}))
    assert stage() is None  # it could still be going
    os.utime(lock, (1, 1))
    assert "stopped partway" in stage()["detail"] and not lock.exists()
    assert stage({})["state"] == "updated"


@pytest.fixture
def apart(stage):
    """Each app from its own folder, as on Brad's server: SirisAI/SirisAI and SirisOS/SirisOS, with nothing in deploy/."""
    (stage.state / "ai_dir").write_text(f"{stage.root / 'SirisAI'}\n")
    (stage.state / "os_dir").write_text(f"{stage.root / 'SirisOS'}\n")
    del stage.env["SIRISOS_SRC"], stage.env["UPDATE_DIR"]
    stage.update_dir = stage.root / "SirisAI" / "data" / "update"
    stage.update_dir.mkdir(parents=True)

    def ask(**request) -> dict:
        (stage.update_dir / "request.json").write_text(json.dumps({"version": "1.3", "from_version": "1.2", **request}))
        done = stage.command("once")
        assert done.returncode == 0, done.stderr
        return json.loads((stage.update_dir / "status.json").read_text())

    stage.ask = ask
    return stage


def _built(stage) -> list[str]:
    return [c for c in _calls(stage).splitlines() if c.startswith("docker compose")]


def test_apps_in_their_own_folders_are_rebuilt_there(apart) -> None:
    assert apart.ask(sirisos_version="12.1.0")["state"] == "updated"
    assert _built(apart) == ["docker compose build in SirisAI", "docker compose up -d in SirisAI", "docker compose build in SirisOS", "docker compose up -d in SirisOS"]


def test_only_the_app_with_a_new_version_is_rebuilt(apart) -> None:
    assert apart.ask(version="1.2", sirisos_version="12.1.0")["state"] == "updated"
    assert _built(apart) == ["docker compose build in SirisOS", "docker compose up -d in SirisOS"]


def test_one_going_wrong_in_its_own_folder_puts_both_back(apart) -> None:
    (apart.state / "os_stuck").touch()
    assert apart.ask(sirisos_version="12.1.0")["state"] == "rolled_back"
    assert (apart.state / "rolled_back").exists() and (apart.state / "os_back").exists()
    assert _built(apart).count("docker compose build in SirisAI") == 2


def test_updating_by_hand_uses_the_same_folders_and_installs_the_updater(apart) -> None:
    done = apart.command("update")
    assert done.returncode == 0, done.stderr
    assert len(_built(apart)) == 4 and not any("in deploy" in c for c in _built(apart))
    cron = (apart.state / "crontab").read_text()
    apart.command("install")
    assert cron.count("# siris-updater") == 1 and (apart.state / "crontab").read_text() == cron


def test_turning_it_on_asks_for_the_pin(apart) -> None:
    assert apart.command("auto", typed="0000\n").returncode == 1
    done = apart.command("auto", typed="1234\n")
    assert done.returncode == 0, done.stderr
    assert json.loads((apart.state / "setting").read_text())["changes"] == {"update_mode": "auto"}


def test_it_refuses_when_sirisai_runs_from_another_checkout(apart) -> None:
    (apart.state / "ai_dir").write_text("/somewhere/else\n")
    done = apart.command("once")
    assert done.returncode == 1 and "/somewhere/else" in done.stderr
    assert not (apart.update_dir / "heartbeat").exists()
