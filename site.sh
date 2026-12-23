#!/usr/bin/env bash
#
# ShadowRealms AI — start, stop and check the whole site.
#
#   ./site.sh start     start Docker if needed, every container, and wait for the backend. With LM Studio it
#                       also starts LM Studio and loads its models (--no-ai skips that); with the local gate
#                       (LOCAL_GATE_SESSION in .env, native: settings.env) nothing is preloaded: llama-swap loads models on demand
#   ./site.sh stop      stop every container (data stays in the volumes and data/)
#   ./site.sh restart   stop, then start
#   ./site.sh status    containers, the site's answer, the AI servers, and the autostart setting
#   ./site.sh logs [service]   follow the logs (all services, or one: backend, nginx, ...)
#   ./site.sh autostart on|off   on: the containers come back whenever Docker starts (restart: unless-stopped);
#                       off: only when started here (restart: no). Saved as SR_RESTART in .env.
#   ./site.sh update    native install, after pulling new code: update the runtime, build the frontend,
#                       restart (Docker: see "After a code update" in RUNNING.md)
#   ./site.sh gui       the same in a small zenity window
#   ./site.sh install-launcher   add "ShadowRealms" to the app launcher (opens the gui)
#   ./site.sh mode [docker|native]   which install the commands above drive (SR_MODE in .env).
#                       native: native/sr-native.sh with SR_HOME (default ~/.local/share/shadowrealms),
#                       no Docker at all; it starts only from here (docs/NATIVE.md)
#
# The voice container (profile "voice") is included when SPEECH_SECRET is set in .env.
# See RUNNING.md.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

PROFILES=()
if [ -f .env ] && grep -q '^SPEECH_SECRET=.\+' .env; then
  PROFILES=(--profile voice)
fi

compose() { docker compose "${PROFILES[@]}" "$@"; }

native_mode() { [ -f .env ] && [ "$(sed -n 's/^SR_MODE=//p' .env | tail -1)" = native ]; }
NATIVE() { SR_HOME="${SR_NATIVE_HOME:-$HOME/.local/share/shadowrealms}" "$ROOT/native/sr-native.sh" "$@"; }

need_docker() {
  if docker info >/dev/null 2>&1; then
    return
  fi
  # docker.service is not enabled at boot; the first call through docker.socket starts it.
  echo "Docker is not running, waiting for it to start..."
  for _ in $(seq 1 30); do
    docker info >/dev/null 2>&1 && return
    sleep 1
  done
  echo "Docker did not start. Try: sudo systemctl start docker" >&2
  exit 1
}

site_url() {
  local port=80
  if native_mode; then
    port=$(sed -n 's/^SR_HTTP_PORT=//p' "${SR_NATIVE_HOME:-$HOME/.local/share/shadowrealms}/settings.env" 2>/dev/null | tail -1)
    port=${port:-8080}
  fi
  [ "$port" = 80 ] && echo "http://localhost/" || echo "http://localhost:$port/"
}

site_answer() {
  local code version url
  url=$(site_url)
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$url" || true)
  version=$(curl -s --max-time 5 "${url}api/version" | sed -n 's/.*"version":"\([^"]*\)".*/\1/p' || true)
  echo "Site: $url -> ${code:-no answer}${version:+, backend $version}"
}

uses_gate() {
  local f=.env
  if native_mode; then f="${SR_NATIVE_HOME:-$HOME/.local/share/shadowrealms}/settings.env"; fi
  [ -f "$f" ] && grep -q '^LOCAL_GATE_SESSION=.\+' "$f"
}

host_ai() {
  if uses_gate; then
    if curl -s --max-time 3 http://localhost:6262/gate/status >/dev/null; then
      echo "Local gate: running (models load on the first request)"
    else
      echo "Local gate: not answering on :6262 (systemctl --user start llama-swap oc-gate)"
    fi
  elif curl -s --max-time 3 http://localhost:1234/v1/models >/dev/null; then
    echo "LM Studio: running"
  else
    echo "LM Studio: not answering on :1234 (run: lms server start, then load the models, see RUNNING.md)"
  fi
  native_mode && return 0  # the native install doesn't use Ollama
  if curl -s --max-time 3 http://localhost:11434/api/tags >/dev/null; then
    echo "Ollama: running"
  else
    echo "Ollama: not answering on :11434"
  fi
}

