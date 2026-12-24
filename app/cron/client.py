"""SSH-based client for reading and toggling cron jobs on other machines on
the network (a home Linux server, Raspberry Pis) -- see app/routines/ for a
completely different concept, SirisAI's own scheduled tool runs. This is a
read/toggle window onto crontabs that already exist independently on other
machines.

Shells out to the system `ssh` + the remote `crontab` command rather than
pulling in a Python SSH library or installing an agent on those machines --
user-requested ("Hermes should be able to access both of these"): it picks
up whatever identity file/agent/known_hosts already grants SirisAI's own
host user access to reach them, the same way Hermes or a human already
would, instead of this codebase reinventing SSH key management.

Only each host's *own connecting-user* crontab (`crontab -l`/`crontab -`) is
read/written -- not /etc/crontab or /etc/cron.d/*, which would need root on
hosts this doesn't have it on and a riskier whole-file rewrite. Connecting
as root (one of the two hosts this was built for) already covers root's own
crontab, which is where most Pi automation typically lives anyway.
"""

import base64
import re
import subprocess
from dataclasses import dataclass
from typing import Any

from app.ssh import sudo

_CRON_LINE_RE = re.compile(r"^(?P<schedule>@\w+|(?:\S+\s+){4}\S+)\s+(?P<command>.+)$")


@dataclass(frozen=True)
class CronHost:
    user: str
    host: str
    port: int = 22

    @property
    def label(self) -> str:
        return f"{self.user}@{self.host}"


def parse_cron_hosts(spec: str) -> list[CronHost]:
    """Parses SIRISAI_CRON_HOSTS, e.g. "brad@192.168.0.127,root@192.168.0.83"
    (optionally "user@host:port"), into CronHost entries. Blank entries
    (an empty spec, or a stray trailing comma) are skipped rather than
    producing a bogus host."""
    hosts = []
    for entry in spec.split(","):
        entry = entry.strip()
        if not entry:
            continue
        user, _, host_port = entry.partition("@")
        host, _, port = host_port.partition(":")
        hosts.append(CronHost(user=user, host=host, port=int(port) if port else 22))
    return hosts


class CronHostError(RuntimeError):
    """Raised when an SSH command to a cron host fails or times out."""


