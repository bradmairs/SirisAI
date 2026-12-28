"""The NAS, against a pretend one that answers as DSM does (tests/real_services.py)."""

import httpx
import pytest

from app.plugins.base import ToolPermission
from app.plugins.builtin.synology import SynologyGetStatusTool
from app.synology.client import SynologyClient
from tests.real_services import Synology

STORAGE = {"volumes": [{"id": "volume_1", "status": "normal", "device_type": "raid_5", "size": {"total": "8000000000000", "used": "6000000000000"}}],
           "disks": [{"id": "sata1", "name": "Drive 1", "model": "WD", "status": "normal", "smart_status": "normal", "temp": 38, "exceed_bad_sector_thr": False, "below_remain_life_thr": False},
                     {"id": "sata2", "name": "Drive 2", "model": "WD", "status": "normal", "smart_status": "normal", "temp": 39, "exceed_bad_sector_thr": True, "below_remain_life_thr": False}]}
TASKS = [{"task_id": 1, "name": "Photos", "state": "backupable", "status": "none", "last_bkp_result": "done", "last_bkp_time": "2026/12/20 03:00", "next_bkp_time": "2026/12/21 03:00"}]


def _nas(real: Synology, password: str = "p") -> SynologyClient:
    return SynologyClient(base_url="https://nas.local", username="sirisai", password=password, transport=real.transport())


def test_everything_the_nas_says_about_itself() -> None:
    real = Synology(STORAGE, TASKS)
    tool = SynologyGetStatusTool(_nas(real))
    for _ in range(2):   # and again: it signs in and out each time
        found = tool.run()
        assert found["system"] == {"model": "DS920+", "temperature": 41, "too_hot": False, "version": "DSM 7.2.2-72806", "uptime_days": 10.0}
        assert found["storage"]["volumes"][0]["size"] == {"total": "8000000000000", "used": "6000000000000"}
        assert [(d["name"], d["bad_sectors"]) for d in found["storage"]["disks"]] == [("Drive 1", False), ("Drive 2", True)]
        assert found["backup_tasks"][0]["name"] == "Photos" and found["backup_tasks"][0]["last_bkp_result"] == "done"
        assert real.sid == ""


def test_the_password_and_the_session_are_never_in_an_address() -> None:
    addresses: list[str] = []
    real = Synology(STORAGE, TASKS, password="s3cret")

    def note(request: httpx.Request) -> httpx.Response:
        addresses.append(str(request.url))
        return real(request)

    SynologyGetStatusTool(SynologyClient("https://nas.local", "sirisai", "s3cret", transport=httpx.MockTransport(note))).run()
    assert addresses and set(addresses) == {"https://nas.local/webapi/entry.cgi"}


def test_it_says_why_it_cannot_get_in() -> None:
    with pytest.raises(RuntimeError, match="username or password is wrong"):
        SynologyGetStatusTool(_nas(Synology(), password="nope")).run()
    with pytest.raises(RuntimeError, match="isn't an administrator"):
        SynologyGetStatusTool(_nas(Synology(admin=False))).run()
    nas = _nas(Synology(STORAGE))
    with pytest.raises(RuntimeError), nas:
        raise RuntimeError("something else")
    with nas:   # not left locked by that
        pass


def test_without_hyper_backup_there_are_no_tasks() -> None:
    assert SynologyGetStatusTool(_nas(Synology(STORAGE, hyper_backup=False))).run()["backup_tasks"] == []


def test_it_only_looks() -> None:
    assert SynologyGetStatusTool.permission is ToolPermission.READ
