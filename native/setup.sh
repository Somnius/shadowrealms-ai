#!/usr/bin/env bash
# First-run setup for the native install, after native/build.sh. Creates SR_HOME/settings.env,
# the database, Redis's config and the data folders.
#
#   native/setup.sh                      a new, empty install: settings from env.template with
#                                        fresh random secrets, an empty database with the schema
#   native/setup.sh --from-docker DIR    move an existing Docker install over: DIR/.env becomes
#                                        settings.env, and the database (pg_dump through docker),
#                                        ChromaDB data, invite codes and the built frontend are copied.
#                                        The Docker install is only read, never changed.
#
# Models are not copied: SR_MODELS_DIR (default SR_HOME/models) should have voice/ (the speech
# models) and laya/model (the classifier). With --from-docker it points at DIR/data, so nothing
# is duplicated. Ports default to 8080 (web), 5000, 5432, 6379, 8000, 5055; set SR_*_PORT in
# settings.env to change them, or pass them to setup.sh (SR_HTTP_PORT=58080 native/setup.sh ...).
set -euo pipefail

SR_HOME="${SR_HOME:-$HOME/.local/share/shadowrealms}"
REPO="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
RT="$SR_HOME/runtime"; DATA="$SR_HOME/data"; PG="$RT/pgsql/bin"
FROM=""
[ "${1:-}" = "--from-docker" ] && FROM="$(cd "${2:?usage: setup.sh --from-docker DIR}" && pwd)"

[ -x "$RT/venv-backend/bin/python" ] || { echo "Build the runtime first: native/build.sh" >&2; exit 1; }
[ -d "$DATA/pg" ] && { echo "$DATA/pg already exists: setup has run before" >&2; exit 1; }
mkdir -p "$DATA/chroma" "$DATA/redis" "$DATA/chronicle_archive" "$DATA/voice-cache" "$SR_HOME/logs" "$SR_HOME/run"
umask 077
PYTHON="$RT/venv-backend/bin/python"

# --- settings.env -------------------------------------------------------------------------
if [ -n "$FROM" ]; then
  cp "$FROM/.env" "$SR_HOME/settings.env"
  printf '\n# native install (native/setup.sh --from-docker %s)\nSR_MODELS_DIR=%s\nVOICE_MODELS_DIR=%s\nLAYA_MODEL_DIR=%s\n' \
    "$FROM" "$FROM/data" "$FROM/data/voice/models" "$FROM/data/laya/model" >> "$SR_HOME/settings.env"
else
  "$PYTHON" - "$REPO/env.template" "$SR_HOME/settings.env" <<'EOF'
import re, secrets, sys
src, dst = sys.argv[1], sys.argv[2]
fresh = {
    "FLASK_SECRET_KEY": secrets.token_urlsafe(48), "JWT_SECRET_KEY": secrets.token_urlsafe(48),
    "POSTGRES_PASSWORD": secrets.token_urlsafe(24), "POSTGRES_USER": "sr_" + secrets.token_hex(4),
    "POSTGRES_DB": "shadowrealms", "SPEECH_SECRET": secrets.token_urlsafe(32), "DATABASE_TYPE": "postgresql",
}
out = []
for line in open(src, encoding="utf-8"):
    m = re.match(r"^([A-Z_]+)=", line)
    if m and m.group(1) in fresh:
        line = f"{m.group(1)}={fresh.pop(m.group(1))}\n"
    out.append(line)
out += [f"{k}={v}\n" for k, v in fresh.items()]
open(dst, "w", encoding="utf-8").write("".join(out))
EOF
fi
for p in SR_HTTP_PORT SR_BACKEND_PORT SR_PG_PORT SR_REDIS_PORT SR_CHROMA_PORT SR_SPEECH_PORT; do
  [ -n "${!p:-}" ] && printf '%s=%s\n' "$p" "${!p}" >> "$SR_HOME/settings.env"   # ports given to setup.sh
done
chmod 600 "$SR_HOME/settings.env"
get() { sed -n "s/^$1=//p" "$SR_HOME/settings.env" | tail -1 | sed "s/^['\"]//; s/['\"]\$//"; }
"$PYTHON" "$REPO/native/render_env.py" "$SR_HOME"
# shellcheck disable=SC1091
. "$SR_HOME/run/ports.env"