class CronHostsClient:
    def __init__(self, hosts: list[CronHost], timeout: float = 10.0, ssh_binary: str = "ssh", reuse_seconds: float = 0) -> None:
        self._hosts = hosts
        self._timeout = timeout
        self._ssh_binary = ssh_binary
        self._reuse = reuse_seconds

    @property
    def hosts(self) -> list[CronHost]:
        return list(self._hosts)

    def _base(self, host: CronHost) -> list[str]:
        return [
            self._ssh_binary,
            "-p",
            str(host.port),
            "-o",
            "BatchMode=yes",
            "-o",
            f"ConnectTimeout={int(self._timeout)}",
            "-o",
            "StrictHostKeyChecking=accept-new",
        ]

    def _ssh_args(self, host: CronHost, remote_command: str) -> list[str]:
        from app.ssh import reuse

        return [*self._base(host), *reuse.options(self._reuse), host.label, remote_command]

    def _run(self, host: CronHost, remote_command: str, input_text: str | None = None) -> str:
        out = self._send(host, remote_command, input_text)
        if out["exit_code"] != 0:
            raise CronHostError(f"ssh {host.label} failed ({out['exit_code']}): {out['stderr'].strip()}")
        return out["stdout"]

    def _send(self, host: CronHost, remote_command: str, input_text: str | None = None) -> dict[str, Any]:
        from app.ssh import reuse

        reuse.ensure(self._base(host), host.label, self._reuse, self._timeout)
        try:
            result = subprocess.run(
                self._ssh_args(host, remote_command),
                input=input_text,
                capture_output=True,
                text=True,
                timeout=self._timeout + 5,
            )
        except subprocess.TimeoutExpired as exc:
            raise CronHostError(f"Timed out connecting to {host.label}") from exc
        except FileNotFoundError as exc:
            # Found live (2026-09-25): the container image had no `ssh` at
            # all, so this escaped as an unhandled FileNotFoundError and
            # GET /siris/cron_jobs returned a bare 500 instead of the
            # per-host error list_jobs() is built to produce.
            raise CronHostError(
                f"The '{self._ssh_binary}' client isn't installed where SirisAI runs, "
                f"so {host.label} can't be reached."
            ) from exc
        return {"exit_code": result.returncode, "stdout": result.stdout, "stderr": result.stderr}

    def _find_host(self, host_label: str) -> CronHost:
        for host in self._hosts:
            if host.label == host_label:
                return host
        raise ValueError(f"Unknown/unconfigured cron host: {host_label}")

    def list_jobs(self) -> list[dict[str, Any]]:
        """Every parsed cron entry across all configured hosts. A host
        whose SSH connection fails contributes one {"host", "error"} entry
        instead of raising -- one unreachable Pi shouldn't blank the whole
        overview."""
        jobs: list[dict[str, Any]] = []
        for host in self._hosts:
            try:
                output = self._run(host, "crontab -l")
            except CronHostError as exc:
                # crontab's own way of saying "empty, not an error" is a
                # nonzero exit with this message on stderr -- distinct from
                # a real connection/permission failure, which is worth
                # surfacing to the user instead of silently showing "no jobs".
                if "no crontab for" in str(exc).lower():
                    continue
                jobs.append({"host": host.label, "error": str(exc)})
                continue
            jobs.extend(_parse_crontab(host.label, output))
        return jobs

    def set_job_enabled(self, host_label: str, line: str, enabled: bool) -> dict[str, Any]:
        """Comments out (disables) or uncomments (enables) one line in
        `host_label`'s own crontab, identified by its exact schedule+command
        text (the "line" field list_jobs() returns) -- not by position,
        since the crontab could have changed between listing and toggling.
        Rewrites the whole crontab via `crontab -` (the same mechanism
        `crontab -e` uses under the hood), so this only ever needs the
        access `crontab -l`/`crontab -e` already needs -- no sudo."""
        host = self._find_host(host_label)
        current = self._run(host, "crontab -l")
        lines = current.splitlines()
        target = line.strip()
        matched = False
        for i, raw in enumerate(lines):
            stripped = raw.strip()
            normalized = stripped.lstrip("#").strip() if stripped.startswith("#") else stripped
            if normalized == target:
                lines[i] = target if enabled else f"# {target}"
                matched = True
        if not matched:
            raise ValueError(f"No matching crontab line on {host_label}: {line!r}")
        new_content = "\n".join(lines) + "\n"
        self._run(host, "crontab -", input_text=new_content)
        return {"host": host_label, "line": target, "enabled": enabled}

    # -- editing (6.38): add, change and delete jobs in the account's own crontab --

    def _rewrite(self, host_label: str, change: Any) -> None:
        host = self._find_host(host_label)
        try:
            current = self._run(host, "crontab -l")
        except CronHostError as exc:
            if "no crontab for" not in str(exc).lower():
                raise
            current = ""
        lines = change(current.splitlines())
        self._run(host, "crontab -", input_text="\n".join(lines).rstrip("\n") + "\n")

    @staticmethod
    def _index(lines: list[str], target: str) -> int:
        for i, raw in enumerate(lines):
            stripped = raw.strip()
            normalized = stripped.lstrip("#").strip() if stripped.startswith("#") else stripped
            if normalized == target.strip():
                return i
        raise ValueError(f"No matching crontab line: {target!r}")

    def add_job(self, host_label: str, schedule: str, command: str, comment: str = "", watch: bool = False) -> dict[str, Any]:
        line = job_line(schedule, wrap(command) if watch and command.strip() else command)
        comment = job_name(comment)

        def change(lines: list[str]) -> list[str]:
            if any(raw.strip().lstrip("#").strip() == line for raw in lines):
                raise ValueError("That job is already there.")
            return [*lines, *([f"# {comment}"] if comment else []), line]

        self._rewrite(host_label, change)
        return {"host": host_label, "line": line, "enabled": True}

    def change_job(self, host_label: str, line: str, schedule: str | None = None, command: str | None = None,
                   comment: str | None = None) -> dict[str, Any]:
        """`comment` (4.59): the job's name, the comment line above it; "" takes it away, None leaves it."""
        m = _CRON_LINE_RE.match(line.strip())
        if not m:
            raise ValueError(f"Not a cron line: {line!r}")
        if command and unwrap(m.group("command"))[1] and not unwrap(command)[1]:
            command = wrap(command)  # a watched job stays watched when its command changes
        new = (job_line(schedule or m.group("schedule"), command) if command  # an unchanged command isn't judged again
               else f"{job_line(schedule, 'x')[:-2]} {m.group('command')}" if schedule else line.strip())
        name = None if comment is None else job_name(comment)

        def change(lines: list[str]) -> list[str]:
            i = self._index(lines, line)
            if new != line.strip() and any(_bare(raw) == new for raw in lines):
                raise ValueError("That job is already there.")
            lines[i] = new if not lines[i].strip().startswith("#") else f"# {new}"
            if name is not None and name != _name_above(lines, i):
                own = [f"# {name}"] if name else []
                if _name_above(lines, i) and _ends_group(lines, i):
                    lines[i - 1:i] = own
                else:  # no name yet, or one that heads a group of jobs: that stays, and this job gets its own
                    lines[i:i] = own
            return lines

        self._rewrite(host_label, change)
        return {"host": host_label, "line": new, "was": line.strip()}

    def delete_job(self, host_label: str, line: str) -> dict[str, Any]:
        def change(lines: list[str]) -> list[str]:
            i = self._index(lines, line)
            # 4.59: its name goes with it, unless more jobs follow under the same comment
            first = i - 1 if _name_above(lines, i) and _ends_group(lines, i) else i
            return lines[:first] + lines[i + 1:]

        self._rewrite(host_label, change)
        return {"host": host_label, "deleted": line.strip()}

    def set_watched(self, host_label: str, line: str, watched: bool) -> dict[str, Any]:
        """Wrap a job so its exit code is logged (`logger -t siris-cron`), or unwrap it."""
        m = _CRON_LINE_RE.match(line.strip())
        if not m:
            raise ValueError(f"Not a cron line: {line!r}")
        inner, _ = unwrap(m.group("command"))
        new = job_line(m.group("schedule"), wrap(inner) if watched else inner)

        def change(lines: list[str]) -> list[str]:
            i = self._index(lines, line)
            lines[i] = new if not lines[i].strip().startswith("#") else f"# {new}"
            return lines

        self._rewrite(host_label, change)
        return {"host": host_label, "line": new, "watched": watched}


    # -- the system files (4.63): /etc/crontab and /etc/cron.d, as root or with sudo that needs no password --

    def edit_system(self, host_label: str, file: str, line: str, action: str, schedule: str | None = None,
                    command: str | None = None) -> dict[str, Any]:
        """Change, delete, switch off or on one job in a system cron file. The line keeps its user ("0 3 * * * root
        cmd"). Rewritten with `tee`, so the file keeps its owner and permissions, which cron checks."""
        import shlex

        if not _SYSTEM_FILE_RE.fullmatch(file):
            raise ValueError("Only /etc/crontab and the files in /etc/cron.d can be changed.")
        host = self._find_host(host_label)
        m = _SYSTEM_LINE_RE.match(line.strip())
        if not m:
            raise ValueError(f"Not a system cron line: {line!r}")
        new = line.strip()
        if action == "change":
            new_command = (command or "").strip() or m.group("command")
            new = job_line(schedule or m.group("schedule"), f"{m.group('user')} {new_command}")
        current = self._run(host, f"cat {shlex.quote(file)}")
        lines = current.splitlines()
        i = self._index(lines, line)
        off = lines[i].strip().startswith("#")
        if action == "delete":
            del lines[i]
        elif action in ("enable", "disable"):
            lines[i] = new if action == "enable" else f"# {new}"
        elif action == "change":
            lines[i] = f"# {new}" if off else new
        else:
            raise ValueError(f"{action} isn't something a system job can do.")
        writer = f"tee {shlex.quote(file)} >/dev/null"
        text = "\n".join(lines).rstrip("\n") + "\n"
        try:
            self._run(host, writer if host.user == "root" else f"sudo -n {writer}", input_text=text)
        except CronHostError as exc:
            if host.user == "root" or not sudo.wants_password(str(exc)):
                raise
            # sudo needs a password, which goes on stdin, so the file's text goes in the command (these files are
            # readable by every account on the server anyway).
            packed = base64.b64encode(text.encode()).decode()
            out = sudo.as_root(lambda remote, stdin: self._send(host, remote, stdin), host.label.rpartition("@")[2], host.user,
                               f"echo {packed} | base64 -d | {writer}", f"change {file}")
            if out["exit_code"] != 0:
                raise CronHostError(f"Couldn't change {file} on {host.label}: {out['stderr'].strip()[-300:]}") from None
        return {"host": host_label, "file": file, "line": new, "was": line.strip(), "action": action}

    # -- Hermes Agent's own jobs (4.63), changed through its `hermes cron` command --

    def edit_hermes(self, host_label: str, home: str, job_id: str, action: str, schedule: str | None = None,
                    prompt: str | None = None, name: str | None = None) -> dict[str, Any]:
        import shlex

        if not re.fullmatch(r"[\w.-]{1,80}", job_id or ""):
            raise ValueError("That isn't a Hermes job id.")
        if not _HERMES_HOME_RE.fullmatch(home or ""):
            raise ValueError("That isn't a Hermes home folder.")
        host = self._find_host(host_label)
        verb = {"change": "edit", "delete": "remove", "enable": "resume", "disable": "pause", "run": "run"}.get(action)
        if verb is None:
            raise ValueError(f"{action} isn't something a Hermes job can do.")
        args = [verb, job_id]
        if action == "change":
            for flag, value in (("--schedule", schedule), ("--prompt", prompt), ("--name", name)):
                if value is not None and value.strip():
                    args += [flag, " ".join(value.split()) if flag != "--prompt" else value.strip()]
            if len(args) == 2:
                raise ValueError("Nothing to change.")
        quoted = " ".join(shlex.quote(a) for a in args)
        script = (
            'HB=$(command -v hermes 2>/dev/null || ls "$HOME/.local/bin/hermes" 2>/dev/null); '
            '[ -n "$HB" ] || { echo "Hermes Agent is not installed for this account" >&2; exit 127; }; '
            f'HERMES_HOME={shlex.quote(home)} "$HB" cron {quoted}'
        )
        output = self._run(host, script)
        return {"host": host_label, "id": job_id, "action": action, "output": output.strip()[-500:]}


