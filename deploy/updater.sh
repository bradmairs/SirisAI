#!/usr/bin/env bash
# The updater: applies an update SirisAI asked for, and rolls it back if the
# new version doesn't come up healthy. SirisAI runs in a container and can't
# rebuild itself, so it writes data/sirisai/update/request.json and this
# script, run every minute by cron on the server, does the rest.
#
#   ./updater.sh once        process a waiting request, if there is one
#   ./updater.sh install     add the every-minute cron entry
#   ./updater.sh auto        install, and have SirisAI ask by itself each night (make auto-update)
#   ./updater.sh update      update both apps now, to the newest of main (make update)
#   ./updater.sh uninstall   remove it
#
# An update: refuse if either checkout has local edits; fast-forward each app
# to its release tag; rebuild and restart; then check both apps answer with
# the version they should be, and SirisAI's tool-selection eval is no worse
# than before. Any failure puts both checkouts back, rebuilds, and says why in
# status.json, which SirisAI reads and reports. It can be for either app or
# both (NEXT_VERSION): SirisOS has releases of its own.
#
# The apps can run together from this folder, or each from its own checkout's
# docker-compose.yml (NEXT_VERSION). Docker says which, and where they are, so
# there's nothing to set.
set -uo pipefail
cd "$(dirname "$0")"
DEPLOY=$(pwd)
AI_SRC=${AI_SRC:-$(cd .. && pwd)}

running_from() {  # running_from <service>: the folder its container was started from
  local dir
  dir=$(docker ps --filter "label=com.docker.compose.service=$1" --format '{{.Label "com.docker.compose.project.working_dir"}}' 2>/dev/null | head -1)
  [ -n "$dir" ] || dir=$(docker ps -a --filter "label=com.docker.compose.service=$1" --format '{{.Label "com.docker.compose.project.working_dir"}}' 2>/dev/null | head -1)
  printf '%s' "$dir"
}

setting() {  # setting <file> <name>: one value from an env file, without running it as a script
  [ -f "$1" ] && sed -n "s/^$2=//p" "$1" | tail -1 | sed "s/^[\"']//; s/[\"'][[:space:]]*$//"
}

ai_dir=$(running_from sirisai)
case "$ai_dir" in
  "$DEPLOY") STACK=together ;;
  "$AI_SRC") STACK=apart ;;
  "") if [ -f .env ]; then STACK=together; else STACK=apart; fi ;;
  *) echo "SirisAI runs from $ai_dir, so use the updater there, not this one." >&2; exit 1 ;;
esac
if [ "$STACK" = together ]; then
  [ -f .env ] && { set -a; . ./.env; set +a; }
  UPDATE_DIR=${UPDATE_DIR:-$DEPLOY/data/sirisai/update}
  OS_SRC=${SIRISOS_SRC:-../../SirisOS}
else
  UPDATE_DIR=${UPDATE_DIR:-$AI_SRC/data/update}
  OS_SRC=${SIRISOS_SRC:-$(running_from sirisos)}
  OS_SRC=${OS_SRC:-../../../SirisOS/SirisOS}
  SIRISAI_API_KEY=${SIRISAI_API_KEY:-$(setting "$AI_SRC/.env" SIRISAI_API_KEY)}
