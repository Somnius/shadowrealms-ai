#!/usr/bin/env bash
# ShadowRealms without Docker: start, stop and check the native processes.
#
#   native/sr-native.sh start | stop | restart | status | logs [name] | update
#
# update: after pulling new code. Brings the runtime up to date (native/build.sh), builds the
# frontend into SR_HOME/web and restarts. Needs npm.
#
# Everything lives under SR_HOME: runtime/ (native/build.sh), settings.env and data/ (native/setup.sh),
# logs/, run/ (rendered settings and pid files) and web/ (the built frontend). Ports come from
# settings.env (SR_HTTP_PORT, SR_BACKEND_PORT, SR_PG_PORT, SR_REDIS_PORT, SR_CHROMA_PORT, SR_SPEECH_PORT).
# Speech starts when SPEECH_SECRET is set and the speech runtime is built (native/build.sh --voice).
set -euo pipefail

SR_HOME="${SR_HOME:-$HOME/.local/share/shadowrealms}"
REPO="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
RT="$SR_HOME/runtime"; DATA="$SR_HOME/data"; LOGS="$SR_HOME/logs"; RUN="$SR_HOME/run"
[ -f "$SR_HOME/settings.env" ] || { echo "No $SR_HOME/settings.env: run native/setup.sh first" >&2; exit 1; }
mkdir -p "$LOGS" "$RUN"

render() {
  "$RT/venv-backend/bin/python" "$REPO/native/render_env.py" "$SR_HOME"
  # shellcheck disable=SC1091
  . "$RUN/ports.env"
}

# "boot id + start time" of a pid: tells our process from another one that got the same pid later
# (after a reboot or crash the pid files stay behind). scripts/sr-backup.sh has the same check.
pid_id() {
  local t; t=$(sed 's/^.*) //' "/proc/$1/stat" 2>/dev/null | cut -d' ' -f20) || true
  [ -n "$t" ] && echo "$(cat /proc/sys/kernel/random/boot_id) $t"
}

# A pid file without its .start file is from an older version of this script: only the pid is checked.
alive() {
  local p; p=$(cat "$RUN/$1.pid" 2>/dev/null) || return 1
  [ -n "$p" ] && kill -0 "$p" 2>/dev/null || return 1
  [ ! -f "$RUN/$1.start" ] || [ "$(cat "$RUN/$1.start")" = "$(pid_id "$p")" ]
}

# rotate_log FILE: a log over 20 MB becomes FILE.1 (one old copy kept). Only called for a service
# that is not running, so nothing still writes to the moved file.
rotate_log() {
  if [ -f "$1" ] && [ "$(wc -c <"$1")" -gt 20971520 ]; then mv -f "$1" "$1.1"; fi
}

# spawn NAME COMMAND...: runs it in the background at low priority and saves its pid
spawn() {
  local name=$1; shift
  alive "$name" && { echo "  $name: already running"; return; }
  rotate_log "$LOGS/$name.log"
  [ "$name" = backend ] && rotate_log "$LOGS/backend-app.log"
  nohup nice -n 10 "$@" >>"$LOGS/$name.log" 2>&1 &
  echo $! >"$RUN/$name.pid"
  pid_id $! >"$RUN/$name.start" || rm -f "$RUN/$name.start"
}

wait_for() {  # NAME COMMAND
  for _ in $(seq 240); do
    if eval "$2" >/dev/null 2>&1; then echo "  $1: up"; return 0; fi
    sleep 0.25
  done
  echo "  $1: not up after 60 s, see $LOGS/$1.log" >&2; return 1
}

speech_wanted() {
  [ -x "$RT/venv-speech/bin/uvicorn" ] && grep -q "^export SPEECH_SECRET='\?[^' ]" "$RUN/speech.env"
}

# Stored times are UTC everywhere in the code, so PostgreSQL runs in UTC whatever the host's zone is
# (initdb writes the host's zone into postgresql.conf). Installs made before this get the line here.
pg_utc() {
  grep -q "^timezone = 'UTC'" "$DATA/pg/postgresql.conf" && return 0
  printf "timezone = 'UTC'\n" >> "$DATA/pg/postgresql.conf"
  if "$RT/pgsql/bin/pg_ctl" -D "$DATA/pg" status >/dev/null 2>&1; then "$RT/pgsql/bin/pg_ctl" -D "$DATA/pg" reload >/dev/null; fi
}

