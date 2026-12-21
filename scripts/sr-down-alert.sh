#!/usr/bin/env bash
# Sends a Telegram message when the site goes down, and again when it's back.
# Native install only: the site counts as "meant to be up" while its pid files exist
# (./site.sh stop removes them, a crash or a reboot leaves them), so a stop on purpose never alerts.
#
#   scripts/sr-down-alert.sh check       one check (what the timer runs)
#   scripts/sr-down-alert.sh test        sends a test message
#   scripts/sr-down-alert.sh install     a systemd user timer, every 5 minutes
#   scripts/sr-down-alert.sh uninstall
#
# Settings (in SR_HOME/settings.env): SR_ALERT_TELEGRAM_TOKEN (a bot token from @BotFather) and
# SR_ALERT_TELEGRAM_CHAT (your chat id). Without them the script does nothing.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SR_HOME="${SR_HOME:-${SR_NATIVE_HOME:-$HOME/.local/share/shadowrealms}}"
SETTINGS="$SR_HOME/settings.env"
get() { [ -f "$SETTINGS" ] && sed -n "s/^\(export \)\{0,1\}$1=//p" "$SETTINGS" | tail -1 | sed "s/^'\(.*\)'$/\1/; s/^\"\(.*\)\"$/\1/"; }
TOKEN="$(get SR_ALERT_TELEGRAM_TOKEN)"; CHAT="$(get SR_ALERT_TELEGRAM_CHAT)"
STATE="$SR_HOME/run/alert.state"
PORT="$(get SR_HTTP_PORT)"; PORT="${PORT:-8080}"

send() {
  [ -n "$TOKEN" ] && [ -n "$CHAT" ] || { echo "sr-down-alert: no SR_ALERT_TELEGRAM_TOKEN/CHAT in settings.env" >&2; return 1; }
  curl -s -m 20 -o /dev/null -w '%{http_code}' "https://api.telegram.org/bot$TOKEN/sendMessage" \
    --data-urlencode "chat_id=$CHAT" --data-urlencode "text=$1" --data-urlencode "disable_notification=${SR_ALERT_SILENT:-false}" | grep -q '^200$'
}

check() {
  [ -f "$SR_HOME/run/backend.pid" ] || { rm -f "$STATE"; return 0; }   # stopped on purpose
  local now=up
  curl -sf -m 10 -o /dev/null "http://127.0.0.1:$PORT/api/version" || {
    sleep 30; curl -sf -m 10 -o /dev/null "http://127.0.0.1:$PORT/api/version" || now=down; }
  local was; was="$(cat "$STATE" 2>/dev/null || echo up)"
  [ "$now" = "$was" ] && return 0
  if [ "$now" = down ]; then
    send "ShadowRealms is down (no answer from the site for 30 s). Start it with ./site.sh start." || return 1
  else
    send "ShadowRealms is back up." || return 1
  fi
  echo "$now" >"$STATE"
}

UNIT="$HOME/.config/systemd/user/sr-down-alert"
case "${1:-}" in
  check) check ;;
  test) send "ShadowRealms alert test: this is how a down alert reaches you." && echo sent ;;
  install)
    mkdir -p "$(dirname "$UNIT")"
    printf '[Unit]\nDescription=ShadowRealms down alert\n\n[Service]\nType=oneshot\nEnvironment=SR_HOME=%s\nExecStart=%s check\n' "$SR_HOME" "$ROOT/scripts/sr-down-alert.sh" >"$UNIT.service"
    printf '[Unit]\nDescription=ShadowRealms down alert every 5 minutes\n\n[Timer]\nOnBootSec=3min\nOnUnitActiveSec=5min\n\n[Install]\nWantedBy=timers.target\n' >"$UNIT.timer"
    systemctl --user daemon-reload && systemctl --user enable --now sr-down-alert.timer && echo "installed: every 5 minutes" ;;
  uninstall)
    systemctl --user disable --now sr-down-alert.timer 2>/dev/null; rm -f "$UNIT.service" "$UNIT.timer"
    systemctl --user daemon-reload; echo removed ;;
  *) sed -n '2,12p' "$0"; exit 2 ;;
esac
