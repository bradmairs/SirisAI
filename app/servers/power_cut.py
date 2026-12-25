"""Safe shutdown in a power cut (NEXT_VERSION, Brad's pick): each server listens to the UPS and turns itself off before its
battery runs out, with a practice run to prove it.

The UPS is plugged into one machine (a NAS, say) that shares it with NUT (Network UPS Tools). The others need NUT's
`upsmon` logged in to that one. **Set up** does it over SSH on Debian and Ubuntu: installs nut-client if it isn't there,
writes nut.conf and upsmon.conf (the old ones are kept beside them once, as `.before-sirisai`), starts it with the machine,
and checks that the UPS's machine sees it listening. If that doesn't work, the old files go back.

**Practice** runs the real thing up to the last step: for a few seconds the shutdown command is swapped for one that only
leaves a mark, `upsmon` is told to shut this machine down, and the mark shows it would have. A listening machine (a
"secondary") told that only acts on itself, so the UPS and the other machines carry on. It won't do it unless upsmon has
restarted with the harmless command, nor on battery, and its "cut the UPS's power"
flag goes somewhere harmless too. The real command is put back whatever happens.

The machine with the UPS plugged in is left alone: it runs its own shutdown.

The work runs detached on the server, since installing can outlast one SSH command, and says how it's going in
/run/sirisai-power-cut (no passwords in it). The UPS's password goes over ssh's stdin like sudo's (app/ssh/sudo.py), never
in a command, the audit log or SirisAI's state; it's kept only in the server's own upsmon.conf, which NUT needs.
"""

from __future__ import annotations

import re
import shlex
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from app.ssh import sudo
from app.ssh.client import SshHost, sudo_check, sudo_prefix

if TYPE_CHECKING:
    from app.core.siris import SirisAI

STATE = "power_cut_shutdown"
Action = Literal["setup", "practice", "remove"]
WAIT_S = 170.0
EVERY_S = 3.0
PROGRESS = "/run/sirisai-power-cut"
OURS = "# Written by SirisAI: safe shutdown in a power cut"
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}")
_USER = re.compile(r"[A-Za-z0-9._-]{1,64}")
_PASSWORD = re.compile(r"[^\s\"\\#\x00-\x1f\x7f]{1,64}")

_COMMON = r"""
PATH=/usr/sbin:/sbin:/usr/bin:/bin:$PATH; export PATH; umask 027
say() { umask 022; echo "$1" > "$PROGRESS.new"; mv "$PROGRESS.new" "$PROGRESS"; umask 027; }
fail() { say "failed $1"; exit 1; }
conf=/etc/nut/upsmon.conf
unit() { for u in nut-monitor nut-client; do systemctl cat "$u.service" >/dev/null 2>&1 && { echo "$u"; return; }; done; }
listening() { seen=$(upsc -c "$UPS" 2>/dev/null) || return 1; for ip in 127.0.0.1 $(hostname -I); do echo "$seen" | grep -qxF "$ip" && return 0; done; return 1; }
wait_listening() { i=0; while [ $i -lt 20 ]; do systemctl is-active -q "$u" && listening && return 0; sleep 1; i=$((i+1)); done; return 1; }
gone() { i=0; while pgrep -x upsmon >/dev/null; do [ $i -lt 10 ] || return 1; sleep 1; i=$((i+1)); done; }
[ -d /run/systemd/system ] || fail "This machine doesn't use systemd, so it has to be set up by hand."
"""

