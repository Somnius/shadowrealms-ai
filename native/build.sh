#!/usr/bin/env bash
# Builds the native runtime for ShadowRealms under SR_HOME (default ~/.local/share/shadowrealms).
# Nothing is installed on the system: Python comes from python-build-standalone through uv, with
# its own install dir and cache, and every download is checked against its published checksum.
# Re-running it skips what is already there.
#
#   native/build.sh              backend, PostgreSQL, Redis, Caddy (the site)
#   native/build.sh --voice      also the speech service: voices, TinyASR (CPU transcription), ffmpeg
#   native/build.sh --whisper    --voice plus Whisper, a second transcriber for NVIDIA GPUs (about 3 GB)
#
# Needs: uv, gh (for GitHub downloads), curl, tar, make and a C compiler (Redis is built from source).
set -euo pipefail

SR_HOME="${SR_HOME:-$HOME/.local/share/shadowrealms}"
REPO="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
RT="$SR_HOME/runtime"; DL="$SR_HOME/downloads"
PY=3.12
PG_VERSION=16.16.0          # theseus-rs/postgresql-binaries (portable, only libc from the host)
REDIS_VERSION=7.4.12
REDIS_SHA256=56588ee1648539556f2b6cf4e873e3734afbbe40fa952fec2fcd6b6d7dae2924
CADDY_VERSION=2.11.9
FFMPEG_ASSET=ffmpeg-n8.1-latest-linux64-lgpl-8.1.tar.xz   # BtbN/FFmpeg-Builds, static, LGPL
TORCH_VERSION=2.14.1
WHISPER_REPO=mobiuslabsgmbh/faster-whisper-large-v3-turbo
WHISPER_REV=0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf

voice=0; whisper=0; warn=""
for a in "$@"; do
  case "$a" in
    --voice) voice=1 ;;
    --whisper) voice=1; whisper=1 ;;
    *) echo "unknown option $a (--voice, --whisper)" >&2; exit 2 ;;
  esac
done

export UV_PYTHON_INSTALL_DIR="$RT/python" UV_CACHE_DIR="$SR_HOME/cache" UV_PYTHON_PREFERENCE=only-managed UV_NO_CONFIG=1
mkdir -p "$RT/bin" "$DL"
# where the speech service reads its models (the same rule as native/render_env.py)
python_models_dir() {
  SR_HOME="$SR_HOME" "$RT/venv-backend/bin/python" -I -c 'import importlib.util, os, sys
spec = importlib.util.spec_from_file_location("render_env", sys.argv[1]); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
p = os.path.join(os.environ["SR_HOME"], "settings.env"); s = m.read_env(p) if os.path.exists(p) else {}
print(s.get("VOICE_MODELS_DIR") or os.path.join(s.get("SR_MODELS_DIR") or os.path.join(os.environ["SR_HOME"], "models"), "voice"))' "$REPO/native/render_env.py"
}

step() { printf '\n== %s\n' "$*"; }
nice_make() { taskset -c 0-23 nice -n 10 make -j8 "$@"; }

step "Python $PY (python-build-standalone, not the system Python)"
nice -n 10 uv python install "$PY" -q

venv() {  # NAME, then pip args
  local dir="$RT/venv-$1"; shift
  [ -x "$dir/bin/python" ] || uv venv -q --python "$PY" --relocatable "$dir"
  VIRTUAL_ENV="$dir" nice -n 10 uv pip install -q "$@"
}

step "backend environment"
venv backend -r "$REPO/native/requirements-backend.txt"

if [ ! -x "$RT/pgsql/bin/postgres" ]; then
  step "PostgreSQL $PG_VERSION"
  n="postgresql-$PG_VERSION-x86_64-unknown-linux-gnu.tar.gz"
  ( cd "$DL" && gh release download "$PG_VERSION" -R theseus-rs/postgresql-binaries -p "$n" -p "$n.sha256" --clobber \
    && awk -v f="$n" '{print $1"  "f}' "$n.sha256" | sha256sum -c - \
    && tar -xzf "$n" -C "$RT" && mv "$RT/${n%.tar.gz}" "$RT/pgsql" )
fi

if [ ! -x "$RT/bin/redis-server" ]; then
  step "Redis $REDIS_VERSION (built from source, no systemd or TLS: only libc from the host)"
  ( cd "$DL" && curl -sSLO "https://download.redis.io/releases/redis-$REDIS_VERSION.tar.gz" \
    && echo "$REDIS_SHA256  redis-$REDIS_VERSION.tar.gz" | sha256sum -c - \
    && rm -rf "redis-$REDIS_VERSION" && tar xzf "redis-$REDIS_VERSION.tar.gz" && cd "redis-$REDIS_VERSION" \
    && nice_make BUILD_TLS=no USE_SYSTEMD=no >build.log 2>&1 \
    && strip src/redis-server src/redis-cli && cp src/redis-server src/redis-cli "$RT/bin/" )
fi

if [ ! -x "$RT/bin/caddy" ]; then
  step "Caddy $CADDY_VERSION (web server, replaces nginx)"
  n="caddy_${CADDY_VERSION}_linux_amd64.tar.gz"
  ( cd "$DL" && gh release download "v$CADDY_VERSION" -R caddyserver/caddy -p "$n" -p "caddy_${CADDY_VERSION}_checksums.txt" --clobber \
    && grep " $n\$" "caddy_${CADDY_VERSION}_checksums.txt" | sha512sum -c - && tar xzf "$n" caddy && mv caddy "$RT/bin/" )
