import gc
import time

import psutil

from app.plugins.builtin.system_info import SystemInfoTool


def test_system_info_does_not_block_on_cpu_sampling(monkeypatch) -> None:
    """Performance hardening pass: this used to call psutil.cpu_percent(
    interval=0.2), a guaranteed 200ms block on nearly every chat turn
    (ContextEngine.build() calls this tool). Regression guard: a real
    call, run twice back to back, should complete in well under 200ms
    each time -- a blocking interval reintroduced here would fail this."""
    tool = SystemInfoTool(disk_paths=["/"])

    # On some of GitHub's machines this takes a steady 0.95 seconds, clean-up off or not, so a failure says which reading
    # was slow.
    took: dict[str, float] = {}

    def timed(name: str) -> None:
        real = getattr(psutil, name)

        def call(*args, **kwargs):
            began = time.monotonic()
            try:
                return real(*args, **kwargs)
            finally:
                took[name] = took.get(name, 0.0) + time.monotonic() - began

        monkeypatch.setattr(psutil, name, call)

    for name in ("virtual_memory", "disk_usage", "sensors_temperatures", "cpu_percent", "cpu_count"):
        if hasattr(psutil, name):  # sensors_temperatures is Linux only
            timed(name)

    # Late in the full suite, Python's own memory clean-up can stop everything for up to a second. Where it falls depends
    # on the tests before this one, so it's kept out of the timing: only the tool is being measured.
    gc.disable()
    try:
        start = time.monotonic()
        tool.run()
        tool.run()
        elapsed = time.monotonic() - start
    finally:
        gc.enable()

    # well under the 0.2s a single blocking call used to take
    assert elapsed < 0.15, f"took {elapsed:.3f}s: " + ", ".join(f"{name} {t:.3f}s" for name, t in took.items())


def test_system_info_returns_expected_shape() -> None:
    tool = SystemInfoTool(disk_paths=["/"])
    result = tool.run()

    assert isinstance(result["cpu_percent"], float)
    assert isinstance(result["cpu_count"], int)
    assert "/" in result["disk"]
    assert result["disk"]["/"]["total_gb"] > 0
    assert 0 <= result["disk"]["/"]["percent_used"] <= 100
    assert result["memory"]["total_gb"] > 0
    assert isinstance(result["temperatures_celsius"], dict)


def test_system_info_skips_unreadable_disk_paths() -> None:
    tool = SystemInfoTool(disk_paths=["/", "/no/such/path/exists"])
    result = tool.run()
    assert "/" in result["disk"]
    assert "/no/such/path/exists" not in result["disk"]
