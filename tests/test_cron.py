"""Tests for the cron overview feature (app/cron/client.py,
app/plugins/builtin/cron.py, GET /siris/cron_jobs)."""

import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.siris import SirisAI, get_siris
from app.cron.client import CronHost, CronHostError, CronHostsClient, parse_cron_hosts
from app.plugins.base import ToolPermission


# -- parse_cron_hosts


def test_parse_cron_hosts_basic() -> None:
    hosts = parse_cron_hosts("brad@192.168.0.127,root@192.168.0.83")
    assert hosts == [
        CronHost(user="brad", host="192.168.0.127", port=22),
        CronHost(user="root", host="192.168.0.83", port=22),
    ]


def test_parse_cron_hosts_with_port_and_blank_entries() -> None:
    hosts = parse_cron_hosts(" brad@192.168.0.127:2222 , , root@192.168.0.83,")
    assert hosts == [
        CronHost(user="brad", host="192.168.0.127", port=2222),
        CronHost(user="root", host="192.168.0.83", port=22),
    ]


def test_parse_cron_hosts_empty_spec_returns_empty_list() -> None:
    assert parse_cron_hosts("") == []


def test_cron_host_label() -> None:
    assert CronHost(user="root", host="192.168.0.83").label == "root@192.168.0.83"


# -- CronHostsClient.list_jobs


class _FakeCompletedProcess:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


_TEST_CRONTAB = """# a comment, not a job
0 3 * * * /usr/bin/backup.sh --full
*/15 * * * * /usr/local/bin/check_temp.sh
#0 4 * * 0 /usr/bin/old_disabled_job.sh
30 2 * * 1 /home/pi/scripts/rotate_logs.sh
@reboot /usr/local/bin/on_boot.sh
PATH=/usr/bin:/bin
"""


def test_list_jobs_parses_schedule_command_and_enabled_state() -> None:
    host = CronHost(user="root", host="pi.local")
    client = CronHostsClient([host])
    with patch("app.cron.client.subprocess.run", return_value=_FakeCompletedProcess(stdout=_TEST_CRONTAB)):
        jobs = client.list_jobs()

    by_command = {j["command"]: j for j in jobs}
    assert by_command["/usr/bin/backup.sh --full"]["schedule"] == "0 3 * * *"
    assert by_command["/usr/bin/backup.sh --full"]["enabled"] is True
    assert by_command["/usr/local/bin/check_temp.sh"]["enabled"] is True
    assert by_command["/usr/bin/old_disabled_job.sh"]["enabled"] is False
    assert by_command["/usr/bin/old_disabled_job.sh"]["schedule"] == "0 4 * * 0"
    assert by_command["/usr/local/bin/on_boot.sh"]["schedule"] == "@reboot"
    assert all(j["host"] == "root@pi.local" for j in jobs)
    # The plain comment and the bare PATH= line aren't schedule-shaped --
    # neither should be reported as a job.
    assert "PATH=/usr/bin:/bin" not in [j["command"] for j in jobs]
    assert len(jobs) == 5


def test_list_jobs_skips_no_crontab_silently() -> None:
    host = CronHost(user="nocrontabuser", host="pi.local")
    client = CronHostsClient([host])
    with patch(
        "app.cron.client.subprocess.run",
        return_value=_FakeCompletedProcess(returncode=1, stderr="no crontab for nocrontabuser"),
    ):
        jobs = client.list_jobs()
    assert jobs == []


def test_list_jobs_reports_unreachable_host_without_failing_others() -> None:
    import subprocess

    good_host = CronHost(user="root", host="pi-good")
    bad_host = CronHost(user="root", host="pi-unreachable")
    client = CronHostsClient([bad_host, good_host])

    def fake_run(args, **kwargs):
        if "pi-unreachable" in args[-2]:
            raise subprocess.TimeoutExpired(cmd=args, timeout=10)
        return _FakeCompletedProcess(stdout="0 3 * * * /bin/true\n")

    with patch("app.cron.client.subprocess.run", side_effect=fake_run):
        jobs = client.list_jobs()

    errored = [j for j in jobs if "error" in j]
    ok = [j for j in jobs if "error" not in j]
    assert len(errored) == 1
    assert errored[0]["host"] == "root@pi-unreachable"
    assert len(ok) == 1
    assert ok[0]["host"] == "root@pi-good"


# -- CronHostsClient.set_job_enabled


def test_set_job_enabled_disables_a_matching_line() -> None:
    host = CronHost(user="root", host="pi.local")
    client = CronHostsClient([host])
    calls = []

    def fake_run(args, input=None, **kwargs):
        calls.append((args, input))
        if input is None:
            return _FakeCompletedProcess(stdout="0 3 * * * /usr/bin/backup.sh --full\n")
        return _FakeCompletedProcess(stdout="")

    with patch("app.cron.client.subprocess.run", side_effect=fake_run):
        result = client.set_job_enabled("root@pi.local", "0 3 * * * /usr/bin/backup.sh --full", enabled=False)

    assert result == {"host": "root@pi.local", "line": "0 3 * * * /usr/bin/backup.sh --full", "enabled": False}
    # Second call is the write (`crontab -` with piped input); confirm the
    # line was actually commented out in what got piped back.
    write_input = calls[1][1]
    assert write_input == "# 0 3 * * * /usr/bin/backup.sh --full\n"


