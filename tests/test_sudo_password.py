"""Asking for a server's sudo password (app/ssh/sudo.py). The stand-in `ssh` runs each command in a real shell, with a
stand-in `sudo` that only lets the right password in, so the quoting and stdin are the real ones."""

import json
import logging
import stat
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core import approvals
from app.core.config import Settings
from app.core.siris import SirisAI, get_siris
from app.hub import attention
from app.main import app
from app.servers import checks
from app.ssh import sudo
from app.ssh.client import SshHost

PASSWORD = "it's $HOME; `not` \"real\" 42"   # everything a shell would trip on

FAKE_SSH = """#!/bin/sh
for last; do :; done
printf '%s\\n' "$*" >> "$WORLD/argv"
PATH="$WORLD/bin:/usr/bin:/bin" exec sh -c "$last"
"""
FAKE_SUDO = r"""#!/bin/sh
case "$1" in
  -n) echo "sudo: a password is required" >&2; exit 1;;
  -S) IFS= read -r typed; [ "$typed" = "$(cat "$WORLD/password")" ] || { echo "Sorry, try again." >&2; exit 1; }
      shift 3; AS_ROOT=1 PATH="$WORLD/bin:/usr/bin:/bin" exec "$@";;
esac
echo "sudo: a terminal is required to read the password" >&2; exit 1
"""
AS_ROOT = """#!/bin/sh
[ -n "$AS_ROOT" ] || { echo "Access denied" >&2; exit 1; }
printf '%s|%s\\n' "$(basename "$0") $*" "$(cat)" >> "$WORLD/ran"
"""


class World:
    def __init__(self, path: Path, monkeypatch: pytest.MonkeyPatch, **settings: Any) -> None:
        self.path = path
        (path / "bin").mkdir()
        (path / "password").write_text(PASSWORD)
        for name, body in {"bin/sudo": FAKE_SUDO, "bin/systemctl": AS_ROOT, "bin/shutdown": AS_ROOT, "ssh": FAKE_SSH}.items():
            (path / name).write_text(body)
            (path / name).chmod((path / name).stat().st_mode | stat.S_IEXEC)
        monkeypatch.setenv("WORLD", str(path))
        self.siris = SirisAI(settings=Settings(**{"ssh_hosts": "nas=brad@10.0.0.2,pi=brad@10.0.0.3", "ssh_reuse_seconds": 0, **settings}))
        self.siris.ssh_client._ssh_binary = str(path / "ssh")  # type: ignore[union-attr]

    def ran(self) -> list[str]:
        return (self.path / "ran").read_text().splitlines() if (self.path / "ran").exists() else []

    def restart(self, password: str | None = None, **kwargs: Any) -> Any:
        with sudo.given(password):
            return self.siris.run_tool("ssh_restart_service", {"server": "nas", "service": "nginx"}, confirmed=True, **kwargs)