# --- PostgreSQL ---------------------------------------------------------------------------
PGUSER_="$(get POSTGRES_USER)"; PGDB="$(get POSTGRES_DB)"
if [ -n "$FROM" ]; then
  # before the database is created here: a Docker problem then leaves nothing to clean up
  echo "copying the database from the Docker install (pg_dump)..."
  ( cd "$FROM" && docker compose exec -T postgresql sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' ) > "$SR_HOME/run/import.dump" \
    || { rm -f "$SR_HOME/run/import.dump"; echo "pg_dump from the Docker install failed (is it running?). No database was created: fix it and run setup.sh again." >&2; exit 1; }
fi
# a failure from here on removes the half-made database, so setup.sh can simply be run again
undo() {
  "$PG/pg_ctl" -D "$DATA/pg" -m fast -w stop >/dev/null 2>&1 || true
  rm -rf "$DATA/pg" "$SR_HOME/run/import.dump" "$SR_HOME/run/pw"
  echo "setup failed: the new database was removed again. Fix the problem above and run setup.sh again." >&2
}
trap undo EXIT
get POSTGRES_PASSWORD > "$SR_HOME/run/pw"
"$PG/initdb" -D "$DATA/pg" -U "$PGUSER_" --pwfile="$SR_HOME/run/pw" -A scram-sha-256 -E UTF8 --locale=C.UTF-8 >"$SR_HOME/logs/initdb.log"
rm -f "$SR_HOME/run/pw"
# UTC, not the host's zone initdb picked: stored times are UTC everywhere in the code
printf "listen_addresses = '127.0.0.1'\nunix_socket_directories = '%s'\ntimezone = 'UTC'\n" "$SR_HOME/run" >> "$DATA/pg/postgresql.conf"
"$PG/pg_ctl" -D "$DATA/pg" -l "$SR_HOME/logs/postgres.log" -o "-p $SR_PG_PORT" -w start >/dev/null
export PGPASSWORD; PGPASSWORD="$(get POSTGRES_PASSWORD)"
"$PG/createdb" -h 127.0.0.1 -p "$SR_PG_PORT" -U "$PGUSER_" "$PGDB"
if [ -n "$FROM" ]; then
  "$PG/pg_restore" -h 127.0.0.1 -p "$SR_PG_PORT" -U "$PGUSER_" -d "$PGDB" --no-owner "$SR_HOME/run/import.dump"
  rm -f "$SR_HOME/run/import.dump"
else
  "$PG/psql" -q -h 127.0.0.1 -p "$SR_PG_PORT" -U "$PGUSER_" -d "$PGDB" -v ON_ERROR_STOP=1 -f "$REPO/backend/init_postgresql_schema.sql" >/dev/null
fi
echo "database: $("$PG/psql" -h 127.0.0.1 -p "$SR_PG_PORT" -U "$PGUSER_" -d "$PGDB" -Atc \
  "select count(*) from information_schema.tables where table_schema='public'") tables"
"$PG/pg_ctl" -D "$DATA/pg" -m fast -w stop >/dev/null

# --- Redis, ChromaDB, frontend, invites ---------------------------------------------------
printf 'bind 127.0.0.1\nprotected-mode yes\ndir %s\nsave 900 1\n' "$DATA/redis" > "$DATA/redis.conf"
if [ -n "$FROM" ]; then
  cp -a "$FROM/data/vector_db/." "$DATA/chroma/"
  [ -d "$FROM/data/chronicle_archive" ] && cp -a "$FROM/data/chronicle_archive/." "$DATA/chronicle_archive/"
  # recorded voice clips and the spoken-line cache (the speech service's VOICE_CACHE_DIR)
  for d in clips tts; do
    if [ -d "$FROM/data/voice/cache/$d" ]; then
      mkdir -p "$DATA/voice-cache/$d" && cp -an "$FROM/data/voice/cache/$d/." "$DATA/voice-cache/$d/"
    fi
  done
  # the proxy in front, as Docker's nginx trusted it (set_real_ip_from), unless settings.env names one
  if ! grep -q '^SR_TRUSTED_PROXY=' "$SR_HOME/settings.env"; then
    tp=$(sed -n 's/^[[:space:]]*set_real_ip_from[[:space:]]\+\([^;]*\);.*/\1/p' "$FROM/nginx/nginx.conf" 2>/dev/null | grep -v '^127\.' | head -1 || true)
    if [ -n "$tp" ]; then printf 'SR_TRUSTED_PROXY=%s\n' "$tp" >> "$SR_HOME/settings.env"; echo "trusted proxy: $tp (from nginx.conf)"; fi
  fi
  cp "$FROM/backend/invites.json" "$SR_HOME/invites.json"
fi
[ -f "$SR_HOME/invites.json" ] || cp "$REPO/backend/invites.template.json" "$SR_HOME/invites.json"
umask 022
if [ ! -d "$SR_HOME/web" ]; then
  if [ -n "$FROM" ] && [ -f "$FROM/frontend/build/index.html" ]; then cp -a "$FROM/frontend/build" "$SR_HOME/web"
  elif [ -f "$REPO/frontend/build/index.html" ]; then cp -a "$REPO/frontend/build" "$SR_HOME/web"
  else echo "note: no built frontend found; build it ((cd frontend && npm ci && npm run build), or scripts/build-frontend.sh with Docker) and copy frontend/build to $SR_HOME/web"
  fi
fi
trap - EXIT

echo
echo "Done. Settings: $SR_HOME/settings.env (keep it private)."
echo "Invite codes: $SR_HOME/invites.json (registration needs one; replace the example codes)."
echo "Start with: SR_HOME=$SR_HOME native/sr-native.sh start   ->  http://localhost:$SR_HTTP_PORT"