def test_set_job_enabled_reenables_a_disabled_line() -> None:
    host = CronHost(user="root", host="pi.local")
    client = CronHostsClient([host])

    def fake_run(args, input=None, **kwargs):
        if input is None:
            return _FakeCompletedProcess(stdout="# 0 4 * * 0 /usr/bin/old_disabled_job.sh\n")
        return _FakeCompletedProcess(stdout="")

    with patch("app.cron.client.subprocess.run", side_effect=fake_run) as mock_run:
        client.set_job_enabled("root@pi.local", "0 4 * * 0 /usr/bin/old_disabled_job.sh", enabled=True)

    write_input = mock_run.call_args_list[1].kwargs["input"]
    assert write_input == "0 4 * * 0 /usr/bin/old_disabled_job.sh\n"


def test_set_job_enabled_raises_for_no_matching_line() -> None:
    host = CronHost(user="root", host="pi.local")
    client = CronHostsClient([host])
    with patch("app.cron.client.subprocess.run", return_value=_FakeCompletedProcess(stdout="0 3 * * * /bin/true\n")):
        try:
            client.set_job_enabled("root@pi.local", "5 5 * * * /bin/nonexistent", enabled=False)
            raise AssertionError("expected ValueError")
        except ValueError:
            pass


def test_set_job_enabled_raises_for_unknown_host() -> None:
    client = CronHostsClient([CronHost(user="root", host="pi.local")])
    try:
        client.set_job_enabled("root@some-other-host", "0 3 * * * /bin/true", enabled=False)
        raise AssertionError("expected ValueError")
    except ValueError:
        pass


def test_run_raises_cron_host_error_on_nonzero_exit() -> None:
    host = CronHost(user="root", host="pi.local")
    client = CronHostsClient([host])
    with patch(
        "app.cron.client.subprocess.run",
        return_value=_FakeCompletedProcess(returncode=255, stderr="Permission denied (publickey)."),
    ):
        try:
            client.list_jobs()
        except CronHostError:
            raise AssertionError("list_jobs should swallow per-host errors, not raise") from None


# -- Tool registration and permission tiers


def test_cron_tools_not_registered_without_cron_hosts() -> None:
    siris = SirisAI(settings=Settings())
    names = {tool.name for tool in siris.tools.list()}
    assert not names & {"cron_list_jobs", "cron_set_job_enabled"}
    assert siris.cron_client is None


def test_cron_tools_registered_with_expected_permissions_when_cron_hosts_configured() -> None:
    siris = SirisAI(settings=Settings(cron_hosts="root@192.168.0.83"))
    list_tool = siris.tools.get("cron_list_jobs")
    set_tool = siris.tools.get("cron_set_job_enabled")
    assert list_tool is not None and list_tool.permission is ToolPermission.READ
    assert set_tool is not None and set_tool.permission is ToolPermission.CONFIRM_REQUIRED
    assert siris.cron_client is not None


def test_cron_tools_categorized_under_cron() -> None:
    siris = SirisAI(settings=Settings(cron_hosts="root@192.168.0.83"))
    categories = siris.capabilities()
    assert "cron_list_jobs" in categories.get("cron", [])
    assert "cron_set_job_enabled" in categories.get("cron", [])


# -- GET /siris/cron_jobs


def test_list_cron_jobs_route_returns_empty_list_without_cron_hosts_configured(client: TestClient) -> None:
    # The shared `client` fixture's app never has SIRISAI_CRON_HOSTS set
    # (see conftest.py) -- same "empty = feature not engaged" convention
    # as MetricsDashboardResponse.power_draw.
    response = client.get("/siris/cron_jobs")
    assert response.status_code == 200
    assert response.json() == []


def test_list_cron_jobs_route_reflects_the_configured_cron_client() -> None:
    siris = SirisAI(settings=Settings(cron_hosts="root@pi.local"))
    with patch("app.cron.client.subprocess.run", return_value=_FakeCompletedProcess(stdout="0 3 * * * /bin/true\n")):
        jobs = siris.cron_client.list_jobs()
    assert jobs == [
        {"host": "root@pi.local", "schedule": "0 3 * * *", "command": "/bin/true", "line": "0 3 * * * /bin/true", "enabled": True, "name": ""}
    ]


def test_missing_ssh_binary_is_reported_per_host_not_raised() -> None:
    """Found live: a container with no `ssh` made GET /siris/cron_jobs 500
    instead of showing each host's error in the tab."""
    client = CronHostsClient(
        [CronHost(user="brad", host="192.168.0.127"), CronHost(user="root", host="192.168.0.83")],
        ssh_binary="/nonexistent/ssh",
    )

    jobs = client.list_jobs()

    assert [j["host"] for j in jobs] == ["brad@192.168.0.127", "root@192.168.0.83"]
    assert all("isn't installed" in j["error"] for j in jobs)