_SETUP = r"""
say "working"
[ -f /etc/nut/nut.conf ] && grep -Eq '^ *MODE *= *"?(standalone|netserver)' /etc/nut/nut.conf && fail "This machine looks after a UPS itself, so it's been left alone."
if ! command -v upsmon >/dev/null || ! command -v upsc >/dev/null; then
  command -v apt-get >/dev/null || fail "SirisAI can only set this up on Debian or Ubuntu. On a NAS, turn on UPS support in its own settings."
  say "installing"
  DEBIAN_FRONTEND=noninteractive apt-get install -y nut-client >/dev/null 2>&1 || { apt-get update >/dev/null 2>&1; DEBIAN_FRONTEND=noninteractive apt-get install -y nut-client >/dev/null 2>&1; } || fail "nut-client wouldn't install."
  say "working"
fi
upsc "$UPS" ups.status >/dev/null 2>&1 || fail "This machine can't reach the UPS. Where the UPS is shared, allow this machine's address."
u=$(unit); [ -n "$u" ] || fail "nut-client is installed, but its service isn't there."
for f in "$conf" /etc/nut/nut.conf; do
  [ -f "$f" ] && ! grep -qF "$OURS" "$f" && [ ! -f "$f.before-sirisai" ] && cp -p "$f" "$f.before-sirisai"
  rm -f "$f.undo"; [ -f "$f" ] && cp -p "$f" "$f.undo"
done
role=secondary; case "$(dpkg-query -W -f='${Version}' nut-client 2>/dev/null)" in 2.[0-7].*) role=slave;; esac
printf '%s\nMODE=netclient\n' "$OURS" > /etc/nut/nut.conf.new
{ printf '%s\n' "$OURS"; printf 'MONITOR %s 1 %s "%s" %s\n' "$UPS" "$UPS_USER" "$UPS_PASSWORD" "$role"
  printf 'MINSUPPLIES 1\nSHUTDOWNCMD "/sbin/shutdown -h +0"\nPOLLFREQ 5\nPOLLFREQALERT 5\nHOSTSYNC 15\nDEADTIME 15\nPOWERDOWNFLAG /etc/killpower\nRBWARNTIME 43200\nNOCOMMWARNTIME 300\nFINALDELAY 5\n'; } > "$conf.new"
chown root:nut "$conf.new" /etc/nut/nut.conf.new; chmod 640 "$conf.new" /etc/nut/nut.conf.new
mv "$conf.new" "$conf"; mv /etc/nut/nut.conf.new /etc/nut/nut.conf
systemctl enable "$u" >/dev/null 2>&1
if systemctl restart "$u" && wait_listening; then rm -f "$conf.undo" /etc/nut/nut.conf.undo; say "done"; exit 0; fi
for f in "$conf" /etc/nut/nut.conf; do if [ -f "$f.undo" ]; then mv "$f.undo" "$f"; else rm -f "$f"; fi; done
systemctl restart "$u" >/dev/null 2>&1 || systemctl disable --now "$u" >/dev/null 2>&1
fail "The UPS wouldn't let this machine listen. Check the user name and password, and that this machine's address is allowed. Nothing was changed."
"""

_PRACTICE = r"""
say "working"
mark=/run/sirisai-power-cut-mark
u=$(unit); [ -n "$u" ] && [ -f "$conf" ] && grep -qF "$OURS" "$conf" || fail "Set this machine up first."
grep -Eq '^ *MONITOR .* (primary|master) *$' "$conf" && fail "This machine looks after a UPS itself, so it's been left alone."
UPS=$(sed -n 's/^MONITOR \([^ ]*\) .*/\1/p' "$conf" | head -1)
[ -x /sbin/shutdown ] && grep -q '^SHUTDOWNCMD "/sbin/shutdown -h +0"$' "$conf" || fail "The shutdown command isn't the one SirisAI wrote. Set it up again."
case "$(upsc "$UPS" ups.status 2>/dev/null)" in *OL*) ;; "") fail "This machine can't reach the UPS.";; *) fail "The UPS is on battery now, so this isn't the time to practise.";; esac
rm -f "$mark"; cp -p "$conf" "$conf.real"
back() { [ -f "$conf.real" ] && mv "$conf.real" "$conf"; systemctl stop "$u"; gone; systemctl start "$u"; }
trap 'back; exit 1' HUP INT TERM
sed -e "s|^SHUTDOWNCMD .*|SHUTDOWNCMD \"touch $mark\"|" -e 's/^FINALDELAY .*/FINALDELAY 0/' -e "s|^POWERDOWNFLAG .*|POWERDOWNFLAG $mark-flag|" "$conf.real" > "$conf"
grep -qxF "SHUTDOWNCMD \"touch $mark\"" "$conf" && systemctl stop "$u" || { back; fail "Couldn't get ready to practise."; }
gone || { back; fail "Another copy of upsmon is running on this machine, so it isn't safe to practise."; }
systemctl start "$u" && wait_listening || { back; fail "It isn't listening to the UPS."; }
upsmon -c fsd >/dev/null 2>&1
i=0; while [ ! -e "$mark" ] && [ $i -lt 25 ]; do sleep 1; i=$((i+1)); done
worked=no; [ -e "$mark" ] && worked=yes
rm -f "$mark" "$mark-flag"; back; trap - HUP INT TERM
[ $worked = yes ] || fail "It was told to shut down, and didn't. It's listening again, but don't count on it."
wait_listening || fail "It would have shut down, but it isn't listening again. Set it up again."
say "done"
"""

_REMOVE = r"""
say "working"
[ -f "$conf" ] && grep -qF "$OURS" "$conf" || fail "SirisAI didn't set this machine up, so it's been left alone."
u=$(unit); [ -n "$u" ] && systemctl disable --now "$u" >/dev/null 2>&1
for f in "$conf" /etc/nut/nut.conf; do if [ -f "$f.before-sirisai" ]; then mv "$f.before-sirisai" "$f"; else rm -f "$f"; fi; done
if [ -f "$conf" ] && grep -Eq '^ *MONITOR ' "$conf"; then systemctl enable --now "$u" >/dev/null 2>&1; fi
say "done"
"""