_SYSTEM_FILE_RE = re.compile(r"/etc/crontab|/etc/cron\.d/[\w.-]+")
_HERMES_HOME_RE = re.compile(r"/[\w./-]*\.hermes(?:/profiles/[\w.-]+)?")


def _bare(raw: str) -> str:
    stripped = raw.strip()
    return stripped.lstrip("#").strip() if stripped.startswith("#") else stripped


def is_job(raw: str) -> bool:
    """Whether a crontab line is a job, switched on or off. A comment is only a switched-off job when it starts with a
    real schedule (4.59): "# Weekly reboot, Sunday midnight, by hand" has five words and more, but is just a comment."""
    from app.cron.schedule import valid

    m = _CRON_LINE_RE.match(_bare(raw))
    return bool(m) and (not raw.strip().startswith("#") or valid(m.group("schedule")))


def _name_above(lines: list[str], i: int) -> str:
    """The comment line right above a job: its name."""
    above = lines[i - 1].strip() if i > 0 else ""
    return above.lstrip("#").strip() if above.startswith("#") and not is_job(above) else ""


def _ends_group(lines: list[str], i: int) -> bool:
    """No other job straight after this one, under the same comment."""
    return i + 1 >= len(lines) or not lines[i + 1].strip() or not is_job(lines[i + 1])