# -- the overview, schedules in words, adding servers (5.73) -------------------------------


def test_schedules_in_words_and_their_next_run() -> None:
    from datetime import UTC, datetime

    from app.cron.schedule import describe, next_run

    assert describe("0 3 * * *") == "Every day at 03:00"
    assert describe("*/5 * * * *") == "Every 5 minutes"
    assert describe("30 2 * * 1") == "Every Monday at 02:30"
    assert describe("0 8 * * 1-5") == "Every weekday at 08:00"
    assert describe("0 22 * * 6,0") == "Weekends at 22:00"
    assert describe("0 0 1 * *") == "On the 1st of every month at 00:00"
    assert describe("@reboot") == "When the server starts"
    assert describe("0 9 * 1,7 *") == "Every day in January and July at 09:00"
    now = datetime(2026, 11, 11, 1, 0, tzinfo=UTC)  # 12:00 in +11:00
    assert next_run("0 3 * * *", now, 660).isoformat() == "2026-11-12T03:00:00+11:00"
    assert next_run("30 2 * * 1", now).isoformat() == "2026-11-16T02:30:00+00:00"
    assert next_run("@reboot", now) is None and next_run("nonsense", now) is None


OVERVIEW_OUTPUT = """##info
nas
+1100
up 3 days, 2 hours
##user
# backup
0 3 * * * /usr/bin/backup.sh --full
# 0 4 * * 0 /usr/bin/old.sh
##file /etc/crontab
SHELL=/bin/sh
17 *\t* * *\troot\tcd / && run-parts --report /etc/cron.hourly
##file /etc/cron.d/certbot
0 */12 * * * root certbot -q renew
##log
2026-11-11T03:00:01+11:00 nas CRON[123]: (brad) CMD (/usr/bin/backup.sh --full)
2026-11-10T03:00:01+11:00 nas CRON[99]: (brad) CMD (/usr/bin/backup.sh --full)
2026-11-11T11:17:01+11:00 nas CRON[5]: (root) CMD (cd / && run-parts --report /etc/cron.hourly)
"""


def test_the_overview_has_every_job_with_details() -> None:
    from datetime import UTC, datetime

    from app.cron.client import overview

    client = CronHostsClient([CronHost(user="brad", host="nas"), CronHost(user="pi", host="pi.local")])

    def fake_run(args, **kwargs):  # type: ignore[no-untyped-def]
        if "pi@pi.local" in args:
            return _FakeCompletedProcess(returncode=255, stderr="No route to host")
        return _FakeCompletedProcess(stdout=OVERVIEW_OUTPUT)

    with patch("app.cron.client.subprocess.run", side_effect=fake_run):
        hosts = overview(client, datetime(2026, 11, 11, 1, 0, tzinfo=UTC))
    nas, pi = hosts
    assert (nas["hostname"], nas["utc_offset"], nas["uptime"], nas["log_available"]) == ("nas", "+1100", "up 3 days, 2 hours", True)
    jobs = {j["command"]: j for j in nas["jobs"]}
    backup = jobs["/usr/bin/backup.sh --full"]
    assert backup["description"] == "Every day at 03:00" and backup["editable"] and backup["run_as"] == "brad"
    assert backup["next_run"] == "2026-11-12T03:00:00+11:00" and backup["last_run"] == "2026-11-11T03:00:01+11:00"
    assert jobs["/usr/bin/old.sh"]["enabled"] is False and jobs["/usr/bin/old.sh"]["next_run"] is None
    hourly = jobs["cd / && run-parts --report /etc/cron.hourly"]
    assert (hourly["source"], hourly["run_as"], hourly["editable"]) == ("/etc/crontab", "root", False)
    assert hourly["last_run"] == "2026-11-11T11:17:01+11:00"
    assert jobs["certbot -q renew"]["source"] == "/etc/cron.d/certbot" and jobs["certbot -q renew"]["last_run"] is None
    assert len(nas["jobs"]) == 4  # the SHELL= line and comments aren't jobs
    assert pi["reachable"] is False and "No route to host" in pi["error"]