@pytest.fixture
def world(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    sudo.forget()
    yield World(tmp_path, monkeypatch)
    sudo.forget()
    app.dependency_overrides.pop(get_siris, None)


def test_it_asks_then_runs_with_the_password_and_keeps_it_nowhere(world: World, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    with pytest.raises(sudo.SudoRequired) as asked:
        world.restart()
    first, _, hint = str(asked.value).partition("\n")
    assert first == "sudo_required: nas needs brad's password to restart nginx.service."
    assert "brad ALL=(root) NOPASSWD: /usr/bin/systemctl restart nginx.service" in hint
    assert not world.ran()

    assert world.restart(PASSWORD)["status"] == "restarted"
    assert world.ran() == ["systemctl restart nginx.service|"]   # and it could read nothing: not the password
    assert PASSWORD not in (world.path / "argv").read_text()   # never on a command line
    assert PASSWORD not in json.dumps(world.siris.audit.list_recent(limit=50), default=str)
    assert PASSWORD not in caplog.text
    with pytest.raises(sudo.SudoRequired):   # used once
        world.restart()


def test_a_wrong_password_says_so_and_five_stop_it(world: World) -> None:
    for _ in range(4):
        with pytest.raises(sudo.SudoRejected, match="^sudo_rejected: nas didn't accept that password for brad"):
            world.restart("wrong")
    assert world.restart(PASSWORD)["status"] == "restarted"   # a right one starts the count again
    for _ in range(4):
        with pytest.raises(sudo.SudoRejected, match="^sudo_rejected"):
            world.restart("wrong")
    with pytest.raises(sudo.SudoRejected, match="^sudo_locked"):
        world.restart("wrong")
    tries = (world.path / "argv").read_text().count("sudo -S")
    with pytest.raises(sudo.SudoRejected, match="^sudo_locked"):
        world.restart(PASSWORD)
    assert (world.path / "argv").read_text().count("sudo -S") == tries   # not even tried
    with pytest.raises(sudo.SudoRejected), sudo.given("two\nlines"):
        pass


def test_a_command_that_fails_is_not_a_wrong_password(world: World) -> None:
    (world.path / "bin/systemctl").write_text(f"#!/bin/sh\necho 'Unit nginx.service not found: {'x'}' >&2; exit 5\n")
    out = world.restart(PASSWORD)
    assert out["status"] == "failed" and "not found" in out["detail"]


def test_restarting_shutting_down_and_cancelling_ask_too(world: World) -> None:
    run = world.siris.run_tool
    for args, did in (({"action": "reboot"}, "systemctl reboot"), ({"action": "shutdown", "delay_minutes": 10}, "shutdown -h +10"), ({"action": "cancel"}, "shutdown -c")):
        with pytest.raises(sudo.SudoRequired):
            run("ssh_power", {**args, "servers": "nas"}, confirmed=True)
        with sudo.given(PASSWORD):
            result = run("ssh_power", {**args, "servers": "nas"}, confirmed=True)
        assert result["results"][0]["status"] != "failed" and world.ran()[-1].startswith(did)
    # One password is for one server: the others say to do them alone.
    count = len(world.ran())
    with sudo.given(PASSWORD):
        result = run("ssh_power", {"action": "reboot", "servers": "all"}, confirmed=True)
    assert [r["status"] for r in result["results"]] == ["started", "failed"] and "by itself" in result["results"][1]["detail"]
    assert len(world.ran()) == count + 1


def test_a_typed_sudo_command_asks_only_when_its_one_command(world: World) -> None:
    run = world.siris.run_tool
    with pytest.raises(sudo.SudoRequired, match="run `systemctl stop nginx`"):
        run("ssh_run", {"server": "nas", "command": "sudo systemctl stop nginx"}, confirmed=True)
    with sudo.given(PASSWORD):
        assert run("ssh_run", {"server": "nas", "command": "sudo systemctl stop nginx"}, confirmed=True)["exit_code"] == 0
        chained = run("ssh_run", {"server": "nas", "command": "sudo systemctl stop nginx && true"}, confirmed=True)
    assert chained["exit_code"] == 1 and "by itself" in chained["note"]
    assert world.ran() == ["systemctl stop nginx|"]
    assert sudo.simple_command("sudo -u postgres psql") is None and sudo.simple_command("sudo a | b") is None
    assert sudo.simple_command("sudo -n reboot") == "reboot" and sudo.simple_command("echo sudo x") is None


def test_updates_as_root_give_the_log_back() -> None:
    root = checks.install_updates_command(SshHost("nas", "root", "x"), "apt", owner="brad")
    assert "rm -f /tmp/sirisai-updates.done /tmp/sirisai-updates.log" in root and "chown brad /tmp/sirisai-updates.done" in root
    assert "sudo" not in root and "chown" not in checks.install_updates_command(SshHost("nas", "brad", "x"), "apt", owner="brad")


def test_the_routes_ask_and_take_it_after_the_pin(world: World, client: TestClient) -> None:
    world.siris.settings.approval_pin = "2468"
    app.dependency_overrides[get_siris] = lambda: world.siris
    url, body = "/siris/tools/ssh_restart_service/run", {"arguments": {"server": "nas", "service": "nginx"}, "confirmed": True}
    assert client.post(url, json=body).json()["detail"].startswith("pin_required")
    assert client.post(url, json={**body, "sudo_password": PASSWORD}).json()["detail"].startswith("pin_required")   # doesn't stand in for the PIN
    asked = client.post(url, json={**body, "pin": "2468"})
    assert asked.status_code == 403 and asked.json()["detail"].startswith("sudo_required: nas")
    assert client.post(url, json={**body, "pin": "2468", "sudo_password": "no"}).json()["detail"].startswith("sudo_rejected")
    done = client.post(url, json={**body, "pin": "2468", "sudo_password": PASSWORD})
    assert done.status_code == 200 and PASSWORD not in done.text

    item = world.siris.attention.raise_item("servers:failed:nas:nginx", "alert", "nginx.service has failed on nas", source="servers",
                                            actions=[attention.action("restart", "Restart")], payload={"server": "nas", "unit": "nginx.service"})
    act = f"/siris/hub/v1/attention/{item['id']}/act"
    assert client.post(act, json={"action": "restart", "pin": "2468"}).json()["detail"].startswith("sudo_required")
    assert world.siris.attention.get(item["id"])["status"] == "open"
    assert client.post(act, json={"action": "restart", "pin": "2468", "sudo_password": PASSWORD}).status_code == 200
    assert world.siris.attention.get(item["id"])["status"] != "open"


def test_allow_in_chat_asks_and_leaves_no_trace(world: World, client: TestClient) -> None:
    app.dependency_overrides[get_siris] = lambda: world.siris
    chat = world.siris.conversation.create_conversation()
    body = {"conversation_id": chat, "tool_name": "ssh_restart_service", "arguments": {"server": "nas", "service": "nginx"}}
    events = [json.loads(line[6:]) for line in client.post("/siris/chat/confirm/stream", json=body).text.splitlines() if line.startswith("data: ")]
    assert events[-1]["type"] == "error" and events[-1]["status"] == 403 and events[-1]["detail"].startswith("sudo_required")
    client.post("/siris/chat/confirm/stream", json={**body, "sudo_password": PASSWORD})
    assert world.ran() == ["systemctl restart nginx.service|"]
    assert PASSWORD not in json.dumps(world.siris.conversation.get_messages(chat), default=str)


def test_a_scheduled_reboot_cant_ask(world: World) -> None:
    from app.servers import power

    with pytest.raises(RuntimeError, match="^nas needs brad's password to restart it.*can't ask for it"):
        power._power(world.siris, "reboot", ["nas"], "set for 3am")


def test_a_system_cron_file_asks_and_the_password_never_lands_in_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, world: World) -> None:
    from app.cron import client as cron

    file = world.path / "certbot"
    file.write_text("# keep\n0 3 * * * root certbot renew\n")
    monkeypatch.setattr(cron, "_SYSTEM_FILE_RE", __import__("re").compile(".*"))
    c = cron.CronHostsClient(cron.parse_cron_hosts("brad@10.0.0.2"), ssh_binary=str(world.path / "ssh"))
    change = ("brad@10.0.0.2", str(file), "0 3 * * * root certbot renew", "change", "0 4 * * *")
    with pytest.raises(sudo.SudoRequired):
        c.edit_system(*change)
    assert "0 3 * * *" in file.read_text()
    with sudo.given(PASSWORD):
        c.edit_system(*change)
    assert file.read_text() == "# keep\n0 4 * * * root certbot renew\n"


def test_what_a_server_offers(world: World, client: TestClient) -> None:
    out = checks.parse_controls("##pending\nUSEC=1766570400000000\nWARN_WALL=1\nMODE=reboot\n##services\n"
                                "nginx.service loaded active running A web server\nsystemd-journald.service loaded active running Journal\n"
                                "smbd.service loaded failed failed Samba\ngone.service not-found inactive dead gone\nonce.service loaded active exited Once\n")
    assert [s["name"] for s in out["services"]] == ["smbd", "nginx"] and out["services"][0]["failed"]
    assert out["pending"] == {"action": "reboot", "at": "2025-12-24T10:00:00+00:00"}
    assert checks.parse_controls("##pending\n##services\n") == {"services": [], "pending": None}
    assert "ssh_restart_service" in approvals.HIGH_RISK_TOOLS
    app.dependency_overrides[get_siris] = lambda: world.siris
    assert client.get("/siris/servers/nas/controls").status_code == 200 and client.get("/siris/servers/what/controls").status_code == 404


def test_a_rule_for_restarting_the_server_isnt_one_for_restarting_a_service(tmp_path: Path) -> None:
    """Found live on 4.81.0: `NOPASSWD: systemctl reboot` counted as allowing `systemctl restart nginx`, which then failed."""
    import subprocess

    from app.ssh.client import passwordless

    fake = tmp_path / "sudo"
    fake.write_text("""#!/bin/sh
[ "$1 $2" = "-n true" ] && exit 1
[ "$1 $2 $3" = "-n -l " ] || exit 0
echo "    (ALL : ALL) ALL"
echo "    (root) NOPASSWD: /usr/bin/systemctl reboot, /usr/bin/systemctl poweroff, /usr/sbin/shutdown"
echo "    (root) NOPASSWD: /usr/bin/apt-get -y -q update, /usr/bin/apt-get -y -q -o Dpkg::Options::=--force-confdef upgrade"
""")
    fake.chmod(0o755)

    def allowed(command: str) -> bool:
        return subprocess.run(["sh", "-c", passwordless(command)], env={"PATH": f"{tmp_path}:/usr/bin:/bin"}, timeout=10).returncode == 0

    assert allowed("systemctl reboot") and allowed("systemctl poweroff") and allowed("shutdown") and allowed("shutdown -c")
    assert allowed(checks.APT_UPDATE) and allowed(checks.APT_UPGRADE)
    assert not allowed("systemctl restart nginx.service") and not allowed("dnf -y upgrade")
    for rule in ("/usr/bin/systemctl", "/usr/bin/systemctl *", "/usr/bin/systemctl restart nginx.service", "ALL"):
        fake.write_text(f"#!/bin/sh\n[ \"$1 $2\" = '-n true' ] && exit 1\necho '    (root) NOPASSWD: {rule}'\n")
        assert allowed("systemctl restart nginx.service"), rule


def test_sudo_refusing_after_the_check_still_asks(world: World) -> None:
    (world.path / "bin/sudo").write_text(FAKE_SUDO.replace("  -n) echo", '  -n) case "$2" in -l|true) echo "(root) NOPASSWD: ALL"; exit 0;; esac; echo'))
    with pytest.raises(sudo.SudoRequired):
        world.restart()
    assert world.restart(PASSWORD)["status"] == "restarted" and len(world.ran()) == 1


def test_a_long_list_of_services_is_read_whole(world: World, client: TestClient) -> None:
    lines = "\n".join(f"app{i}.service loaded active running {'words ' * 12}" for i in range(200))
    (world.path / "bin/systemctl").write_text(f"#!/bin/sh\ncat <<'X'\n{lines}\nX\n")
    app.dependency_overrides[get_siris] = lambda: world.siris
    assert len(client.get("/siris/servers/nas/controls").json()["services"]) == 200