wait_backend() {
  local id state
  id=$(compose ps -q backend)
  for _ in $(seq 1 90); do
    state=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$id" 2>/dev/null || true)
    case "$state" in
      healthy|running) echo "Backend: $state"; return ;;
    esac
    sleep 2
  done
  echo "Backend is not healthy after 3 minutes. Check: ./site.sh logs backend" >&2
  return 1
}

# LM Studio runs on the host, not in Docker. Start its server and load the two models
# the README lists, unless they are already loaded. Skipped when lms is not installed.
LMS="$(command -v lms || echo "$HOME/.lmstudio/bin/lms")"
start_lm_studio() {
  if [ ! -x "$LMS" ]; then
    echo "LM Studio: lms not found, skipped"
    return
  fi
  "$LMS" server start
  local loaded
  loaded=$("$LMS" ps --json 2>/dev/null || true)
  if ! grep -q 'llama-krikri-8b-instruct' <<<"$loaded"; then
    "$LMS" load llama-krikri-8b-instruct -y --context-length "${KRIKRI_CONTEXT:-32768}"
  fi
  if ! grep -q 'text-embedding-bge-m3' <<<"$loaded"; then
    "$LMS" load text-embedding-bge-m3 -y
  fi
}

start() {
  if native_mode; then
    host_ai; NATIVE start; site_answer; return
  fi
  if uses_gate; then
    host_ai
  elif [ "${1:-}" != "--no-ai" ]; then
    start_lm_studio
  fi
  need_docker
  ./docker-up.sh --dirs-only
  compose up -d
  wait_backend
  site_answer
  host_ai
}

stop() {
  if native_mode; then NATIVE stop; return; fi
  need_docker
  compose stop
}

status() {
  if native_mode; then
    NATIVE status; echo; site_answer; host_ai; echo "Install: native (starts only from here)"; return
  fi
  # Ask systemd, not docker: any docker call wakes the daemon through its socket,
  # and the containers (unless autostart is off) would come up with it.
  if ! systemctl is-active --quiet docker.service; then
    echo "Docker is not running, so the site is down. Start it with: ./site.sh start"
    host_ai
    return
  fi
  compose ps -a --format 'table {{.Name}}\t{{.Status}}'
  echo
  site_answer
  host_ai
  echo "Autostart with Docker: $(autostart_state)"
}

autostart_state() {
  [ "$(sed -n 's/^SR_RESTART=//p' .env 2>/dev/null | tail -1)" = no ] && echo off || echo on
}

autostart() {
  if native_mode; then echo "The native install starts only from here (./site.sh start)."; return; fi
  local policy
  case "${1:-}" in
    on) policy=unless-stopped ;;
    off) policy=no ;;
    *) echo "usage: ./site.sh autostart on|off" >&2; exit 2 ;;
  esac
  if grep -q '^SR_RESTART=' .env; then
    sed -i "s/^SR_RESTART=.*/SR_RESTART=$policy/" .env
  else
    printf '\n# on: containers come back whenever Docker starts; no: only with ./site.sh start\nSR_RESTART=%s\n' "$policy" >> .env
  fi
  need_docker
  local ids
  ids=$(compose ps -aq)
  # the existing containers too, so it applies without recreating them
  [ -z "$ids" ] || docker update --restart "$policy" $ids >/dev/null
  echo "Autostart with Docker: $1"
}

# Runs one ./site.sh command for the gui and shows how it went.
gui_run() {
  local out rc=0
  out=$("$ROOT/site.sh" "$@" 2>&1) || rc=$?
  if [ $rc -eq 0 ]; then
    zenity --info --title "ShadowRealms" --width 420 --text "$(tail -6 <<<"$out")" 2>/dev/null || true
  else
    zenity --error --title "ShadowRealms" --width 420 --text "$(tail -10 <<<"$out")" 2>/dev/null || true
  fi
}