def test_servers_can_be_added_and_removed(client: TestClient, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from app.core import settings_overrides

    siris = get_siris()
    monkeypatch.setattr(settings_overrides, "path", lambda: Path(tempfile.mkdtemp()) / "settings.json")
    monkeypatch.setattr(siris.settings, "cron_hosts", "")
    before = (siris.cron_client, siris.tools._tools.get("cron_list_jobs"), siris.tools._tools.get("cron_set_job_enabled"))
    try:
        assert client.post("/siris/cron_jobs/hosts", json={"target": "not a host"}).status_code == 422
        with patch("app.cron.client.subprocess.run", return_value=_FakeCompletedProcess(returncode=255, stderr="brad@10.0.0.9: Permission denied (publickey).")):
            refused = client.post("/siris/cron_jobs/hosts", json={"target": "brad@10.0.0.9"})
        assert refused.status_code == 502 and "doesn't accept SirisAI's" in refused.json()["detail"]
        assert siris.settings.cron_hosts == ""
        with patch("app.cron.client.subprocess.run", return_value=_FakeCompletedProcess(stdout="nas\n3\n")):
            added = client.post("/siris/cron_jobs/hosts", json={"target": "brad@10.0.0.9:2222"})
        assert added.status_code == 200 and added.json()["hostname"] == "nas"
        assert siris.settings.cron_hosts == "brad@10.0.0.9:2222" and siris.cron_client.hosts[0].port == 2222
        assert siris.tools.get("cron_list_jobs") is not None
        assert client.post("/siris/cron_jobs/hosts", json={"target": "brad@10.0.0.9"}).status_code == 422  # already there
        assert client.delete("/siris/cron_jobs/hosts/brad@10.0.0.9").json()["hosts"] == []
        assert siris.cron_client is None and client.get("/siris/cron_jobs/overview").json()["hosts"] == []
        assert client.delete("/siris/cron_jobs/hosts/brad@10.0.0.9").status_code == 404
    finally:
        siris.cron_client = before[0]
        for name, tool in (("cron_list_jobs", before[1]), ("cron_set_job_enabled", before[2])):
            if tool is None:
                siris.tools._tools.pop(name, None)
            else:
                siris.tools._tools[name] = tool


# -- 6.38: editing, watching, missed and failed runs, the cache, reusing SSH --------------


class _FakeCrontab:
    """A stand-in `ssh` for one host's crontab: `crontab -l` and `crontab -`."""

    def __init__(self, content: str = "") -> None:
        self.content = content
        self.calls: list[list[str]] = []

    def __call__(self, args, input=None, **kwargs):  # type: ignore[no-untyped-def]
        self.calls.append(args)
        if args[-1] == "crontab -":
            self.content = input
            return _FakeCompletedProcess()
        if args[-1] == "crontab -l":
            if not self.content:
                return _FakeCompletedProcess(returncode=1, stderr="no crontab for brad")
            return _FakeCompletedProcess(stdout=self.content)
        return _FakeCompletedProcess()


def test_jobs_can_be_added_changed_watched_and_deleted() -> None:
    from app.cron.client import unwrap, wrap

    client = CronHostsClient([CronHost(user="brad", host="nas")])
    fake = _FakeCrontab()
    with patch("app.cron.client.subprocess.run", side_effect=fake):
        client.add_job("brad@nas", "0 3 * * *", "/usr/bin/backup.sh", comment="nightly backup")
        assert fake.content == "# nightly backup\n0 3 * * * /usr/bin/backup.sh\n"
        with pytest.raises(ValueError, match="already there"):
            client.add_job("brad@nas", "0  3 * * *", "/usr/bin/backup.sh")
        with pytest.raises(ValueError, match="isn't a cron schedule"):
            client.add_job("brad@nas", "every day", "/bin/true")
        with pytest.raises(ValueError, match="%"):
            client.add_job("brad@nas", "@daily", "date +%F")
        client.change_job("brad@nas", "0 3 * * * /usr/bin/backup.sh", schedule="30 4 * * 1")
        assert "30 4 * * 1 /usr/bin/backup.sh" in fake.content
        client.set_watched("brad@nas", "30 4 * * 1 /usr/bin/backup.sh", True)
        watched = fake.content.splitlines()[-1]
        assert watched == "30 4 * * 1 " + wrap("/usr/bin/backup.sh") and unwrap(watched[11:])[0] == "/usr/bin/backup.sh"
        client.set_watched("brad@nas", watched, False)
        assert fake.content.splitlines()[-1] == "30 4 * * 1 /usr/bin/backup.sh"
        client.delete_job("brad@nas", "30 4 * * 1 /usr/bin/backup.sh")
        assert fake.content.strip() == ""  # 4.59: its name went with it
        with pytest.raises(ValueError, match="No matching"):
            client.delete_job("brad@nas", "30 4 * * 1 /usr/bin/backup.sh")


def test_the_edit_tool_says_when_it_runs() -> None:
    siris = SirisAI(settings=Settings(cron_hosts="brad@nas"))
    fake = _FakeCrontab("0 3 * * * /bin/true\n")
    with patch("app.cron.client.subprocess.run", side_effect=fake):
        out = siris.run_tool("cron_edit_job", {"action": "add", "host": "brad@nas", "schedule": "0 8 * * 1-5", "command": "/bin/report"}, confirmed=True)
    assert out["summary"] == "Added on brad@nas: every weekday at 08:00." and out["next_run_utc"]
    assert siris.tools.get("cron_edit_job").permission is ToolPermission.CONFIRM_REQUIRED
    assert siris.tools.get("cron_watch_job").permission is ToolPermission.CONFIRM_REQUIRED


def test_previous_runs_and_valid_schedules() -> None:
    from datetime import UTC, datetime

    from app.cron.schedule import prev_run, valid

    at = datetime(2026, 11, 11, 1, 0, tzinfo=UTC)  # 12:00 +11:00
    assert prev_run("0 3 * * *", at, 660).isoformat() == "2026-11-11T03:00:00+11:00"
    assert prev_run("30 2 * * 1", at).isoformat() == "2026-11-09T02:30:00+00:00"
    assert prev_run("@reboot", at) is None
    assert valid("0 3 * * *") and valid("@daily") and valid("@reboot") and not valid("0 3 * *") and not valid("61 * * * *")


def _host(jobs: list[dict], log_since: str | None = "2026-11-08T00:00:00+11:00") -> dict:
    return {"host": "brad@nas", "reachable": True, "utc_offset": "+1100", "log_since": log_since, "jobs": jobs}


def _job(schedule: str, command: str, **extra) -> dict:  # type: ignore[no-untyped-def]
    from app.cron.schedule import describe

    return {"schedule": schedule, "command": command, "line": f"{schedule} {command}", "enabled": True, "inner": command,
            "description": describe(schedule), "run_as": "brad", "source": "crontab", "last_run": None, "watched": False,
            "last_exit": None, **extra}


def test_missed_and_failed_runs_are_found() -> None:
    from datetime import UTC, datetime

    from app.cron.watch import problems

    now = datetime(2026, 11, 11, 1, 0, tzinfo=UTC)  # 12:00 in +11:00
    hosts = [_host([
        _job("0 3 * * *", "/usr/bin/backup.sh", last_run="2026-11-10T03:00:01+11:00"),  # missed today's 03:00
        _job("0 4 * * *", "/usr/bin/ok.sh", last_run="2026-11-11T04:00:01+11:00"),
        _job("*/5 * * * *", "/usr/bin/often.sh"),  # too frequent to judge
        _job("0 5 * * *", "/usr/bin/off.sh", enabled=False),
        _job("0 6 * * *", "/usr/bin/flaky.sh", last_run="2026-11-11T06:00:01+11:00", watched=True, last_exit=2,
             last_exit_at="2026-11-11T06:00:09+11:00"),
    ])]
    found = {p["title"]: p for p in problems(hosts, now)}
    assert set(found) == {"/usr/bin/backup.sh on brad@nas didn't run at Wed 03:00", "/usr/bin/flaky.sh on brad@nas failed (exit 2)"}
    assert "it last ran Tue 10 Nov 03:00" in found["/usr/bin/backup.sh on brad@nas didn't run at Wed 03:00"]["body"]
    # A log that starts after the run (rotated, or unreadable) can't say it was missed.
    assert problems([_host([_job("0 3 * * *", "/usr/bin/backup.sh")], log_since="2026-11-11T05:00:00+11:00")], now) == []
    assert problems([_host([_job("0 3 * * *", "/usr/bin/backup.sh")], log_since=None)], now) == []


def test_the_overview_reads_exit_codes_and_is_kept(client: TestClient, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from datetime import UTC, datetime

    from app.cron import watch
    from app.cron.client import overview_for, wrap

    out = OVERVIEW_OUTPUT.replace("0 3 * * * /usr/bin/backup.sh --full", "0 3 * * * " + wrap("/usr/bin/backup.sh --full")) + (
        "2026-11-11T03:00:09+11:00 nas siris-cron[44]: job=" + wrap("/usr/bin/backup.sh --full").split("job=")[1][:8] + " exit=1\n")
    host = overview_for(CronHost(user="brad", host="nas"), out, datetime(2026, 11, 11, 1, 0, tzinfo=UTC))
    backup = next(j for j in host["jobs"] if j["inner"] == "/usr/bin/backup.sh --full")
    assert backup["watched"] and backup["last_exit"] == 1 and host["log_since"] == "2026-11-10T03:00:01+11:00"

    siris = get_siris()
    monkeypatch.setattr(siris, "cron_client", CronHostsClient([CronHost(user="brad", host="nas")]))
    with patch("app.cron.client.subprocess.run", return_value=_FakeCompletedProcess(stdout=out)):
        fresh = client.get("/siris/cron_jobs/overview").json()
    kept = client.get("/siris/cron_jobs/overview?cached=true").json()
    assert kept["cached"] and kept["hosts"] == fresh["hosts"] and kept["at"]
    assert watch.cached(siris)["hosts"][0]["host"] == "brad@nas"


def test_servers_are_asked_together_in_order() -> None:
    import threading
    import time as _time

    from app.cron.client import overview

    client = CronHostsClient([CronHost(user="a", host="one"), CronHost(user="b", host="two"), CronHost(user="c", host="three")])
    seen: set[str] = set()

    def slow(args, **kwargs):  # type: ignore[no-untyped-def]
        seen.add(threading.current_thread().name)
        _time.sleep(0.2)
        return _FakeCompletedProcess(stdout="##info\nh\n+0000\nup\n##user\n")

    start = _time.monotonic()
    with patch("app.cron.client.subprocess.run", side_effect=slow):
        hosts = overview(client)
    assert [h["host"] for h in hosts] == ["a@one", "b@two", "c@three"]
    assert _time.monotonic() - start < 0.5 and len(seen) > 1


def test_ssh_connections_are_reused_when_on(tmp_path: Path) -> None:
    import stat

    from app.ssh import reuse
    from app.ssh.client import SshClient, parse_ssh_hosts

    log = tmp_path / "calls"
    fake = tmp_path / "ssh"
    fake.write_text(f'#!/bin/sh\necho "$*" >> {log}\ncase "$*" in *"-O check"*) exit 255;; esac\necho ok\n')
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    reuse.forget()
    os_env = {"SIRISAI_SSH_CONTROL_DIR": str(tmp_path / "cm")}
    with patch.dict("os.environ", os_env):
        client = SshClient(parse_ssh_hosts("nas=brad@10.0.0.2"), ssh_binary=str(fake), reuse_seconds=120)
        client.run("nas", "uptime")
        client.run("nas", "uptime")
    calls = log.read_text().splitlines()
    assert "-O check" in calls[0] and "ControlMaster=yes" in calls[1] and "ControlPersist=120" in calls[1] and "-f -N" in calls[1]
    assert all("ControlMaster=no" in c and c.endswith("uptime") for c in calls[2:]) and len(calls) == 4  # checked once
    assert reuse.options(0) == []
    reuse.forget()


# -- 4.59: the SirisOS cron screen: names, advice, previews and one edit route --------------

BRADS = """# Siris Second Brain: pull new/edited notes from the old vaults (hourly)
17 * * * * sh "$HOME/sync.sh"
# Weekly reboot, Sunday midnight, by hand
0 0 * * 0 /sbin/shutdown -r now
# Backups
0 1 * * * /bin/a
0 2 * * * /bin/b
"""


def test_comments_are_names_not_switched_off_jobs() -> None:
    from app.cron.client import _parse_crontab

    jobs = _parse_crontab("brad@nas", BRADS)
    assert [(j["command"], j["enabled"]) for j in jobs] == [('sh "$HOME/sync.sh"', True), ("/sbin/shutdown -r now", True), ("/bin/a", True), ("/bin/b", True)]
    assert [j["name"] for j in jobs] == ["Siris Second Brain: pull new/edited notes from the old vaults (hourly)",
                                         "Weekly reboot, Sunday midnight, by hand", "Backups", ""]


def test_names_change_and_go_with_their_job_but_a_group_heading_stays() -> None:
    client = CronHostsClient([CronHost(user="brad", host="nas")])
    fake = _FakeCrontab(BRADS)
    with patch("app.cron.client.subprocess.run", side_effect=fake):
        client.change_job("brad@nas", "0 0 * * 0 /sbin/shutdown -r now", comment="Reboot")
        assert "\n# Reboot\n0 0 * * 0 /sbin/shutdown -r now\n" in fake.content and "by hand" not in fake.content
        client.change_job("brad@nas", "0 1 * * * /bin/a", schedule="0 4 * * *", comment="A")
        assert fake.content.endswith("# Backups\n# A\n0 4 * * * /bin/a\n0 2 * * * /bin/b\n")
        client.delete_job("brad@nas", "0 4 * * * /bin/a")  # more jobs follow: comments stay
        client.delete_job("brad@nas", "0 0 * * 0 /sbin/shutdown -r now")
        assert "Reboot" not in fake.content and "# Backups" in fake.content
        with pytest.raises(ValueError, match="already there"):
            client.change_job("brad@nas", "0 2 * * * /bin/b", schedule="17 * * * *", command='sh "$HOME/sync.sh"')
        with pytest.raises(ValueError, match="reads like a cron job"):
            client.change_job("brad@nas", "0 2 * * * /bin/b", comment="0 3 * * * x")


def test_a_watched_job_stays_watched_and_an_old_percent_doesnt_block_a_new_time() -> None:
    from app.cron.client import wrap

    client = CronHostsClient([CronHost(user="brad", host="nas")])
    fake = _FakeCrontab("0 1 * * * mail x%hello\n")
    with patch("app.cron.client.subprocess.run", side_effect=fake):
        client.add_job("brad@nas", "0 3 * * *", "/bin/x", "X", watch=True)
        client.change_job("brad@nas", "0 3 * * * " + wrap("/bin/x"), command="/bin/y")
        assert fake.content.splitlines()[-1] == "0 3 * * * " + wrap("/bin/y")
        client.change_job("brad@nas", "0 1 * * * mail x%hello", schedule="5  1 * * *")
        assert fake.content.splitlines()[0] == "5 1 * * * mail x%hello"
        with pytest.raises(ValueError, match="isn't a cron schedule"):
            client.change_job("brad@nas", "5 1 * * * mail x%hello", schedule="soon")
        with pytest.raises(ValueError, match="%"):
            client.add_job("brad@nas", "@daily", "date +\\%F %H")  # one escaped, one not


def test_advice_says_what_would_stop_it() -> None:
    from app.cron.client import advice, wrap

    assert "needs root" in advice("/sbin/shutdown -r now", "brad")[0] and advice("/sbin/shutdown -r now", "root") == []
    assert "needs root" in advice(wrap("cd /x && apt-get upgrade -y"), "brad")[0]
    assert advice("systemctl --user restart x", "brad") == advice("sudo -n reboot-helper", "brad") == []
    assert "password" in advice("sudo /bin/x", "brad")[0]
    assert "%" in advice("date +%F", "brad")[0] and advice("date +\\%F", "brad") == []
    assert "whole path" in advice("./x.sh", "brad")[0]


def test_preview_and_edit_routes(client: TestClient, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from app.core import guest

    siris = get_siris()
    ok = client.post("/siris/cron_jobs/preview", json={"schedule": "0 3 * * *", "command": "reboot", "host": "brad@nas"}).json()
    assert ok["valid"] and ok["description"] == "Every day at 03:00" and len(ok["next_runs"]) == 3 and "root" in ok["advice"][0]
    assert client.post("/siris/cron_jobs/preview", json={"schedule": "0 3 * *"}).json()["valid"] is False
    assert "never" in client.post("/siris/cron_jobs/preview", json={"schedule": "0 0 31 2 *"}).json()["error"]
    assert client.post("/siris/cron_jobs/preview", json={"schedule": "@reboot"}).json()["valid"] is True

    def edit(**body):  # type: ignore[no-untyped-def]
        return client.post("/siris/cron_jobs/edit", json={"host": "brad@nas", **body})

    monkeypatch.setattr(siris, "cron_client", None)
    assert edit(action="delete", line="x").status_code == 409
    monkeypatch.setattr(siris, "cron_client", CronHostsClient([CronHost(user="brad", host="nas")]))
    fake = _FakeCrontab("0 1 * * * /bin/a\n")
    with patch("app.cron.client.subprocess.run", side_effect=fake):
        made = edit(action="add", schedule="0 3 * * *", command="/bin/b", name="Bee", watch=False)
        assert made.status_code == 200 and fake.content == "0 1 * * * /bin/a\n# Bee\n0 3 * * * /bin/b\n"
        line = made.json()["line"]
        assert edit(action="disable", line=line).json()["enabled"] is False and "# 0 3 * * * /bin/b" in fake.content
        assert edit(action="enable", line=line).status_code == 200
        assert "siris-cron" in edit(action="watch", line=line).json()["line"]
        before = fake.content
        assert edit(action="change", line="9 9 * * * /gone", schedule="@daily").status_code == 422
        assert edit(action="add", schedule="0 3 * * *", command="/bin/x\n* * * * * /bin/evil").status_code == 422
        assert edit(action="change", line="0 1 * * * /bin/a", name="x\n* * * * * /bin/evil").status_code == 422
        assert edit(action="change", line="", schedule="@daily").status_code == 422 and fake.content == before
        assert edit(action="add", host="root@elsewhere", schedule="@daily", command="/bin/x").status_code == 422
        monkeypatch.setattr(guest, "is_on", lambda s: True)
        assert edit(action="delete", line="0 1 * * * /bin/a").status_code == 403 and fake.content == before
    monkeypatch.undo()
    monkeypatch.setattr(siris, "cron_client", CronHostsClient([CronHost(user="brad", host="nas")]))
    with patch("app.cron.client.subprocess.run", return_value=_FakeCompletedProcess(returncode=255, stderr="No route to host")):
        assert edit(action="delete", line="0 1 * * * /bin/a").status_code == 502


HERMES_JSON = """{
  "jobs": [
    {"id": "a1b2c3", "name": "Morning digest", "prompt": "Summarise my inbox",
     "schedule": {"kind": "cron", "expr": "0 7 * * *", "display": "0 7 * * *"}, "schedule_display": "0 7 * * *",
     "enabled": true, "state": "scheduled", "next_run_at": "2026-12-22T07:00:00+11:00",
     "last_run_at": "2026-12-21T07:00:02+11:00", "last_status": "error", "last_error": "model timed out"},
    {"id": "d4e5f6", "name": "", "prompt": "Check the backups finished",
     "schedule": {"kind": "interval", "minutes": 60, "display": "every 60m"}, "schedule_display": "every 60m",
     "enabled": true, "state": "paused", "paused_at": "2026-12-20T10:00:00+11:00"}
  ]
}"""


def test_hermes_jobs_and_system_access_show_in_the_overview() -> None:
    from datetime import UTC, datetime

    from app.cron.client import overview_for
    from app.cron.watch import problems

    out = OVERVIEW_OUTPUT.replace("##log\n", "##access\nsudo\n##hermes /home/brad/.hermes/cron/jobs.json\n" + HERMES_JSON
                                  + "\n##hermes /home/brad/.hermes/profiles/work/cron/jobs.json\n{\"jobs\": []}\n##log\n")
    host = overview_for(CronHost(user="brad", host="nas"), out, datetime(2026, 11, 11, 1, 0, tzinfo=UTC))
    assert host["system_access"] == "sudo"
    certbot = next(j for j in host["jobs"] if j["command"] == "certbot -q renew")
    assert certbot["editable"] and certbot["kind"] == "system" and certbot["file"] == "/etc/cron.d/certbot"
    digest, backups = host["hermes"]
    assert (digest["id"], digest["name"], digest["schedule"], digest["enabled"]) == ("a1b2c3", "Morning digest", "0 7 * * *", True)
    assert digest["home"] == "/home/brad/.hermes" and digest["source"] == "Hermes Agent" and digest["last_error"] == "model timed out"
    assert backups["name"] == "Check the backups finished" and backups["enabled"] is False and backups["next_run"] is None
    # a Hermes job that failed is raised like a cron job that failed
    titles = [p["title"] for p in problems([host], datetime(2026, 11, 11, 1, 0, tzinfo=UTC))]
    assert any("Hermes job Morning digest" in t for t in titles)
    # without root or sudo, the system files stay read only
    plain = overview_for(CronHost(user="brad", host="nas"), OVERVIEW_OUTPUT, datetime(2026, 11, 11, 1, 0, tzinfo=UTC))
    assert not next(j for j in plain["jobs"] if j["command"] == "certbot -q renew")["editable"] and plain["hermes"] == []


def test_a_system_job_can_be_changed_and_removed() -> None:
    client = CronHostsClient([CronHost(user="brad", host="nas")])
    calls: list[tuple[str, str | None]] = []
    content = "SHELL=/bin/sh\n0 */12 * * * root certbot -q renew\n"

    def fake_run(args, input=None, **kwargs):  # type: ignore[no-untyped-def]
        calls.append((args[-1], input))
        return _FakeCompletedProcess(stdout=content if args[-1].startswith("cat ") else "")

    with patch("app.cron.client.subprocess.run", side_effect=fake_run):
        out = client.edit_system("brad@nas", "/etc/cron.d/certbot", "0 */12 * * * root certbot -q renew", "change", schedule="0 4 * * *")
        assert out["line"] == "0 4 * * * root certbot -q renew"
        assert calls[-1] == ("sudo -n tee /etc/cron.d/certbot >/dev/null", "SHELL=/bin/sh\n0 4 * * * root certbot -q renew\n")
        client.edit_system("brad@nas", "/etc/cron.d/certbot", "0 */12 * * * root certbot -q renew", "delete")
        assert calls[-1][1] == "SHELL=/bin/sh\n"
        client.edit_system("brad@nas", "/etc/cron.d/certbot", "0 */12 * * * root certbot -q renew", "disable")
        assert calls[-1][1] == "SHELL=/bin/sh\n# 0 */12 * * * root certbot -q renew\n"
    with pytest.raises(ValueError):
        client.edit_system("brad@nas", "/etc/passwd", "0 */12 * * * root certbot -q renew", "delete")


def test_a_hermes_job_is_changed_through_its_own_command() -> None:
    client = CronHostsClient([CronHost(user="brad", host="nas")])
    seen: list[str] = []

    def fake_run(args, **kwargs):  # type: ignore[no-untyped-def]
        seen.append(args[-1])
        return _FakeCompletedProcess(stdout="Updated\n")

    with patch("app.cron.client.subprocess.run", side_effect=fake_run):
        client.edit_hermes("brad@nas", "/home/brad/.hermes/profiles/work", "a1b2c3", "change", schedule="0 8 * * *", prompt="It's 'quoted'")
        client.edit_hermes("brad@nas", "/home/brad/.hermes", "a1b2c3", "delete")
        client.edit_hermes("brad@nas", "/home/brad/.hermes", "a1b2c3", "disable")
    assert "HERMES_HOME=/home/brad/.hermes/profiles/work" in seen[0]
    assert "cron edit a1b2c3 --schedule '0 8 * * *' --prompt " in seen[0] and "'\"'\"'quoted'\"'\"'" in seen[0]
    assert seen[1].endswith("cron remove a1b2c3") and seen[2].endswith("cron pause a1b2c3")
    for bad in (("/etc", "a1b2c3"), ("/home/brad/.hermes", "a1; rm -rf ~")):
        with pytest.raises(ValueError):
            client.edit_hermes("brad@nas", bad[0], bad[1], "delete")


def test_the_edit_route_reaches_hermes_and_system_jobs(client: TestClient, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    siris = get_siris()
    monkeypatch.setattr(siris, "cron_client", CronHostsClient([CronHost(user="root", host="pi")]))
    seen: list[str] = []

    def fake_run(args, **kwargs):  # type: ignore[no-untyped-def]
        seen.append(args[-1])
        return _FakeCompletedProcess(stdout="0 3 * * * root /opt/x.sh\n" if args[-1].startswith("cat ") else "")

    with patch("app.cron.client.subprocess.run", side_effect=fake_run):
        r = client.post("/siris/cron_jobs/edit", json={"action": "run", "host": "root@pi", "hermes_id": "a1b2c3",
                                                        "hermes_home": "/root/.hermes"})
        assert r.status_code == 200 and seen[-1].endswith("cron run a1b2c3")
        r = client.post("/siris/cron_jobs/edit", json={"action": "delete", "host": "root@pi", "file": "/etc/crontab",
                                                        "line": "0 3 * * * root /opt/x.sh"})
        assert r.status_code == 200 and seen[-1] == "tee /etc/crontab >/dev/null"
        assert client.post("/siris/cron_jobs/edit", json={"action": "run", "host": "root@pi", "line": "x"}).status_code == 422