def job_name(text: str) -> str:
    name = " ".join(text.split()).lstrip("#").strip()
    if name and is_job(f"# {name}"):
        raise ValueError("That name reads like a cron job. Start it with a word.")
    return name


_WRAP_RE = re.compile(r"^\( (?P<inner>.+) \); logger -t siris-cron \"job=(?P<id>[0-9a-f]{8}) exit=\$\?\"$")


def job_id(command: str) -> str:
    import hashlib

    return hashlib.sha1(command.strip().encode()).hexdigest()[:8]


def wrap(command: str) -> str:
    """The command with its exit code logged after it runs (6.38)."""
    inner = command.strip()
    return f'( {inner} ); logger -t siris-cron "job={job_id(inner)} exit=$?"'


def unwrap(command: str) -> tuple[str, str | None]:
    """The original command, and its watch id if it's wrapped."""
    m = _WRAP_RE.match(command.strip())
    return (m.group("inner"), m.group("id")) if m else (command.strip(), None)


_UNESCAPED_PERCENT = re.compile(r"(?<!\\)%")
_NEEDS_ROOT = re.compile(r"(?:^|[;&|(]\s*)(?:/\S*/)?(shutdown|reboot|poweroff|halt|apt|apt-get|dpkg|systemctl)\b")
_LOOKS_ONLY = re.compile(r"systemctl\s+(?:--user|status|is-active|is-enabled|is-failed|show|list-\S+)")


