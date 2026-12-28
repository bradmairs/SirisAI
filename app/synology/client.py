"""Client for a Synology NAS (DSM's Web API): how it is, its volumes and drives, and its Hyper Backup tasks.

The names are the ones Home Assistant's own Synology integration uses (py-synologydsm-api) and, for Hyper Backup, those
of the synology-api package, both read in December 2026. Everything is sent in the body of a POST, so the password and
the session never end up in an address that gets logged. The account has to be an administrator: DSM shows storage and
backups to nobody else.
"""

import json
import threading
from typing import Any

import httpx

from app.core import patience

_LOGIN = {
    400: "the username or password is wrong", 401: "that account is turned off", 402: "that account isn't allowed in",
    403: "that account needs a 2-step code: use one without it", 404: "the 2-step code was refused", 406: "that account has to set up 2-step sign-in: use one without it",
    407: "the NAS has blocked SirisAI's address after too many tries", 408: "the password has expired", 409: "the password has expired", 410: "the password has to be changed first",
}
_REFUSED = {102: "it doesn't have that", 103: "it doesn't have that", 104: "it doesn't have that version", 105: "the account isn't an administrator", 106: "the session timed out", 107: "somebody else signed in with that account", 119: "the session wasn't accepted"}
_NOT_THERE = (102, 103, 104)


class SynologyError(RuntimeError):
    def __init__(self, code: int | None, message: str) -> None:
        super().__init__(message)
        self.code = code


class SynologyClient:
    """Used as `with client:`, which signs in and out. One at a time: they share the session."""

    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        timeout: float = 15.0,
        verify_ssl: bool = True,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._username = username
        self._password = password
        self._sid: str | None = None
        self._busy = threading.Lock()
        self._client = patience.PatientClient(quick=lambda r: b"Backup" not in r.content, called="the NAS",
            base_url=base_url.rstrip("/"), timeout=timeout, headers={"Accept": "application/json"}, verify=verify_ssl, transport=transport
        )

    def _call(self, api: str, version: int, method: str, **params: Any) -> dict:
        sent = {"api": api, "version": version, "method": method, **params}
        if self._sid:
            sent["_sid"] = self._sid
        response = self._client.post("/webapi/entry.cgi", data=sent)
        response.raise_for_status()
        answer = response.json()
        if not isinstance(answer, dict) or not answer.get("success"):
            code = ((answer.get("error") if isinstance(answer, dict) else None) or {}).get("code")
            if api == "SYNO.API.Auth":
                raise SynologyError(code, f"The NAS didn't let SirisAI sign in: {_LOGIN.get(code, f'error {code}')}.")
            raise SynologyError(code, f"The NAS didn't answer {api}: {_REFUSED.get(code, f'error {code}')}.")
        return answer.get("data") or {}

    def login(self) -> None:
        self._sid = None
        data = self._call("SYNO.API.Auth", 6, "login", account=self._username, passwd=self._password, session="SirisAI", format="sid")
        self._sid = data.get("sid")
        if not self._sid:
            raise SynologyError(None, "Synology accepted the login but sent no session.")

    def logout(self) -> None:
        if self._sid:
            try:
                self._call("SYNO.API.Auth", 6, "logout", session="SirisAI")
            finally:
                self._sid = None

    def get_system_status(self) -> dict:
        """Model, temperature (and whether that's too hot), DSM's version and how long it's been on."""
        info = self._call("SYNO.DSM.Info", 2, "getinfo")
        return {
            "model": info.get("model"),
            "temperature": info.get("temperature"),
            "too_hot": bool(info.get("temperature_warn")),
            "version": info.get("version_string"),
            "uptime_days": round(info["uptime"] / 86400, 1) if isinstance(info.get("uptime"), (int, float)) else None,
        }

    def get_storage_info(self) -> dict:
        """The volumes (sizes in bytes) and drives, with what DSM says about each."""
        found = self._call("SYNO.Storage.CGI.Storage", 1, "load_info")
        return {
            "volumes": [
                {"id": v.get("id"), "status": v.get("status"), "type": v.get("device_type"), "size": {"total": (v.get("size") or {}).get("total"), "used": (v.get("size") or {}).get("used")}}
                for v in found.get("volumes") or []
            ],
            "disks": [
                {
                    "id": d.get("id"),
                    "name": d.get("name"),
                    "model": d.get("model"),
                    "status": d.get("status"),
                    "smart_status": d.get("smart_status"),
                    "temperature": d.get("temp"),
                    "bad_sectors": bool(d.get("exceed_bad_sector_thr")),
                    "worn_out": bool(d.get("below_remain_life_thr")),
                }
                for d in found.get("disks") or []
            ],
        }

    def get_backup_tasks(self) -> list[dict]:
        """Hyper Backup's tasks, each with its last result and times. None when Hyper Backup isn't installed."""
        try:
            tasks = self._call("SYNO.Backup.Task", 1, "list").get("task_list") or []
        except SynologyError as exc:
            if exc.code in _NOT_THERE:
                return []
            raise
        more = json.dumps(["last_bkp_time", "next_bkp_time", "last_bkp_result", "is_modified", "last_bkp_progress"])   # it leaves these out unless asked
        return [{**t, **(self._call("SYNO.Backup.Task", 1, "status", task_id=t["task_id"], blOnline="false", additional=more) if t.get("task_id") is not None else {}), "name": t.get("name")} for t in tasks]

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "SynologyClient":
        self._busy.acquire()
        try:
            self.login()
        except BaseException:
            self._busy.release()
            raise
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        """Signs out, but keeps the connection: SirisAI has one client for as long as it runs. Closing it here (until 4.66)
        meant the NAS answered once after each restart and never again."""
        try:
            self.logout()
        except Exception:  # noqa: BLE001 - the session times out by itself
            pass
        finally:
            self._busy.release()
