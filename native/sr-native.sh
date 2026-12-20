#!/usr/bin/env bash
# ShadowRealms without Docker: start, stop and check the native processes.
#
#   native/sr-native.sh start | stop | restart | status
#
# Everything lives under SR_HOME (runtime/, data/, logs/, run/). Ports (defaults for the trial,
# next to the Docker site): SR_HTTP_PORT 58080, backend 55000, PostgreSQL 55432, Redis 56379,
# ChromaDB 58000. The backend's settings come from $SR_HOME/run/backend.env; the built
# frontend is served from $SR_HOME/web.
set -euo pipefail

SR_HOME="${SR_HOME:-$HOME/dev/sr-native-run}"
REPO="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
RT="$SR_HOME/runtime"; DATA="$SR_HOME/data"; LOGS="$SR_HOME/logs"; RUN="$SR_HOME/run"
HTTP_PORT="${SR_HTTP_PORT:-58080}"; BACKEND_PORT=55000; PG_PORT=55432; REDIS_PORT=56379; CHROMA_PORT=58000
mkdir -p "$LOGS" "$RUN"

alive() { [ -f "$RUN/$1.pid" ] && kill -0 "$(cat "$RUN/$1.pid")" 2>/dev/null; }

# start NAME COMMAND...: runs it in the background at low priority, saves its pid
spawn() {
  local name=$1; shift
  alive "$name" && { echo "  $name: already running"; return; }
  nohup nice -n 10 "$@" >"$LOGS/$name.log" 2>&1 &
  echo $! >"$RUN/$name.pid"
}

wait_for() {  # NAME URL-or-command
  for _ in $(seq 120); do
    if eval "$2" >/dev/null 2>&1; then echo "  $1: up"; return 0; fi
    sleep 0.25
  done
  echo "  $1: not up after 30 s, see $LOGS/$1.log" >&2; return 1
}

start() {
  local t0; t0=$(date +%s.%N)
  "$RT/pgsql/bin/pg_ctl" -D "$DATA/pg" -l "$LOGS/postgres.log" -w status >/dev/null 2>&1 \
    || nice -n 10 "$RT/pgsql/bin/pg_ctl" -D "$DATA/pg" -l "$LOGS/postgres.log" -w start >/dev/null
  echo "  postgres: up"
  spawn redis "$RT/bin/redis-server" "$DATA/redis.conf"
  spawn chroma "$RT/venv-backend/bin/chroma" run --path "$DATA/chroma" --host 127.0.0.1 --port $CHROMA_PORT
  SR_STATUS_FILE="$LOGS/system_status.json" spawn monitor "$RT/venv-backend/bin/python" "$REPO/monitoring/monitor.py" --run
  wait_for redis "$RT/bin/redis-cli -p $REDIS_PORT ping"
  wait_for chroma "curl -sf 127.0.0.1:$CHROMA_PORT/api/v2/heartbeat"
  # shellcheck disable=SC1091
  ( cd "$REPO/backend" && . "$RUN/backend.env" && spawn backend "$RT/venv-backend/bin/gunicorn" -c gunicorn.conf.py wsgi:app )
  SR_HTTP_PORT=$HTTP_PORT SR_BACKEND=127.0.0.1:$BACKEND_PORT SR_WEB_ROOT="${SR_WEB_ROOT:-$SR_HOME/web}" \
    spawn web "$RT/bin/caddy" run --config "$REPO/native/Caddyfile" --adapter caddyfile
  # speech (voice) only when its settings exist; CPU-capped to 8 threads like the container
  if [ -f "$RUN/speech.env" ]; then
    # shellcheck disable=SC1091
    ( cd "$REPO/speech" && . "$RUN/speech.env" && spawn speech taskset -c 0-7 "$RT/venv-speech/bin/uvicorn" app.main:app \
        --host 127.0.0.1 --port "${SPEECH_PORT:-55055}" --workers 1 --no-access-log )
  fi
  wait_for backend "curl -sf 127.0.0.1:$BACKEND_PORT/health"
  wait_for web "curl -sf 127.0.0.1:$HTTP_PORT/api/version"
  awk -v a="$t0" -v b="$(date +%s.%N)" -v p="$HTTP_PORT" 'BEGIN{printf "ShadowRealms (native) is up on http://localhost:%s in %.1f s\n", p, b-a}'
}

stop() {
  for n in web speech backend monitor chroma redis; do
    if alive $n; then kill "$(cat "$RUN/$n.pid")"; echo "  $n: stopped"; fi
    rm -f "$RUN/$n.pid"
  done
  "$RT/pgsql/bin/pg_ctl" -D "$DATA/pg" -m fast -w stop >/dev/null 2>&1 && echo "  postgres: stopped" || true
}

status() {
  for n in redis chroma monitor backend speech web; do
    if alive $n; then echo "  $n: running (pid $(cat "$RUN/$n.pid"))"; else echo "  $n: stopped"; fi
  done
  "$RT/pgsql/bin/pg_ctl" -D "$DATA/pg" status >/dev/null 2>&1 && echo "  postgres: running" || echo "  postgres: stopped"
  curl -s -o /dev/null -w "  site: http://localhost:$HTTP_PORT/ -> %{http_code}\n" --max-time 5 "127.0.0.1:$HTTP_PORT/" || true
}

case "${1:-}" in
  start) start ;;
  stop) stop ;;
  restart) stop; start ;;
  status) status ;;
  *) sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
