#!/usr/bin/env bash
#
# ShadowRealms AI backups, for the native and the Docker install.
#
#   scripts/sr-backup.sh create [--tag TAG] [--no-voice] [--with-secrets]
#   scripts/sr-backup.sh list
#   scripts/sr-backup.sh verify NAME
#   scripts/sr-backup.sh restore NAME --yes
#   scripts/sr-backup.sh prune [KEEP]        keep the newest KEEP nightly backups (default 7)
#
# A backup is one .tar in SR_BACKUP_DIR (native: SR_HOME/backups, Docker: ./data/backups) with:
#   db.dump        pg_dump -Fc of the database
#   chroma.tar.gz  the ChromaDB data (ChromaDB is paused for the few seconds of the copy)
#   files.tar.gz   voice clips and chronicle archives (left out with --no-voice)
#   invites.json   the invite codes
#   secrets.env    only with --with-secrets: settings.env / .env (the file name then ends in -secrets)
#   manifest.json  version, install, PostgreSQL version, sha256 of every part
# The spoken-line cache isn't kept: it is made again on demand.
#
# Restore is only done here, never from the admin panel: it first makes a "pre-restore" backup,
# stops the site, restores the database and ChromaDB, and starts the site again.
# The install comes from SR_MODE in .env (./site.sh mode), like site.sh. See docs/BACKUPS.md.

set -euo pipefail
umask 077

ROOT="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"
cd "$ROOT"
SR_HOME="${SR_HOME:-${SR_NATIVE_HOME:-$HOME/.local/share/shadowrealms}}"
# KEY=value from the settings file, like native/render_env.py reads it ("export " and quotes allowed)
get() {
  [ -f "$SETTINGS" ] || return 0
  sed -n "s/^\(export \)\{0,1\}$1=//p" "$SETTINGS" | tail -1 | sed "s/^'\(.*\)'$/\1/; s/^\"\(.*\)\"$/\1/"
}
MODE="${SR_BACKUP_MODE:-$( [ -f .env ] && sed -n 's/^SR_MODE=//p' .env | tail -1)}"
MODE="${MODE:-docker}"
if [ "$MODE" = native ]; then
  SETTINGS="$SR_HOME/settings.env"
  PGBIN="$SR_HOME/runtime/pgsql/bin"
  PGPORT="$(sed -n "s/^export SR_PG_PORT=//p" "$SR_HOME/run/ports.env" 2>/dev/null | tr -d "'" | tail -1)"
  PGPORT="${PGPORT:-$(get SR_PG_PORT)}"; PGPORT="${PGPORT:-5432}"
  CHROMA_DIR="$SR_HOME/data/chroma"
  FILES_BASE="$SR_HOME/data"; FILES=(voice-cache/clips chronicle_archive)
  INVITES="$SR_HOME/invites.json"
else
  SETTINGS="$ROOT/.env"
  CHROMA_DIR="$ROOT/data/vector_db"
  FILES_BASE="$ROOT/data"; FILES=(voice/cache/clips chronicle_archive)
  INVITES="$ROOT/backend/invites.json"
fi
if [ "$MODE" = native ]; then DIR="${SR_BACKUP_DIR:-$(get SR_BACKUP_DIR)}"; DIR="${DIR:-$SR_HOME/backups}"
else DIR="${SR_BACKUP_DIR:-$(get SR_BACKUP_DIR)}"; DIR="${DIR:-$ROOT/data/backups}"; fi
PGUSER_="$(get POSTGRES_USER)"; PGDB_="$(get POSTGRES_DB)"
NAME_RE='^sr-(native|docker)-[0-9]{8}-[0-9]{6}(-[a-z0-9-]{1,32})?\.tar$'

die() { echo "sr-backup: $*" >&2; exit 1; }
need_name() { [[ "${1:-}" =~ $NAME_RE ]] || die "not a backup name: ${1:-}"; [ -f "$DIR/$1" ] || die "no such backup: $1"; }

pg_dump_to() {  # FILE
  if [ "$MODE" = native ]; then
    PGPASSWORD="$(get POSTGRES_PASSWORD)" "$PGBIN/pg_dump" -h 127.0.0.1 -p "$PGPORT" -U "$PGUSER_" -d "$PGDB_" -Fc -f "$1"
  else
    docker compose exec -T postgresql sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' >"$1"
  fi
}
pg_version() {
  if [ "$MODE" = native ]; then "$PGBIN/postgres" --version | awk '{print $3}'
  else docker compose exec -T postgresql postgres --version | awk '{print $3}'; fi
}

# ChromaDB is paused (not stopped) while its files are copied, and always resumed.
chroma_pause() {
  if [ "$MODE" = native ]; then
    local p; p=$(cat "$SR_HOME/run/chroma.pid" 2>/dev/null || true)
    if [ -n "$p" ] && kill -0 "$p" 2>/dev/null && kill -STOP "$p"; then echo "$p" >"$WORK/.chroma-paused"; return 0; fi
  else
    docker compose pause chromadb >/dev/null 2>&1 && { touch "$WORK/.chroma-paused"; return 0; }
  fi
  echo "sr-backup: ChromaDB isn't running or couldn't be paused: copying its files as they are" >&2
}
chroma_resume() {
  [ -f "$WORK/.chroma-paused" ] || return 0
  if [ "$MODE" = native ]; then kill -CONT "$(cat "$WORK/.chroma-paused")" 2>/dev/null || true
  else docker compose unpause chromadb >/dev/null 2>&1 || true; fi
  rm -f "$WORK/.chroma-paused"
}

