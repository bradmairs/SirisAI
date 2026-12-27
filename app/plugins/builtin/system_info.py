"""System resource info -- CPU, memory, disk, temperatures (where
available) on the machine SirisAI is running on.

Backed by `psutil` reading local /proc, not an external service, so unlike
the other tools in this file's package there's no base_url/token to
configure and it's always registered. Note this reflects the *container's*
view unless deployed with the host's PID namespace and relevant mounts --
see the README for the docker-compose tweak that gives it a real host view.

CPU sampling (a performance hardening pass): `psutil.cpu_percent()` with
no `interval` returns instantly, using the delta since whenever it was
last called anywhere in this process, rather than blocking to measure a
fresh window -- see app/main.py's startup priming call and the README's
writeup for why a blocking interval here mattered more than it looks
like it should.

Temperatures are read in the background (4.80.1): some machines' sensors
take half a second to answer, and a chat reply shouldn't wait for them. A quick
machine still answers with fresh ones; a slow one gives the last it read.
"""

import threading
import time
from datetime import UTC, datetime
from typing import Any

import psutil

from app.plugins.base import Tool, ToolPermission


TEMPERATURES_FRESH_S = 30.0  # read again after this long
TEMPERATURES_WAIT_S = 0.05  # the most a call waits for them


def _read_temperatures() -> dict[str, float]:
    found: dict[str, float] = {}
    try:
        for label, entries in (psutil.sensors_temperatures() or {}).items():
            for entry in entries:
                found[f"{label}:{entry.label}" if entry.label else label] = entry.current
    except (AttributeError, OSError):
        pass  # sensors_temperatures() is Linux-only and not always available.
    return found


class SystemInfoTool(Tool):
    name = "system_info"
    description = (
        "Get current system resource usage: CPU load, memory, disk usage, and "
        "temperatures (where available) on the machine SirisAI is running on."
    )
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def __init__(self, disk_paths: list[str]) -> None:
        self._disk_paths = disk_paths
        self._temperatures: dict[str, float] = {}
        self._temperatures_at: float | None = None
        self._reading: threading.Thread | None = None
        self._lock = threading.Lock()

    def _read(self) -> None:
        found = _read_temperatures()
        self._temperatures, self._temperatures_at = found, time.monotonic()

    def _current_temperatures(self) -> dict[str, float]:
        with self._lock:
            stale = self._temperatures_at is None or time.monotonic() - self._temperatures_at > TEMPERATURES_FRESH_S
            started = None
            if stale and (self._reading is None or not self._reading.is_alive()):
                started = self._reading = threading.Thread(target=self._read, name="temperatures", daemon=True)
                started.start()
        if started is not None:
            started.join(TEMPERATURES_WAIT_S)
        return dict(self._temperatures)

    def run(self, **kwargs: Any) -> Any:
        memory = psutil.virtual_memory()
        disk = {}
        for path in self._disk_paths:
            try:
                usage = psutil.disk_usage(path)
            except OSError:
                continue
            disk[path] = {
                "total_gb": round(usage.total / 1e9, 1),
                "used_gb": round(usage.used / 1e9, 1),
                "percent_used": usage.percent,
            }

        return {
            "cpu_percent": psutil.cpu_percent(interval=None),
            "cpu_count": psutil.cpu_count(),
            "memory": {
                "total_gb": round(memory.total / 1e9, 1),
                "used_gb": round(memory.used / 1e9, 1),
                "percent_used": memory.percent,
            },
            "disk": disk,
            "booted_at": datetime.fromtimestamp(psutil.boot_time(), UTC).isoformat(timespec="seconds"),   # NEXT_VERSION: "how long has the server been up?"
            "temperatures_celsius": self._current_temperatures(),
        }