_BODY = {"setup": _SETUP, "practice": _PRACTICE, "remove": _REMOVE}
_MARK = "@@sirisai-ups"
# Reads the password (after sudo's own line, if that's still there), then leaves the work running and lets go of ssh.
_START = (f'while IFS= read -r line; do [ "$line" = "{_MARK}" ] && break; done; IFS= read -r UPS_PASSWORD; export UPS_PASSWORD; '
          'rm -f "$PROGRESS"; echo starting > "$PROGRESS"; chmod 644 "$PROGRESS"; setsid sh -c "$BODY" </dev/null >/dev/null 2>&1 & echo started')


def script(action: Action, ups: str, host: str, user: str) -> str:
    known = {"PROGRESS": PROGRESS, "OURS": OURS, "UPS": f"{ups}@{host}", "UPS_USER": user, "BODY": _COMMON + _BODY[action]}
    return "; ".join(f"{k}={shlex.quote(v)}; export {k}" for k, v in known.items()) + "; " + _START


def _checked(ups: str, host: str, user: str, password: str) -> None:
    for ok, words in ((_NAME.fullmatch(ups), "The UPS's name"), (_HOST.fullmatch(host), "The UPS's address"), (_USER.fullmatch(user), "The user name"),
                      (_PASSWORD.fullmatch(password), "The password")):
        if not ok:
            raise ValueError(f"{words} has something in it NUT can't use.")


def _start(siris: "SirisAI", host: SshHost, action: Action, text: str, password: str) -> None:
    client = siris.ssh_client
    what = {"setup": "set up safe shutdown", "practice": "practise a safe shutdown", "remove": "undo the safe shutdown"}[action]
    result = sudo.run(client, host, lambda h: sudo_check(h, "sh") + f"{sudo_prefix(h)}sh -c {shlex.quote(text)}", what, timeout=20,  # type: ignore[arg-type]
                      feed=f"{_MARK}\n{password}\n")
    if result["exit_code"] != 0 or "started" not in result["stdout"]:
        raise RuntimeError((result["stderr"] or result["stdout"]).strip()[-300:] or "It didn't start.")


def _follow(siris: "SirisAI", host: SshHost) -> str:
    """'done', or why it failed."""
    until = time.monotonic() + WAIT_S
    while time.monotonic() < until:
        time.sleep(EVERY_S)
        said = siris.ssh_client.run(host.name, f"cat {PROGRESS}", timeout=10)["stdout"].strip()  # type: ignore[union-attr]
        if said == "done":
            return "done"
        if said.startswith("failed "):
            return said.removeprefix("failed ")
    return f"It hasn't finished after {int(WAIT_S // 60)} minutes. Try again in a while."


def run(siris: "SirisAI", server: str, action: Action, ups: str = "ups", ups_host: str = "", user: str = "monuser", password: str = "") -> dict[str, Any]:
    if not siris.settings.ssh_allow_changes:
        raise PermissionError("Changes over SSH are turned off (SIRISAI_SSH_ALLOW_CHANGES=false).")
    host = siris.ssh_client.find(server)  # type: ignore[union-attr]
    if action == "setup":
        _checked(ups, ups_host, user, password)
        if ups_host == host.host:
            raise ValueError(f"The UPS is plugged into {host.name}, so it runs its own shutdown.")
    kept = _kept(siris)
    if action != "setup" and host.name not in kept:
        raise ValueError(f"Set {host.name} up first.")
    _start(siris, host, action, script(action, ups, ups_host, user), password)
    said = _follow(siris, host)
    now = datetime.now(UTC).isoformat(timespec="seconds")
    kept = _kept(siris)
    if said == "done" and action == "remove":
        kept.pop(host.name, None)
    elif action == "practice":
        kept[host.name] = {**kept.get(host.name, {}), "practised_at": now, "practice": "worked" if said == "done" else said}
    elif action == "setup" and said == "done":
        kept[host.name] = {"set_up_at": now, "ups": ups, "ups_host": ups_host}
    siris.state.set(STATE, kept)
    siris.audit.record("power_cut_shutdown", {"server": host.name, "action": action, "ups": ups, "ups_host": ups_host, "user": user},
                       result=said if said == "done" else None, error=None if said == "done" else said, trigger="the user's tap in SirisOS")
    if said != "done":
        raise RuntimeError(said)
    return page(siris)


def _kept(siris: "SirisAI") -> dict[str, dict[str, Any]]:
    return dict(siris.state.get(STATE) or {})


def page(siris: "SirisAI") -> dict[str, Any]:
    kept = _kept(siris)
    return {"servers": [{"name": h.name, "host": h.host, "set_up": h.name in kept, **{k: kept.get(h.name, {}).get(k) for k in ("set_up_at", "ups_host", "practised_at", "practice")}}
                        for h in siris.ssh_client.hosts]}  # type: ignore[union-attr]