create() {
  local tag="" voice=1 secrets=0
  while [ $# -gt 0 ]; do
    case "$1" in
      --tag) tag="${2:-}"; shift 2 ;;
      --no-voice) voice=0; shift ;;
      --with-secrets) secrets=1; shift ;;
      *) die "unknown option: $1" ;;
    esac
  done
  [ -z "$tag" ] || [[ "$tag" =~ ^[a-z0-9-]{1,24}$ ]] || die "tag: lowercase letters, digits and - only"
  [ "$secrets" = 1 ] && tag="${tag:+$tag-}secrets"
  mkdir -p "$DIR"
  exec 9>"$DIR/.lock"
  flock -n 9 || die "another backup is running"
  NAME="sr-$MODE-$(date +%Y%m%d-%H%M%S)${tag:+-$tag}.tar"
  WORK=$(mktemp -d "$DIR/.work.XXXXXX")
  trap 'chroma_resume; rm -rf "$WORK" "$DIR/$NAME.partial"' EXIT
  # room for it: twice the newest backup, or 1 GB
  local last need free
  last=$(find "$DIR" -maxdepth 1 -name 'sr-*.tar' -printf '%s\n' 2>/dev/null | sort -n | tail -1)
  need=$(( ${last:-0} * 2 > 1073741824 ? ${last:-0} * 2 : 1073741824 ))
  free=$(df -B1 --output=avail "$DIR" | tail -1)
  [ "$free" -gt "$need" ] || die "not enough free space in $DIR"

  pg_dump_to "$WORK/db.dump"
  [ -d "$CHROMA_DIR" ] && { chroma_pause; tar -C "$CHROMA_DIR" -czf "$WORK/chroma.tar.gz" .; chroma_resume; }
  if [ "$voice" = 1 ]; then
    local have=(); for f in "${FILES[@]}"; do [ -e "$FILES_BASE/$f" ] && have+=("$f"); done
    [ ${#have[@]} -eq 0 ] || tar -C "$FILES_BASE" -czf "$WORK/files.tar.gz" "${have[@]}"
  fi
  [ -f "$INVITES" ] && cp "$INVITES" "$WORK/invites.json"
  [ "$secrets" = 1 ] && cp "$SETTINGS" "$WORK/secrets.env"
  local version; version=$(sed -n 's/^VERSION=//p' "$ROOT/env.template" | tail -1)
  ( cd "$WORK" && python3 - "$MODE" "$version" "$(pg_version)" <<'PY'
import hashlib, json, os, sys, time
def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()
parts = {f: sha(f) for f in sorted(os.listdir(".")) if not f.startswith(".")}
json.dump({"format": 1, "install": sys.argv[1], "app_version": sys.argv[2], "postgres": sys.argv[3],
           "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "parts": parts}, open("manifest.json", "w"), indent=1)
PY
  )
  local parts=(); for f in manifest.json db.dump chroma.tar.gz files.tar.gz invites.json secrets.env; do [ -f "$WORK/$f" ] && parts+=("$f"); done
  tar -C "$WORK" -cf "$DIR/$NAME.partial" "${parts[@]}"
  mv "$DIR/$NAME.partial" "$DIR/$NAME"
  echo "$NAME $(du -h "$DIR/$NAME" | cut -f1)"
}

list() {
  [ -d "$DIR" ] || return 0
  find "$DIR" -maxdepth 1 -name 'sr-*.tar' -printf '%f %s %TY-%Tm-%Td %TH:%TM\n' | sort
}

verify() {
  need_name "${1:-}"
  local t rc=0; t=$(mktemp -d)
  tar -C "$t" -xf "$DIR/$1" || rc=$?
  [ $rc -eq 0 ] && { python3 - "$t" <<'PY' || rc=$?; }
import hashlib, json, os, sys
d = sys.argv[1]; m = json.load(open(os.path.join(d, "manifest.json")))
def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()
bad = [f for f, h in m["parts"].items() if sha(os.path.join(d, f)) != h]
if bad: sys.exit("checksum mismatch: " + ", ".join(bad))
print("ok", m["install"], m["app_version"], "postgres", m["postgres"], m["created"])
PY
  rm -rf "$t"
  return $rc
}

# stop/start the install this backup belongs to: on native its own sr-native.sh with this SR_HOME
# (site.sh follows .env, which may say docker or point at another home)
site_ctl() {
  if [ "$MODE" = native ]; then SR_HOME="$SR_HOME" "$ROOT/native/sr-native.sh" "$1"
  else ./site.sh "$1"; fi
}

# waits (up to 60 s) until the native backend, speech and ChromaDB processes are gone
wait_stopped() {
  [ "$MODE" = native ] || return 0
  local n p alive
  for _ in $(seq 120); do
    alive=0
    for n in backend speech chroma; do
      p=$(cat "$SR_HOME/run/$n.pid" 2>/dev/null || true)
      [ -n "$p" ] && kill -0 "$p" 2>/dev/null && alive=1
    done
    [ $alive = 0 ] && return 0
    sleep 0.5
  done
  return 1
}

restore() {
  local name="${1:-}"; need_name "$name"
  [ "${2:-}" = --yes ] || die "restore replaces the database and ChromaDB: run it with --yes"
  # 1. everything is checked and unpacked before the site is touched
  verify "$name" >/dev/null || die "$name doesn't pass verify"
  local t; t=$(mktemp -d "$DIR/.restore.XXXXXX")
  tar -C "$t" -xf "$DIR/$name"
  read -r was_install was_pg < <(python3 -c 'import json,sys;m=json.load(open(sys.argv[1]));print(m["install"],m["postgres"].split(".")[0])' "$t/manifest.json")
  [ "$was_install" = "$MODE" ] || { rm -rf "$t"; die "$name is from the $was_install install, this is $MODE"; }
  [ "$(pg_version | cut -d. -f1)" = "$was_pg" ] || { rm -rf "$t"; die "$name is from PostgreSQL $was_pg, this server is $(pg_version)"; }
  if [ -f "$t/chroma.tar.gz" ]; then mkdir "$t/chroma" && tar -C "$t/chroma" -xzf "$t/chroma.tar.gz"; fi
  # 2. a backup of what's there now, or no restore
  local pre; pre=$("$0" create --tag pre-restore) || { rm -rf "$t"; die "the pre-restore backup failed, nothing was changed"; }
  pre=${pre%% *}
  echo "pre-restore backup: $pre"
  # 3. from here on a failure says where it stopped and starts the site again
  local step="stopping the site"
  trap 'echo "sr-backup: restore failed while $step. Undo with: scripts/sr-backup.sh restore $pre --yes" >&2; rm -rf "$t"; site_ctl start >/dev/null 2>&1 || true' ERR
  set -E
  site_ctl stop
  wait_stopped || { step="waiting for the site to stop"; false; }
  step="restoring the database"
  if [ "$MODE" = native ]; then
    "$PGBIN/pg_ctl" -D "$SR_HOME/data/pg" status >/dev/null 2>&1 \
      || "$PGBIN/pg_ctl" -D "$SR_HOME/data/pg" -l "$SR_HOME/logs/postgres.log" -o "-p $PGPORT" -w start >/dev/null
    PGPASSWORD="$(get POSTGRES_PASSWORD)" "$PGBIN/pg_restore" -h 127.0.0.1 -p "$PGPORT" -U "$PGUSER_" -d "$PGDB_" \
      --clean --if-exists --single-transaction --no-owner "$t/db.dump"
  else
    docker compose up -d postgresql >/dev/null
    local ok=0
    for _ in $(seq 30); do
      docker compose exec -T postgresql sh -c 'pg_isready -U "$POSTGRES_USER"' >/dev/null 2>&1 && { ok=1; break; }
      sleep 1
    done
    [ $ok = 1 ] || false
    docker compose exec -T postgresql sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --single-transaction --no-owner' <"$t/db.dump"
  fi
  step="putting ChromaDB back"
  local old=""
  if [ -d "$t/chroma" ]; then
    old="$CHROMA_DIR.old-$(date +%s)"
    [ -d "$CHROMA_DIR" ] && mv "$CHROMA_DIR" "$old"
    mv "$t/chroma" "$CHROMA_DIR"
  fi
  step="putting the files back"
  [ -f "$t/files.tar.gz" ] && tar -C "$FILES_BASE" -xzf "$t/files.tar.gz"
  [ -f "$t/invites.json" ] && cp "$t/invites.json" "$INVITES"
  step="starting the site"
  trap - ERR
  set +E
  rm -rf "$t"
  site_ctl start
  if [ -n "$old" ] && [ -d "$old" ]; then
    rm -rf "$old" 2>/dev/null || echo "sr-backup: couldn't remove $old (owned by another user?): remove it by hand" >&2
  fi
  echo "restored $name"
}

prune() {
  local keep="${1:-7}"; [[ "$keep" =~ ^[0-9]+$ ]] && [ "$keep" -ge 1 ] || die "keep must be 1 or more"
  [ -d "$DIR" ] || return 0
  find "$DIR" -maxdepth 1 -name "sr-*-nightly.tar" -printf '%f\n' | sort -r | tail -n +"$((keep + 1))" \
    | while read -r f; do rm -f "$DIR/$f"; echo "removed $f"; done
}

case "${1:-}" in
  create) shift; create "$@" ;;
  list) list ;;
  verify) verify "${2:-}" ;;
  restore) restore "${2:-}" "${3:-}" ;;
  prune) prune "${2:-}" ;;
  *) sed -n '3,22p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