def advice(command: str, user: str) -> list[str]:
    """What would likely stop this command working from cron (4.59), in plain words."""
    inner, _ = unwrap(command)
    out = []
    root = _NEEDS_ROOT.search(inner)
    if root and user != "root" and not _LOOKS_ONLY.search(inner):
        out.append(f"{root.group(1)} usually needs root, and this runs as {user}, so it will probably fail. It belongs in root's crontab.")
    if re.search(r"(?:^|[;&|(]\s*)sudo\s+(?!-n\b)", inner) and user != "root":
        out.append(f"cron can't type a password, so sudo only works if {user} may run this without one.")
    if _UNESCAPED_PERCENT.search(inner):
        out.append("cron treats % as a new line: write it as \\%.")
    if re.match(r"\.\.?/", inner):
        out.append("cron starts in the home folder, so use the whole path instead of ./")
    return out


def job_line(schedule: str, command: str) -> str:
    from app.cron.schedule import valid

    schedule, command = " ".join(schedule.split()), command.strip()
    if not valid(schedule):
        raise ValueError(f"{schedule!r} isn't a cron schedule (five fields, e.g. '0 3 * * *', or @daily, @reboot).")
    if not command or "\n" in command or "\r" in command:
        raise ValueError("The command must be one line.")
    if _UNESCAPED_PERCENT.search(command):
        raise ValueError("cron treats % as a new line: write it as \\% in the command.")
    return f"{schedule} {command}"


def _parse_crontab(host_label: str, content: str) -> list[dict[str, Any]]:
    jobs = []
    lines = content.splitlines()
    for i, raw_line in enumerate(lines):
        stripped = raw_line.strip()
        if not stripped:
            continue
        enabled = not stripped.startswith("#")
        candidate = stripped if enabled else stripped.lstrip("#").strip()
        # Env var assignments (PATH=..., MAILTO=...) and plain comments
        # aren't schedule-shaped -- skip anything that doesn't parse as
        # <schedule> <command>, rather than misreporting them as jobs.
        match = _CRON_LINE_RE.match(candidate)
        if not match or not is_job(raw_line):
            continue
        jobs.append(
            {
                "host": host_label,
                "schedule": match.group("schedule"),
                "command": match.group("command"),
                "line": candidate,
                "enabled": enabled,
                "name": _name_above(lines, i),
            }
        )
    return jobs


# -- the overview (5.73): every job with when it runs, what runs it and when it last ran --

OVERVIEW_COMMAND = (
    "echo '##info'; hostname 2>/dev/null; date +%z; uptime -p 2>/dev/null; "
    "echo '##user'; crontab -l 2>&1; "
    "echo '##file /etc/crontab'; cat /etc/crontab 2>/dev/null; "
    "for f in /etc/cron.d/*; do [ -f \"$f\" ] && { echo \"##file $f\"; cat \"$f\" 2>/dev/null; }; done; "
    # 4.63: whether the system files can be changed (as root, or sudo without a password) ...
    "echo '##access'; if [ \"$(id -u)\" = 0 ]; then echo root; elif sudo -n true 2>/dev/null; then echo sudo; "
    "elif id -nG 2>/dev/null | grep -qwE 'sudo|wheel|admin'; then echo password; else echo none; fi; "
    # ... and Hermes Agent's own scheduled jobs, which live in its jobs.json, not in a crontab.
    "for f in \"${HERMES_HOME:-$HOME/.hermes}/cron/jobs.json\" \"$HOME\"/.hermes/profiles/*/cron/jobs.json; do "
    "[ -f \"$f\" ] && { echo \"##hermes $f\"; cat \"$f\" 2>/dev/null; echo; }; done; "
    "echo '##log'; { journalctl -q --no-pager -o short-iso -t CRON -t siris-cron --since '-3 days' 2>/dev/null "
    "|| grep -hE 'CRON\\[|siris-cron' /var/log/syslog /var/log/cron 2>/dev/null; } | grep -E 'CMD|siris-cron' | tail -n 800"
)
_SYSTEM_LINE_RE = re.compile(r"^(?P<schedule>@\w+|(?:\S+\s+){4}\S+)\s+(?P<user>[a-z_][\w.-]*)\s+(?P<command>.+)$")
_LOG_RE = re.compile(r"^(?P<at>\S+)\s+\S+\s+\S*CRON\[\d+\]:\s+\((?P<user>[^)]+)\)\s+CMD\s+\((?P<command>.*)\)\s*$")
_EXIT_RE = re.compile(r"^(?P<at>\S+)\s+\S+\s+siris-cron(?:\[\d+\])?:\s+job=(?P<id>[0-9a-f]{8}) exit=(?P<exit>\d+)")


