"""Safe shutdown in a power cut (app/servers/power_cut.py): starting it over ssh, following it, and what's kept.

The scripts themselves need root, systemd and NUT. They were run against a real upsd, upsmon and stand-in UPS when they were
written (Ubuntu 24.04, NUT 2.8.1): set up, a wrong password put back, a practice, no practice on battery, and undone."""

import json
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.siris import get_siris
from app.main import app
from app.servers import power_cut
from app.ssh import sudo
from tests.test_sudo_password import PASSWORD, World

UPS = {"action": "setup", "ups": "ups", "ups_host": "10.0.0.9", "user": "monuser", "password": "s3cret!'$x"}
URL = "/siris/servers/nas/power-cut"


@pytest.fixture
def world(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    sudo.forget()
    w = World(tmp_path, monkeypatch)
    # The work writes what it was given, then says it's done, instead of touching this machine.
    body = 'printf "%s|%s|%s|%s" "$UPS" "$UPS_USER" "$UPS_PASSWORD" "$AS_ROOT" > "$WORLD/did"; echo done > "$PROGRESS"'
    monkeypatch.setattr(power_cut, "PROGRESS", str(tmp_path / "progress"))
    monkeypatch.setattr(power_cut, "_COMMON", "")
    monkeypatch.setattr(power_cut, "_BODY", {"setup": body, "remove": body, "practice": 'echo "failed It didn\'t." > "$PROGRESS"'})
    monkeypatch.setattr(power_cut, "EVERY_S", 0.05)
    monkeypatch.setattr(power_cut, "WAIT_S", 5.0)
    app.dependency_overrides[get_siris] = lambda: w.siris
    w.siris.state.delete(power_cut.STATE)
    yield w
    w.siris.state.delete(power_cut.STATE)
    sudo.forget()
    app.dependency_overrides.pop(get_siris, None)


def test_it_asks_for_sudo_then_sets_up_with_the_password_nowhere_else(world: World, client: TestClient) -> None:
    asked = client.post(URL, json=UPS)
    assert asked.status_code == 403 and asked.json()["detail"].startswith("sudo_required: nas needs brad's password to set up safe shutdown")
    got = client.post(URL, json={**UPS, "sudo_password": PASSWORD})
    assert got.status_code == 200, got.text
    assert (world.path / "did").read_text() == f"ups@10.0.0.9|monuser|{UPS['password']}|1"
    nas = got.json()["servers"][0]
    assert nas["name"] == "nas" and nas["set_up"] and nas["ups_host"] == "10.0.0.9" and nas["practised_at"] is None
    assert client.get("/siris/servers/power-cut").json() == got.json()
    everywhere = (world.path / "argv").read_text() + json.dumps(world.siris.audit.list_recent(20), default=str) + json.dumps(world.siris.state.get(power_cut.STATE))
    assert "s3cret" not in everywhere and PASSWORD not in everywhere


def test_a_practice_that_fails_says_so_and_is_kept(world: World, client: TestClient) -> None:
    assert client.post(URL, json={"action": "practice", "sudo_password": PASSWORD}).status_code == 422  # not set up
    client.post(URL, json={**UPS, "sudo_password": PASSWORD})
    got = client.post(URL, json={"action": "practice", "sudo_password": PASSWORD})
    assert got.status_code == 409 and got.json()["detail"] == "It didn't."
    nas = client.get("/siris/servers/power-cut").json()["servers"][0]
    assert nas["set_up"] and nas["practice"] == "It didn't." and nas["practised_at"]
    assert client.post(URL, json={"action": "remove", "sudo_password": PASSWORD}).status_code == 200
    assert not client.get("/siris/servers/power-cut").json()["servers"][0]["set_up"]


@pytest.mark.parametrize("change", [{"password": 'a"b'}, {"password": ""}, {"password": "a b"}, {"user": "a;b"}, {"ups_host": "x y"}, {"ups": "$(id)"}, {"ups_host": "10.0.0.2"}])
def test_what_nut_cant_take_never_reaches_the_server(world: World, client: TestClient, change: dict) -> None:
    assert client.post(URL, json={**UPS, **change, "sudo_password": PASSWORD}).status_code == 422
    assert not (world.path / "argv").exists()


def test_it_needs_the_pin_when_there_is_one(world: World, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(world.siris.settings, "approval_pin", "2468")
    got = client.post(URL, json=UPS)
    assert got.status_code == 403 and got.json()["detail"].startswith("pin_required") and not (world.path / "argv").exists()


def test_one_that_never_finishes_says_so(world: World, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(power_cut, "_BODY", {"setup": 'echo working > "$PROGRESS"'})
    monkeypatch.setattr(power_cut, "WAIT_S", 0.3)
    started = time.monotonic()
    got = client.post(URL, json={**UPS, "sudo_password": PASSWORD})
    assert got.status_code == 409 and "hasn't finished" in got.json()["detail"] and time.monotonic() - started < 5
    assert not client.get("/siris/servers/power-cut").json()["servers"][0]["set_up"]


@pytest.mark.parametrize("body", [power_cut._SETUP, power_cut._PRACTICE, power_cut._REMOVE])
def test_the_scripts_are_plain_sh(body: str) -> None:
    assert subprocess.run(["sh", "-n"], input=power_cut._COMMON + body, text=True, capture_output=True).returncode == 0


def test_a_practice_can_only_ever_leave_a_mark() -> None:
    """The order that keeps it harmless: the command swapped and checked, the old upsmon gone, and only then told."""
    p = power_cut._PRACTICE.split("trap 'back")[1]
    steps = [p.index(x) for x in ("|SHUTDOWNCMD \\\"touch $mark\\\"|", "grep -qxF \"SHUTDOWNCMD", "systemctl stop", "gone || {", "wait_listening || { back", "upsmon -c fsd", "back; trap -")]
    assert steps == sorted(steps) and p.count("upsmon -c fsd") == 1