fi

if [ "$voice" = 1 ]; then
  step "speech environment (CPU torch for Pocket TTS)"
  venv speech "torch==$TORCH_VERSION" --index-url https://download.pytorch.org/whl/cpu
  venv speech -r "$REPO/speech/requirements.txt"
  sp="$RT/venv-speech/lib/python$PY/site-packages"
  rm -rf "$sp/networkx"   # not used (docs/NATIVE.md); sympy stays: torch imports it for Pocket TTS
  if [ ! -x "$RT/bin/ffmpeg" ]; then
    step "ffmpeg (static)"
    ( cd "$DL" && gh release download latest -R BtbN/FFmpeg-Builds -p "$FFMPEG_ASSET" -p checksums.sha256 --clobber \
      && grep " $FFMPEG_ASSET\$" checksums.sha256 | sha256sum -c - && tar xJf "$FFMPEG_ASSET" \
      && cp "${FFMPEG_ASSET%.tar.xz}/bin/ffmpeg" "${FFMPEG_ASSET%.tar.xz}/bin/ffprobe" "$RT/bin/" )
  fi

  # TinyASR: speech recognition on the CPU (speech/tinyasr, a separate program). Built here with cargo,
  # or taken from this version's GitHub release, checked against the release's own checksum. Without
  # either, the rest still installs and a warning says so at the end.
  tinyasr_build() {
    command -v cargo >/dev/null || return 1
    step "TinyASR (Rust, release build)"
    CARGO_TARGET_DIR="$SR_HOME/cache/tinyasr-target" taskset -c 0-23 nice -n 10 cargo build --release --locked -q \
      --manifest-path "$REPO/speech/tinyasr/Cargo.toml" \
      && install -m 755 "$SR_HOME/cache/tinyasr-target/release/sr-tinyasr" "$RT/bin/sr-tinyasr"
  }
  tinyasr_download() {
    local v n=sr-tinyasr-x86_64-linux
    v="$(sed -n 's/^VERSION=//p' "$REPO/env.template" | head -1)"
    step "TinyASR (the program from release $v)"
    ( cd "$DL" && gh release download "v$v" -R Somnius/shadowrealms-ai -p "$n" -p "$n.sha256" --clobber \
      && sha256sum -c "$n.sha256" && install -m 755 "$n" "$RT/bin/sr-tinyasr" )
  }
  models="$(python_models_dir)"
  tinyasr_build || tinyasr_download \
    || warn="TinyASR was not installed or updated: cargo could not build it, and release $(sed -n 's/^VERSION=//p' "$REPO/env.template" | head -1) has no program for it. Install or update Rust (https://rustup.rs) and run this again."
  "$REPO/speech/tinyasr/fetch-models.sh" "$models/tinyasr" \
    || warn="${warn:+$warn }The TinyASR models could not be downloaded; run this again when online."

  # An install that already has Whisper, packages and model, keeps it up to date
  if [ "$whisper" = 0 ] && [ -d "$sp/faster_whisper" ] \
     && compgen -G "$models/faster-whisper/models--${WHISPER_REPO/\//--}/snapshots/*/model.bin" >/dev/null; then
    whisper=1
  fi
fi

if [ "$whisper" = 1 ]; then
  step "Whisper (optional; needs an NVIDIA GPU)"
  venv speech -r "$REPO/speech/requirements-whisper.txt"
  # Not loaded by ctranslate2; tested without them (docs/NATIVE.md)
  rm -rf "$sp/nvidia/cudnn/lib/libcudnn_engines_precompiled.so.9" "$sp/nvidia/cudnn/lib/libcudnn_adv.so.9" \
         "$sp/nvidia/cuda_nvrtc/lib/libnvrtc.alt.so.12"
  "$RT/venv-speech/bin/python" -I - "$WHISPER_REPO" "$WHISPER_REV" "$models/faster-whisper" <<'PYEOF'
import sys
from huggingface_hub import snapshot_download
repo, rev, root = sys.argv[1:]
try:
    snapshot_download(repo, revision=rev, cache_dir=root, local_files_only=True)
except Exception:
    print("  Whisper model (1.6 GB)", flush=True)
    snapshot_download(repo, revision=rev, cache_dir=root)
PYEOF
  # faster-whisper looks the model up by branch name when it is offline
  ref="$models/faster-whisper/models--${WHISPER_REPO/\//--}/refs"; mkdir -p "$ref"
  [ -s "$ref/main" ] || printf %s "$WHISPER_REV" > "$ref/main"
fi

step "done"
# A port below 1024 needs the bind permission on caddy, and a new caddy binary loses it.
port=""
[ -f "$SR_HOME/settings.env" ] && port=$(sed -n 's/^[[:space:]]*SR_HTTP_PORT[[:space:]]*=[[:space:]]*//p' "$SR_HOME/settings.env" | tail -1 | tr -d "\r\"' " || true)
if [ -n "$port" ] && [ "$port" -lt 1024 ] 2>/dev/null \
   && ! getcap "$RT/bin/caddy" 2>/dev/null | grep -q cap_net_bind_service; then
  echo
  echo "The site uses port $port, and caddy can't bind it yet. Run once (as root):"
  echo "  sudo setcap cap_net_bind_service=+ep $RT/bin/caddy"
  echo
fi
du -sh "$RT"/* 2>/dev/null
if [ -n "$warn" ]; then printf '\nWARNING: %s\n' "$warn" >&2; fi
