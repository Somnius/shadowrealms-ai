#!/usr/bin/env bash
# ShadowRealms without Docker: start, stop and check the native processes.
#
#   native/sr-native.sh start | stop | restart | status | logs [name]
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

alive() { [ -f "$RUN/$1.pid" ] && kill -0 "$(cat "$RUN/$1.pid")" 2>/dev/null; }

# spawn NAME COMMAND...: runs it in the background at low priority and saves its pid
spawn() {
  local name=$1; shift
  alive "$name" && { echo "  $name: already running"; return; }
  nohup nice -n 10 "$@" >>"$LOGS/$name.log" 2>&1 &
  echo $! >"$RUN/$name.pid"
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

start() {
  local t0; t0=$(date +%s.%N)
  render
  "$RT/pgsql/bin/pg_ctl" -D "$DATA/pg" status >/dev/null 2>&1 \
    || nice -n 10 "$RT/pgsql/bin/pg_ctl" -D "$DATA/pg" -l "$LOGS/postgres.log" -o "-p $SR_PG_PORT" -w start >/dev/null
  echo "  postgres: up"
  spawn redis "$RT/bin/redis-server" "$DATA/redis.conf" --port "$SR_REDIS_PORT"
  spawn chroma "$RT/venv-backend/bin/chroma" run --path "$DATA/chroma" --host 127.0.0.1 --port "$SR_CHROMA_PORT"
  SR_STATUS_FILE="$LOGS/system_status.json" spawn monitor "$RT/venv-backend/bin/python" "$REPO/monitoring/monitor.py" --run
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

stop() {
  for n in web speech backend monitor chroma redis; do
    if alive $n; then kill "$(cat "$RUN/$n.pid")"; echo "  $n: stopped"; fi
    rm -f "$RUN/$n.pid"
  done
  "$RT/pgsql/bin/pg_ctl" -D "$DATA/pg" -m fast -w stop >/dev/null 2>&1 && echo "  postgres: stopped" || true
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
  *) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
