#!/usr/bin/env bash
#
# ShadowRealms AI — start all Docker Compose services (detached).
# Run from anywhere: ./docker-up.sh   or   bash docker-up.sh
# Extra args are passed through (e.g. ./docker-up.sh --build).
# --dirs-only: only create the data folders (./site.sh start uses it).

set -e

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

# Docker creates a missing bind-mount folder as root, and then the backup script and the speech
# container (uid 1000) can't write there.
mkdir -p data/logs data/vector_db data/backups data/voice/models data/voice/cache 2>/dev/null \
  && [ -w data ] && [ -w data/backups ] && [ -w data/voice/cache ] \
  || echo "note: data/ isn't writable by $(id -un), so backups and voices can fail: see \"data/ belongs to root\" in RUNNING.md" >&2
[ "${1:-}" = --dirs-only ] && exit 0

exec docker compose up -d "$@"