fi
case "$OS_SRC" in /*) ;; *) OS_SRC="$DEPLOY/$OS_SRC" ;; esac
[ "$STACK" = apart ] && SIRISOS_PORT=${SIRISOS_PORT:-$(setting "$OS_SRC/.env" SIRISOS_PORT)}
COMPOSE=${COMPOSE:-docker compose}
HEALTH_TIMEOUT=${HEALTH_TIMEOUT:-180}
AI_URL=${AI_URL:-http://localhost:${SIRISAI_PORT:-8000}}
OS_URL=${OS_URL:-http://localhost:${SIRISOS_PORT:-8094}}
REQ="$UPDATE_DIR/request.json"
WORK="$UPDATE_DIR/request.processing.json"
STATUS="$UPDATE_DIR/status.json"
LOG="$UPDATE_DIR/update.log"

log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" >>"$LOG"; }

status() {  # status <state> <detail>
  python3 - "$STATUS" "$1" "$2" "${target:-}" "${from:-}" "$LOG" "${os_target:-}" <<'PY'
import json, sys, datetime
path, state, detail, version, from_version, log, sirisos_version = sys.argv[1:]
try:
    tail = "".join(open(log).readlines()[-40:])
except OSError:
    tail = ""
out = {"state": state, "detail": detail, "version": version, "from_version": from_version, "sirisos_version": sirisos_version or None, "log_tail": tail}
now = datetime.datetime.now(datetime.timezone.utc).isoformat()
out["finished_at" if state != "running" else "started_at"] = now
json.dump(out, open(path, "w"), indent=2)
PY
}

field() { python3 -c 'import json,sys; v=json.load(open(sys.argv[1])).get(sys.argv[2]); print("" if v is None else v)' "$1" "$2"; }

ai_get() { curl -fsS --max-time 10 -H "Authorization: Bearer ${SIRISAI_API_KEY:-}" "$@"; }

sirisos_version() {  # what's running
  curl -fsS --max-time 5 "$OS_URL/health" 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("version",""))' 2>/dev/null
}

sirisos_ok() {  # SirisOS answers, with the version its checkout says, and serves its page
  local version want
  curl -fsS --max-time 5 "$OS_URL/health" >/dev/null 2>&1 || return 1
  version=$(sirisos_version)
  want=$(tr -d '[:space:]' <"$OS_SRC/VERSION" 2>/dev/null)
  [ -z "$version" ] || [ -z "$want" ] || [ "$version" = "$want" ] || return 1
  curl -fsS --max-time 5 -o /dev/null "$OS_URL/" 2>/dev/null
}

healthy() {  # healthy <expected version>: wait for both apps, each on the version it should be
  local deadline=$(( $(date +%s) + HEALTH_TIMEOUT )) version
  while [ "$(date +%s)" -lt "$deadline" ]; do
    if curl -fsS --max-time 5 "$AI_URL/health" >/dev/null 2>&1 && sirisos_ok; then
      version=$(ai_get "$AI_URL/siris/status" 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("version",""))' 2>/dev/null)
      [ -z "$1" ] || [ "$version" = "$1" ] && return 0
    fi
    sleep "${HEALTH_POLL:-5}"
  done
  return 1
}

rebuild() {  # both apps, or with each in its own folder only the one that's changing
  if [ "$STACK" = together ]; then
    $COMPOSE build >>"$LOG" 2>&1 && $COMPOSE up -d >>"$LOG" 2>&1
    return
  fi
  if [ -n "${ai_changes:-}" ]; then ( cd "$AI_SRC" && $COMPOSE build && $COMPOSE up -d ) >>"$LOG" 2>&1 || return 1; fi
  if [ -n "${os_changes:-}" ]; then ( cd "$OS_SRC" && $COMPOSE build && $COMPOSE up -d ) >>"$LOG" 2>&1 || return 1; fi
}

# SirisAI's container runs as root, so it may have made this folder first: give it to whoever runs the updater.
own_dir() {
  local id
  mkdir -p "$UPDATE_DIR" 2>/dev/null && [ -w "$UPDATE_DIR" ] && return 0
  id=$(docker ps -q --filter "label=com.docker.compose.service=sirisai" 2>/dev/null | head -1)
  [ -n "$id" ] && docker exec "$id" sh -c "mkdir -p /app/data/update && chown -R $(id -u):$(id -g) /app/data/update" 2>/dev/null
  [ -w "$UPDATE_DIR" ] || { echo "I can't write to $UPDATE_DIR" >&2; return 1; }
}

rollback() {  # rollback <why>
  log "rolling back: $1"
  git -C "$AI_SRC" reset -q --hard "$old_ai" >>"$LOG" 2>&1
  [ -n "${old_os:-}" ] && git -C "$OS_SRC" reset -q --hard "$old_os" >>"$LOG" 2>&1
  if rebuild && healthy "$from"; then
    status rolled_back "$1; rolled back to $from"
  else
    status failed "$1, and the rollback to $from didn't come back healthy either"
  fi
  finish
}

finish() { rm -f "$WORK"; rmdir "$UPDATE_DIR/.lock" 2>/dev/null; exit 0; }

# A server that restarted mid-update leaves its lock behind, and nothing would ever update again. An hour is far longer
# than an update takes.
clear_stale() {
  [ -d "$UPDATE_DIR/.lock" ] && [ -n "$(find "$UPDATE_DIR/.lock" -maxdepth 0 -mmin +60 2>/dev/null)" ] || return 0
  rmdir "$UPDATE_DIR/.lock" 2>/dev/null
  [ -f "$WORK" ] || return 0
  target=$(field "$WORK" version); from=$(field "$WORK" from_version); os_target=$(field "$WORK" sirisos_version)
  log "the last update was cut off"
  status failed "the server stopped partway through the update"
  rm -f "$WORK"
}

once() {
  clear_stale
  [ -f "$REQ" ] || exit 0
  mkdir "$UPDATE_DIR/.lock" 2>/dev/null || exit 0  # another run is on it
  mv "$REQ" "$WORK"
  target=$(field "$WORK" version); from=$(field "$WORK" from_version); baseline=$(field "$WORK" baseline_selection_accuracy)
  os_target=$(field "$WORK" sirisos_version)
  names=""; [ "$target" != "$from" ] && names="SirisAI $target"
  [ -n "$os_target" ] && names="${names:+$names and }SirisOS $os_target"
  log "update requested: ${names:-nothing new} (from SirisAI $from)"
  status running "updating to ${names:-$target}"

  for src in "$AI_SRC" "$OS_SRC"; do
    if [ -d "$src/.git" ] && [ -n "$(git -C "$src" status --porcelain --untracked-files=no 2>/dev/null)" ]; then
      status skipped "$src has local edits, so I left it alone. Commit or stash them, then ask again"; finish
    fi
  done
  old_ai=$(git -C "$AI_SRC" rev-parse HEAD)
  old_os=""; [ -d "$OS_SRC/.git" ] && old_os=$(git -C "$OS_SRC" rev-parse HEAD)

  # Everything that could stop it is checked before anything changes.
  if [ "$target" != "$from" ]; then
    git -C "$AI_SRC" fetch -q --tags origin >>"$LOG" 2>&1 || { status skipped "couldn't fetch from GitHub"; finish; }
    git -C "$AI_SRC" rev-parse -q --verify "refs/tags/v$target" >/dev/null || { status skipped "there's no v$target tag"; finish; }
  fi
  if [ -n "$os_target" ]; then
    [ -n "$old_os" ] || { status skipped "there's no SirisOS checkout at $OS_SRC"; finish; }
    git -C "$OS_SRC" fetch -q --tags origin >>"$LOG" 2>&1 || { status skipped "couldn't fetch SirisOS from GitHub"; finish; }
    git -C "$OS_SRC" rev-parse -q --verify "refs/tags/v$os_target" >/dev/null || { status skipped "there's no SirisOS v$os_target tag"; finish; }
    git -C "$OS_SRC" merge -q --ff-only "v$os_target" >>"$LOG" 2>&1 || { status skipped "SirisOS v$os_target isn't a fast-forward from its checkout (local commits?)"; finish; }
  fi
  if [ "$target" != "$from" ] && ! git -C "$AI_SRC" merge -q --ff-only "v$target" >>"$LOG" 2>&1; then
    [ -n "$os_target" ] && git -C "$OS_SRC" reset -q --hard "$old_os" >>"$LOG" 2>&1
    status skipped "v$target isn't a fast-forward from this checkout (local commits?)"; finish
  fi
  # An older SirisAI asks without naming SirisOS's version: its newest, as before.
  if [ -n "$old_os" ] && [ -z "$os_target" ]; then git -C "$OS_SRC" pull -q --ff-only >>"$LOG" 2>&1 || log "SirisOS didn't pull (kept as it was)"; fi

  ai_changes=""; [ "$target" != "$from" ] && ai_changes=yes
  os_changes=""; [ -n "$old_os" ] && { [ -n "$os_target" ] || [ "$(git -C "$OS_SRC" rev-parse HEAD)" != "$old_os" ]; } && os_changes=yes
  rebuild || rollback "the build failed"
  healthy "$target" || rollback "${names:-SirisAI $target} didn't come up healthy within ${HEALTH_TIMEOUT}s"
  if [ -n "$baseline" ] && [ "$target" != "$from" ]; then
    accuracy=$(ai_get -X POST "$AI_URL/siris/evals/run?selection_only=true" 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["selection"]["accuracy"])' 2>/dev/null)
    [ -n "$accuracy" ] || rollback "the selection eval didn't run on $target"
    python3 -c 'import sys; sys.exit(0 if float(sys.argv[1]) >= float(sys.argv[2]) else 1)' "$accuracy" "$baseline" \
      || rollback "tool selection got worse on $target ($baseline% -> $accuracy%)"
  fi
  log "updated to ${names:-$target}"
  # Each build leaves the image it replaced behind, a gigabyte or so a time. Only these apps', and only unused ones.
  for project in siris sirisai sirisos; do docker image prune -f --filter "label=com.docker.compose.project=$project" >>"$LOG" 2>&1; done
  status updated "${accuracy:+tool selection $accuracy%}"
  rm -f "$UPDATE_DIR/latest.json"  # looked up again in a minute: SirisOS's running version just changed
  finish
}

# Each app's newest release tag, through git on the server (4.5): it already has access to the repos, so SirisAI can see
# a new release of a private repo without a GitHub token. At most once an hour. SirisOS's comes with the version
# that's running (NEXT_VERSION).
newest_tag() {  # newest_tag <checkout>
  git -C "$1" ls-remote --tags --refs origin 'v*' 2>/dev/null | awk -F/ '{print $3}' | sed 's/^v//' \
        | python3 -c 'import sys, re
vs = [v.strip() for v in sys.stdin if v.strip()]
ok = [(tuple(int(p) for p in v.split(".")), v) for v in vs if re.fullmatch(r"\d+\.\d+\.\d+", v)]
print(max(ok)[1] if ok else "")' 2>/dev/null
}

latest_tag() {
  local out="$UPDATE_DIR/latest.json" tag os_tag="" os_now=""
  [ -f "$out" ] && [ -z "$(find "$out" -mmin +55 2>/dev/null)" ] && return 0
  tag=$(newest_tag "$AI_SRC")
  if [ -d "$OS_SRC/.git" ]; then os_tag=$(newest_tag "$OS_SRC"); os_now=$(sirisos_version); fi
  [ -n "$tag$os_tag" ] && printf '{"version": "%s", "sirisos": "%s", "sirisos_running": "%s", "checked_at": "%s", "via": "git"}\n' \
    "$tag" "$os_tag" "$os_now" "$(date -u +%FT%TZ)" >"$out"
}

install() {
  own_dir || return 1
  ( crontab -l 2>/dev/null | grep -v '# siris-updater'; echo "* * * * * \"$DEPLOY/updater.sh\" once >/dev/null 2>&1 # siris-updater" ) | crontab -
}

by_hand() {  # both apps to the newest of main, now
  local src
  for src in "$AI_SRC" "$OS_SRC"; do
    [ -d "$src/.git" ] || { echo "There's no checkout at $src" >&2; return 1; }
    echo "Getting the newest $(basename "$src")"
    git -C "$src" pull --ff-only || return 1
  done
  if [ "$STACK" = together ]; then $COMPOSE build && $COMPOSE up -d; return; fi
  for src in "$AI_SRC" "$OS_SRC"; do
    echo "Rebuilding $(basename "$src")"
    ( cd "$src" && $COMPOSE build && $COMPOSE up -d ) || return 1
  done
}

nightly() {  # tell SirisAI to ask by itself, as Settings > Update by themselves does; it wins over .env
  local n page="" pin=""
  for n in 1 2 3 4 5 6 7 8 9 10 11 12; do
    page=$(ai_get "$AI_URL/siris/settings" 2>/dev/null) && break
    sleep "${HEALTH_POLL:-5}"  # it may have only just restarted
  done
  [ -n "$page" ] || return 1
  if [ "$(printf '%s' "$page" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("pin_enabled"))' 2>/dev/null)" = True ]; then
    read -r -s -p "Your SirisAI PIN: " pin; echo
  fi
  printf '%s' "$pin" | python3 -c 'import json,sys; print(json.dumps({"changes": {"update_mode": "auto"}, "pin": sys.stdin.read() or None}))' \
    | ai_get -X PUT -H 'Content-Type: application/json' --data-binary @- "$AI_URL/siris/settings" >/dev/null 2>&1
}

case "${1:-once}" in
  # The heartbeat tells SirisAI (and SirisOS's Update button) the updater is installed and running.
  once) own_dir || exit 1; date -u +%FT%TZ >"$UPDATE_DIR/heartbeat"; latest_tag; once ;;
  update) by_hand && install && echo "Updated. The updater runs every minute." ;;
  install) install && echo "Installed: the updater runs every minute (crontab -l to see it)." ;;
  auto)
    install || exit 1
    if nightly; then echo "Done: SirisAI and SirisOS update themselves overnight."
    else echo "The updater is installed, but SirisAI didn't take the setting (a wrong PIN?). Try again, or in SirisAI: Settings > Daily > Update by themselves: auto." >&2; exit 1; fi ;;
  uninstall)
    crontab -l 2>/dev/null | grep -v '# siris-updater' | crontab -
    echo "Removed the updater's cron entry." ;;
  *) echo "usage: $0 once|update|install|auto|uninstall" >&2; exit 2 ;;
esac