gui() {
  command -v zenity >/dev/null || { echo "zenity is not installed" >&2; exit 1; }
  local up choice
  while true; do
    up=no
    if native_mode; then
      local st; st=$(NATIVE status 2>/dev/null || true)
      grep -q "backend: running" <<<"$st" && up=yes
    elif systemctl is-active --quiet docker.service && [ -n "$(compose ps -q --status running backend 2>/dev/null)" ]; then
      up=yes
    fi
    choice=$(zenity --list --title "ShadowRealms" --width 460 --height 380 \
      --text "Site running: $up      $(native_mode && echo "Install: native" || echo "Autostart with Docker: $(autostart_state)")" \
      --column "Action" --column "" \
      "Start" "start the site and wait for it" \
      "Stop" "stop the site (data is kept)" \
      "Restart" "stop, then start" \
      "Status" "containers, site, AI servers" \
      "Open site" "the site in the browser" \
      "Autostart on" "come back whenever Docker starts" \
      "Autostart off" "start only from here" \
      2>/dev/null) || return 0
    case "$choice" in
      "Start") gui_run start ;;
      "Stop") zenity --question --title "ShadowRealms" --text "Stop the site? Nobody can play until it is started again." 2>/dev/null && gui_run stop ;;
      "Restart") gui_run restart ;;
      "Status") "$ROOT/site.sh" status 2>&1 | zenity --text-info --title "ShadowRealms status" --width 560 --height 400 2>/dev/null || true ;;
      "Open site") xdg-open "$(site_url)" >/dev/null 2>&1 & ;;
      "Autostart on") gui_run autostart on ;;
      "Autostart off") gui_run autostart off ;;
      *) return 0 ;;
    esac
  done
}

install_launcher() {
  local d="$HOME/.local/share/applications"
  mkdir -p "$d"
  printf '%s\n' "[Desktop Entry]" "Type=Application" "Name=ShadowRealms" \
    "Comment=Start, stop and check the ShadowRealms site" "Exec=$ROOT/site.sh gui" \
    "Icon=applications-games" "Terminal=false" "Categories=Game;" > "$d/shadowrealms.desktop"
  echo "Launcher added: $d/shadowrealms.desktop"
}

case "${1:-}" in
  start) start "${2:-}" ;;
  stop) stop ;;
  restart) stop; start "${2:-}" ;;
  status) status ;;
  update)
    native_mode || { echo "update is for the native install. For Docker see \"After a code update\" in RUNNING.md" >&2; exit 2; }
    NATIVE update; site_answer ;;
  logs) if native_mode; then NATIVE logs "${2:-backend}"; else need_docker; shift; compose logs -f --tail 100 "$@"; fi ;;
  mode)
    case "${2:-}" in
      native|docker)
        [ -f .env ] || { echo "no .env here (see README quick start)" >&2; exit 1; }
        if grep -q '^SR_MODE=' .env; then sed -i "s/^SR_MODE=.*/SR_MODE=$2/" .env
        else printf '\n# docker or native: which install ./site.sh drives\nSR_MODE=%s\n' "$2" >> .env; fi
        echo "site.sh now drives the $2 install. Stop the other one first if it is running."
        if [ "$2" = native ] && [ "$(sed -n 's/^SR_RESTART=//p' .env | tail -1)" != no ]; then
          echo "Note: Docker autostart is on, so the containers would take port 80 back whenever Docker starts. Run './site.sh mode docker; ./site.sh autostart off; ./site.sh mode native' first."
        fi ;;
      "") native_mode && echo native || echo docker ;;
      *) echo "usage: ./site.sh mode [docker|native]" >&2; exit 2 ;;
    esac ;;
  autostart) autostart "${2:-}" ;;
  gui) gui ;;
  install-launcher) install_launcher ;;
  *)
    sed -n '3,/^# See RUNNING/p' "$0" | sed 's/^# \{0,1\}//'
    exit 1
    ;;
esac