def _sections(output: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    current = ""
    for line in output.splitlines():
        if line.startswith("##"):
            current = line[2:].strip()
            out.setdefault(current, [])
        elif current:
            out[current].append(line)
    return out


def _offset_minutes(text: str) -> int:
    m = re.fullmatch(r"([+-])(\d{2})(\d{2})", text.strip())
    if not m:
        return 0
    minutes = int(m.group(2)) * 60 + int(m.group(3))
    return -minutes if m.group(1) == "-" else minutes


def _last_runs(lines: list[str]) -> list[tuple[str, str, str]]:
    runs = []
    for line in lines:
        m = _LOG_RE.match(line.strip())
        if m:
            runs.append((m.group("at"), m.group("user"), m.group("command").strip()))
    return runs


def _last_run(runs: list[tuple[str, str, str]], command: str, user: str | None) -> str | None:
    want = command.strip()[:80]
    hits = [at for at, who, cmd in runs if cmd[:80] == want and (user is None or who == user)]
    return max(hits) if hits else None


def overview_for(host: CronHost, output: str, now: Any) -> dict[str, Any]:
    from app.cron.schedule import describe, next_run, valid

    parts = _sections(output)
    info = parts.get("info", [])
    offset = _offset_minutes(info[1]) if len(info) > 1 else 0
    runs = _last_runs(parts.get("log", []))
    exits: dict[str, tuple[str, int]] = {}
    for raw in parts.get("log", []):
        m = _EXIT_RE.match(raw.strip())
        if m and (m.group("id") not in exits or m.group("at") > exits[m.group("id")][0]):
            exits[m.group("id")] = (m.group("at"), int(m.group("exit")))
    jobs: list[dict[str, Any]] = []

    def add(job: dict[str, Any], run_as: str | None) -> None:
        upcoming = next_run(job["schedule"], now, offset) if job["enabled"] else None
        inner, watch_id = unwrap(job["command"])
        last_exit = exits.get(watch_id) if watch_id else None
        jobs.append({
            **job,
            "description": describe(job["schedule"]),
            "next_run": upcoming.isoformat() if upcoming else None,
            "last_run": _last_run(runs, job["command"], run_as),
            # 6.38: a watched job (see wrap) logs its exit code after each run.
            "inner": inner,
            "watched": watch_id is not None,
            "last_exit": last_exit[1] if last_exit else None,
            "last_exit_at": last_exit[0] if last_exit else None,
        })

    access = (parts.get("access") or ["none"])[0].strip()
    can_edit_system = access in ("root", "sudo", "password")   # password: asked for when it's saved (app/ssh/sudo.py)
    user_lines = parts.get("user", [])
    if not any("no crontab for" in line.lower() for line in user_lines):
        for job in _parse_crontab(host.label, "\n".join(user_lines)):
            add({**job, "source": "crontab", "run_as": host.user, "editable": True, "kind": "crontab",
                 "advice": advice(job["command"], host.user)}, host.user)
    for key, lines in parts.items():
        if not key.startswith("file "):
            continue
        source = key[5:]
        for raw in lines:
            stripped = raw.strip()
            if not stripped or (stripped.startswith("#") and not _SYSTEM_LINE_RE.match(stripped.lstrip("#").strip())):
                continue
            enabled = not stripped.startswith("#")
            candidate = stripped if enabled else stripped.lstrip("#").strip()
            m = _SYSTEM_LINE_RE.match(candidate)
            if not m or "=" in m.group("schedule") or (not enabled and not valid(m.group("schedule"))):
                continue
            # run-parts lines are the cron.daily/weekly folders: name them as such.
            command = m.group("command")
            add({"host": host.label, "schedule": m.group("schedule"), "command": command, "line": candidate, "enabled": enabled,
                 "source": source, "run_as": m.group("user"), "editable": can_edit_system, "kind": "system", "file": source,
                 "advice": advice(command, m.group("user")) if can_edit_system else []}, m.group("user"))
    return {
        "host": host.label,
        "hostname": info[0].strip() if info else None,
        "utc_offset": info[1].strip() if len(info) > 1 else None,
        "uptime": info[2].strip() if len(info) > 2 else None,
        "reachable": True,
        "log_available": bool(parts.get("log")),
        "log_since": min((at for at, _, _ in runs), default=None),
        "system_access": access,
        "jobs": jobs,
        "hermes": hermes_jobs(host.label, parts),
    }


def hermes_jobs(host_label: str, parts: dict[str, list[str]]) -> list[dict[str, Any]]:
    """Hermes Agent's scheduled jobs (4.63), from each jobs.json the overview found: the default home's and each
    profile's. Hermes runs them itself, so they never show in a crontab. `home` is the Hermes home the job lives in,
    which is how a change finds it again (HERMES_HOME for `hermes cron`)."""
    import json

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for key, lines in parts.items():
        if not key.startswith("hermes "):
            continue
        path = key[7:].strip()
        if path in seen:
            continue
        seen.add(path)
        try:
            data = json.loads("\n".join(lines).strip() or "{}")
        except ValueError:
            continue
        listed = data.get("jobs") if isinstance(data, dict) else data
        home = path[: -len("/cron/jobs.json")] if path.endswith("/cron/jobs.json") else path
        profile = home.rsplit("/profiles/", 1)[1] if "/profiles/" in home else ""
        for job in listed if isinstance(listed, list) else []:
            if not isinstance(job, dict) or not job.get("id"):
                continue
            schedule = job.get("schedule") if isinstance(job.get("schedule"), dict) else {}
            paused = str(job.get("state") or "") == "paused" or bool(job.get("paused_at"))
            enabled = bool(job.get("enabled", True)) and not paused
            prompt = str(job.get("prompt") or job.get("script") or "")
            out.append({
                "host": host_label,
                "kind": "hermes",
                "id": str(job["id"]),
                "name": str(job.get("name") or "").strip() or prompt[:60],
                "prompt": prompt,
                "schedule": str(schedule.get("expr") or schedule.get("display") or job.get("schedule_display") or ""),
                "schedule_kind": schedule.get("kind"),
                "description": str(job.get("schedule_display") or schedule.get("display") or ""),
                "enabled": enabled,
                "state": str(job.get("state") or ("paused" if paused else "scheduled")),
                "next_run": job.get("next_run_at") if enabled else None,
                "last_run": job.get("last_run_at"),
                "last_status": job.get("last_status"),
                "last_error": (str(job.get("last_error"))[:300] if job.get("last_error") else None),
                "deliver": job.get("deliver"),
                "profile": profile,
                "home": home,
                "source": "Hermes Agent" + (f" ({profile})" if profile else ""),
                "editable": True,
            })
    return out


def overview(client: "CronHostsClient", now: Any = None) -> list[dict[str, Any]]:
    """Each host: its name, time offset and uptime, then every job (its own
    crontab, which can be switched on and off, and the system ones in
    /etc/crontab and /etc/cron.d, read only) with the schedule in words, the
    next run in the host's time and when it last ran (from the cron log,
    the last three days, when the account can read it).

    6.38: the servers are asked at the same time, so one slow or
    unreachable server no longer holds up the rest."""
    from concurrent.futures import ThreadPoolExecutor
    from datetime import UTC, datetime

    now = now or datetime.now(UTC)

    def one(host: CronHost) -> dict[str, Any]:
        try:
            output = client._run(host, OVERVIEW_COMMAND)
        except CronHostError as exc:
            return {"host": host.label, "reachable": False, "error": str(exc), "jobs": []}
        return overview_for(host, output, now)

    hosts = client.hosts
    if len(hosts) <= 1:
        return [one(h) for h in hosts]
    with ThreadPoolExecutor(max_workers=min(8, len(hosts))) as pool:
        return list(pool.map(one, hosts))
