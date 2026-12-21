#!/usr/bin/env bash
# Builds the native runtime for ShadowRealms under SR_HOME (default ~/.local/share/shadowrealms).
# Nothing is installed on the system: Python comes from python-build-standalone through uv, with
# its own install dir and cache, and every download is checked against its published checksum.
# Re-running it skips what is already there.
#
#   native/build.sh              backend, PostgreSQL, Redis, Caddy (the site)
#   native/build.sh --voice      also the speech service and a static ffmpeg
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
TINYASR_HF_REV=444b8ff30da9237f4b0e9532bf483d158dde40cb   # TelegramMessenger/TinyASR (GPL-3.0)
TINYASR_SHA256="el.tzf:1812d4438bf59356ffc03658f2a6889b59a7dec00269f3735a0c7465e55c5c6a
en-es-it-pt.tzf:93d31b5893148bc52012611ad0075fd84d1b51eee5b32bac8fca39fa1c8afdf3
silero_vad.onnx:f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31"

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

if [ "${1:-}" = "--voice" ]; then
  step "speech environment (CPU torch; CUDA cuBLAS/cuDNN from wheels, libcuda from the driver)"
  venv speech "torch==$TORCH_VERSION" --index-url https://download.pytorch.org/whl/cpu
  venv speech -r "$REPO/speech/requirements.txt" nvidia-cublas-cu12 "nvidia-cudnn-cu12>=9,<10"
  # Not used by Whisper (ctranslate2) or Pocket TTS; tested without them (docs/NATIVE.md): 869 MB.
  # sympy stays: torch imports it for Pocket TTS.
  sp="$RT/venv-speech/lib/python$PY/site-packages"
  rm -rf "$sp/nvidia/cudnn/lib/libcudnn_engines_precompiled.so.9" "$sp/nvidia/cudnn/lib/libcudnn_adv.so.9" \
         "$sp/nvidia/cuda_nvrtc/lib/libnvrtc.alt.so.12" "$sp/networkx"
  if [ ! -x "$RT/bin/ffmpeg" ]; then
    step "ffmpeg (static)"
    ( cd "$DL" && gh release download latest -R BtbN/FFmpeg-Builds -p "$FFMPEG_ASSET" -p checksums.sha256 --clobber \
      && grep " $FFMPEG_ASSET\$" checksums.sha256 | sha256sum -c - && tar xJf "$FFMPEG_ASSET" \
      && cp "${FFMPEG_ASSET%.tar.xz}/bin/ffmpeg" "${FFMPEG_ASSET%.tar.xz}/bin/ffprobe" "$RT/bin/" )
  fi
fi

if [ "${1:-}" = "--voice" ]; then
  # tinyasr: CPU speech-to-text (speech/tinyasr, GPL-3.0, a separate program). Needs cargo; without it
  # the speech service uses Whisper only.
  if command -v cargo >/dev/null; then
    step "tinyasr (Rust, release build)"
    if CARGO_TARGET_DIR="$SR_HOME/cache/tinyasr-target" taskset -c 0-23 nice -n 10 cargo build --release -q \
         --manifest-path "$REPO/speech/tinyasr/Cargo.toml"; then
      cp "$SR_HOME/cache/tinyasr-target/release/sr-tinyasr" "$RT/bin/"
    else
      echo "  tinyasr build failed: speech recognition uses Whisper only"
    fi
  else
    echo "  cargo not found: skipping tinyasr (speech recognition uses Whisper only)"
  fi
  td="$(python_models_dir)/tinyasr"; mkdir -p "$td"
  bad=0
  while IFS=: read -r f sum; do
    [ -f "$td/$f" ] && echo "$sum  $td/$f" | sha256sum -c --quiet - 2>/dev/null && continue
    step "tinyasr model $f"
    curl -fsSL "https://huggingface.co/TelegramMessenger/TinyASR/resolve/$TINYASR_HF_REV/models/$f.gz" | gunzip > "$td/$f.part" \
      && echo "$sum  $td/$f.part" | sha256sum -c --quiet - && mv "$td/$f.part" "$td/$f" \
      || { rm -f "$td/$f.part"; echo "  $f: download or checksum failed" >&2; bad=1; }
  done <<< "$TINYASR_SHA256"
  [ "$bad" = 0 ] || { echo "tinyasr models are missing: fix the download and run build.sh --voice again" >&2; exit 1; }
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