start() {
  local t0; t0=$(date +%s.%N)
  render
  pg_utc
  if ! "$RT/pgsql/bin/pg_ctl" -D "$DATA/pg" status >/dev/null 2>&1; then
    rotate_log "$LOGS/postgres.log"
    nice -n 10 "$RT/pgsql/bin/pg_ctl" -D "$DATA/pg" -l "$LOGS/postgres.log" -o "-p $SR_PG_PORT" -w start >/dev/null
  fi
  echo "  postgres: up"
  spawn redis "$RT/bin/redis-server" "$DATA/redis.conf" --port "$SR_REDIS_PORT"
  spawn chroma "$RT/venv-backend/bin/chroma" run --path "$DATA/chroma" --host 127.0.0.1 --port "$SR_CHROMA_PORT"
  # No /status port here: the backend reads the status file, and the port would clash with chroma's default.
  TZ=UTC SR_MONITOR_PORT=0 SR_STATUS_FILE="$LOGS/system_status.json" spawn monitor "$RT/venv-backend/bin/python" "$REPO/monitoring/monitor.py" --run
  wait_for redis "$RT/bin/redis-cli -p $SR_REDIS_PORT ping"
  wait_for chroma "curl -sf 127.0.0.1:$SR_CHROMA_PORT/api/v2/heartbeat"
  # shellcheck disable=SC1091
  ( cd "$REPO/backend" && . "$RUN/backend.env" && spawn backend "$RT/venv-backend/bin/gunicorn" -c gunicorn.conf.py wsgi:app )
  if speech_wanted; then
    # shellcheck disable=SC1091
    ( cd "$REPO/speech" && . "$RUN/speech.env" && spawn speech taskset -c 0-7 "$RT/venv-speech/bin/uvicorn" app.main:app \
        --host 127.0.0.1 --port "$SR_SPEECH_PORT" --workers 1 --no-access-log )
  fi
  SR_HTTP_PORT=$SR_HTTP_PORT SR_BACKEND=127.0.0.1:$SR_BACKEND_PORT SR_WEB_ROOT="$SR_HOME/web" SR_TRUSTED_PROXY="$SR_TRUSTED_PROXY" \
    spawn web "$RT/bin/caddy" run --config "$REPO/native/Caddyfile" --adapter caddyfile
  wait_for backend "curl -sf 127.0.0.1:$SR_BACKEND_PORT/health"
  wait_for web "curl -sf 127.0.0.1:$SR_HTTP_PORT/api/version"
  if speech_wanted; then
    wait_for speech "curl -sf -o /dev/null -H \"X-Speech-Secret: \$(. $RUN/speech.env; echo \$SPEECH_SECRET)\" 127.0.0.1:$SR_SPEECH_PORT/health"
  fi
  awk -v a="$t0" -v b="$(date +%s.%N)" -v p="$SR_HTTP_PORT" \
    'BEGIN{printf "ShadowRealms (native) is up on http://localhost:%s in %.1f s\n", p, b-a}'
}

# stop_group SECONDS NAME...: SIGTERM, wait until they are gone, SIGKILL what is left after SECONDS.
# The pid files go at once (scripts/sr-down-alert.sh reads a missing backend.pid as "stopped on purpose").
stop_group() {
  local secs=$1 n p left=() still; shift
  for n in "$@"; do
    if alive "$n"; then p=$(cat "$RUN/$n.pid"); kill "$p" 2>/dev/null || true; left+=("$n:$p"); fi
    rm -f "$RUN/$n.pid" "$RUN/$n.start"
  done
  for _ in $(seq $((secs * 4))); do
    still=()
    for n in ${left[@]+"${left[@]}"}; do
      if kill -0 "${n#*:}" 2>/dev/null; then still+=("$n"); else echo "  ${n%%:*}: stopped"; fi
    done
    left=(${still[@]+"${still[@]}"})
    [ ${#left[@]} -eq 0 ] && return 0
    sleep 0.25
  done
  for n in "${left[@]}"; do
    pkill -KILL -P "${n#*:}" 2>/dev/null || true; kill -KILL "${n#*:}" 2>/dev/null || true
    echo "  ${n%%:*}: killed (still running after $secs s)"
  done
}

# Returns only when every process is gone: a start that comes while the old backend still finishes
# a request (gunicorn's graceful timeout is 30 s) finds the port taken.
stop() {
  stop_group 5 web
  stop_group 35 speech backend
  stop_group 10 monitor chroma redis
  "$RT/pgsql/bin/pg_ctl" -D "$DATA/pg" -m fast -w stop >/dev/null 2>&1 && echo "  postgres: stopped" || true
}

# After a code update: runtime, frontend, restart. The new frontend is built first and swapped in
# with two renames, so a failed build leaves the running site as it was.
update() {
  command -v npm >/dev/null || { echo "npm is needed to build the frontend" >&2; exit 1; }
  local nm="$REPO/frontend/node_modules" voice=()
  if [ -d "$nm" ] && [ ! -w "$nm" ]; then  # left behind by Docker, owned by root
    rmdir "$nm" 2>/dev/null || { echo "$nm belongs to another user. Once: sudo rm -rf $nm" >&2; exit 1; }
  fi
  [ -x "$RT/venv-speech/bin/uvicorn" ] && voice=(--voice)   # build.sh keeps Whisper where it is
  SR_HOME="$SR_HOME" "$REPO/native/build.sh" ${voice[@]+"${voice[@]}"}
  echo; echo "== frontend"
  rm -rf "$SR_HOME/web.new" "$SR_HOME/web.old"
  ( cd "$REPO/frontend" && nice -n 10 npm ci --no-audit --no-fund \
      && nice -n 10 npm run build -- --outDir "$SR_HOME/web.new" --emptyOutDir )
  [ -f "$SR_HOME/web.new/index.html" ] || { echo "the frontend build left no index.html" >&2; exit 1; }
  [ ! -d "$SR_HOME/web" ] || mv "$SR_HOME/web" "$SR_HOME/web.old"
  mv "$SR_HOME/web.new" "$SR_HOME/web"
  rm -rf "$SR_HOME/web.old"
  echo; echo "== restart"
  stop; start
}

status() {
  render
  for n in redis chroma monitor backend speech web; do
    if alive $n; then echo "  $n: running (pid $(cat "$RUN/$n.pid"))"; else echo "  $n: stopped"; fi
  done
  "$RT/pgsql/bin/pg_ctl" -D "$DATA/pg" status >/dev/null 2>&1 && echo "  postgres: running" || echo "  postgres: stopped"
  curl -s -o /dev/null -w "  site: http://localhost:$SR_HTTP_PORT/ -> %{http_code}\n" --max-time 5 "127.0.0.1:$SR_HTTP_PORT/" || true
}

case "${1:-}" in
  start) start ;;
  stop) stop ;;
  restart) stop; start ;;
  status) status ;;
  logs) tail -n 100 -f "$LOGS/${2:-backend}.log" ;;
  update) update ;;
  *) sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
